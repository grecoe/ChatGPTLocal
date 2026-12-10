from datetime import date, datetime, timezone
import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from Scripts import calendar_reader as reader
from Scripts import job_details


VALID_JOB_DESCRIPTION = (
    "JobId: TEST-JOB-1\nJobCode: TEST-1\nJobType: remote\nHours: 2.5\n"
    "Location: Example Office\nDescription: Synthetic work"
)
VALID_JOB_FIELDS = {
    "job_id": "TEST-JOB-1",
    "job_code": "TEST-1",
    "job_type": "remote",
    "location": "Example Office",
    "hours": 2.5,
    "mileage": None,
    "job_description": "Synthetic work",
    "customer_name": None,
    "customer_address": None,
    "comments": "",
}


def event_block(
    uid="test-event",
    title="Billable: Synthetic event",
    description=VALID_JOB_DESCRIPTION,
    start="20261201T090000Z",
    end="20261201T170000Z",
    extra=(),
):
    lines = ["BEGIN:VEVENT", f"UID:{uid}", f"SUMMARY:{title}"]
    if start is not None:
        lines.append(f"DTSTART{start}" if start.startswith(";") else f"DTSTART:{start}")
    if end is not None:
        lines.append(f"DTEND{end}" if end.startswith(";") else f"DTEND:{end}")
    if description is not None:
        escaped = description.replace("\\", "\\\\").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")
        lines.append("DESCRIPTION:" + escaped)
    return "\r\n".join([*lines, *extra, "END:VEVENT"])


class JobDetailsTests(unittest.TestCase):
    def test_general_customer_fields_preserve_separate_multiline_addresses(self):
        result = job_details.parse_job_details(
            VALID_JOB_DESCRIPTION.replace("TEST-1", "General")
            + "\nCUSTOMERNAME: Synthetic Customer & Team"
            "\ncustomeraddress: 100 Example Lane\nSuite 2\nSampletown, MA 00000"
            "\nMileage: 0"
        )
        self.assertEqual(result["customer_name"], "Synthetic Customer & Team")
        self.assertEqual(result["customer_address"], "100 Example Lane\nSuite 2\nSampletown, MA 00000")
        self.assertEqual(result["location"], "Example Office")
        self.assertEqual(result["job_description"], "Synthetic work")
        self.assertEqual(result["comments"], "")

    def test_general_requires_customer_fields_without_changing_other_job_codes(self):
        for key, label in (("customer_name", "CustomerName"), ("customer_address", "CustomerAddress")):
            invalid_values = (None, 123, False) if key == "customer_address" else (None, "", " \t", 123, False)
            for value in invalid_values:
                with self.subTest(key=key, value=value):
                    record = {
                        **VALID_JOB_FIELDS, "job_code": "General", "is_billable": True, "processed": False,
                        "customer_name": "Synthetic Customer", "customer_address": "100 Example Lane",
                        key: value,
                    }
                    self.assertFalse(job_details.is_valid_billable_job(record))
                    self.assertTrue(reader.needs_calendar_check(record))
                    self.assertTrue(any(label in error for error in job_details.job_validation_errors(record)))
        self.assertTrue(job_details.is_valid_billable_job({**VALID_JOB_FIELDS, "is_billable": True}))
        missing = job_details.parse_job_details(VALID_JOB_DESCRIPTION.replace("TEST-1", "General"))
        self.assertIn("CustomerName is required", missing["comments"])
        self.assertIn("CustomerAddress is required", missing["comments"])

    def test_general_accepts_explicitly_blank_customer_address_but_not_customer_name(self):
        description = (
            VALID_JOB_DESCRIPTION.replace("TEST-1", "General")
            + "\nCustomerName: Synthetic Customer\nCustomerAddress: "
        )
        for value in ("", " \t"):
            with self.subTest(value=value):
                result = job_details.parse_job_details(description + value)
                self.assertEqual(result["customer_address"], "")
                self.assertEqual(result["comments"], "")
                self.assertTrue(job_details.is_valid_billable_job({**result, "is_billable": True}))
                missing_name = job_details.parse_job_details(
                    description.replace("Synthetic Customer", value),
                )
                self.assertIn("CustomerName is required", missing_name["comments"])

    def test_general_duplicate_customer_labels_are_invalid(self):
        description = (
            VALID_JOB_DESCRIPTION.replace("TEST-1", "General")
            + "\nCustomerName: Synthetic Customer\nCustomerAddress: 100 Example Lane"
        )
        for label in ("CustomerName", "CustomerAddress"):
            with self.subTest(label=label):
                result = job_details.parse_job_details(description + f"\n{label}: Other")
                self.assertIn(f"Duplicate {label}", result["comments"])
                self.assertFalse(job_details.is_valid_billable_job({**result, "is_billable": True}))

    def test_remote_requires_no_mileage_and_preserves_multiline_description(self):
        result = job_details.parse_job_details(
            "jobid: TEST-JOB-1\r\njobcode: TEST-1\r\nJOBTYPE: REMOTE\r\nHOURS: 2.5\r\n"
            "Location: Example Office\r\n"
            "Description: Synthetic work\r\nSecond line."
        )
        self.assertEqual(result, {
            **VALID_JOB_FIELDS, "job_description": "Synthetic work\nSecond line.",
        })

    def test_location_is_required_for_both_types_and_accepts_multiline_addresses(self):
        for job_type in ("remote", "onsite"):
            for value in (None, " \t", "Example Office\n123 Example Road\nSampletown"):
                with self.subTest(job_type=job_type, value=value):
                    description = VALID_JOB_DESCRIPTION.replace("remote", job_type)
                    description = description.replace("Location: Example Office\n", "")
                    if value is not None:
                        description = description.replace("Description:", f"Location: {value}\nDescription:")
                    result = job_details.parse_job_details(description + "\nMileage: 0")
                    if value is not None and value.strip():
                        self.assertEqual(result["location"], value)
                        self.assertEqual(result["job_description"], "Synthetic work")
                        self.assertEqual(result["comments"], "")
                    else:
                        self.assertIsNone(result["location"])
                        self.assertIn("Location is required", result["comments"])
                        self.assertFalse(job_details.is_valid_billable_job({**result, "is_billable": True}))

    def test_job_id_is_optional_but_preserves_supplied_string_values(self):
        for value in (None, "", " \t", " JOB-001 ", "000123"):
            with self.subTest(value=value):
                description = VALID_JOB_DESCRIPTION.replace("JobId: TEST-JOB-1\n", "")
                if value is not None:
                    description += f"\nJobId: {value}"
                result = job_details.parse_job_details(description)
                expected = value.strip() if value is not None else ""
                self.assertEqual(result["job_id"], expected or None)
                if expected or value is None:
                    self.assertEqual(result["comments"], "")
                    self.assertEqual(result["job_description"], "Synthetic work")
                    self.assertTrue(job_details.is_valid_billable_job({**result, "is_billable": True}))
                else:
                    self.assertIn("JobId, when supplied", result["comments"])
                    self.assertFalse(job_details.is_valid_billable_job({**result, "is_billable": True}))

    def test_invalid_cached_job_ids_are_rechecked_and_cannot_be_queued(self):
        for value in ("", " \t", 123, False, [], {}):
            with self.subTest(value=value):
                record = {
                    **VALID_JOB_FIELDS, "job_id": value, "is_billable": True, "processed": False,
                }
                self.assertFalse(job_details.is_valid_billable_job(record))
                self.assertTrue(reader.needs_calendar_check(record))
                self.assertTrue(any("JobId" in error for error in job_details.job_validation_errors(record)))

    def test_onsite_accepts_zero_and_decimal_mileage(self):
        for value in ("0", "0.0", "12.5"):
            with self.subTest(value=value):
                result = job_details.parse_job_details(
                    VALID_JOB_DESCRIPTION.replace("remote", "onsite") + f"\nMileage: {value}"
                )
                self.assertEqual(result["comments"], "")
                self.assertEqual(result["mileage"], float(value))

    def test_hours_accept_zero_and_decimals_for_remote_and_onsite_jobs(self):
        for job_type in ("remote", "onsite"):
            for value in ("0", "0.0", "2.75"):
                with self.subTest(job_type=job_type, value=value):
                    description = (
                        VALID_JOB_DESCRIPTION.replace("remote", job_type)
                        .replace("Hours: 2.5", f"Hours: {value}")
                    )
                    result = job_details.parse_job_details(description + "\nMileage: 0")
                    self.assertEqual(result["comments"], "")
                    self.assertEqual(result["hours"], float(value))
                    self.assertTrue(job_details.is_valid_billable_job({**result, "is_billable": True}))

    def test_missing_and_invalid_hours_block_billable_jobs(self):
        for job_type in ("remote", "onsite"):
            for value in (None, "", "-1", "two", "NaN", "inf", "-Infinity", "1e9999"):
                with self.subTest(job_type=job_type, value=value):
                    description = (
                        VALID_JOB_DESCRIPTION.replace("remote", job_type)
                        .replace("Hours: 2.5\n", "")
                    )
                    if value is not None:
                        description += f"\nHours: {value}"
                    result = job_details.parse_job_details(description + "\nMileage: 0")
                    self.assertIn("Hours", result["comments"])
                    self.assertFalse(job_details.is_valid_billable_job({**result, "is_billable": True}))
                    json.dumps(result, allow_nan=False)

    def test_invalid_cached_hours_are_not_treated_as_valid_numbers(self):
        for value in (None, True, "2.5", -1, float("nan"), float("inf")):
            with self.subTest(value=value):
                record = {**VALID_JOB_FIELDS, "hours": value, "is_billable": True}
                self.assertFalse(job_details.is_valid_billable_job(record))
                self.assertTrue(any("Hours" in error for error in job_details.job_validation_errors(record)))

    def test_missing_and_invalid_required_fields_have_readable_comments(self):
        cases = [
            ("", ("JobCode", "JobType", "Description")),
            (None, ("JobCode", "JobType", "Description")),
            ("JobCode: \nJobType: hybrid\nDescription: ", ("JobCode", "JobType", "Description")),
            (VALID_JOB_DESCRIPTION.replace("remote", "onsite"), ("Mileage is required",)),
        ]
        for description, messages in cases:
            with self.subTest(description=description):
                result = job_details.parse_job_details(description)
                for message in messages:
                    self.assertIn(message, result["comments"])
                self.assertFalse(job_details.is_valid_billable_job({**result, "is_billable": True}))

    def test_onsite_rejects_negative_nonnumeric_and_nonfinite_mileage(self):
        for value in ("-1", "twelve", "NaN", "inf", "-Infinity", "1e9999", ""):
            with self.subTest(value=value):
                result = job_details.parse_job_details(
                    VALID_JOB_DESCRIPTION.replace("remote", "onsite") + f"\nMileage: {value}"
                )
                self.assertIn("Mileage", result["comments"])
                self.assertFalse(job_details.is_valid_billable_job({**result, "is_billable": True}))
                json.dumps(result, allow_nan=False)

    def test_rich_text_preserves_labels_lines_and_entities(self):
        result = job_details.parse_job_details(
            '<div><b>JobCode:</b> TEST-1</div><div>JobType: onsite<br>'
            'Hours: 2.5<br>Mileage: 12.5</div>'
            '<p>Description: Install &amp; configure equipment.</p>'
            '<div>Location: Example Office</div>'
            '<div><b>JobId:</b> TEST-JOB-1</div>'
            '<script>JobCode: hidden</script>'
        )
        self.assertEqual(result, {
            **VALID_JOB_FIELDS, "job_type": "onsite", "mileage": 12.5,
            "job_description": "Install & configure equipment.",
        })

    def test_duplicate_labels_are_not_silently_overwritten(self):
        for line, label in (
            ("JobId: SECOND", "JobId"), ("JobCode: SECOND", "JobCode"), ("Hours: 5", "Hours"),
            ("Location: SECOND", "Location"),
        ):
            with self.subTest(label=label):
                result = job_details.parse_job_details(VALID_JOB_DESCRIPTION + "\n" + line)
                self.assertEqual(result["job_id"], "TEST-JOB-1")
                self.assertEqual(result["job_code"], "TEST-1")
                self.assertEqual(result["hours"], 2.5)
                self.assertIn(f"Duplicate {label}", result["comments"])
                self.assertFalse(job_details.is_valid_billable_job({**result, "is_billable": True}))

    def test_remote_mileage_is_ignored_because_it_does_not_apply(self):
        result = job_details.parse_job_details(VALID_JOB_DESCRIPTION + "\nMileage: not applicable")
        self.assertEqual(result, VALID_JOB_FIELDS)


class DateWindowTests(unittest.TestCase):
    def test_explicit_dates_include_entire_end_day_across_dst(self):
        lower, upper = reader.resolve_window(date(2026, 3, 7), date(2026, 3, 8), "America/New_York")
        self.assertEqual(lower.isoformat(), "2026-03-07T00:00:00-05:00")
        self.assertEqual(upper.isoformat(), "2026-03-09T00:00:00-04:00")
        self.assertEqual(
            (upper.astimezone(timezone.utc) - lower.astimezone(timezone.utc)).total_seconds() / 3600, 47
        )

    def test_start_only_ends_at_current_instant(self):
        now = datetime(2026, 12, 8, 13, 30, tzinfo=timezone.utc)
        lower, upper = reader.resolve_window(date(2026, 12, 1), None, "America/New_York", now)
        self.assertEqual(lower.isoformat(), "2026-12-01T00:00:00-05:00")
        self.assertEqual(upper, now)

    def test_invalid_ranges_and_time_zones_are_explicit_errors(self):
        for start, end, zone in (
            (date(2026, 12, 2), date(2026, 12, 1), "UTC"),
            (date(9999, 12, 31), date(9999, 12, 31), "UTC"),
            (date(2026, 12, 1), None, "Not/AZone"),
            (date(2026, 12, 9), None, "UTC"),
        ):
            with self.subTest(start=start, end=end, zone=zone):
                with self.assertRaises(reader.CalendarError):
                    reader.resolve_window(start, end, zone, datetime(2026, 12, 8, tzinfo=timezone.utc))

    def test_dates_are_strict_yyyy_mm_dd(self):
        for value in ("20261201", "2026-2-1", "2026-02-30"):
            with self.subTest(value=value):
                with self.assertRaises(reader.argparse.ArgumentTypeError):
                    reader.parse_date(value)

    def test_reversed_dates_do_not_access_any_files(self):
        args = reader.parser().parse_args(["read", "--start", "2026-12-02", "--end", "2026-12-01"])
        with patch.object(reader, "select_ics_file") as select, patch.object(reader, "load_tracker") as load:
            with self.assertRaises(reader.CalendarError):
                reader.run(args)
        select.assert_not_called()
        load.assert_not_called()


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(reader, "ROOT", self.root))
        self.source = self.root / "Data" / "export.ics"
        self.tracker = self.root / "CalendarData" / "events.json"

    def write_calendar(self, *events, name="Synthetic calendar", zone="UTC"):
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Calendar workspace tests//EN"]
        if name is not None:
            lines.append("X-WR-CALNAME:" + name)
        if zone is not None:
            lines.append("X-WR-TIMEZONE:" + zone)
        lines.extend([*events, "END:VCALENDAR", ""])
        self.source.parent.mkdir(parents=True, exist_ok=True)
        self.source.write_bytes("\r\n".join(lines).encode("utf-8"))

    def read(self, start=date(2026, 12, 1), end=date(2026, 12, 2), query=None, zone=None, calendar_id=None):
        return reader.read_events(
            self.source, calendar_id, start, end, zone, query, reader.load_tracker(self.tracker)
        )

    def track(self, **kwargs):
        return reader.update_tracker(self.read(**kwargs))

    def saved(self):
        return json.loads(self.tracker.read_text(encoding="utf-8"))

    def complete(self, record):
        record.update({
            "processed": True,
            "processed_at": "2026-12-08T09:00:00+00:00",
            "invoice_file": str(self.root / "synthetic-invoice.pdf"),
        })


class IcsReadTests(WorkspaceTests):
    def test_selects_only_ics_file_under_data_and_accepts_explicit_path(self):
        self.write_calendar()
        renamed = self.source.with_suffix(".ICS")
        self.source.rename(renamed)
        self.assertEqual(reader.select_ics_file(None), renamed)
        explicit = self.root / "other.ics"
        self.assertEqual(reader.select_ics_file(explicit), explicit)

    def test_missing_or_ambiguous_export_requires_explicit_selection(self):
        with self.assertRaises(reader.CalendarError) as caught:
            reader.select_ics_file(None)
        self.assertEqual(caught.exception.code, "ics_file_required")
        self.write_calendar()
        self.source.with_name("another.ics").write_bytes(self.source.read_bytes())
        with self.assertRaises(reader.CalendarError) as caught:
            reader.select_ics_file(None)
        self.assertEqual(caught.exception.code, "ics_file_required")

    def test_reads_export_without_modifying_it_or_requiring_network(self):
        self.write_calendar(event_block())
        before = hashlib.sha256(self.source.read_bytes()).digest()
        result = self.read()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["count"], 1)
        event = result["events"][0]
        self.assertEqual(event["ics_uid"], "test-event")
        self.assertEqual(event["description"], VALID_JOB_DESCRIPTION)
        self.assertIsNone(event["recurringEventId"])
        self.assertIsNone(event["originalStartTime"])
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).digest(), before)
        self.assertFalse(self.tracker.exists())

    def test_end_date_is_inclusive_and_overlap_is_included(self):
        self.write_calendar(
            event_block("before", start="20261130T220000Z", end="20261201T010000Z"),
            event_block("late", start="20261202T230000Z", end="20261203T000000Z"),
            event_block("after", start="20261203T000000Z", end="20261203T010000Z"),
            event_block("ended", start="20261130T220000Z", end="20261201T000000Z"),
        )
        result = self.read()
        self.assertEqual({event["ics_uid"] for event in result["events"]}, {"before", "late"})

    def test_all_day_events_and_exclusive_dtend(self):
        self.write_calendar(
            event_block("all-day", start=";VALUE=DATE:20261202", end=";VALUE=DATE:20261203"),
            event_block("ended", start=";VALUE=DATE:20261130", end=";VALUE=DATE:20261201"),
        )
        events = self.read()["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["start"], {"date": "2026-12-02"})
        self.assertEqual(events[0]["end"], {"date": "2026-12-03"})

    def test_missing_dtend_defaults_to_one_day_or_zero_duration(self):
        self.write_calendar(
            event_block("all-day", start=";VALUE=DATE:20261201", end=None),
            event_block("instant", end=None),
            event_block("duration", end=None, extra=("DURATION:PT2H",)),
        )
        events = {event["ics_uid"]: event for event in self.read()["events"]}
        self.assertEqual(events["all-day"]["end"], {"date": "2026-12-02"})
        self.assertEqual(events["instant"]["start"], events["instant"]["end"])
        self.assertEqual(events["duration"]["end"]["dateTime"], "2026-12-01T11:00:00+00:00")

    def test_floating_dates_use_export_timezone_not_filter_timezone(self):
        self.write_calendar(
            event_block(start="20261201T090000", end="20261201T100000"),
            zone="America/New_York",
        )
        result = self.read(zone="UTC")
        instant = datetime.fromisoformat(result["events"][0]["start"]["dateTime"])
        self.assertEqual(instant.astimezone(timezone.utc).hour, 14)

    def test_floating_dates_without_metadata_use_explicit_timezone(self):
        self.write_calendar(event_block(start="20261201T090000", end="20261201T100000"), zone=None)
        result = self.read(zone="America/New_York")
        instant = datetime.fromisoformat(result["events"][0]["start"]["dateTime"])
        self.assertEqual(instant.astimezone(timezone.utc).hour, 14)

    def test_expands_recurrences_and_honors_excluded_and_added_dates(self):
        self.write_calendar(event_block(extra=(
            "RRULE:FREQ=DAILY;COUNT=3", "EXDATE:20261202T090000Z", "RDATE:20261205T090000Z",
        )))
        events = self.read(end=date(2026, 12, 6))["events"]
        self.assertEqual(
            {event["originalStartTime"]["dateTime"] for event in events},
            {"2026-12-01T09:00:00+00:00", "2026-12-03T09:00:00+00:00", "2026-12-05T09:00:00+00:00"},
        )
        self.assertEqual(len({event["id"] for event in events}), 3)

    def test_all_day_recurring_occurrences_have_distinct_original_dates(self):
        self.write_calendar(event_block(
            start=";VALUE=DATE:20261201", end=";VALUE=DATE:20261202",
            extra=("RRULE:FREQ=DAILY;COUNT=2",),
        ))
        events = self.read()["events"]
        self.assertEqual(len({event["id"] for event in events}), 2)
        self.assertEqual(
            {event["originalStartTime"]["date"] for event in events}, {"2026-12-01", "2026-12-02"}
        )

    def test_recurring_local_times_follow_daylight_saving_changes(self):
        self.write_calendar(event_block(
            start=";TZID=America/New_York:20260307T090000",
            end=";TZID=America/New_York:20260307T100000",
            extra=("RRULE:FREQ=DAILY;COUNT=3",),
        ), zone="America/New_York")
        events = self.read(start=date(2026, 3, 7), end=date(2026, 3, 9))["events"]
        self.assertEqual(len(events), 3)
        self.assertEqual(
            [datetime.fromisoformat(event["start"]["dateTime"]).astimezone(timezone.utc).hour for event in events],
            [14, 13, 13],
        )

    def test_moved_recurring_occurrence_keeps_identity_across_exports(self):
        master = event_block(title="No marker", extra=("RRULE:FREQ=DAILY;COUNT=2",))
        self.write_calendar(master)
        first = self.track()
        original = {
            event["original_start_time"]["dateTime"]: event for event in first["pending_jobs"]
        }
        self.assertEqual(original, {})
        saved = self.saved()["events"]
        second = next(record for record in saved if record["original_start_time"]["dateTime"].startswith("2026-12-02"))
        self.write_calendar(master, event_block(
            title="Billable: Moved occurrence", start="20261205T110000Z", end="20261205T120000Z",
            extra=("RECURRENCE-ID:20261202T090000Z",),
        ))
        result = self.track(start=date(2026, 12, 7), end=date(2026, 12, 7))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["pending_job_count"], 1)
        moved = result["pending_jobs"][0]
        self.assertEqual(moved["event_id"], second["event_id"])
        self.assertEqual(moved["original_start_time"], second["original_start_time"])
        self.assertTrue(moved["start"]["dateTime"].startswith("2026-12-05"))
        self.assertEqual(len(self.saved()["events"]), 2)

    def test_canceled_recurrence_is_not_discovered_and_preserves_stored_record(self):
        master = event_block(title="No marker", extra=("RRULE:FREQ=DAILY;COUNT=2",))
        self.write_calendar(master)
        self.track()
        previous = self.saved()["events"]
        self.write_calendar(master, event_block(
            start=None, end=None, extra=("RECURRENCE-ID:20261202T090000Z", "STATUS:CANCELLED"),
        ))
        result = self.track()
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["discovered_event_count"], 1)
        self.assertEqual(result["recheck_errors"][0]["code"], "event_canceled")
        canceled = next(record for record in self.saved()["events"] if record["event_id"] == result["recheck_errors"][0]["event_id"])
        self.assertEqual(canceled, next(record for record in previous if record["event_id"] == canceled["event_id"]))

    def test_canceled_single_without_dates_is_not_discovered(self):
        self.write_calendar(event_block(start=None, end=None, extra=("STATUS:CANCELLED",)))
        self.assertEqual(self.read()["events"], [])

    def test_folded_utf8_and_escaped_descriptions_reach_job_validation(self):
        self.write_calendar(event_block(description=VALID_JOB_DESCRIPTION.replace("Synthetic work", "Caf\u00e9, setup; check.")))
        content = self.source.read_text(encoding="utf-8").replace("JobType: remote", "JobType: re\n mote")
        self.source.write_text(content, encoding="utf-8")
        result = self.track()
        self.assertEqual(result["pending_job_count"], 1)
        self.assertEqual(result["pending_jobs"][0]["job_description"], "Caf\u00e9, setup; check.")

    def test_local_query_narrows_discovery_but_not_stored_rechecks(self):
        self.write_calendar(event_block("old", title="No marker"))
        self.track()
        self.write_calendar(
            event_block("old"),
            event_block("match", title="Billable: FILTER"),
            event_block("not-matched"),
        )
        result = self.track(query="filter")
        self.assertEqual(result["discovered_event_count"], 1)
        self.assertEqual(result["pending_job_count"], 2)
        self.assertEqual({record["ics_uid"] for record in result["pending_jobs"]}, {"old", "match"})

    def test_calendar_name_is_required_unless_stable_id_is_supplied(self):
        self.write_calendar(event_block(), name=None)
        with self.assertRaises(reader.CalendarError) as caught:
            self.read()
        self.assertEqual(caught.exception.code, "calendar_id_required")
        self.assertEqual(self.read(calendar_id="chosen-calendar")["calendar_id"], "chosen-calendar")

    def test_missing_file_is_an_explicit_read_error(self):
        with self.assertRaises(reader.CalendarError) as caught:
            self.read()
        self.assertEqual(caught.exception.code, "ics_read_failed")

    def test_invalid_or_duplicate_calendar_data_does_not_create_tracker(self):
        invalid_events = (
            event_block().replace("UID:test-event\r\n", ""),
            event_block(extra=("RRULE:FREQ=INVALID",)),
            event_block(start="20261202T090000Z", end="20261201T170000Z"),
            event_block(start=";TZID=Unknown/Zone:20261201T090000"),
            event_block().replace("DTSTART:20261201T090000Z", "DTSTART:not-a-date"),
            event_block() + "\r\n" + event_block(),
        )
        for event in invalid_events:
            with self.subTest(event=event):
                self.write_calendar(event)
                with self.assertRaises(reader.CalendarError) as caught:
                    self.track()
                self.assertEqual(caught.exception.code, "ics_invalid")
                self.assertFalse(self.tracker.exists())

    def test_invalid_file_content_is_not_leaked_to_output(self):
        self.source.parent.mkdir()
        self.source.write_text("not an ICS file: synthetic private details", encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = reader.main(["read", "--start", "2026-12-01"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.getvalue())["code"], "ics_invalid")
        self.assertNotIn("synthetic private details", output.getvalue())


class TrackerTests(WorkspaceTests):
    def test_module_cli_uses_workspace_data_and_tracker_directories(self):
        self.write_calendar(event_block())
        shutil.copytree(
            Path(reader.__file__).resolve().parent,
            self.root / "Scripts",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        child = subprocess.run(
            [
                sys.executable, "-m", "Scripts.calendar_reader", "read",
                "--start", "2026-12-01", "--end", "2026-12-02",
            ],
            cwd=self.root, capture_output=True, text=True, check=True, timeout=15,
        )
        result = json.loads(child.stdout)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(Path(result["source_file"]), self.source)
        self.assertEqual(Path(result["tracker_file"]), self.tracker)
        self.assertEqual(result["pending_job_count"], 1)
        self.assertEqual(self.saved()["events"][0]["job_id"], "TEST-JOB-1")
        self.assertFalse((self.root / "Scripts" / "CalendarData").exists())

    def test_cli_creates_tracker_with_job_fields_and_unprocessed_state(self):
        self.write_calendar(event_block())
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = reader.main(["read", "--start", "2026-12-01", "--end", "2026-12-02"])
        self.assertEqual(code, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(Path(result["tracker_file"]), self.tracker)
        record = self.saved()["events"][0]
        self.assertEqual(self.saved()["schema_version"], 1)
        self.assertEqual(record["source"], "ics")
        self.assertEqual(record["ics_uid"], "test-event")
        self.assertFalse(record["processed"])
        self.assertIsNone(record["processed_at"])
        self.assertIsNone(record["invoice_file"])
        self.assertEqual(record["first_seen_at"], record["last_seen_at"])
        self.assertNotIn("description", record)
        for key, value in VALID_JOB_FIELDS.items():
            self.assertEqual(record[key], value)
        self.assertEqual({path.name for path in self.tracker.parent.iterdir()}, {"events.json", ".events.lock"})

    def test_billable_marker_is_a_case_insensitive_title_substring(self):
        cases = [
            ("Billable: Synthetic work", True), ("Client - billable: work", True),
            ("BILLABLE: Work", True), ("Billable without colon", False), ("", False),
        ]
        self.write_calendar(*(event_block(str(index), title) for index, (title, _) in enumerate(cases)))
        self.track()
        self.assertEqual([record["is_billable"] for record in self.saved()["events"]], [flag for _, flag in cases])

    def test_valid_and_completed_records_are_frozen_while_old_unmarked_job_becomes_billable(self):
        self.write_calendar(event_block("valid"), event_block("paid", title="No marker"), event_block("old", title="No marker"))
        self.track()
        tracker = self.saved()
        paid = next(record for record in tracker["events"] if record["ics_uid"] == "paid")
        self.complete(paid)
        self.tracker.write_text(json.dumps(tracker), encoding="utf-8")
        original = {record["ics_uid"]: record.copy() for record in tracker["events"]}
        self.write_calendar(
            event_block("valid", title="Marker removed", description=None),
            event_block("paid"),
            event_block("old"),
        )
        result = self.track(start=date(2026, 12, 7), end=date(2026, 12, 7))
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["pending_job_count"], 2)
        records = {record["ics_uid"]: record for record in self.saved()["events"]}
        self.assertEqual(records["paid"], original["paid"])
        self.assertEqual(records["valid"], original["valid"])
        self.assertEqual(records["old"]["first_seen_at"], original["old"]["first_seen_at"])
        self.assertEqual([notice["code"] for notice in result["notifications"]], ["became_billable"])
        repeated = self.track()
        self.assertEqual(repeated["count"], 0)
        self.assertEqual(repeated["pending_jobs"], result["pending_jobs"])
        self.assertEqual(repeated["notifications"], [])

    def test_invalid_job_is_rechecked_until_fixed_and_then_retried_from_cache(self):
        self.write_calendar(event_block(description="JobType: onsite\nDescription: Synthetic work"))
        first = self.track()
        record = self.saved()["events"][0]
        self.assertTrue(record["is_billable"])
        for label in ("JobCode", "Hours", "Mileage"):
            self.assertIn(label, record["comments"])
        self.assertEqual(first["pending_jobs"], [])
        self.assertEqual(first["notifications"][0]["code"], "job_validation_failed")
        self.write_calendar(event_block(description=VALID_JOB_DESCRIPTION.replace("remote", "onsite") + "\nMileage: 0"))
        corrected = self.track(start=date(2026, 12, 7), end=date(2026, 12, 7))
        self.assertEqual(corrected["pending_job_count"], 1)
        self.assertEqual(corrected["pending_jobs"][0]["comments"], "")
        self.assertEqual(corrected["pending_jobs"][0]["mileage"], 0)
        self.assertEqual(corrected["notifications"][0]["code"], "job_ready")
        repeated = self.track()
        self.assertEqual(repeated["count"], 0)
        self.assertEqual(repeated["pending_jobs"], corrected["pending_jobs"])
        self.assertEqual(repeated["notifications"], [])

    def test_legacy_missing_job_fields_are_rechecked_but_completed_history_is_unchanged(self):
        self.write_calendar(event_block("legacy"), event_block("paid"))
        self.track()
        tracker = self.saved()
        self.complete(tracker["events"][1])
        for record in tracker["events"]:
            for key in VALID_JOB_FIELDS:
                del record[key]
        paid = tracker["events"][1].copy()
        self.tracker.write_text(json.dumps(tracker), encoding="utf-8")
        fixed = self.track()
        self.assertEqual(fixed["count"], 1)
        self.assertEqual(fixed["pending_job_count"], 1)
        self.assertEqual(self.saved()["events"][1], paid)

    def test_hours_are_explicit_not_calendar_duration_and_missing_hours_block_queue(self):
        self.write_calendar(event_block(description=VALID_JOB_DESCRIPTION.replace("Hours: 2.5\n", "")))
        blocked = self.track()
        self.assertEqual(blocked["pending_jobs"], [])
        self.assertIsNone(self.saved()["events"][0]["hours"])
        self.assertIn("Hours", self.saved()["events"][0]["comments"])
        self.write_calendar(event_block())
        fixed = self.track()
        self.assertEqual(fixed["pending_jobs"][0]["hours"], 2.5)
        self.assertEqual(fixed["notifications"][0]["code"], "job_ready")

    def test_missing_mcdhh_request_id_is_saved_with_comments_until_corrected(self):
        description = VALID_JOB_DESCRIPTION.replace("TEST-1", "MCDHH").replace("JobId: TEST-JOB-1\n", "")
        self.write_calendar(event_block(
            description=description,
        ))
        blocked = self.track()
        original = self.saved()["events"][0]
        self.assertIsNone(original["job_id"])
        self.assertIn("RequestId is required", original["comments"])
        self.assertEqual(blocked["pending_jobs"], [])
        self.assertEqual(blocked["notifications"][0]["code"], "job_validation_failed")
        self.write_calendar(event_block(description=description + "\nRequestId: 000123"))
        fixed = self.track(start=date(2026, 12, 7), end=date(2026, 12, 7))
        record = fixed["pending_jobs"][0]
        self.assertEqual(record["request_id"], "000123")
        self.assertEqual(record["comments"], "")
        self.assertEqual(record["event_id"], original["event_id"])
        self.assertEqual(record["first_seen_at"], original["first_seen_at"])
        self.assertEqual(fixed["notifications"][0]["code"], "job_ready")
        self.write_calendar(event_block(
            description=description + "\nRequestId: CHANGED",
        ))
        retry = self.track()
        self.assertEqual(retry["count"], 0)
        self.assertEqual(retry["pending_jobs"], fixed["pending_jobs"])

    def test_legacy_missing_request_id_is_rechecked_without_modifying_completed_history(self):
        description = VALID_JOB_DESCRIPTION.replace("TEST-1", "MCDHH") + "\nRequestId: 000123"
        self.write_calendar(
            event_block("legacy", description=description), event_block("paid", description=description),
        )
        self.track()
        tracker = self.saved()
        self.complete(tracker["events"][1])
        for record in tracker["events"]:
            del record["request_id"]
        paid = tracker["events"][1].copy()
        self.tracker.write_text(json.dumps(tracker), encoding="utf-8")
        loaded = reader.load_tracker(self.tracker)
        legacy = next(record for record in loaded.values() if record["ics_uid"] == "legacy")
        self.assertIn("RequestId is required", legacy["comments"])
        self.assertTrue(reader.needs_calendar_check(legacy))
        fixed = self.track(start=date(2026, 12, 7), end=date(2026, 12, 7))
        self.assertEqual(fixed["count"], 1)
        self.assertEqual(fixed["pending_job_count"], 1)
        self.assertEqual(fixed["pending_jobs"][0]["request_id"], "000123")
        self.assertEqual(fixed["notifications"][0]["code"], "job_ready")
        self.assertEqual(self.saved()["events"][1], paid)

    def test_empty_discovery_retries_all_valid_jobs_without_reading_their_details(self):
        self.write_calendar(event_block())
        first = self.track()
        with patch.object(reader, "parse_job_details", side_effect=AssertionError("Protected job was revalidated")):
            retry = self.track(start=date(2026, 12, 7), end=date(2026, 12, 7))
        self.assertEqual(retry["count"], 0)
        self.assertEqual(retry["pending_jobs"], first["pending_jobs"])

    def test_missing_or_canceled_unprocessed_records_report_partial_and_preserve_history(self):
        for canceled in (False, True):
            with self.subTest(canceled=canceled):
                self.write_calendar(event_block("pending"), event_block("old", title="No marker"))
                self.track()
                before = next(record for record in self.saved()["events"] if record["ics_uid"] == "old")
                events = [event_block("pending")]
                if canceled:
                    events.append(event_block("old", title="No marker", extra=("STATUS:CANCELLED",)))
                self.write_calendar(*events)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = reader.main(["read", "--start", "2026-12-01", "--end", "2026-12-02"])
                result = json.loads(output.getvalue())
                self.assertEqual(code, 1)
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["pending_job_count"], 1)
                self.assertEqual(result["recheck_errors"][0]["code"], "event_canceled" if canceled else "event_not_in_export")
                after = next(record for record in self.saved()["events"] if record["ics_uid"] == "old")
                self.assertEqual(after, before)

    def test_reexport_filename_and_nonrecurring_rescheduling_do_not_duplicate_records(self):
        self.write_calendar(event_block(title="No marker"))
        self.track()
        original = self.saved()["events"][0]
        self.write_calendar(event_block(start="20261202T110000Z", end="20261202T120000Z"))
        renamed = self.source.with_name("fresh-export.ics")
        self.source.rename(renamed)
        self.source = renamed
        result = self.track()
        self.assertEqual(result["tracked_event_count"], 1)
        self.assertEqual(result["pending_jobs"][0]["event_id"], original["event_id"])

    def test_different_calendar_is_rejected_without_changing_tracker(self):
        self.write_calendar(event_block())
        self.track()
        previous = self.tracker.read_bytes()
        self.write_calendar(event_block(), name="Different calendar")
        with self.assertRaises(reader.CalendarError) as caught:
            self.track()
        self.assertEqual(caught.exception.code, "tracker_calendar_mismatch")
        self.assertEqual(self.tracker.read_bytes(), previous)

    def test_old_google_api_tracker_requires_verified_migration_not_silent_duplicate_import(self):
        self.write_calendar(event_block())
        self.track()
        tracker = self.saved()
        del tracker["events"][0]["source"]
        self.tracker.write_text(json.dumps(tracker), encoding="utf-8")
        previous = self.tracker.read_bytes()
        with self.assertRaises(reader.CalendarError) as caught:
            self.track()
        self.assertEqual(caught.exception.code, "tracker_source_mismatch")
        self.assertEqual(self.tracker.read_bytes(), previous)

    def test_invalid_tracker_prevents_reading_export(self):
        self.tracker.parent.mkdir()
        self.tracker.write_text("{invalid", encoding="utf-8")
        with patch.object(reader, "read_events") as read:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = reader.main(["read", "--start", "2026-12-01"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.getvalue())["code"], "tracker_invalid")
        read.assert_not_called()

    def test_failed_write_preserves_tracker_cleans_staging_and_releases_lock(self):
        self.write_calendar(event_block())
        self.track()
        previous = self.tracker.read_bytes()
        fetched = self.read()
        with patch.object(reader.Path, "write_text", side_effect=OSError("private details")):
            with self.assertRaises(reader.CalendarError) as caught:
                reader.update_tracker(fetched)
        self.assertEqual(caught.exception.code, "tracker_failed")
        self.assertNotIn("private details", str(caught.exception))
        self.assertEqual(self.tracker.read_bytes(), previous)
        self.assertEqual({path.name for path in self.tracker.parent.iterdir()}, {"events.json", ".events.lock"})
        self.assertEqual(self.track()["tracked_event_count"], 1)

    def test_corrupt_or_duplicate_records_are_not_overwritten(self):
        self.write_calendar(event_block())
        self.track()
        valid = self.saved()
        mutations = [
            {**valid, "schema_version": 2},
            {**valid, "events": valid["events"] * 2},
        ]
        for key, value in (
            ("processed", None), ("processed", True), ("comments", []),
            ("ics_uid", None), ("event_id", "ics:incorrect"), ("original_start_time", []),
        ):
            invalid = json.loads(json.dumps(valid))
            invalid["events"][0][key] = value
            mutations.append(invalid)
        for data in mutations:
            with self.subTest(data=data):
                content = json.dumps(data)
                self.tracker.write_text(content, encoding="utf-8")
                with self.assertRaises(reader.CalendarError) as caught:
                    self.track()
                self.assertEqual(caught.exception.code, "tracker_invalid")
                self.assertEqual(self.tracker.read_text(encoding="utf-8"), content)

    def test_busy_tracker_is_not_updated_and_can_be_reused_after_unlock(self):
        self.write_calendar(event_block())
        self.track()
        previous = self.tracker.read_bytes()
        fetched = self.read()
        probe = (
            "import json, sys\n"
            "from Scripts import calendar_reader as reader\n"
            "from pathlib import Path\n"
            "reader.ROOT = Path(sys.argv[1])\n"
            "try:\n"
            "    reader.update_tracker(json.loads(sys.argv[2]))\n"
            "except reader.CalendarError as error:\n"
            "    print(error.code)\n"
        )
        with reader.tracker_lock(self.tracker.parent):
            child = subprocess.run(
                [sys.executable, "-c", probe, str(self.root), json.dumps(fetched)],
                cwd=Path(reader.__file__).resolve().parent.parent, capture_output=True,
                text=True, check=True, timeout=15,
            )
            self.assertEqual(child.stdout.strip(), "tracker_busy")
            self.assertEqual(self.tracker.read_bytes(), previous)
        self.assertEqual(self.track()["tracked_event_count"], 1)

    def test_empty_export_preserves_old_snapshots_without_importing_them(self):
        old = self.tracker.parent / "2026-12-01" / "events-old.json"
        old.parent.mkdir(parents=True)
        content = '{"events": [{"id": "old-snapshot-event"}]}'
        old.write_text(content, encoding="utf-8")
        self.write_calendar()
        result = self.track()
        self.assertEqual(result["tracked_event_count"], 0)
        self.assertEqual(old.read_text(encoding="utf-8"), content)

    def test_bad_event_identity_cannot_reset_existing_tracking(self):
        self.write_calendar(event_block())
        result = self.track()
        previous = self.tracker.read_bytes()
        with self.assertRaises(reader.CalendarError):
            reader.update_tracker({**result, "events": [{"summary": "Missing identity"}]})
        self.assertEqual(self.tracker.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
