"""Validate extracted billing values and build a DOCX invoice.

Usage:
  uv run python build_invoice.py <values.json> --validate-only
  uv run python build_invoice.py <values.json> [--invoice-number INV-001] [--out-dir output] [--force]

Only keys listed in ../references/fields.json are accepted. Anything else,
such as a client name, is rejected so it cannot reach the invoice.
"""

import argparse
import datetime as dt
import json
import pathlib
import re
import sys

FIELDS_FILE = pathlib.Path(__file__).resolve().parent.parent / "references" / "fields.json"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def load_fields() -> list[dict]:
    return json.loads(FIELDS_FILE.read_text(encoding="utf-8"))["fields"]


def to_minutes(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def validate(values: dict, fields: list[dict]) -> list[str]:
    errors = []
    by_key = {f["key"]: f for f in fields}

    unknown = sorted(set(values) - set(by_key))
    if unknown:
        errors.append(f"keys not in the allow-list (remove them): {', '.join(unknown)}")

    for field in fields:
        key, kind = field["key"], field["type"]
        value = values.get(key)
        if value in (None, ""):
            if field["required"]:
                errors.append(f"missing required value: {key}")
            continue
        if kind == "date":
            try:
                if not DATE_RE.match(str(value)):
                    raise ValueError
                dt.date.fromisoformat(value)
            except ValueError:
                errors.append(f"{key} must be a real date in YYYY-MM-DD format, got '{value}'")
        elif kind == "time" and not (isinstance(value, str) and TIME_RE.match(value)):
            errors.append(f"{key} must be 24-hour HH:MM, got '{value}'")
        elif kind == "minutes" and (not isinstance(value, int) or isinstance(value, bool) or value <= 0):
            errors.append(f"{key} must be a positive whole number of minutes, got '{value}'")
        elif kind == "string" and not isinstance(value, str):
            errors.append(f"{key} must be text")

    if errors:
        return errors

    start, end, duration = values.get("start_time"), values.get("end_time"), values.get("duration_minutes")
    if start and end:
        minutes = to_minutes(end) - to_minutes(start)
        if minutes <= 0:
            errors.append("end_time must be after start_time; confirm the times with the user")
        elif duration and duration != minutes:
            errors.append(f"duration_minutes ({duration}) does not match the start and end times ({minutes}); confirm which is right")
    elif not duration:
        errors.append("provide duration_minutes, or both start_time and end_time")
    return errors


def format_duration(minutes: int) -> str:
    hours, mins = divmod(minutes, 60)
    return " ".join(p for p in (f"{hours} hr" if hours else "", f"{mins} min" if mins else "") if p)


def build_docx(values: dict, invoice_number: str, out_path: pathlib.Path) -> None:
    import docx

    start, end = values.get("start_time"), values.get("end_time")
    duration = values.get("duration_minutes") or to_minutes(end) - to_minutes(start)
    time_text = f"{start} - {end}" if start and end else (start or "")

    city_line = ", ".join(v for v in (values.get("city"), values.get("region")) if v)
    city_line = " ".join(v for v in (city_line, values.get("postal_code")) if v)
    address_lines = [values.get("address_line1"), values.get("address_line2"), city_line, values.get("country")]

    document = docx.Document()
    document.add_heading("INVOICE", level=0)

    header = document.add_table(rows=0, cols=2)
    for label, value in (("Invoice number", invoice_number), ("Issue date", dt.date.today().isoformat())):
        cells = header.add_row().cells
        cells[0].text, cells[1].text = label, value

    document.add_heading("Client Address", level=2)
    for line in address_lines:
        if line:
            document.add_paragraph(line)

    document.add_heading("Service", level=2)
    service = document.add_table(rows=1, cols=3)
    service.style = "Table Grid"
    for cell, text in zip(service.rows[0].cells, ("Date", "Time", "Duration")):
        cell.text = text
    row = service.add_row().cells
    row[0].text, row[1].text, row[2].text = values["service_date"], time_text, format_duration(duration)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(out_path))


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate billing values and build a DOCX invoice.")
    parser.add_argument("values", type=pathlib.Path, help="JSON file of extracted values")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--invoice-number")
    parser.add_argument("--out-dir", type=pathlib.Path, default=pathlib.Path("output"))
    parser.add_argument("--force", action="store_true", help="overwrite an existing invoice")
    args = parser.parse_args()

    try:
        values = json.loads(args.values.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read {args.values}: {exc}", file=sys.stderr)
        return 2
    if not isinstance(values, dict):
        print("error: the values file must contain one JSON object", file=sys.stderr)
        return 2

    errors = validate(values, load_fields())
    if errors:
        for error in errors:
            print(f"invalid: {error}", file=sys.stderr)
        return 1
    if args.validate_only:
        print("valid")
        return 0

    invoice_number = args.invoice_number or f"INV-{values['service_date'].replace('-', '')}-{dt.datetime.now():%H%M%S}"
    if not SAFE_NAME_RE.match(invoice_number):
        print("error: the invoice number may contain only letters, digits, '.', '_' and '-'", file=sys.stderr)
        return 2

    out_path = args.out_dir / f"invoice-{invoice_number}.docx"
    if out_path.exists() and not args.force:
        print(f"error: {out_path} already exists; pass --force to overwrite", file=sys.stderr)
        return 2

    try:
        build_docx(values, invoice_number, out_path)
    except ImportError as exc:
        print(f"error: missing Python package ({exc.name}). From the repository root, run: uv sync --locked", file=sys.stderr)
        return 3
    print(out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
