from datetime import date
import contextlib
import io
import json
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from Scripts import calendar_reader as reader
from Scripts import invoices
from test_calendar_reader import VALID_JOB_DESCRIPTION, WorkspaceTests, event_block


W = invoices.W
NS = {"w": W}
FIELDS = [
    ("Date", "CalenderEventDate"), ("JobId", "JobId"), ("Client", "ClientName"),
    ("Location", "Location"), ("Type", "JobType == Remote or OnSite"),
    ("Hours", "BillableHours"), ("Rate", "BillingRate"), ("Mileage", "Mileage"),
    ("MileageAllowance", "MileageAllowance"),
    ("Total", "Total == is hours*rate + mileage * mileageallowance"),
]


class InvoiceTests(WorkspaceTests):
    def setUp(self):
        super().setUp()
        self.template = self.root / "Templates" / "test.docx"
        self.write_template()
        self.clients = [{
            "JobCode": "TEST-1", "JobName": "Synthetic Client & Company",
            "RemoteRate": 75, "OnSiteRate": 80, "MileageAllowance": 0.70,
            "Template": "Templates\\test.docx",
        }]
        self.write_clients()

    def write_clients(self):
        (self.root / "clients.json").write_text(json.dumps(self.clients), encoding="utf-8")

    def write_template(self, *, split=False, unknown=False, general=False):
        document = ET.Element(f"{{{W}}}document")
        body = ET.SubElement(document, f"{{{W}}}body")
        tables = [FIELDS]
        if general:
            tables = [
                [("Company Name:", "CustomerName"), ("Company Address:", "CustomerAddress")],
                [(label + ":", token) for label, token in FIELDS],
            ]
        for fields in tables:
            table = ET.SubElement(body, f"{{{W}}}tbl")
            ET.SubElement(table, f"{{{W}}}tblPr")
            grid = ET.SubElement(table, f"{{{W}}}tblGrid")
            for _ in range(2):
                ET.SubElement(grid, f"{{{W}}}gridCol")
            for label, token in fields:
                row = ET.SubElement(table, f"{{{W}}}tr")
                for text in (label, "{{" + ("Unknown" if unknown and label.rstrip(":") == "Total" else token) + "}}"):
                    cell = ET.SubElement(row, f"{{{W}}}tc")
                    paragraph = ET.SubElement(cell, f"{{{W}}}p")
                    parts = (text[:5], text[5:]) if split and text.startswith("{{") else (text,)
                    for part in parts:
                        run = ET.SubElement(paragraph, f"{{{W}}}r")
                        ET.SubElement(run, f"{{{W}}}t").text = part
        self.template.parent.mkdir(exist_ok=True)
        with ZipFile(self.template, "w", compression=ZIP_DEFLATED) as package:
            package.writestr(
                "[Content_Types].xml",
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                '</Types>',
            )
            package.writestr(
                "_rels/.rels",
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                '</Relationships>',
            )
            package.writestr("word/document.xml", ET.tostring(document, encoding="utf-8", xml_declaration=True))

    def invoice(self, **kwargs):
        return reader.update_tracker(self.read(**kwargs), create_invoices=True)

    def values(self, path):
        with ZipFile(path) as package:
            self.assertIsNone(package.testzip())
            document = ET.fromstring(package.read("word/document.xml"))
        result = {}
        for row in document.findall(".//w:tr", NS):
            cells = []
            for cell in row.findall("w:tc", NS):
                cells.append("".join(
                    node.text or "" if node.tag == f"{{{W}}}t" else "\n"
                    for node in cell.iter() if node.tag in (f"{{{W}}}t", f"{{{W}}}br")
                ))
            result[cells[0]] = cells[1]
        return result

    def use_general_template(self):
        self.write_template(general=True)
        self.clients = [{
            "JobCode": "General", "RemoteRate": 85, "OnSiteRate": 90,
            "MileageAllowance": 0.70, "Template": "Templates\\test.docx",
        }]
        self.write_clients()

    def test_general_invoices_use_event_customer_without_configured_job_name(self):
        self.use_general_template()
        address = "100 Example Lane & Road\nSuite 2\n{{literal customer text}}"
        for job_type, total in (("remote", "$212.50"), ("onsite", "$232.00")):
            with self.subTest(job_type=job_type):
                description = (
                    VALID_JOB_DESCRIPTION.replace("TEST-1", "General")
                    .replace("TEST-JOB-1", job_type).replace("remote", job_type)
                    + "\nCustomerName: Synthetic Customer & Team"
                    f"\nCustomerAddress: {address}\nMileage: 10"
                )
                self.write_calendar(event_block(job_type, description=description))
                result = self.invoice()
                self.assertEqual(result["status"], "ok")
                self.assertEqual(result["pending_job_count"], 0)
                path = self.root / result["invoices"][0]["invoice_file"]
                values = self.values(path)
                self.assertEqual(values["Company Name:"], "Synthetic Customer & Team")
                self.assertEqual(values["Company Address:"], address)
                self.assertEqual(values["Client:"], "Synthetic Customer & Team")
                self.assertEqual(values["Location:"], "Example Office")
                self.assertEqual(values["Total:"], total)
                self.assertEqual(path.name, f"General_{job_type}_12012026.docx")
                with ZipFile(path) as package:
                    document = ET.fromstring(package.read("word/document.xml"))
                tables = document.findall("w:body/w:tbl", NS)
                self.assertIn("Synthetic Customer & Team", "".join(tables[0].itertext()))
                self.assertNotIn("Example Office", "".join(tables[0].itertext()))
                self.assertEqual(
                    self.saved()["events"][-1]["customer_address"], address,
                )

    def test_general_missing_customer_is_rechecked_before_invoicing_outside_range(self):
        self.use_general_template()
        description = VALID_JOB_DESCRIPTION.replace("TEST-1", "General")
        self.write_calendar(event_block(description=description))
        blocked = self.invoice()
        self.assertEqual(blocked["invoice_count"], 0)
        self.assertEqual(blocked["pending_job_count"], 0)
        self.assertIn("CustomerName is required", self.saved()["events"][0]["comments"])
        self.assertFalse((self.root / "Invoices").exists())
        self.write_calendar(event_block(
            description=description + "\nCustomerName: Synthetic Customer\nCustomerAddress: 100 Example Lane",
        ))
        fixed = self.invoice(start=date(2026, 12, 7), end=date(2026, 12, 7))
        self.assertEqual(fixed["invoice_count"], 1)
        self.assertEqual(fixed["notifications"][0]["code"], "job_ready")
        self.assertTrue(self.saved()["events"][0]["processed"])

    def test_general_invoice_accepts_blank_customer_address(self):
        self.use_general_template()
        self.write_calendar(event_block(
            description=VALID_JOB_DESCRIPTION.replace("TEST-1", "General")
            + "\nCustomerName: Synthetic Customer\nCustomerAddress:\nMileage: 0",
        ))
        result = self.invoice()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["invoice_count"], 1)
        path = self.root / result["invoices"][0]["invoice_file"]
        self.assertEqual(self.values(path)["Company Name:"], "Synthetic Customer")
        self.assertEqual(self.values(path)["Company Address:"], "")
        self.assertEqual(self.saved()["events"][0]["customer_address"], "")
        self.assertTrue(self.saved()["events"][0]["processed"])

    def test_general_template_cannot_omit_customer_information(self):
        self.clients[0]["JobCode"] = "General"
        self.write_clients()
        self.write_calendar(event_block(
            description=VALID_JOB_DESCRIPTION.replace("TEST-1", "General")
            + "\nCustomerName: Synthetic Customer\nCustomerAddress: 100 Example Lane",
        ))
        result = self.invoice()
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_template_invalid")
        self.assertEqual(result["pending_job_count"], 1)
        self.assertFalse((self.root / "Invoices").exists())

    def test_named_clients_still_require_a_job_name(self):
        del self.clients[0]["JobName"]
        self.write_clients()
        self.write_calendar(event_block())
        result = self.invoice()
        self.assertEqual(result["invoice_errors"][0]["code"], "clients_invalid")
        self.assertEqual(result["pending_job_count"], 1)

    def test_read_only_default_does_not_create_invoices(self):
        self.write_calendar(event_block())
        result = self.track()
        self.assertFalse(result["invoices_requested"])
        self.assertFalse((self.root / "Invoices").exists())
        self.assertFalse(self.saved()["events"][0]["processed"])

    def test_cli_invoice_flag_reports_partial_failure_and_preserves_failed_job(self):
        self.write_calendar(
            event_block("valid"),
            event_block("unmatched", description=VALID_JOB_DESCRIPTION.replace("TEST-1", "UNKNOWN")),
        )
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = reader.main([
                "read", "--start", "2026-12-01", "--end", "2026-12-02", "--create-invoices",
            ])
        result = json.loads(output.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["invoice_count"], 1)
        self.assertEqual(result["invoice_total"], "187.50")
        self.assertEqual(result["invoice_errors"][0]["code"], "client_not_found")
        self.assertEqual(result["pending_job_count"], 1)
        self.assertEqual(sum(record["processed"] for record in self.saved()["events"]), 1)

    def test_invalid_or_duplicate_client_registry_is_reported_without_completion(self):
        self.write_calendar(event_block())
        for contents in ("{invalid", "{}", json.dumps(self.clients * 2)):
            with self.subTest(contents=contents):
                (self.root / "clients.json").write_text(contents, encoding="utf-8")
                result = self.invoice()
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["invoice_errors"][0]["code"], "clients_invalid")
                self.assertFalse(self.saved()["events"][0]["processed"])
                self.assertFalse((self.root / "Invoices").exists())

    def test_onsite_invoice_populates_values_and_marks_complete_only_once(self):
        description = VALID_JOB_DESCRIPTION.replace("remote", "onsite") + "\nMileage: 12.5"
        self.write_calendar(event_block(description=description))
        source = self.source.read_bytes()
        template = self.template.read_bytes()
        result = self.invoice()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["invoice_count"], 1)
        self.assertEqual(result["pending_jobs"], [])
        self.assertEqual(result["invoice_total"], "208.75")
        path = self.root / "Invoices" / "TEST-1_TEST-JOB-1_12012026.docx"
        self.assertEqual(self.values(path), {
            "Date": "12/01/2026", "JobId": "TEST-JOB-1", "Client": "Synthetic Client & Company",
            "Location": "Example Office", "Type": "OnSite", "Hours": "2.5",
            "Rate": "$80.00", "Mileage": "12.5", "MileageAllowance": "$0.70", "Total": "$208.75",
        })
        record = self.saved()["events"][0]
        self.assertTrue(record["processed"])
        self.assertTrue(record["processed_at"])
        self.assertEqual(record["invoice_file"], "Invoices/TEST-1_TEST-JOB-1_12012026.docx")
        self.assertEqual(self.source.read_bytes(), source)
        self.assertEqual(self.template.read_bytes(), template)
        before = path.read_bytes()
        with patch.object(invoices, "create_invoice", side_effect=AssertionError("Already processed")):
            retry = self.invoice()
        self.assertEqual(retry["invoice_count"], 0)
        self.assertEqual(path.read_bytes(), before)

    def test_remote_invoice_retries_cached_job_and_uses_current_client_name(self):
        self.write_calendar(event_block())
        self.track()
        self.clients[0]["JobName"] = "Updated Synthetic Client"
        self.write_clients()
        result = self.invoice(start=date(2026, 12, 7), end=date(2026, 12, 7))
        self.assertEqual(result["count"], 0)
        path = self.root / result["invoices"][0]["invoice_file"]
        values = self.values(path)
        self.assertEqual(values["Client"], "Updated Synthetic Client")
        self.assertEqual(values["Type"], "Remote")
        self.assertEqual(values["Mileage"], "0")
        self.assertEqual(values["Total"], "$187.50")

    def test_multiline_location_and_split_placeholders_preserve_literal_event_text(self):
        self.write_template(split=True)
        address = "Example Office & Team\n123 Example Road\n{{not an instruction}}"
        self.write_calendar(event_block(
            description=VALID_JOB_DESCRIPTION.replace("Example Office", address),
        ))
        result = self.invoice()
        path = self.root / result["invoices"][0]["invoice_file"]
        self.assertEqual(self.values(path)["Location"], address)

    def test_missing_location_is_not_invoiced_and_legacy_record_is_rechecked(self):
        self.write_calendar(event_block())
        self.track()
        tracker = self.saved()
        del tracker["events"][0]["location"]
        self.tracker.write_text(json.dumps(tracker), encoding="utf-8")
        self.write_calendar(event_block(
            description=VALID_JOB_DESCRIPTION.replace("Location: Example Office\n", ""),
        ))
        result = self.invoice(start=date(2026, 12, 7), end=date(2026, 12, 7))
        self.assertEqual(result["invoice_count"], 0)
        self.assertIn("Location is required", self.saved()["events"][0]["comments"])
        self.assertFalse((self.root / "Invoices").exists())

    def test_filename_date_uses_calendar_timezone_not_filter_or_creation_date(self):
        self.write_calendar(event_block(
            start="20261202T003000Z", end="20261202T013000Z",
        ), zone="America/New_York")
        result = self.invoice(start=date(2026, 12, 2), end=date(2026, 12, 2), zone="UTC")
        self.assertTrue(result["invoices"][0]["invoice_file"].endswith("_12012026.docx"))

    def test_money_uses_decimal_half_up_rounding(self):
        self.clients[0]["RemoteRate"] = 0.01
        self.write_clients()
        self.write_calendar(event_block())
        result = self.invoice()
        path = self.root / result["invoices"][0]["invoice_file"]
        self.assertEqual(self.values(path)["Total"], "$0.03")

    def test_client_template_and_filename_errors_leave_job_pending(self):
        cases = [
            ("client_not_found", lambda: self.clients.clear(), VALID_JOB_DESCRIPTION),
            ("clients_invalid", lambda: self.clients[0].pop("Template"), VALID_JOB_DESCRIPTION),
            ("invoice_template_invalid", lambda: self.clients[0].update(Template="../outside.docx"), VALID_JOB_DESCRIPTION),
            ("invoice_data_invalid", lambda: self.clients[0].update(RemoteRate=-1), VALID_JOB_DESCRIPTION),
            ("invoice_filename_invalid", lambda: None, VALID_JOB_DESCRIPTION.replace("TEST-JOB-1", "../escape")),
        ]
        for code, mutate, description in cases:
            with self.subTest(code=code):
                self.clients = [{
                    "JobCode": "TEST-1", "JobName": "Synthetic Client", "RemoteRate": 75,
                    "OnSiteRate": 80, "MileageAllowance": 0.70, "Template": "Templates/test.docx",
                }]
                mutate()
                self.write_clients()
                self.write_calendar(event_block(description=description))
                # Each case must refresh otherwise deliberately frozen job details.
                if self.tracker.exists():
                    tracker = self.saved()
                    tracker["events"][0]["comments"] = "Synthetic recheck required"
                    self.tracker.write_text(json.dumps(tracker), encoding="utf-8")
                result = self.invoice()
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["invoice_errors"][0]["code"], code)
                self.assertEqual(result["pending_job_count"], 1)
                self.assertFalse(self.saved()["events"][0]["processed"])

    def test_unknown_placeholder_is_an_error_not_an_incomplete_invoice(self):
        self.write_template(unknown=True)
        self.write_calendar(event_block())
        result = self.invoice()
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_template_invalid")
        self.assertFalse((self.root / "Invoices").exists())

    def test_invoice_write_failure_is_reported_and_next_run_retries(self):
        self.write_calendar(event_block())
        with patch.object(invoices.os, "link", side_effect=OSError("Synthetic private details")):
            result = self.invoice()
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_write_failed")
        self.assertNotIn("Synthetic private details", json.dumps(result))
        self.assertFalse(self.saved()["events"][0]["processed"])
        self.assertEqual(list((self.root / "Invoices").iterdir()), [])
        self.assertEqual(self.invoice()["invoice_count"], 1)

    def test_tracker_failure_recovers_identical_saved_invoice_without_overwriting(self):
        self.write_calendar(event_block())
        self.track()
        before = self.tracker.read_bytes()
        with patch.object(reader.Path, "replace", side_effect=OSError("Synthetic save failure")):
            with self.assertRaises(reader.CalendarError) as caught:
                self.invoice()
        self.assertEqual(caught.exception.code, "tracker_failed")
        self.assertEqual(self.tracker.read_bytes(), before)
        path = next((self.root / "Invoices").glob("*.docx"))
        modified = path.stat().st_mtime_ns
        result = self.invoice()
        self.assertEqual(result["invoices"][0]["status"], "recovered")
        self.assertEqual(result["invoice_total"], "187.50")
        self.assertTrue(self.saved()["events"][0]["processed"])
        self.assertEqual(path.stat().st_mtime_ns, modified)

    def test_distinct_events_cannot_overwrite_the_same_invoice_filename(self):
        self.write_calendar(event_block("first"), event_block("second"))
        result = self.invoice()
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["invoice_count"], 1)
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_conflict")
        self.assertEqual(result["pending_job_count"], 1)
        self.assertEqual(sum(record["processed"] for record in self.saved()["events"]), 1)
        self.assertEqual(len(list((self.root / "Invoices").glob("*.docx"))), 1)

    def test_modified_existing_invoice_is_not_overwritten_or_marked_complete(self):
        self.write_calendar(event_block())
        self.track()
        path = self.root / "Invoices" / "TEST-1_TEST-JOB-1_12012026.docx"
        path.parent.mkdir()
        path.write_bytes(b"Synthetic preexisting file")
        result = self.invoice()
        self.assertEqual(result["invoice_errors"][0]["code"], "invoice_conflict")
        self.assertEqual(path.read_bytes(), b"Synthetic preexisting file")
        self.assertFalse(self.saved()["events"][0]["processed"])


if __name__ == "__main__":
    unittest.main()
