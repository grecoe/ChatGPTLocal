from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, DecimalException, ROUND_HALF_UP, localcontext
import hashlib
import json
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

from Scripts import invoices
from Scripts.job_details import is_valid_billable_job


def scheduled_time(value: dict[str, str], zone: ZoneInfo) -> datetime:
    if "dateTime" in value:
        result = datetime.fromisoformat(value["dateTime"])
        if result.tzinfo is None:
            raise ValueError("Stored times must include a time zone.")
        return result.astimezone(zone)
    return datetime.fromisoformat(value["date"]).replace(tzinfo=zone)


def overlaps(record: dict[str, Any], lower: datetime, upper: datetime, zone: ZoneInfo) -> bool:
    start = scheduled_time(record["start"], zone)
    end = scheduled_time(record["end"], zone)
    if end < start:
        raise ValueError("Stored event ends before it starts.")
    return start < upper and (end > lower or start >= lower)


def member_id(record: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(
        [record["calendar_id"], record["event_id"]], separators=(",", ":"),
    ).encode("utf-8")).hexdigest()


def _check_uncommitted_overlap(
    directory: Path, destination: Path, members: list[str], legacy_markers: set[bytes],
) -> None:
    """Prevent re-billing after a failed tracker save, even when the span changes."""
    for path in directory.glob("*.docx"):
        if path == destination:
            continue
        if path.is_symlink():
            raise invoices.InvoiceError("invoice_conflict", "An existing invoice is a symbolic link; review it before retrying.")
        try:
            with ZipFile(path) as package:
                if package.comment in legacy_markers:
                    raise invoices.InvoiceError(
                        "invoice_conflict",
                        "A saved single-job invoice contains one of these events, but tracker completion "
                        "is missing. Reconcile that invoice before switching it to period billing.",
                    )
                name = "customXml/calendar-invoice.xml"
                if name not in package.namelist():
                    continue
                manifest = ET.fromstring(package.read(name))
                if manifest.tag != "calendar-invoice" or manifest.get("version") != "1":
                    raise ValueError("Unsupported invoice manifest.")
                previous = {node.text for node in manifest.findall("member")}
                if previous.intersection(members):
                    raise invoices.InvoiceError(
                        "invoice_conflict",
                        "A saved invoice already contains one of these events, but tracker completion "
                        "is missing. Retry the original date span to recover it; do not delete the file.",
                    )
        except (OSError, BadZipFile, KeyError, ET.ParseError, ValueError, RuntimeError) as error:
            raise invoices.InvoiceError(
                "invoice_conflict",
                "An existing invoice's billing history cannot be checked. Repair or review it "
                "before retrying; no existing file was overwritten.",
            ) from error


def _recipient(client: dict[str, Any], record: dict[str, Any]) -> tuple[str, str]:
    if client.get("CustomerFromEvent") is True:
        name, address = record.get("customer_name"), record.get("customer_address")
    else:
        name, address = client.get("JobName"), client.get("CustomerAddress")
    if not isinstance(name, str) or not name.strip() or not isinstance(address, str):
        raise invoices.InvoiceError(
            "invoice_data_invalid",
            "The recipient requires a nonempty name and a billing address (which may be explicitly blank).",
        )
    return name.strip(), address.strip()


def _line(
    record: dict[str, Any], client: dict[str, Any], zone: ZoneInfo,
) -> tuple[dict[str, str], tuple[Decimal, Decimal, Decimal, Decimal]]:
    hours = invoices._number(record["hours"], "Hours")
    onsite = (
        invoices._number(record.get("onsite_hours", record["hours"]), "OnSiteHours")
        if record["job_type"] == "onsite" else Decimal(0)
    )
    remote = hours - onsite
    labor = Decimal(0)
    rates = []
    for amount, key, label in (
        (remote, "RemoteRate", "remote"), (onsite, "OnSiteRate", "onsite"),
    ):
        if amount or (not hours and record["job_type"] == label):
            rate = invoices._number(client.get(key), key)
            labor += amount * rate
            rates.append(f"{invoices._money(rate)}/h {label}")
    miles = (
        invoices._number(record["mileage"], "Mileage")
        if record["job_type"] == "onsite" else Decimal(0)
    )
    mileage = miles * invoices._number(client.get("MileageAllowance"), "MileageAllowance") if miles else Decimal(0)
    travel = Decimal(0)
    if miles and client.get("TravelEnabled") is True:
        speed = invoices._number(client.get("TravelMilesPerHour"), "TravelMilesPerHour")
        if not speed:
            raise invoices.InvoiceError("clients_invalid", "TravelMilesPerHour must be greater than zero.")
        travel = miles / speed * invoices._number(client.get("TravelHourlyRate"), "TravelHourlyRate")
    start = scheduled_time(record["start"], zone)
    return {
        "CalendarEventDate": start.strftime("%m/%d/%Y"),
        "Description": record["job_description"],
        "Location": record["location"],
        "RequestId": record.get("request_id") or "",
        "BillableHours": format(hours.normalize(), "f"),
        "OnSiteHours": format(onsite.normalize(), "f"),
        "BillingRate": "\n".join(rates),
        "Mileage": format(miles.normalize(), "f"),
        "MileageAmount": invoices._money(mileage),
        "TravelAmount": invoices._money(travel),
        "LineTotal": invoices._money(labor + mileage + travel),
    }, (hours, labor, mileage, travel)


def create_period_invoice(
    root: Path, records: list[dict[str, Any]], client: dict[str, Any],
    lower: datetime, upper: datetime, zone: ZoneInfo,
) -> tuple[Path, bool, Decimal]:
    if not records or any(not is_valid_billable_job(record) or record["processed"] for record in records):
        raise invoices.InvoiceError("invoice_data_invalid", "Every included job must be valid and unprocessed.")
    if type(client.get("TravelEnabled")) is not bool or type(client.get("CustomerFromEvent")) is not bool:
        raise invoices.InvoiceError("clients_invalid", "Period clients require TravelEnabled and CustomerFromEvent booleans.")
    recipients = {_recipient(client, record) for record in records}
    if len(recipients) != 1:
        raise invoices.InvoiceError(
            "invoice_recipient_conflict",
            "Jobs sharing this code have different billing recipients. Correct their "
            "CustomerName/CustomerAddress values or assign separate client codes.",
        )
    customer, address = next(iter(recipients))
    records = sorted(records, key=lambda record: (scheduled_time(record["start"], zone), record["event_id"]))
    period_start = lower.date()
    period_end = (upper - timedelta(microseconds=1)).date()
    try:
        with localcontext() as context:
            context.prec = 40
            lines = []
            totals = [Decimal(0)] * 4
            onsite_hours = Decimal(0)
            for record in records:
                line, amounts = _line(record, client, zone)
                lines.append(line)
                totals = [total + amount for total, amount in zip(totals, amounts)]
                onsite_hours += Decimal(line["OnSiteHours"])
            hours, labor, mileage, travel = totals
            rate_rows = []
            for amount, key, kind in (
                (hours - onsite_hours, "RemoteRate", "remote"),
                (onsite_hours, "OnSiteRate", "onsite"),
            ):
                if amount or (not hours and any(record["job_type"] == kind for record in records)):
                    rate = invoices._number(client.get(key), key)
                    rate_rows.append({
                        "RateType": kind,
                        "RateHours": format(amount.normalize(), "f"),
                        "HourlyRate": invoices._money(rate),
                        "RateTotal": invoices._money(amount * rate),
                    })
            total = (labor + mileage + travel).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            values = {
                "InvoiceNumber": "[ENTER INVOICE NUMBER]",
                "InvoiceDescription": "[ENTER INVOICE DESCRIPTION]",
                "InvoiceDate": period_end.strftime("%m/%d/%Y"),
                "CustomerName": customer,
                "CustomerAddress": address,
                "PeriodStart": period_start.strftime("%m/%d/%Y"),
                "PeriodEnd": period_end.strftime("%m/%d/%Y"),
                "MileageTotal": invoices._money(mileage),
                "TravelTotal": invoices._money(travel),
                "InvoiceTotal": invoices._money(total),
            }
    except DecimalException as error:
        raise invoices.InvoiceError("invoice_data_invalid", "The billing amounts exceed supported decimal precision.") from error
    code = invoices._filename_component(records[0]["job_code"])
    if code == "General":
        words = ["".join(character for character in word if character.isalnum()) for word in customer.split()]
        initials = "".join(word[0].upper() for word in words if word)
        if not initials:
            raise invoices.InvoiceError(
                "invoice_filename_invalid", "CustomerName needs at least one letter or number to form invoice initials.",
            )
        filename = f"{code}_{initials}_{period_end:%m%d%Y}.docx"
    else:
        filename = f"{code}_{period_start:%m%d%Y}_{period_end:%m%d%Y}.docx"
    if len(filename.encode("utf-8")) > 240:
        raise invoices.InvoiceError("invoice_filename_invalid", "The invoice filename is too long; shorten JobCode or CustomerName.")
    members = [member_id(record) for record in records]
    identity = ("period-v1", json.dumps(
        [records[0]["calendar_id"], code, period_start.isoformat(), period_end.isoformat(), sorted(members)],
        separators=(",", ":"),
    ))
    payload = invoices._render(
        invoices.template_path(root, client), values, identity, lines=lines,
        require_request=code == "MCDHH", members=members, rates=rate_rows,
    )
    legacy_markers = {
        ("calendar-invoice-v1:" + hashlib.sha256(json.dumps(
            (record["calendar_id"], record["event_id"]),
        ).encode("utf-8")).hexdigest()).encode("ascii")
        for record in records
    }
    _check_uncommitted_overlap(root / "Invoices", root / "Invoices" / filename, members, legacy_markers)
    path, recovered = invoices.publish_invoice(root, filename, payload)
    return path, recovered, total


def process_period_groups(
    root: Path, records: list[dict[str, Any]], clients: dict[str, dict[str, Any]],
    result: dict[str, Any], processed_at: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    zone = ZoneInfo(result["calendar_time_zone"])
    lower = datetime.fromisoformat(result["time_min_inclusive"])
    upper = datetime.fromisoformat(result["time_max_exclusive"]).astimezone(lower.tzinfo)
    selected = [record for record in records if record["is_billable"] and overlaps(record, lower, upper, zone)]
    already = [
        {key: record[key] for key in ("calendar_id", "event_id", "job_code", "invoice_file") if key in record}
        for record in selected if record["processed"]
    ]
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for record in selected:
        client = clients.get(record.get("job_code"), {})
        if record["processed"] or client.get("InvoiceMode") != "period":
            continue
        name, address = ("", "")
        if record["job_code"] == "General":
            name, address = record.get("customer_name") or "", record.get("customer_address") or ""
        groups.setdefault((record["job_code"], name, address), []).append(record)
    saved = []
    errors = []
    unclassified = any(not record["processed"] and not record.get("job_code") for record in selected)
    invalid_codes = {
        record.get("job_code") for record in selected
        if not record["processed"] and not is_valid_billable_job(record)
    }
    for (code, _, _), jobs in sorted(groups.items()):
        try:
            if result["status"] != "ok" or result.get("discovery_filtered"):
                raise invoices.InvoiceError(
                    "invoice_period_incomplete",
                    "Consolidated invoicing requires a complete, unfiltered read. Resolve recheck errors "
                    "and omit --query, then retry with a fresh full export.",
                )
            if unclassified or code in invalid_codes:
                raise invoices.InvoiceError(
                    "invoice_period_incomplete",
                    "A billable job in this date span is invalid or has no JobCode. "
                    "Correct the event and export again; this invoice was not created.",
                )
            path, recovered, total = create_period_invoice(root, jobs, clients[code], lower, upper, zone)
        except invoices.InvoiceError as error:
            errors.append({"job_code": code, "code": error.code, "message": str(error)})
            continue
        relative = path.relative_to(root).as_posix()
        for record in jobs:
            record.update({"processed": True, "processed_at": processed_at, "invoice_file": relative})
        saved.append({
            "calendar_id": jobs[0]["calendar_id"], "job_code": code,
            "event_ids": [record["event_id"] for record in jobs], "job_count": len(jobs),
            "invoice_file": relative, "status": "recovered" if recovered else "created",
            "invoice_total": format(total, ".2f"),
        })
    return saved, errors, already
