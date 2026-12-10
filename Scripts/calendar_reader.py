from __future__ import annotations

import argparse
from collections.abc import Iterator
import contextlib
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, localcontext
import errno
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from icalendar import Calendar
import recurring_ical_events

from Scripts.job_details import is_valid_billable_job, job_validation_errors, parse_job_details
from Scripts import invoices, period_invoices


ROOT = Path(__file__).resolve().parent.parent


class CalendarError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def parse_date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Use a valid YYYY-MM-DD date.") from error
    if parsed.isoformat() != value:
        raise argparse.ArgumentTypeError("Use a valid YYYY-MM-DD date.")
    return parsed


def resolve_window(
    start: date,
    end: date | None,
    zone_name: str,
    now: datetime | None = None,
) -> tuple[datetime, datetime]:
    if end is not None and end < start:
        raise CalendarError("invalid_date_range", "The end date precedes the start date.")
    try:
        zone = ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise CalendarError(
            "invalid_time_zone", "Use an IANA time zone, for example America/New_York."
        ) from error
    lower = datetime.combine(start, time.min, tzinfo=zone)
    if end is None:
        upper = now if now is not None else datetime.now(timezone.utc)
    else:
        try:
            upper = datetime.combine(end + timedelta(days=1), time.min, tzinfo=zone)
        except OverflowError as error:
            raise CalendarError(
                "invalid_date_range", "The end date is outside the supported range."
            ) from error
    if lower >= upper:
        raise CalendarError(
            "invalid_date_range", "The start must be earlier than the end or current time."
        )
    return lower, upper


def select_ics_file(path: Path | None) -> Path:
    if path is not None:
        return path.expanduser().resolve()
    files = [
        item for item in (ROOT / "Data").rglob("*")
        if item.is_file() and item.suffix.casefold() == ".ics"
    ]
    if len(files) != 1:
        raise CalendarError(
            "ics_file_required",
            "Place exactly one ICS export under Data, or pass --ics-file to choose one. "
            "ZIP exports must be extracted first.",
        )
    return files[0].resolve()


def event_identity(calendar_id: str, event: dict[str, Any]) -> tuple[str, str]:
    event_id = event.get("id")
    if not isinstance(calendar_id, str) or not calendar_id or not isinstance(event_id, str) or not event_id:
        raise CalendarError(
            "calendar_data_invalid", "The export contains an event without a usable calendar or event ID."
        )
    return calendar_id, event_id


def needs_calendar_check(record: dict[str, Any] | None) -> bool:
    return record is None or (not record["processed"] and not is_valid_billable_job(record))


def check_tracker_calendar(
    records: dict[tuple[str, str], dict[str, Any]], calendar_id: str
) -> None:
    if any(identity[0] != calendar_id for identity in records):
        raise CalendarError(
            "tracker_calendar_mismatch",
            "This tracker belongs to a different calendar. Use its original calendar; "
            "no records have been changed.",
        )
    if any(record.get("source") != "ics" for record in records.values()):
        raise CalendarError(
            "tracker_source_mismatch",
            "This tracker contains records from the former Google API reader. API and ICS "
            "event IDs are different; a verified migration is required before importing. "
            "Do not discard processing history.",
        )


def ics_date(value: Any, zone: ZoneInfo, *, canonical: bool = False) -> dict[str, str]:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=zone)
        return {"dateTime": (value.astimezone(timezone.utc) if canonical else value).isoformat()}
    if isinstance(value, date):
        return {"date": value.isoformat()}
    raise CalendarError("ics_invalid", "The export contains an invalid event date or time.")


def stored_date(value: dict[str, str], zone: ZoneInfo) -> datetime:
    if "dateTime" in value:
        result = datetime.fromisoformat(value["dateTime"])
        if result.tzinfo is None:
            raise ValueError("An occurrence timestamp must have a time zone.")
        return result
    return datetime.combine(date.fromisoformat(value["date"]), time.min, tzinfo=zone)


def ics_event_id(uid: str, original: dict[str, str] | None) -> str:
    identity = json.dumps([uid, original], sort_keys=True, separators=(",", ":"))
    return "ics:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()


def event_span(event: Any, zone: ZoneInfo) -> tuple[dict[str, str], dict[str, str]]:
    start = event["DTSTART"].dt
    if "DTEND" in event:
        end = event["DTEND"].dt
    elif "DURATION" in event:
        end = start + event["DURATION"].dt
    else:
        end = start if isinstance(start, datetime) else start + timedelta(days=1)
    if isinstance(start, datetime) != isinstance(end, datetime):
        raise CalendarError("ics_invalid", "An event mixes all-day dates and timed boundaries.")
    start_value, end_value = ics_date(start, zone), ics_date(end, zone)
    if stored_date(end_value, zone) < stored_date(start_value, zone):
        raise CalendarError("ics_invalid", "An event ends before it starts.")
    return start_value, end_value


def normalize_event(event: Any, recurring_uids: set[str], zone: ZoneInfo) -> dict[str, Any]:
    uid = str(event["UID"])
    start_value, end_value = event_span(event, zone)
    original = None
    if uid in recurring_uids:
        if "RECURRENCE-ID" not in event:
            raise CalendarError("ics_invalid", "A recurring occurrence has no original identity.")
        original = ics_date(event["RECURRENCE-ID"].dt, zone, canonical=True)
    return {
        "id": ics_event_id(uid, original),
        "ics_uid": uid,
        "summary": str(event.get("SUMMARY", "")),
        "description": str(event.get("DESCRIPTION", "")),
        "start": start_value,
        "end": end_value,
        "status": str(event.get("STATUS", "CONFIRMED")).casefold(),
        "recurringEventId": uid if original is not None else None,
        "originalStartTime": original,
    }


def read_events(
    path: Path,
    calendar_id: str | None,
    start: date,
    end: date | None,
    zone_name: str | None,
    query: str | None,
    records: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise CalendarError(
            "ics_read_failed", "The ICS export could not be read. Check its path and file permissions."
        ) from error
    try:
        calendar = Calendar.from_ical(raw.decode("utf-8-sig"))
        if not isinstance(calendar, Calendar) or str(calendar.get("VERSION")) != "2.0":
            raise ValueError("A single iCalendar 2.0 export is required.")
        name = str(calendar.get("X-WR-CALNAME", "")).strip()
        calendar_id = calendar_id or name
        if not calendar_id:
            raise CalendarError(
                "calendar_id_required",
                "This export has no calendar name. Supply a stable --calendar-id and reuse it for future exports.",
            )
        check_tracker_calendar(records, calendar_id)
        source_zone_name = str(calendar.get("X-WR-TIMEZONE", "")).strip()
        zone_name = zone_name or source_zone_name or "UTC"
        lower, upper = resolve_window(start, end, zone_name)
        zone = ZoneInfo(source_zone_name or zone_name)
        calendar["X-WR-TIMEZONE"] = zone.key
        components: dict[tuple[str, str], Any] = {}
        masters: dict[str, Any] = {}
        recurring_uids: set[str] = set()
        unplaced_cancellations = []
        for component in calendar.walk():
            if component.errors:
                raise ValueError("An ICS property could not be parsed.")
            if component.name != "VEVENT":
                continue
            uid = component.get("UID")
            if not isinstance(uid, str) or not uid.strip():
                raise ValueError("An event UID is missing or repeated.")
            for key in ("DTSTART", "DTEND", "DURATION", "RECURRENCE-ID", "RRULE", "STATUS", "SUMMARY", "DESCRIPTION"):
                if isinstance(component.get(key), list):
                    raise ValueError("An event has ambiguous repeated properties.")
            for key in ("DTSTART", "DTEND", "RECURRENCE-ID"):
                value = component.get(key)
                if value is not None:
                    ics_date(value.dt, zone)
                    if isinstance(value.dt, datetime) and value.dt.tzinfo is None and value.params.get("TZID"):
                        raise ValueError("An event time zone could not be resolved.")
            original = component.get("RECURRENCE-ID")
            original_key = json.dumps(ics_date(original.dt, zone, canonical=True), sort_keys=True) if original else ""
            identity = (uid, original_key)
            if identity in components:
                raise ValueError("The export contains a duplicate occurrence identity.")
            components[identity] = component
            if original is None:
                masters[uid] = component
            if original is not None or "RRULE" in component or "RDATE" in component:
                recurring_uids.add(uid)
            if "DTSTART" not in component:
                if str(component.get("STATUS", "")).upper() != "CANCELLED":
                    raise ValueError("An event start is missing.")
                if original is None:
                    unplaced_cancellations.append(component)
                    continue
                # Expansion requires a start even for canceled instances; never queue these placeholders.
                component.add("DTSTART", original.dt)
            event_span(component, zone)
        calendar.subcomponents = [
            component for component in calendar.subcomponents if component not in unplaced_cancellations
        ]
        occurrences = recurring_ical_events.of(calendar)
        discovered: dict[str, dict[str, Any]] = {}
        for component in occurrences.between(lower, upper):
            event = normalize_event(component, recurring_uids, zone)
            if event["status"] == "cancelled":
                continue
            if query is not None and query.casefold() not in (
                event["summary"] + "\n" + event["description"]
            ).casefold():
                continue
            discovered[event["id"]] = event
        events = {
            event_id: event for event_id, event in discovered.items()
            if needs_calendar_check(records.get((calendar_id, event_id)))
        }
        recheck_errors = []
        for (_, event_id), record in records.items():
            if not needs_calendar_check(record) or event_id in events:
                continue
            uid = record.get("ics_uid")
            if not isinstance(uid, str) or not uid:
                raise CalendarError("tracker_invalid", "A stored ICS record has no usable original UID.")
            original = record.get("original_start_time")
            event = None
            canceled = False
            if original is None:
                component = masters.get(uid)
                if component is not None and uid not in recurring_uids:
                    if str(component.get("STATUS", "")).upper() == "CANCELLED":
                        canceled = True
                    else:
                        event = normalize_event(component, recurring_uids, zone)
            else:
                override = components.get((uid, json.dumps(original, sort_keys=True)))
                if override is not None and str(override.get("STATUS", "")).upper() == "CANCELLED":
                    canceled = True
                else:
                    target = ics_date(override["DTSTART"].dt, zone) if override is not None else original
                    target_start = stored_date(target, zone)
                    for component in occurrences.between(target_start, target_start + timedelta(days=1)):
                        candidate = normalize_event(component, recurring_uids, zone)
                        if candidate["id"] == event_id:
                            event = candidate
                            break
            if event is not None and event["status"] != "cancelled":
                events[event_id] = event
            else:
                recheck_errors.append({
                    "calendar_id": calendar_id,
                    "event_id": event_id,
                    "code": "event_canceled" if canceled or event is not None else "event_not_in_export",
                    "message": "This event is canceled or absent from the export. Its stored record "
                    "was retained. Check the calendar and provide a fresh full export; "
                    "absence does not prove deletion.",
                })
    except (ValueError, TypeError, KeyError, OverflowError, UnicodeError) as error:
        raise CalendarError(
            "ics_invalid",
            "The ICS export contains invalid or unsupported calendar data. Re-export the calendar "
            "and retry. The tracker has not been updated.",
        ) from error
    return {
        "status": "partial" if recheck_errors else "ok",
        "source": "ics",
        "source_file": str(path),
        "calendar_id": calendar_id,
        "calendar_name": name or calendar_id,
        "time_zone": zone_name,
        "calendar_time_zone": zone.key,
        "time_min_inclusive": lower.isoformat(),
        "time_max_exclusive": upper.isoformat(),
        "discovered_event_count": len(discovered),
        "discovery_filtered": query is not None,
        "count": len(events),
        "events": list(events.values()),
        "recheck_errors": recheck_errors,
    }


@contextlib.contextmanager
def tracker_lock(directory: Path) -> Iterator[None]:
    # Keep this file in place; closing its handle releases the OS lock.
    with (directory / ".events.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                raise
            raise CalendarError(
                "tracker_busy", "The event tracker is busy. Retry after other calendar reads finish."
            ) from error
        yield


def load_tracker(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    message = (
        "The event tracker is invalid or uses an unsupported schema. It has not been "
        "replaced. Restore or repair CalendarData/events.json before retrying; do not "
        "discard invoice-processing history."
    )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (UnicodeError, json.JSONDecodeError) as error:
        raise CalendarError("tracker_invalid", message) from error
    except OSError as error:
        raise CalendarError(
            "tracker_failed", "The event tracker could not be read. Check file permissions and retry."
        ) from error
    if (
        not isinstance(data, dict)
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != 1
        or not isinstance(data.get("events"), list)
    ):
        raise CalendarError("tracker_invalid", message)
    required_types = {
        "calendar_id": str,
        "event_id": str,
        "title": str,
        "is_billable": bool,
        "processed": bool,
        "first_seen_at": str,
        "last_seen_at": str,
    }
    records: dict[tuple[str, str], dict[str, Any]] = {}
    for record in data["events"]:
        if (
            not isinstance(record, dict)
            or any(not isinstance(record.get(key), kind) for key, kind in required_types.items())
            or not record["calendar_id"]
            or not record["event_id"]
            or any(
                key not in record or (record[key] is not None and not isinstance(record[key], str))
                for key in ("processed_at", "invoice_file")
            )
            or (record["processed"] and (not record["processed_at"] or not record["invoice_file"]))
            or ("comments" in record and not isinstance(record["comments"], str))
        ):
            raise CalendarError("tracker_invalid", message)
        identity = (record["calendar_id"], record["event_id"])
        if identity in records:
            raise CalendarError("tracker_invalid", message)
        if record.get("source") == "ics":
            uid = record.get("ics_uid")
            original = record.get("original_start_time")
            if (
                not isinstance(uid, str) or not uid
                or not (
                    original is None
                    or (
                        isinstance(original, dict) and len(original) == 1
                        and set(original).issubset({"date", "dateTime"})
                        and all(isinstance(value, str) for value in original.values())
                    )
                )
                or record["event_id"] != ics_event_id(uid, original)
            ):
                raise CalendarError("tracker_invalid", message)
        if not record["processed"]:
            if not record.get("comments"):
                record["comments"] = " ".join(job_validation_errors(record))
        records[identity] = record
    return records


def update_tracker(result: dict[str, Any], *, create_invoices: bool = False) -> dict[str, Any]:
    tracked_at = datetime.now().astimezone().isoformat()
    directory = ROOT / "CalendarData"
    destination = directory / "events.json"
    calendar_id = result.get("calendar_id")
    if not isinstance(calendar_id, str) or not calendar_id:
        raise CalendarError("calendar_data_invalid", "The export did not provide a usable calendar ID.")
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tracker_lock(directory):
            records = load_tracker(destination)
            check_tracker_calendar(records, calendar_id)
            notifications = []
            for event in result["events"]:
                identity = event_identity(calendar_id, event)
                previous = records.get(identity)
                if not needs_calendar_check(previous):
                    continue
                title = event.get("summary", "")
                if not isinstance(title, str):
                    raise CalendarError(
                        "calendar_data_invalid",
                        "An event has no usable title. The tracker has not been updated.",
                    )
                record = previous.copy() if previous is not None else {
                    "first_seen_at": tracked_at,
                    "processed": False,
                    "processed_at": None,
                    "invoice_file": None,
                }
                record.update({
                    "source": "ics",
                    "ics_uid": event.get("ics_uid"),
                    "calendar_id": identity[0],
                    "event_id": identity[1],
                    "recurring_event_id": event.get("recurringEventId"),
                    "original_start_time": event.get("originalStartTime"),
                    "title": title,
                    "start": event.get("start"),
                    "end": event.get("end"),
                    "is_billable": "billable:" in title.casefold(),
                    "last_seen_at": tracked_at,
                    **parse_job_details(event.get("description")),
                })
                records[identity] = record
                if previous is not None and record["is_billable"] and not previous["is_billable"]:
                    notifications.append({
                        "code": "became_billable",
                        "calendar_id": identity[0],
                        "event_id": identity[1],
                        "title": title,
                        "read_at": tracked_at,
                        "message": "A previously non-billable item is now tagged Billable.",
                    })
                elif previous is not None and is_valid_billable_job(record):
                    notifications.append({
                        "code": "job_ready",
                        "calendar_id": identity[0],
                        "event_id": identity[1],
                        "title": title,
                        "read_at": tracked_at,
                        "message": "A previously incomplete billable job is now valid and pending.",
                    })
                if record["is_billable"] and record["comments"]:
                    notifications.append({
                        "code": "job_validation_failed",
                        "calendar_id": identity[0],
                        "event_id": identity[1],
                        "title": title,
                        "read_at": tracked_at,
                        "message": record["comments"],
                    })
            pending_jobs = [
                record.copy() for record in records.values()
                if not record["processed"] and is_valid_billable_job(record)
            ]
            saved_invoices = []
            invoice_errors = []
            already_processed = []
            if create_invoices:
                try:
                    clients = invoices.load_clients(ROOT)
                except invoices.InvoiceError as error:
                    invoice_errors.append({"code": error.code, "message": str(error)})
                else:
                    zone = ZoneInfo(result["calendar_time_zone"])
                    try:
                        saved_invoices, invoice_errors, already_processed = period_invoices.process_period_groups(
                            ROOT, list(records.values()), clients, result, tracked_at,
                        )
                    except (ValueError, KeyError, TypeError) as error:
                        raise CalendarError(
                            "tracker_invalid", "An invoice has invalid stored scheduling data. "
                            "Repair the tracker without discarding history.",
                        ) from error
                    for pending in pending_jobs:
                        if clients.get(pending["job_code"], {}).get("InvoiceMode") == "period":
                            continue
                        identity = (pending["calendar_id"], pending["event_id"])
                        try:
                            event_date = stored_date(pending["start"], zone).astimezone(zone).date()
                            path, recovered, total = invoices.create_invoice(ROOT, pending, clients, event_date)
                        except invoices.InvoiceError as error:
                            invoice_errors.append({
                                "calendar_id": identity[0], "event_id": identity[1],
                                "code": error.code, "message": str(error),
                            })
                            continue
                        except (ValueError, KeyError, TypeError) as error:
                            raise CalendarError(
                                "tracker_invalid", "A pending invoice has invalid stored scheduling data. "
                                "Repair the tracker without discarding history.",
                            ) from error
                        records[identity].update({
                            "processed": True,
                            "processed_at": datetime.now().astimezone().isoformat(),
                            "invoice_file": path.relative_to(ROOT).as_posix(),
                        })
                        saved_invoices.append({
                            "calendar_id": identity[0], "event_id": identity[1],
                            "invoice_file": records[identity]["invoice_file"],
                            "status": "recovered" if recovered else "created",
                            "invoice_total": format(total, ".2f"),
                        })
                pending_jobs = [
                    record.copy() for record in records.values()
                    if not record["processed"] and is_valid_billable_job(record)
                ]
            tracker = {
                "schema_version": 1,
                "updated_at": tracked_at,
                "events": list(records.values()),
            }
            with tempfile.TemporaryDirectory(prefix=".tracker-", dir=directory) as staging:
                staged = Path(staging) / "events.json"
                staged.write_text(
                    json.dumps(tracker, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
                )
                staged.chmod(0o600)
                staged.replace(destination)
    except OSError as error:
        raise CalendarError(
            "tracker_failed",
            "The export was read, but its tracker could not be updated. Check free disk "
            "space and read/write permission for CalendarData, then retry. No successful "
            "tracking update is being reported.",
        ) from error
    with localcontext() as context:
        context.prec = 40 + len(str(len(saved_invoices)))
        invoice_total = sum((Decimal(invoice["invoice_total"]) for invoice in saved_invoices), Decimal(0))
    return {
        **result,
        "status": "partial" if invoice_errors else result["status"],
        "tracked_at": tracked_at,
        "tracker_file": str(destination),
        "tracked_event_count": len(records),
        "pending_jobs": pending_jobs,
        "pending_job_count": len(pending_jobs),
        "notifications": notifications,
        "invoices_requested": create_invoices,
        "invoice_count": len(saved_invoices),
        "invoice_total": format(invoice_total, ".2f"),
        "invoices": saved_invoices,
        "invoice_errors": invoice_errors,
        "already_processed": already_processed,
        "already_processed_count": len(already_processed),
    }


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Read a local calendar ICS export without modifying it.")
    commands = result.add_subparsers(dest="command", required=True)
    command = commands.add_parser("read")
    command.add_argument("--ics-file", type=Path, help="ICS export; default is the only ICS file under Data.")
    command.add_argument("--start", required=True, type=parse_date)
    command.add_argument("--end", type=parse_date, help="Inclusive end date; default is now.")
    command.add_argument("--calendar-id", help="Stable calendar label; default is the export's calendar name.")
    command.add_argument("--time-zone", help="IANA time zone; default is the export's zone, or UTC.")
    command.add_argument("--query", help="Optional case-insensitive title/description substring for discovery.")
    command.add_argument(
        "--create-invoices", action="store_true",
        help="Create invoices; period clients group unprocessed jobs in the requested date span by code.",
    )
    return result


def run(args: argparse.Namespace) -> dict[str, Any]:
    if args.end is not None and args.end < args.start:
        raise CalendarError("invalid_date_range", "The end date precedes the start date.")
    if args.time_zone:
        resolve_window(args.start, args.end, args.time_zone)
    records = load_tracker(ROOT / "CalendarData" / "events.json")
    path = select_ics_file(args.ics_file)
    return update_tracker(read_events(
        path, args.calendar_id, args.start, args.end, args.time_zone, args.query, records
    ), create_invoices=args.create_invoices)


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        result = run(args)
    except CalendarError as error:
        result = {"status": "error", "code": error.code, "message": str(error)}
    except OSError:
        result = {
            "status": "error",
            "code": "file_access_failed",
            "message": "A local file could not be accessed. Check its path and permissions, then retry.",
        }
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
