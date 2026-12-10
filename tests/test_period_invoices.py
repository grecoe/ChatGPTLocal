from datetime import date
import hashlib
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from Scripts import calendar_reader as reader
from Scripts import invoices, job_details
from Scripts.create_invoice_templates import build_templates
from test_calendar_reader import WorkspaceTests, event_block


NS = invoices.NS


def description(code="BU", job_type="remote", hours="2", extra=""):
    return (
        f"JobCode: {code}\nJobType: {job_type}\nHours: {hours}\n"
        "Location: Example Office\nDescription: Synthetic interpreting assignment\n" + extra
    )


class PeriodInvoiceTests(WorkspaceTests):
    def setUp(self):
        super().setUp()
        build_templates(self.root)
        self.clients = []
        for code, base in (("BU", 86), ("MCDHH", 79), ("DPC", 79), ("Harvard", 115), ("General", 85)):
            self.clients.append({
                "JobCode": code, "JobName": f"Synthetic {code}", "CustomerAddress": "",
                "RemoteRate": base, "OnSiteRate": base + 5, "InvoiceMode": "period",
                "CustomerFromEvent": code in job_details.CUSTOMER_CODES,
                "MileageAllowance": 0.70 if code in ("MCDHH", "DPC", "General") else None,
                "TravelEnabled": code in ("MCDHH", "DPC"),
                "TravelMilesPerHour": 50, "TravelHourlyRate": 39.50,
                "Template": f"Templates\\{code}TemplateNew.docx",
            })
        self.write_clients()

    def write_clients(self):
        (self.root / "clients.json").write_text(json.dumps(self.clients), encoding="utf-8")

    def invoice(self, **kwargs):
        return reader.update_tracker(self.read(**kwargs), create_invoices=True)

    def document(self, result, index=0):
        path = self.root / result["invoices"][index]["invoice_file"]
        with ZipFile(path) as package:
            self.assertIsNone(package.testzip())
            for name in package.namelist():
                if name.endswith((".xml", ".rels")):
                    ET.fromstring(package.read(name))
            return ET.fromstring(package.read("word/document.xml"))

    def text(self, document):
        return "\n".join(node.text or "" for node in document.findall(".//w:t", NS))

    def summary(self, document):
        table = document.findall("w:body/w:tbl", NS)[2]
        cells = ["".join(cell.itertext()) for cell in table.findall("w:tr/w:tc", NS)]
        return dict(zip(cells[::2], cells[1::2]))

    def test_span_consolidates_by_code_across_months_and_excludes_cached_outside_jobs(self):
        self.write_calendar(
            event_block("nov", description=description(), start="20261130T090000Z", end="20261130T100000Z"),
            event_block("dec", description=description()),
            event_block("outside", description=description(), start="20261208T090000Z", end="20261208T100000Z"),
        )
        self.track(start=date(2026, 11, 1), end=date(2026, 12, 9))
        result = self.invoice(start=date(2026, 11, 25), end=date(2026, 12, 2))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["invoice_count"], 1)
        self.assertEqual(result["invoices"][0]["job_count"], 2)
        self.assertEqual(result["invoices"][0]["invoice_file"], "Invoices/BU_11252026_12022026.docx")
        self.assertEqual([job["ics_uid"] for job in result["pending_jobs"]], ["outside"])
        document = self.document(result)
        table = document.findall("w:body/w:tbl", NS)[1]
        self.assertEqual(len(table.findall("w:tr", NS)), 3)
        text = self.text(document)
        self.assertIn("[ENTER INVOICE NUMBER]", text)
        self.assertIn("Invoice date", text)
        header_cells = [
            "".join(cell.itertext())
            for cell in document.findall("w:body/w:tbl", NS)[0].findall("w:tr/w:tc", NS)
        ]
        header = dict(zip(header_cells[::2], header_cells[1::2]))
        self.assertEqual(header["Invoice number"], "[ENTER INVOICE NUMBER]")
        self.assertEqual(header["Invoice description"], "[ENTER INVOICE DESCRIPTION]")
        self.assertEqual(header["Invoice date"], "12/02/2026")
        self.assertEqual(header["Billing period"], "11/25/2026 - 12/02/2026")
        intro = document.findall("w:body/w:tbl", NS)[0]
        description_cell = intro.findall("w:tr", NS)[-1].findall("w:tc", NS)[-1]
        self.assertEqual(description_cell.find("w:tcPr/w:gridSpan", NS).get(f"{{{invoices.W}}}val"), "3")
        self.assertNotIn("ASL/English interpreting assignments", text)
        self.assertNotIn("{{", text)
        summary = self.summary(document)
        self.assertEqual(summary["TOTAL DUE"], "$344.00")
        self.assertEqual(
            {label: amount for label, amount in summary.items() if label.startswith("Total ")},
            {"Total remote hours: 4 @ $86.00/hour": "$344.00"},
        )
        saved = self.saved()["events"]
        self.assertEqual(saved[0]["invoice_file"], saved[1]["invoice_file"])
        self.assertIsNone(saved[0]["job_id"])

    def test_overlapping_spans_report_completed_jobs_and_bill_only_new_work(self):
        old = event_block("old", description=description())
        new = event_block("new", description=description(), start="20261203T090000Z", end="20261203T100000Z")
        self.write_calendar(old, new)
        first = self.invoice()
        original = (self.root / first["invoices"][0]["invoice_file"]).read_bytes()
        paid = self.saved()["events"][0]
        result = self.invoice(end=date(2026, 12, 4))
        self.assertEqual(result["already_processed_count"], 1)
        self.assertEqual(result["already_processed"][0]["event_id"], paid["event_id"])
        self.assertEqual(result["invoices"][0]["job_count"], 1)
        self.assertEqual(result["invoice_total"], "172.00")
        self.assertEqual(self.summary(self.document(result))["TOTAL DUE"], "$172.00")
        self.assertEqual(self.saved()["events"][0], paid)
        self.assertEqual((self.root / first["invoices"][0]["invoice_file"]).read_bytes(), original)
        repeated = self.invoice(end=date(2026, 12, 4))
        self.assertEqual(repeated["invoice_count"], 0)
        self.assertEqual(repeated["invoice_total"], "0.00")
        self.assertEqual(repeated["already_processed_count"], 2)

    def test_mcdhh_mixed_hours_request_id_and_separate_reimbursements(self):
        self.write_calendar(event_block(description=description(
            "MCDHH", "onsite", "6", "OnSiteHours: 2\nMileage: 50\nRequestId: 000123",
        )))
        result = self.invoice()
        self.assertEqual(result["status"], "ok")
        document = self.document(result)
        text = self.text(document)
        self.assertIn("000123", text)
        self.assertIn("$79.00/h remote", text)
        self.assertIn("$84.00/h onsite", text)
        row = document.findall("w:body/w:tbl", NS)[1].findall("w:tr", NS)[1]
        reimbursements = row.findall("w:tc", NS)[5]
        reimbursement_text = "".join(
            "\n" if node.tag == f"{{{invoices.W}}}br" else node.text or ""
            for node in reimbursements.iter()
            if node.tag in (f"{{{invoices.W}}}t", f"{{{invoices.W}}}br")
        )
        self.assertEqual(reimbursement_text, "Miles: 50\nMileage: $35.00\nTravel: $39.50")
        summary = self.summary(document)
        self.assertEqual(
            {label: amount for label, amount in summary.items() if label.startswith("Total ")},
            {
                "Total remote hours: 4 @ $79.00/hour": "$316.00",
                "Total onsite hours: 2 @ $84.00/hour": "$168.00",
            },
        )
        self.assertEqual(summary["Mileage reimbursement"], "$35.00")
        self.assertEqual(summary["Travel reimbursement"], "$39.50")
        self.assertEqual(summary["TOTAL DUE"], "$558.50")

    def test_summary_combines_separate_and_mixed_jobs_at_current_configured_rates(self):
        self.clients[1].update(RemoteRate=81, OnSiteRate=88)
        self.write_clients()
        self.write_calendar(
            event_block("remote", description=description("MCDHH", hours="1.25", extra="RequestId: R1")),
            event_block("onsite", description=description(
                "MCDHH", "onsite", "2.5", "RequestId: R2\nMileage: 0",
            )),
            event_block("mixed", description=description(
                "MCDHH", "onsite", "3", "RequestId: R3\nMileage: 0\nOnSiteHours: 0.5",
            )),
        )
        result = self.invoice()
        summary = self.summary(self.document(result))
        self.assertEqual(
            {label: amount for label, amount in summary.items() if label.startswith("Total ")},
            {
                "Total remote hours: 3.75 @ $81.00/hour": "$303.75",
                "Total onsite hours: 3 @ $88.00/hour": "$264.00",
            },
        )
        self.assertEqual(summary["TOTAL DUE"], "$567.75")

    def test_zero_hour_jobs_keep_their_applicable_rate_row(self):
        self.write_calendar(
            event_block("remote", description=description(hours="0")),
            event_block("onsite", description=description("DPC", "onsite", "0", "Mileage: 0")),
        )
        result = self.invoice()
        self.assertEqual(result["invoice_count"], 2)
        for index, invoice in enumerate(result["invoices"]):
            summary = self.summary(self.document(result, index))
            label = "Total remote hours: 0 @ $86.00/hour" if invoice["job_code"] == "BU" else "Total onsite hours: 0 @ $84.00/hour"
            self.assertEqual(summary[label], "$0.00")
            self.assertEqual(summary["TOTAL DUE"], "$0.00")

    def test_dpc_rates_and_travel_match_example_formula(self):
        self.clients[2]["CustomerAddress"] = "10 Example Lane\nSuite 2"
        self.write_clients()
        self.write_calendar(event_block(description=description(
            "DPC", "onsite", "3.5", "Mileage: 50",
        )))
        result = self.invoice()
        document = self.document(result)
        summary = self.summary(document)
        self.assertEqual(summary["TOTAL DUE"], "$368.50")
        self.assertEqual(
            {label: amount for label, amount in summary.items() if label.startswith("Total ")},
            {"Total onsite hours: 3.5 @ $84.00/hour": "$294.00"},
        )
        self.assertNotIn("Request ID", self.text(document))
        self.assertGreater(len(document.findall(".//w:br", NS)), 0)
        self.assertIn("Suite 2", self.text(document))
        recipient = document.findall("w:body/w:tbl", NS)[0].findall("w:tr", NS)[1].findall("w:tc", NS)[1]
        recipient_text = "".join(
            "\n" if node.tag == f"{{{invoices.W}}}br" else node.text or ""
            for node in recipient.iter()
            if node.tag in (f"{{{invoices.W}}}t", f"{{{invoices.W}}}br")
        )
        self.assertEqual(recipient_text, "Synthetic DPC\n10 Example Lane\nSuite 2")

    def test_named_clients_use_configured_recipients_without_customer_fields_in_events(self):
        codes = ("MCDHH", "DPC", "Harvard")
        for client in self.clients:
            if client["JobCode"] in codes:
                client["CustomerAddress"] = "Example Department\nSuite 2"
        self.write_clients()
        self.write_calendar(*[
            event_block(code, description=description(
                code, extra="RequestId: SAMPLE-001" if code == "MCDHH" else "",
            )) for code in codes
        ])
        result = self.invoice()
        self.assertEqual(result["status"], "ok", result["invoice_errors"])
        self.assertEqual(result["invoice_count"], 3)
        for index, invoice in enumerate(result["invoices"]):
            document = self.document(result, index)
            table = document.findall("w:body/w:tbl", NS)[0]
            text = self.text(table)
            self.assertIn(f"Synthetic {invoice['job_code']}", text)
            self.assertIn("Example Department", text)
            self.assertIn("Suite 2", text)
        for record in self.saved()["events"]:
            self.assertIsNone(record["customer_name"])
            self.assertIsNone(record["customer_address"])

    def test_different_codes_get_distinct_invoices_and_no_duplicate_job_id_is_needed(self):
        self.write_calendar(
            event_block("bu", description=description()),
            event_block("mc", description=description("MCDHH", extra="RequestId: R1")),
        )
        result = self.invoice()
        self.assertEqual(result["invoice_count"], 2)
        self.assertEqual({item["job_code"] for item in result["invoices"]}, {"BU", "MCDHH"})
        self.assertEqual(result["invoice_total"], "330.00")
        self.assertEqual(
            {item["job_code"]: item["invoice_total"] for item in result["invoices"]},
            {"BU": "172.00", "MCDHH": "158.00"},
        )

    def test_summary_sums_individually_rounded_invoices_and_excludes_failed_groups(self):
        self.clients[0]["RemoteRate"] = 0.01
        self.clients[3]["RemoteRate"] = 0.01
        self.clients[2]["RemoteRate"] = None
        self.write_clients()
        self.write_calendar(
            event_block("bu1", description=description(hours="0.25")),
            event_block("bu2", description=description(hours="0.25")),
            event_block("harvard", description=description("Harvard", hours="0.5")),
            event_block("failed", description=description("DPC")),
        )
        result = self.invoice()
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["invoice_count"], 2)
        self.assertEqual([item["invoice_total"] for item in result["invoices"]], ["0.01", "0.01"])
        self.assertEqual(result["invoice_total"], "0.02")
        self.assertEqual(result["invoice_errors"][0]["job_code"], "DPC")
        self.assertEqual(result["pending_job_count"], 1)

    def test_invalid_assignment_blocks_whole_client_but_not_other_clients(self):
        self.write_calendar(
            event_block("valid", description=description("MCDHH", extra="RequestId: R1")),
            event_block("invalid", description=description("MCDHH")),
            event_block("other", description=description()),
        )
        result = self.invoice()
        self.assertEqual(result["status"], "partial")
        self.assertEqual([item["job_code"] for item in result["invoices"]], ["BU"])
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_period_incomplete")
        self.assertEqual(result["pending_job_count"], 1)
        self.assertIn("RequestId", self.saved()["events"][1]["comments"])

    def test_unknown_job_code_blocks_consolidation_when_billable_job_has_no_code(self):
        self.write_calendar(
            event_block("valid", description=description()),
            event_block("invalid", description=description().replace("JobCode: BU\n", "")),
        )
        result = self.invoice()
        self.assertEqual(result["invoice_count"], 0)
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_period_incomplete")

    def test_invalid_general_customer_blocks_all_general_groups(self):
        self.write_calendar(
            event_block("valid", description=description(
                "General", extra="CustomerName: Example Company\nCustomerAddress:",
            )),
            event_block("invalid", description=description("General")),
        )
        result = self.invoice()
        self.assertEqual(result["invoice_count"], 0)
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_period_incomplete")

    def test_filtered_or_partial_reads_do_not_publish_period_invoices(self):
        self.write_calendar(
            event_block("valid", description=description()),
            event_block("invalid", description=description().replace("Hours: 2", "Hours: invalid")),
        )
        filtered = self.invoice(query="Synthetic")
        self.assertEqual(filtered["invoice_errors"][0]["code"], "invoice_period_incomplete")
        self.write_calendar(event_block("valid", description=description()))
        partial = self.invoice()
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["invoice_count"], 0)
        self.assertTrue(partial["recheck_errors"])

    def test_general_recipients_are_separate_but_named_code_conflicts_are_not_split(self):
        for code in ("General", "DPC"):
            with self.subTest(code=code):
                if code == "DPC":
                    self.clients[2]["CustomerFromEvent"] = True
                    self.write_clients()
                self.write_calendar(*[
                    event_block(f"{code}-{index}", description=description(
                        code, extra=f"CustomerName: Example {index}\nCustomerAddress:",
                    )) for index in range(2)
                ])
                result = self.invoice()
                if code == "General":
                    self.assertEqual(result["invoice_count"], 2)
                    self.assertNotEqual(result["invoices"][0]["invoice_file"], result["invoices"][1]["invoice_file"])
                else:
                    self.assertEqual(result["invoice_count"], 0)
                    self.assertEqual(result["invoice_errors"][0]["code"], "invoice_recipient_conflict")

    def test_general_filename_uses_customer_initials_and_one_invoice_date(self):
        self.write_calendar(
            event_block(description=description(
                "General", extra="CustomerName: Example Community Services, Inc.\nCustomerAddress:",
            )),
            event_block("apostrophe", description=description(
                "General", extra="CustomerName: O'Neil & Partners\nCustomerAddress:",
            )),
        )
        result = self.invoice()
        self.assertEqual(result["status"], "ok", result["invoice_errors"])
        self.assertEqual(result["invoices"][0]["invoice_file"], "Invoices/General_ECSI_12022026.docx")
        self.assertEqual(result["invoices"][1]["invoice_file"], "Invoices/General_OP_12022026.docx")
        document = self.document(result)
        self.assertIn("12/01/2026 - 12/02/2026", self.text(document))
        self.assertIn("Example Community Services, Inc.", self.text(document))

    def test_general_initials_collision_preserves_existing_invoice_and_leaves_other_job_pending(self):
        self.write_calendar(*[
            event_block(str(index), description=description(
                "General", extra=f"CustomerName: {name}\nCustomerAddress:",
            )) for index, name in enumerate(("Elm Care", "Example Consulting"))
        ])
        result = self.invoice()
        self.assertEqual(result["invoice_count"], 1)
        self.assertEqual(result["invoices"][0]["invoice_file"], "Invoices/General_EC_12022026.docx")
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_conflict")
        self.assertEqual(result["pending_job_count"], 1)
        text = self.text(self.document(result))
        self.assertIn("Elm Care", text)
        self.assertNotIn("Example Consulting", text)

    def test_general_customer_without_initials_reports_filename_error(self):
        self.write_calendar(event_block(description=description(
            "General", extra="CustomerName: & / ...\nCustomerAddress:",
        )))
        result = self.invoice()
        self.assertEqual(result["invoice_count"], 0)
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_filename_invalid")
        self.assertEqual(result["pending_job_count"], 1)

    def test_unknown_mileage_allowance_blocks_positive_miles_not_zero(self):
        self.write_calendar(event_block(description=description("BU", "onsite", extra="Mileage: 5")))
        blocked = self.invoice()
        self.assertEqual(blocked["invoice_errors"][0]["code"], "invoice_data_invalid")
        self.assertEqual(blocked["pending_job_count"], 1)
        self.clients[0]["MileageAllowance"] = 0.70
        self.write_clients()
        result = self.invoice()
        self.assertEqual(self.summary(self.document(result))["TOTAL DUE"], "$185.50")

    def test_rounding_occurs_once_after_adding_all_jobs(self):
        self.clients[0]["RemoteRate"] = 0.01
        self.write_clients()
        self.write_calendar(*[
            event_block(str(index), description=description(hours="0.5")) for index in range(2)
        ])
        result = self.invoice()
        document = self.document(result)
        self.assertEqual(self.summary(document)["TOTAL DUE"], "$0.01")
        self.assertEqual(self.summary(document)["Total remote hours: 1 @ $0.01/hour"], "$0.010")

    def test_failed_tracker_save_recovers_entire_group_without_rewriting(self):
        self.write_calendar(*[event_block(str(index), description=description()) for index in range(2)])
        self.track()
        with patch.object(reader.Path, "replace", side_effect=OSError("Synthetic failure")):
            with self.assertRaises(reader.CalendarError):
                self.invoice()
        self.assertFalse(any(record["processed"] for record in self.saved()["events"]))
        path = next((self.root / "Invoices").glob("*.docx"))
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        result = self.invoice()
        self.assertEqual(result["invoices"][0]["status"], "recovered")
        self.assertEqual(result["invoices"][0]["job_count"], 2)
        self.assertEqual(result["invoice_total"], "344.00")
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
        self.assertTrue(all(record["processed"] for record in self.saved()["events"]))

    def test_failed_save_cannot_rebill_events_by_changing_date_span(self):
        self.write_calendar(event_block(description=description()))
        self.track()
        with patch.object(reader.Path, "replace", side_effect=OSError("Synthetic failure")):
            with self.assertRaises(reader.CalendarError):
                self.invoice()
        result = self.invoice(end=date(2026, 12, 4))
        self.assertEqual(result["invoice_count"], 0)
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_conflict")
        self.assertFalse(self.saved()["events"][0]["processed"])
        self.assertEqual(len(list((self.root / "Invoices").glob("*.docx"))), 1)
        recovered = self.invoice()
        self.assertEqual(recovered["invoices"][0]["status"], "recovered")

    def test_unreconciled_legacy_single_job_invoice_blocks_period_rebilling(self):
        self.write_calendar(event_block(description=description()))
        self.track()
        record = self.saved()["events"][0]
        marker = hashlib.sha256(json.dumps(
            (record["calendar_id"], record["event_id"]),
        ).encode("utf-8")).hexdigest()
        directory = self.root / "Invoices"
        directory.mkdir()
        with ZipFile(directory / "legacy.docx", "w") as package:
            package.comment = ("calendar-invoice-v1:" + marker).encode("ascii")
        result = self.invoice()
        self.assertEqual(result["invoice_count"], 0)
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_conflict")
        self.assertEqual(result["pending_job_count"], 1)

    def test_same_span_with_late_new_job_conflicts_without_overwriting(self):
        old = event_block("old", description=description())
        self.write_calendar(old)
        first = self.invoice()
        path = self.root / first["invoices"][0]["invoice_file"]
        before = path.read_bytes()
        self.write_calendar(old, event_block("late", description=description()))
        result = self.invoice()
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_conflict")
        self.assertEqual(result["already_processed_count"], 1)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(result["pending_job_count"], 1)

    def test_service_date_uses_calendar_zone_without_printing_times(self):
        self.write_calendar(event_block(
            description=description(), start="20261202T003000Z", end="20261202T013000Z",
        ), zone="America/New_York")
        result = self.invoice(start=date(2026, 12, 2), end=date(2026, 12, 2), zone="UTC")
        document = self.document(result)
        text = self.text(document)
        self.assertIn("12/01/2026", text)
        self.assertNotIn("19:30", text)
        self.assertNotIn("20:30", text)
        self.assertTrue(result["invoices"][0]["invoice_file"].endswith("_12022026_12022026.docx"))

    def test_all_day_and_boundary_crossing_events_bill_explicit_hours_only_once(self):
        self.write_calendar(
            event_block(
                "all-day", description=description(hours="1.5"),
                start=";VALUE=DATE:20261201", end=";VALUE=DATE:20261202",
            ),
            event_block(
                "crossing", description=description(hours="3.5"),
                start="20261130T230000Z", end="20261202T010000Z",
            ),
        )
        first = self.invoice(end=date(2026, 12, 1))
        document = self.document(first)
        self.assertIn("12/01/2026", self.text(document))
        self.assertNotIn("All day", self.text(document))
        self.assertEqual(self.summary(document)["TOTAL DUE"], "$430.00")
        second = self.invoice(start=date(2026, 12, 2), end=date(2026, 12, 2))
        self.assertEqual(second["invoice_count"], 0)
        self.assertEqual(second["already_processed_count"], 1)

    def test_split_placeholders_and_literal_braces_are_not_evaluated(self):
        template = self.root / self.clients[0]["Template"].replace("\\", "/")
        with ZipFile(template) as package:
            contents = {entry.filename: package.read(entry.filename) for entry in package.infolist()}
        contents["word/document.xml"] = contents["word/document.xml"].replace(
            b"{{LineTotal}}", b"{{Line</w:t></w:r><w:r><w:t>Total}}",
        )
        with ZipFile(template, "w") as package:
            for name, content in contents.items():
                package.writestr(name, content)
        self.write_calendar(event_block(description=description().replace(
            "Example Office", "Example Office\n{{literal event text}}\n{{RateTotal}}",
        )))
        result = self.invoice()
        self.assertEqual(result["status"], "ok")
        self.assertIn("{{literal event text}}", self.text(self.document(result)))
        self.assertIn("{{RateTotal}}", self.text(self.document(result)))

    def test_synthetic_templates_are_reproducible_and_contain_no_inherited_parts(self):
        paths = build_templates(self.root)
        before = {path.name: path.read_bytes() for path in paths}
        build_templates(self.root)
        self.assertEqual(before, {path.name: path.read_bytes() for path in paths})
        for path in paths:
            with self.subTest(template=path.name), ZipFile(path) as package:
                self.assertEqual(set(package.namelist()), {"[Content_Types].xml", "_rels/.rels", "word/document.xml"})
                document = ET.fromstring(package.read("word/document.xml"))
                text = self.text(document)
                self.assertIn("Alex Morgan", text)
                self.assertIn("alex.morgan@example.com", text)
                self.assertIn("Invoice date", text)
                self.assertEqual(len(document.findall("w:body/w:tbl", NS)), 3)
                self.assertEqual("Request ID" in text, path.name == "MCDHHTemplateNew.docx")
                header = document.findall("w:body/w:tbl", NS)[1].find("w:tr", NS)
                self.assertNotIn("Time", ["".join(cell.itertext()) for cell in header.findall("w:tc", NS)])
                self.assertNotIn("{{Time}}", text)

    def test_shipped_client_registry_and_templates_create_synthetic_group_invoices(self):
        repository = Path(__file__).resolve().parents[1]
        self.clients = json.loads((repository / "clients.json").read_text(encoding="utf-8"))
        self.write_clients()
        events = []
        for client in self.clients:
            relative = Path(client["Template"].replace("\\", "/"))
            shutil.copyfile(repository / relative, self.root / relative)
            events.append(event_block(
                client["JobCode"], description=description(
                    client["JobCode"], "onsite",
                    extra="Mileage: 0\nRequestId: SAMPLE-001\nCustomerName: Example Company\nCustomerAddress:",
                ),
            ))
        self.write_calendar(*events)
        result = self.invoice()
        self.assertEqual(result["status"], "ok", result["invoice_errors"])
        self.assertEqual(result["invoice_count"], len(self.clients))
        self.assertEqual(result["pending_job_count"], 0)
        for index in range(result["invoice_count"]):
            self.assertNotIn("{{", self.text(self.document(result, index)))


class ExtendedJobValidationTests(unittest.TestCase):
    def test_malformed_cached_job_code_is_rechecked_instead_of_crashing_validation(self):
        record = {**job_details.parse_job_details(description()), "job_code": ["BU"], "is_billable": True}
        self.assertFalse(job_details.is_valid_billable_job(record))
        record["processed"] = False
        self.assertTrue(reader.needs_calendar_check(record))

    def test_request_id_is_required_only_for_mcdhh_and_preserves_leading_zeroes(self):
        for code in ("BU", "MCDHH", "DPC", "Harvard", "General"):
            with self.subTest(code=code):
                extra = "CustomerName: Example Company\nCustomerAddress:" if code in job_details.CUSTOMER_CODES else ""
                result = job_details.parse_job_details(description(code, extra=extra))
                if code == "MCDHH":
                    self.assertIn("RequestId", result["comments"])
                    fixed = job_details.parse_job_details(description(code, extra="RequestId: 000123"))
                    self.assertEqual(fixed["request_id"], "000123")
                    self.assertEqual(fixed["comments"], "")
                else:
                    self.assertEqual(result["comments"], "")
                    self.assertIsNone(result["job_id"])

    def test_mixed_hours_reject_invalid_values_and_remote_onsite_hours(self):
        for value in ("-1", "3", "NaN", "inf", "two", ""):
            with self.subTest(value=value):
                result = job_details.parse_job_details(description(
                    "MCDHH", "onsite", extra=f"Mileage: 0\nRequestId: R1\nOnSiteHours: {value}",
                ))
                self.assertIn("OnSiteHours", result["comments"])
                self.assertFalse(job_details.is_valid_billable_job({**result, "is_billable": True}))
                json.dumps(result, allow_nan=False)
        remote = job_details.parse_job_details(description(extra="OnSiteHours: 1"))
        self.assertIn("Remote jobs cannot", remote["comments"])
        valid = job_details.parse_job_details(description("BU", "onsite", extra="Mileage: 0\nOnSiteHours: 0"))
        self.assertEqual(valid["comments"], "")


if __name__ == "__main__":
    unittest.main()
