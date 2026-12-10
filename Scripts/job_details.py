from __future__ import annotations

from html.parser import HTMLParser
import math
import re
from typing import Any


LABELS = {
    "jobid": "job_id",
    "jobcode": "job_code",
    "jobtype": "job_type",
    "location": "location",
    "hours": "hours",
    "mileage": "mileage",
    "description": "job_description",
    "customername": "customer_name",
    "customeraddress": "customer_address",
    "requestid": "request_id",
    "onsitehours": "onsite_hours",
}
CUSTOMER_CODES = {"General"}


class DescriptionText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self.hidden = tag
        if not self.hidden and tag in ("br", "p", "div", "li", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == self.hidden:
            self.hidden = None
        if not self.hidden and tag in ("p", "div", "li", "tr"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def job_validation_errors(details: dict[str, Any]) -> list[str]:
    errors = []
    required_strings = [
        ("job_code", "JobCode"), ("job_description", "Description"),
        ("location", "Location"),
    ]
    code = details.get("job_code")
    if code == "MCDHH":
        required_strings.append(("request_id", "RequestId"))
    if isinstance(code, str) and code in CUSTOMER_CODES:
        required_strings.append(("customer_name", "CustomerName"))
        if not isinstance(details.get("customer_address"), str):
            errors.append(f"CustomerAddress is required for {code} jobs; its value may be blank.")
    if details.get("job_id") is not None and (
        not isinstance(details["job_id"], str) or not details["job_id"].strip()
    ):
        errors.append("JobId, when supplied, must be a nonempty string.")
    for key, label in required_strings:
        value = details.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{label} is required and must be a nonempty string.")
    job_type = details.get("job_type")
    if job_type not in ("remote", "onsite"):
        errors.append("JobType is required and must be remote or onsite.")
    numeric_fields = [("hours", "Hours", "")]
    if job_type == "onsite":
        numeric_fields.append(("mileage", "Mileage", " for onsite jobs"))
    if "onsite_hours" in details:
        numeric_fields.append(("onsite_hours", "OnSiteHours", " when supplied"))
    for key, label, context in numeric_fields:
        value = details.get(key)
        if value is None:
            errors.append(f"{label} is required{context}.")
        elif (
            type(value) not in (int, float)
            or value < 0
            or (isinstance(value, float) and not math.isfinite(value))
        ):
            errors.append(f"{label} must be a finite, nonnegative number{context}.")
    onsite_hours = details.get("onsite_hours")
    hours = details.get("hours")
    if (
        type(onsite_hours) in (int, float)
        and (not isinstance(onsite_hours, float) or math.isfinite(onsite_hours))
        and type(hours) in (int, float)
        and (not isinstance(hours, float) or math.isfinite(hours))
    ):
        if onsite_hours > hours:
            errors.append("OnSiteHours cannot exceed Hours.")
        if job_type == "remote" and onsite_hours != 0:
            errors.append("Remote jobs cannot have nonzero OnSiteHours; use JobType: onsite for mixed work.")
    return errors


def parse_job_details(description: Any) -> dict[str, Any]:
    values: dict[str, str] = {}
    errors = []
    if not isinstance(description, str):
        description = ""
    if re.search(r"</?(?:br|p|div|li|span|b|strong|i|em|a|u|script|style)\b", description, re.I):
        parser = DescriptionText()
        parser.feed(description)
        parser.close()
        description = "".join(parser.parts)
    current = None
    for line in description.splitlines():
        match = re.fullmatch(
            r"(" + "|".join(LABELS) + r")\s*:\s*(.*)", line.strip(), re.I,
        )
        if match:
            label, value = match.groups()
            key = LABELS[label.casefold()]
            if key in values:
                errors.append(f"Duplicate {label}: use one labeled value per field.")
                current = None
                continue
            values[key] = value.strip()
            current = key
        elif current in ("job_description", "location", "customer_address"):
            values[current] += "\n" + line.strip()
    details: dict[str, Any] = {
        "job_id": values.get("job_id", "").strip() or None,
        "job_code": values.get("job_code", "").strip() or None,
        "job_type": values.get("job_type", "").strip().casefold() or None,
        "location": values.get("location", "").strip() or None,
        "hours": None,
        "mileage": None,
        "job_description": values.get("job_description", "").strip() or None,
        "customer_name": values.get("customer_name", "").strip() or None,
        "customer_address": values["customer_address"].strip() if "customer_address" in values else None,
    }
    if "job_id" in values and not values["job_id"]:
        errors.append("JobId, when supplied, must be a nonempty string.")
    if "request_id" in values or details["job_code"] == "MCDHH":
        details["request_id"] = values.get("request_id", "").strip() or None
    numeric_fields = ["hours", "mileage"] if details["job_type"] == "onsite" else ["hours"]
    if "onsite_hours" in values:
        details["onsite_hours"] = None
        numeric_fields.append("onsite_hours")
    for key in numeric_fields:
        if values.get(key):
            try:
                details[key] = float(values[key])
            except ValueError:
                details[key] = values[key]
    errors.extend(job_validation_errors(details))
    for key in numeric_fields:
        if (
            details[key] is not None
            and (not isinstance(details[key], float) or not math.isfinite(details[key]))
        ):
            details[key] = None
    details["comments"] = " ".join(errors)
    return details


def is_valid_billable_job(record: dict[str, Any]) -> bool:
    return (
        record.get("is_billable") is True
        and not record.get("comments")
        and not job_validation_errors(record)
    )
