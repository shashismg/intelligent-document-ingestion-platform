"""Realistic synthetic documents for extraction tests and ``sample_documents/``.

Regenerate the samples with: uv run python -m tests.fixtures.documents ../sample_documents
"""

import io
import sys
from pathlib import Path

import docx
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Inches
from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

REGIONS = [
    ["Region", "Units", "Revenue"],
    ["North", "120", "48000"],
    ["South", "95", "38000"],
    ["West", "143", "57200"],
]
SCAN_LINES = [
    "DELIVERY NOTE",
    "",
    "Order number: 48213",
    "The shipment contains twelve desk lamps",
    "and four standing desks.",
    "",
    "Please inspect all items on arrival and",
    "report any damage within five days.",
]


def picture(color: str = "navy") -> io.BytesIO:
    buf = io.BytesIO()
    Image.new("RGB", (200, 120), color).save(buf, "PNG")
    buf.seek(0)
    return buf


def report_pdf() -> bytes:
    styles = getSampleStyleSheet()
    table = Table(REGIONS, colWidths=[150, 100, 100])
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.8, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ]
        )
    )
    body = styles["BodyText"]
    story = [
        Paragraph("Annual Sales Report", styles["Title"]),
        Paragraph(
            "This fictional report summarises sales performance for the past year. It covers "
            "regional results, the main drivers of growth and the outlook for next year.",
            body,
        ),
        Paragraph("1. Regional results", styles["Heading1"]),
        Paragraph(
            "Sales grew in every region. The western region performed best, helped by two new "
            "distribution partners that joined in the second quarter.",
            body,
        ),
        Spacer(1, 12),
        table,
        Spacer(1, 12),
        Paragraph("The table lists units sold and revenue for each region.", body),
        PageBreak(),
        Paragraph("2. Outlook", styles["Heading1"]),
        Paragraph(
            "Demand is expected to remain stable. The company plans to open a service centre in "
            "the southern region and to extend the warranty on all furniture products.",
            body,
        ),
    ]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=LETTER, title="Annual Sales Report").build(story)
    return buf.getvalue()


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size)


def scan_page(lines: list[str]) -> Image.Image:
    page = Image.new("RGB", (1275, 1650), "white")  # Letter at 150 dpi
    draw = ImageDraw.Draw(page)
    y = 150
    for line in lines:
        draw.text((140, y), line, fill="black", font=_font(44 if y == 150 else 34))
        y += 64
    return page


def scanned_pdf(pages: int = 1) -> bytes:
    """Image-only PDF: contains no text layer at all."""
    images = [scan_page(SCAN_LINES) for _ in range(pages)]
    buf = io.BytesIO()
    images[0].save(buf, "PDF", resolution=150, save_all=True, append_images=images[1:])
    return buf.getvalue()


def blank_pdf() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (1275, 1650), "white").save(buf, "PDF", resolution=150)
    return buf.getvalue()


def policy_docx() -> bytes:
    doc = docx.Document()
    doc.add_heading("Travel Policy", 0)
    doc.add_paragraph("This fictional policy explains how staff book and claim business travel.")
    doc.add_heading("Booking", 1)
    doc.add_paragraph("Book trains and flights at least fourteen days in advance.")
    doc.add_heading("Hotels", 2)
    doc.add_paragraph("Choose a hotel from the approved list where one is available.")
    doc.add_paragraph("Breakfast is included", style="List Bullet")
    doc.add_paragraph("Free cancellation", style="List Bullet")
    doc.add_heading("Expense limits", 1)
    table = doc.add_table(rows=0, cols=2)
    table.style = "Table Grid"
    for row in (["Category", "Daily limit"], ["Meals", "60"], ["Local transport", "40"]):
        cells = table.add_row().cells
        cells[0].text, cells[1].text = row
    doc.add_picture(picture(), width=Inches(1.5))
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def kickoff_pptx() -> bytes:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = "Project Kickoff"
    slide.placeholders[1].text = "Website relaunch (fictional)"
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Goals"
    frame = slide.placeholders[1].text_frame
    frame.text = "Reduce page load time"
    frame.add_paragraph().text = "Improve accessibility"
    slide.notes_slide.notes_text_frame.text = "Mention the accessibility audit results."
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Timeline"
    rows = [["Phase", "Finish"], ["Design", "March"], ["Build", "June"]]
    table = slide.shapes.add_table(3, 2, Inches(1), Inches(2), Inches(6), Inches(2)).table
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_picture(picture("darkgreen"), Inches(1), Inches(1))
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def budget_xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws["A1"] = "Budget 2026 (fictional)"  # title row above the table
    ws.append([])
    ws.append(["Department", "Planned", "Actual"])
    for row in (["Engineering", 120000, 118500], ["Support", 45000, 46250.5], ["Sales", 80000, 0]):
        ws.append(row)
    ws.append([])
    ws.append(["Reviewer", "Date"])  # second table on the same sheet
    ws.append(["Finance team", "2026-01-15"])
    chart = BarChart()
    chart.add_data(Reference(ws, min_col=2, min_row=3, max_row=6), titles_from_data=True)
    ws.add_chart(chart, "F3")
    people = wb.create_sheet("Headcount")
    people.append(["Team", "People"])
    for i in range(1, 41):
        people.append([f"Team {i}", i])
    wb.create_sheet("Empty")
    hidden = wb.create_sheet("Internal")
    hidden.append(["Key", "Value"])
    hidden.append(["margin", 12])
    hidden.sheet_state = "hidden"
    formulas = wb.create_sheet("Formulas")
    formulas.append(["A", "Sum"])
    formulas.append([1, "=A2*2"])  # never calculated: no cached value
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


SAMPLES = {
    "annual-report.pdf": report_pdf,
    "scanned-delivery-note.pdf": scanned_pdf,
    "travel-policy.docx": policy_docx,
    "project-kickoff.pptx": kickoff_pptx,
    "department-budget.xlsx": budget_xlsx,
}

if __name__ == "__main__":
    target = Path(sys.argv[1])
    for name, build in SAMPLES.items():
        (target / name).write_bytes(build())
        print(target / name)
