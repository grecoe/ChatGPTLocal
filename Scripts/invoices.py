from __future__ import annotations

from copy import deepcopy
from datetime import date
from decimal import Decimal, DecimalException, ROUND_HALF_UP, localcontext
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile, ZipInfo

from Scripts.job_details import is_valid_billable_job


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"w": W}
ET.register_namespace("w", W)
ET.register_namespace("r", R)
TOKEN = re.compile(r"\{\{([^{}]+)\}\}")
REQUIRED_FIELDS = {
    "CalenderEventDate", "JobId", "ClientName", "Location", "JobType",
    "BillableHours", "BillingRate", "Mileage", "MileageAllowance", "Total",
}
ALIASES = {
    "CalendarEventDate": "CalenderEventDate",
    "JobType == Remote or OnSite": "JobType",
    "Total == is hours*rate + mileage * mileageallowance": "Total",
}


class InvoiceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def load_clients(root: Path) -> dict[str, dict[str, Any]]:
    """Load unambiguous client records without exposing configuration contents."""
    try:
        data = json.loads((root / "clients.json").read_text(encoding="utf-8"), parse_float=Decimal)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise InvoiceError(
            "clients_invalid", "Read or repair clients.json, then retry. No invoices were created."
        ) from error
    clients = {}
    if not isinstance(data, list):
        raise InvoiceError("clients_invalid", "clients.json must contain an array of client records.")
    for client in data:
        code = client.get("JobCode") if isinstance(client, dict) else None
        if not isinstance(code, str) or not code.strip() or code in clients:
            raise InvoiceError("clients_invalid", "Each client needs a nonempty, unique JobCode.")
        if client.get("InvoiceMode", "job") not in ("job", "period"):
            raise InvoiceError("clients_invalid", "InvoiceMode must be job or period.")
        clients[code] = client
    return clients


def _number(value: Any, label: str) -> Decimal:
    if type(value) not in (int, float, Decimal):
        raise InvoiceError("invoice_data_invalid", f"{label} must be a finite, nonnegative number.")
    number = Decimal(str(value))
    if not number.is_finite() or number < 0:
        raise InvoiceError("invoice_data_invalid", f"{label} must be a finite, nonnegative number.")
    return number


def _money(value: Decimal) -> str:
    text = format(value, "f")
    whole, separator, fraction = text.partition(".")
    return "$" + whole + "." + (fraction if separator else "").ljust(2, "0")


def _filename_component(value: Any) -> str:
    if (
        not isinstance(value, str) or not value.strip()
        or value.endswith((".", " "))
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', value)
    ):
        raise InvoiceError(
            "invoice_filename_invalid",
            "JobCode and JobId must be usable Windows/macOS filename components: "
            "no path separators, control characters, or reserved filename punctuation.",
        )
    return value


def _replace_paragraph(paragraph: ET.Element, values: dict[str, str]) -> set[str]:
    texts = paragraph.findall(".//w:t", NS)
    line_breaks = {
        node for node in paragraph.findall(".//w:br", NS)
        if node.get(f"{{{W}}}type", "textWrapping") == "textWrapping"
    }
    source = "".join(
        "\n" if node in line_breaks else node.text or ""
        for node in paragraph.iter() if node.tag == f"{{{W}}}t" or node in line_breaks
    )
    if "{{" not in source and "}}" not in source:
        return set()
    used = set()

    def replacement(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        if key not in values:
            key = ALIASES.get(key, key)
        if key not in values:
            raise InvoiceError("invoice_template_invalid", "The template contains an unknown placeholder.")
        used.add(key)
        return values[key]

    # Validate template syntax before inserting event text, which may itself contain braces.
    remaining = TOKEN.sub("", source)
    if "{{" in remaining or "}}" in remaining:
        raise InvoiceError("invoice_template_invalid", "The template contains an incomplete placeholder.")
    rendered = TOKEN.sub(replacement, source)
    for node in paragraph.iter():
        for child in list(node):
            if child in line_breaks:
                node.remove(child)
    first = texts[0]
    parent = next(node for node in paragraph.iter() if first in list(node))
    position = list(parent).index(first)
    for node in texts:
        node.text = ""
    for index, line in enumerate(rendered.split("\n")):
        if index:
            parent.insert(position, ET.Element(f"{{{W}}}br"))
            position += 1
        node = ET.Element(f"{{{W}}}t")
        node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        node.text = line
        parent.insert(position, node)
        position += 1
    return used


def _row_prototype(document: ET.Element, marker: str) -> tuple[ET.Element, ET.Element]:
    prototypes = [
        (table, row)
        for table in document.findall(".//w:tbl", NS)
        for row in table.findall("w:tr", NS)
        if any(
            match.group(1).strip() == marker
            for paragraph in row.findall(".//w:p", NS)
            for match in TOKEN.finditer("".join(
                node.text or "" for node in paragraph.findall(".//w:t", NS)
            ))
        )
    ]
    if len(prototypes) != 1:
        raise InvoiceError(
            "invoice_template_invalid", f"Period templates require exactly one repeating {marker} row.",
        )
    return prototypes[0]


def _repeat_rows(
    prototype: tuple[ET.Element, ET.Element], rows: list[dict[str, str]],
    values: dict[str, str], required: set[str],
) -> tuple[set[str], set[ET.Element]]:
    table, source = prototype
    position = list(table).index(source)
    used = set()
    rendered = set()
    for offset, line in enumerate(rows):
        row = deepcopy(source)
        line_used = set()
        for paragraph in row.findall(".//w:p", NS):
            line_used.update(_replace_paragraph(paragraph, {**values, **line}))
            rendered.add(paragraph)
        if not required.issubset(line_used):
            raise InvoiceError(
                "invoice_template_invalid", "A repeating row is missing documented invoice placeholders.",
            )
        used.update(line_used)
        table.insert(position + offset, row)
    table.remove(source)
    return used, rendered


def _render(
    template: Path, values: dict[str, str], identity: tuple[str, str],
    *, require_customer: bool = False,
    lines: list[dict[str, str]] | None = None,
    require_request: bool = False,
    members: list[str] | None = None,
    rates: list[dict[str, str]] | None = None,
) -> bytes:
    try:
        with ZipFile(template) as package:
            if len(package.namelist()) != len(set(package.namelist())):
                raise InvoiceError("invoice_template_invalid", "The template has duplicate package parts.")
            if package.testzip() is not None:
                raise InvoiceError("invoice_template_invalid", "The template DOCX archive is damaged.")
            if members is not None and "customXml/calendar-invoice.xml" in package.namelist():
                raise InvoiceError("invoice_template_invalid", "A template cannot contain an invoice completion manifest.")
            document = ET.fromstring(package.read("word/document.xml"))
            used = set()
            rendered_paragraphs: set[ET.Element] = set()
            if lines is not None:
                if not lines or not rates:
                    raise InvoiceError(
                        "invoice_template_invalid", "Period invoices require jobs and an hours-at-rate summary.",
                    )
                # Locate both rows before inserting event text that may contain literal tokens.
                line_prototype = _row_prototype(document, "LineTotal")
                rate_prototype = _row_prototype(document, "RateTotal")
                if line_prototype[1] is rate_prototype[1]:
                    raise InvoiceError("invoice_template_invalid", "Jobs and rate totals require separate repeating rows.")
                required_line = {
                    "CalendarEventDate", "Description", "Location", "BillableHours",
                    "OnSiteHours", "BillingRate", "Mileage", "MileageAmount", "TravelAmount", "LineTotal",
                }
                if require_request:
                    required_line.add("RequestId")
                for prototype, rows, fields in (
                    (line_prototype, lines, required_line),
                    (rate_prototype, rates, {"RateType", "RateHours", "HourlyRate", "RateTotal"}),
                ):
                    row_used, row_paragraphs = _repeat_rows(prototype, rows, values, fields)
                    used.update(row_used)
                    rendered_paragraphs.update(row_paragraphs)
            paragraphs = (
                document.findall(".//w:p", NS) if lines is not None
                else document.findall(".//w:tbl/w:tr/w:tc/w:p", NS)
            )
            for paragraph in paragraphs:
                if paragraph in rendered_paragraphs:
                    continue
                used.update(_replace_paragraph(paragraph, values))
            required = (
                {"InvoiceNumber", "InvoiceDescription", "InvoiceDate", "CustomerName", "CustomerAddress",
                 "PeriodStart", "PeriodEnd", "InvoiceTotal",
                 "MileageTotal", "TravelTotal"}
                if lines is not None else REQUIRED_FIELDS
            )
            if not required.issubset(used):
                raise InvoiceError(
                    "invoice_template_invalid",
                    "The template is missing documented invoice placeholders.",
                )
            if require_customer and not {"CustomerName", "CustomerAddress"}.issubset(used):
                raise InvoiceError(
                    "invoice_template_invalid",
                    "General templates must contain CustomerName and CustomerAddress table placeholders.",
                )
            output = BytesIO()
            with ZipFile(output, "w") as invoice:
                for entry in package.infolist():
                    content = (
                        ET.tostring(document, encoding="utf-8", xml_declaration=True)
                        if entry.filename == "word/document.xml" else package.read(entry.filename)
                    )
                    if entry.filename.endswith((".xml", ".rels")):
                        ET.fromstring(content)
                    invoice.writestr(entry, content)
                if members is not None:
                    manifest = ET.Element("calendar-invoice", version="1")
                    for member in sorted(members):
                        ET.SubElement(manifest, "member").text = member
                    manifest_entry = ZipInfo("customXml/calendar-invoice.xml", (2000, 1, 1, 0, 0, 0))
                    manifest_entry.create_system = 0
                    manifest_entry.external_attr = 0o600 << 16
                    invoice.writestr(
                        # Fixed ZIP metadata keeps retries byte-identical.
                        manifest_entry,
                        ET.tostring(manifest, encoding="utf-8", xml_declaration=True),
                    )
                marker = hashlib.sha256(json.dumps(identity).encode("utf-8")).hexdigest()
                invoice.comment = ("calendar-invoice-v1:" + marker).encode("ascii")
            return output.getvalue()
    except (OSError, BadZipFile, KeyError, ET.ParseError, UnicodeError, RuntimeError) as error:
        raise InvoiceError(
            "invoice_template_invalid",
            "Read or repair the configured DOCX template. No invoice was saved for this job.",
        ) from error


def create_invoice(
    root: Path, record: dict[str, Any], clients: dict[str, dict[str, Any]], event_date: date,
) -> tuple[Path, bool, Decimal]:
    """Save a verified invoice; return its path, recovery flag, and rounded total."""
    if not is_valid_billable_job(record):
        raise InvoiceError("invoice_data_invalid", "The job must pass calendar validation before invoicing.")
    client = clients.get(record["job_code"])
    if client is None:
        raise InvoiceError("client_not_found", "Add a matching JobCode entry to clients.json, then retry.")
    is_general = record["job_code"] == "General"
    for field in (("Template",) if is_general else ("JobName", "Template")):
        if not isinstance(client.get(field), str) or not client[field].strip():
            raise InvoiceError("clients_invalid", f"The matching client requires a nonempty {field}.")
    template = template_path(root, client)
    rate_key = "OnSiteRate" if record["job_type"] == "onsite" else "RemoteRate"
    try:
        with localcontext() as context:
            context.prec = 40
            hours = _number(record["hours"], "Hours")
            rate = _number(client.get(rate_key), rate_key)
            mileage = _number(record["mileage"], "Mileage") if record["job_type"] == "onsite" else Decimal(0)
            allowance = _number(client.get("MileageAllowance"), "MileageAllowance")
            total = (hours * rate + mileage * allowance).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            values = {
                "CalenderEventDate": event_date.strftime("%m/%d/%Y"),
                "JobId": record["job_id"],
                "ClientName": record["customer_name"] if is_general else client["JobName"],
                "Location": record["location"],
                "JobType": "OnSite" if record["job_type"] == "onsite" else "Remote",
                "BillableHours": format(hours.normalize(), "f"),
                "BillingRate": _money(rate),
                "Mileage": format(mileage.normalize(), "f"),
                "MileageAllowance": _money(allowance),
                "Total": _money(total),
                "Description": record["job_description"],
            }
            if is_general:
                values.update({
                    "CustomerName": record["customer_name"],
                    "CustomerAddress": record["customer_address"],
                })
    except DecimalException as error:
        raise InvoiceError("invoice_data_invalid", "The billing amounts exceed supported decimal precision.") from error
    code = _filename_component(record["job_code"])
    job_id = _filename_component(record["job_id"])
    filename = f"{code}_{job_id}_{event_date:%m%d%Y}.docx"
    if len(filename.encode("utf-8")) > 240:
        raise InvoiceError("invoice_filename_invalid", "The invoice filename is too long; shorten JobCode or JobId.")
    payload = _render(
        template, values, (record["calendar_id"], record["event_id"]),
        require_customer=is_general,
    )
    path, recovered = publish_invoice(root, filename, payload)
    return path, recovered, total


def template_path(root: Path, client: dict[str, Any]) -> Path:
    value = client.get("Template")
    if not isinstance(value, str) or not value.strip():
        raise InvoiceError("clients_invalid", "The matching client requires a nonempty Template.")
    try:
        template = (root / value.replace("\\", os.sep).replace("/", os.sep)).resolve()
    except (OSError, ValueError, RuntimeError) as error:
        raise InvoiceError("invoice_template_invalid", "The configured template path cannot be resolved.") from error
    if template.suffix.casefold() != ".docx" or not template.is_relative_to((root / "Templates").resolve()):
        raise InvoiceError("invoice_template_invalid", "Template must select a DOCX inside Templates.")
    return template


def publish_invoice(root: Path, filename: str, payload: bytes) -> tuple[Path, bool]:
    """Atomically publish verified bytes, or recover an identical existing invoice."""
    directory = root / "Invoices"
    destination = directory / filename
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".invoice-", dir=directory) as staging:
            staged = Path(staging) / filename
            with staged.open("xb") as handle:
                staged.chmod(0o600)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            if staged.read_bytes() != payload:
                raise InvoiceError("invoice_write_failed", "The staged invoice failed verification; retry.")
            recovered = False
            try:
                # Atomic, same-filesystem publication that cannot replace an existing invoice.
                os.link(staged, destination)
            except FileExistsError:
                if destination.is_symlink() or destination.read_bytes() != payload:
                    raise InvoiceError(
                        "invoice_conflict",
                        "An existing invoice has this filename but different contents or event identity. "
                        "Review it before retrying; it was not overwritten.",
                    )
                recovered = True
            if destination.read_bytes() != payload:
                raise InvoiceError("invoice_write_failed", "The saved invoice failed verification; review it before retrying.")
        return destination, recovered
    except OSError as error:
        raise InvoiceError(
            "invoice_write_failed",
            "The invoice could not be saved. Check free space, permissions, and support for "
            "same-folder hard links in Invoices, then retry.",
        ) from error
