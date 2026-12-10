from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZipInfo

from Scripts.invoices import W


CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
RELATIONSHIPS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
TEMPLATE_NAMES = ("Base", "BU", "DPC", "Harvard", "MCDHH", "General")


def element(parent: ET.Element, name: str, **attributes: str) -> ET.Element:
    return ET.SubElement(parent, f"{{{W}}}{name}", {f"{{{W}}}{key}": value for key, value in attributes.items()})


def paragraph(parent: ET.Element, text: str, *, bold: bool = False, size: str = "19") -> None:
    node = element(parent, "p")
    properties = element(node, "pPr")
    element(properties, "spacing", after="60")
    run = element(node, "r")
    run_properties = element(run, "rPr")
    element(run_properties, "rFonts", ascii="Calibri", hAnsi="Calibri")
    if bold:
        element(run_properties, "b")
    element(run_properties, "sz", val=size)
    for index, line in enumerate(text.split("\n")):
        if index:
            element(run, "br")
        element(run, "t").text = line


def table(parent: ET.Element, rows: list[list[str]], widths: list[int], *, header: bool = False) -> None:
    node = element(parent, "tbl")
    properties = element(node, "tblPr")
    element(properties, "tblW", w=str(sum(widths)), type="dxa")
    borders = element(properties, "tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element(borders, side, val="single", sz="4", color="B4B4B4")
    element(properties, "tblLayout", type="fixed")
    grid = element(node, "tblGrid")
    for width in widths:
        element(grid, "gridCol", w=str(width))
    for index, values in enumerate(rows):
        row = element(node, "tr")
        properties = element(row, "trPr")
        element(properties, "cantSplit")
        if index == 0 and header:
            element(properties, "tblHeader")
        for column, value in enumerate(values):
            span = len(widths) - column if column == len(values) - 1 else 1
            width = sum(widths[column:column + span])
            cell = element(row, "tc")
            properties = element(cell, "tcPr")
            element(properties, "tcW", w=str(width), type="dxa")
            if span > 1:
                element(properties, "gridSpan", val=str(span))
            if index == 0 and header:
                element(properties, "shd", fill="E8EDF2")
            paragraph(cell, value, bold=index == 0 and header, size="17")


def template_document(*, request_id: bool) -> bytes:
    document = ET.Element(f"{{{W}}}document")
    body = element(document, "body")
    paragraph(body, "Alex Morgan, CI/CT", bold=True, size="28")
    paragraph(body, "123 Example Avenue\nSampletown, MA 00000\n202-555-0142\nalex.morgan@example.com")
    if request_id:
        paragraph(body, "Vendor Code: SAMPLE-000001")
    paragraph(body, "INVOICE", bold=True, size="24")
    table(body, [
        ["Invoice number", "{{InvoiceNumber}}", "Invoice date", "{{InvoiceDate}}"],
        ["To", "{{CustomerName}}\n{{CustomerAddress}}", "Billing period", "{{PeriodStart}} - {{PeriodEnd}}"],
        ["Invoice description", "{{InvoiceDescription}}"],
    ], [1300, 3900, 1300, 3900])
    paragraph(body, "")
    headings = ["Date", "Assignment / location", "Hours", "Rate", "Reimbursements", "Amount"]
    row = [
        "{{CalendarEventDate}}", "{{Description}}\n{{Location}}",
        "Total: {{BillableHours}}\nOnsite: {{OnSiteHours}}", "{{BillingRate}}",
        "Miles: {{Mileage}}\nMileage: {{MileageAmount}}\nTravel: {{TravelAmount}}", "{{LineTotal}}",
    ]
    widths = [1150, 3350, 1100, 1450, 1900, 1450]
    if request_id:
        headings.insert(0, "Request ID")
        row.insert(0, "{{RequestId}}")
        widths = [1000, 1150, 2650, 1000, 1400, 1750, 1450]
    table(body, [headings, row], widths, header=True)
    paragraph(body, "")
    table(body, [
        ["Total {{RateType}} hours: {{RateHours}} @ {{HourlyRate}}/hour", "{{RateTotal}}"],
        ["Mileage reimbursement", "{{MileageTotal}}"],
        ["Travel reimbursement", "{{TravelTotal}}"],
        ["TOTAL DUE", "{{InvoiceTotal}}"],
    ], [7600, 2800])
    paragraph(body, "Thank you.")
    section = element(body, "sectPr")
    element(section, "pgSz", w="12240", h="15840")
    element(section, "pgMar", top="720", right="720", bottom="720", left="720", header="360", footer="360")
    return ET.tostring(document, encoding="utf-8", xml_declaration=True)


def build_templates(root: Path) -> list[Path]:
    """Build only synthetic new templates, without opening any source invoice."""
    directory = root / "Templates"
    directory.mkdir(exist_ok=True)
    paths = []
    for name in TEMPLATE_NAMES:
        path = directory / f"{name}TemplateNew.docx"
        with ZipFile(path, "w") as package:
            parts = {
                "[Content_Types].xml": CONTENT_TYPES.encode("utf-8"),
                "_rels/.rels": RELATIONSHIPS.encode("utf-8"),
                "word/document.xml": template_document(request_id=name == "MCDHH"),
            }
            for part_name, content in parts.items():
                entry = ZipInfo(part_name, (2000, 1, 1, 0, 0, 0))
                entry.create_system = 0
                entry.external_attr = 0o600 << 16
                package.writestr(entry, content)
        paths.append(path)
    return paths


if __name__ == "__main__":
    for path in build_templates(Path(__file__).resolve().parent.parent):
        print(path.name)
