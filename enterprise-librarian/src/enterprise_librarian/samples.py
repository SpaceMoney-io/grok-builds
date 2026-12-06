"""Synthetic sample documents. Nothing here is a real company's manual.

PDFs are drawn with reportlab (vector text, tables, and schematic rectangles) so
ingestion can be tested offline. A final page is a raster placard with no text layer.
"""

from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.pdfgen import canvas

SEL_DIMM = """\
   1 | 12/06/2026 | 02:14:11 | Memory #0xa1 | Uncorrectable ECC | Asserted
   2 | 12/06/2026 | 02:14:12 | Memory #0xa1 | Memory Device Disabled | Asserted
"""

SEL_PSU = """\
   3 | 12/06/2026 | 04:02:44 | Power Supply #0x02 | Failure detected | Asserted
"""

BMC_PSU = """\
PSU2_STATUS | failure | discrete | nr
PSU1_STATUS | ok | discrete | ok
FAN3 | 4200 | RPM | ok
"""

SYSLOG_DIMM = """\
Dec  6 02:14:11 rs1u kernel: EDAC MC0: 1 UE memory read error on CPU_SrcID#0_MC#0_Chan#0_DIMM#0
Dec  6 02:14:12 rs1u kernel: EDAC MC0: DIMM#0 disabled after uncorrectable ECC
"""

REDFISH_DIMM = """\
{
  "@odata.type": "#LogEntryCollection.LogEntryCollection",
  "Members": [
    {
      "@odata.type": "#LogEntry.v1_4_0.LogEntry",
      "Severity": "Critical",
      "MessageId": "Memory.1.0.UncorrectableECC",
      "Message": "Uncorrectable ECC on Memory #0xa1",
      "EntryType": "SEL"
    }
  ]
}
"""

SMART_DRIVE = """\
=== START OF INFORMATION SECTION ===
Device Model:     ACME RS-SSD-1T
Serial Number:    SYNTH0001
=== START OF READ SMART DATA SECTION ===
ID# ATTRIBUTE_NAME          FLAG     VALUE WORST THRESH TYPE      UPDATED  WHEN_FAILED RAW_VALUE
  5 Reallocated_Sector_Ct   0x0033   090   090   036    Pre-fail  Always       -       40
197 Current_Pending_Sector  0x0012   100   100   000    Old_age   Always       -       8
"""


def _font(size: int) -> ImageFont.ImageFont:
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _styles():
    base = getSampleStyleSheet()
    body = ParagraphStyle(
        "Body",
        parent=base["Normal"],
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        spaceAfter=8,
    )
    title = ParagraphStyle(
        "Title2",
        parent=base["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=16,
        leading=20,
        spaceAfter=10,
    )
    return title, body


def _table(data: list[list[str]], widths: list[int]) -> Table:
    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.6, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.Color(0.9, 0.9, 0.9)),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return table


def _write_story(path: Path, story: list) -> None:
    doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=36, rightMargin=36, topMargin=40, bottomMargin=36)
    doc.build(story)


def _manual_text(path: Path) -> None:
    title, body = _styles()
    story = [
        Paragraph("FICTIONAL SAMPLE", title),
        Paragraph("Acme XR-4100 Field Service Manual", title),
        Paragraph("Revision C", body),
        Paragraph(
            "Synthetic document generated for the enterprise librarian demo. "
            "This is not a real product and it is not any real company's manual. "
            "A company must authorize uploading its own documents into a librarian space.",
            body,
        ),
        Paragraph(
            "The Acme XR-4100 is a fictional cabinet X-ray inspection system. "
            "Service procedures in this manual refer to the interlock, the filament supply, and the GHB bias block.",
            body,
        ),
        PageBreak(),
        Paragraph("Safety", title),
        Paragraph(
            "DANGER: HIGH VOLTAGE is present at the tank and the GHB bias supply after power is removed until the bleed resistors discharge.",
            body,
        ),
        Paragraph(
            "WARNING: X-RAY RADIATION is produced whenever the beam is enabled. Use the interlocks and do not defeat them.",
            body,
        ),
        Paragraph(
            "LOCKOUT/TAGOUT is required before any cover is removed or any connector is reseated.",
            body,
        ),
        PageBreak(),
        Paragraph("Error codes", title),
        _table(
            [
                ["Code", "Meaning", "Likely cause", "Fix steps"],
                ["E-217", "Beam interlock open", "DS1 open or PN-HV-44 unseated", "LOTO, check DS1, reseat cable, reset"],
                ["E-104", "Filament current low", "Filament aging or driver U12", "Check current; replace PN-XRT-9"],
                ["E-330", "Cooling flow fault", "Pump M1 or flow switch FS2", "Check coolant; inspect M1 and FS2"],
            ],
            [52, 120, 180, 180],
        ),
        PageBreak(),
        Paragraph("Procedure for E-217 Beam interlock open", title),
        Paragraph(
            "This procedure exposes the technician to high voltage and X-ray radiation. "
            "Complete lockout/tagout before removing covers.",
            body,
        ),
        Paragraph("1. Apply lockout/tagout to the XR-4100 main disconnect.", body),
        Paragraph("2. Verify door switch DS1 is seated and the actuator meets the switch.", body),
        Paragraph("3. Reseat high-voltage cable PN-HV-44 at the tank.", body),
        Paragraph("4. Reset the beam interlock and confirm E-217 clears.", body),
        Paragraph(
            "E-104: measure filament current at U12 and replace tube PN-XRT-9 if it is below the fictional spec.",
            body,
        ),
        Paragraph("E-330: inspect pump M1 and flow switch FS2, then refill coolant.", body),
    ]
    _write_story(path, story)


def _draw_block(c: canvas.Canvas, x: float, y: float, w: float, h: float, label: str, subtitle: str, lines: list[str], banner: str = "") -> None:
    c.setStrokeColor(colors.black)
    c.setFillColor(colors.black)
    c.setLineWidth(1.5)
    c.rect(x, y, w, h, stroke=1, fill=0)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(x + 12, y + h - 28, label)
    c.setFont("Helvetica-Oblique", 9)
    c.drawString(x + 12, y + h - 46, subtitle)
    c.setFont("Helvetica", 9)
    cursor = y + h - 70
    for line in lines:
        c.drawString(x + 16, cursor, line)
        cursor -= 18
    if banner:
        c.setFillColor(colors.Color(0.55, 0.1, 0.1))
        c.setFont("Helvetica-Bold", 8)
        c.drawString(x + 12, y + 12, banner)
        c.setFillColor(colors.black)


def _manual_sheets(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=letter)
    c.setTitle("Acme XR-4100 schematics (fictional)")
    width, height = letter

    def header(sheet: str, name: str) -> None:
        c.setFillColor(colors.black)
        c.setFont("Helvetica-Bold", 11)
        c.drawString(48, height - 48, f"{sheet}   Acme XR-4100   Rev C   {name}")

    header("Sheet 1 of 3", "ILK door interlock")
    _draw_block(
        c,
        48,
        360,
        500,
        280,
        "ILK",
        "Door interlock",
        [
            "DS1  PN-SW-DS1  Door interlock switch",
            "K1  PN-RELAY-K1  Interlock relay",
            "NET ILK_LOOP",
        ],
    )
    c.showPage()

    header("Sheet 2 of 3", "GHB grid heater bias")
    _draw_block(
        c,
        48,
        250,
        520,
        430,
        "GHB",
        "Grid Heater Bias",
        [
            "R101  10k  PN-RES-10K  Grid bleed resistor",
            "R102  2.2k  PN-RES-2K2  Sense resistor",
            "R?103  4.7k  PN-RES-4K7  Unclear resistor",
            "C201  100nF  PN-CAP-100N  Bias filter",
            "C202  10uF  PN-CAP-10U  Bulk capacitor",
            "U301  XR-BIAS  PN-AMP-17  Bias amplifier",
            "Q401  IRF540  PN-FET-540  Pass transistor",
            "D601  BAV99  PN-DIO-BAV99  Clamp diode",
            "J501  PN-CONN-6  Bias output connector",
            "NET BIAS_OUT",
            "+120V",
        ],
        banner="HIGH VOLTAGE CIRCUIT",
    )
    c.showPage()

    header("Sheet 3 of 3", "FIL filament drive")
    _draw_block(
        c,
        48,
        380,
        500,
        260,
        "FIL",
        "Filament drive",
        [
            "R11  1ohm  PN-RES-1R0  Filament shunt",
            "U12  FIL-DRV  PN-FIL-12  Filament driver",
            "NET FIL_RTN",
        ],
    )
    c.showPage()

    # Raster placard: no PDF text operators, so ingestion must treat it as a scan.
    placard = Image.new("RGB", (1700, 2200), "white")
    draw = ImageDraw.Draw(placard)
    font = _font(48)
    draw.rectangle((40, 40, 1660, 2160), outline="black", width=8)
    draw.multiline_text(
        (120, 180),
        "ACME XR-4100\nSCANNED PLACARD\nDANGER: HIGH VOLTAGE\nX-RAY RADIATION\nLOCKOUT/TAGOUT REQUIRED\nFICTIONAL SAMPLE",
        fill="black",
        font=font,
        spacing=16,
    )
    png = path.with_suffix(".placard.png")
    placard.save(png)
    c.drawImage(str(png), 0, 0, width=width, height=height, preserveAspectRatio=True, anchor="c")
    c.save()
    png.unlink(missing_ok=True)


def _merge(parts: list[Path], dest: Path) -> None:
    output = pdfium.PdfDocument.new()
    handles = []
    try:
        for part in parts:
            source = pdfium.PdfDocument(str(part))
            handles.append(source)
            output.import_pages(source)
        output.save(str(dest))
    finally:
        for handle in handles:
            handle.close()
        output.close()


def write_manual(dest: Path) -> None:
    text = dest.with_suffix(".text.pdf")
    sheets = dest.with_suffix(".sheets.pdf")
    _manual_text(text)
    _manual_sheets(sheets)
    _merge([text, sheets], dest)
    text.unlink(missing_ok=True)
    sheets.unlink(missing_ok=True)


def _server_text_front(path: Path) -> None:
    title, body = _styles()
    story = [
        Paragraph("FICTIONAL SAMPLE", title),
        Paragraph("Acme RackServer RS-1U Service Guide", title),
        Paragraph("Revision B", body),
        Paragraph(
            "Synthetic 1U server guide for the librarian demo. Not a real server and not a real company's manual.",
            body,
        ),
        PageBreak(),
        Paragraph("Sensor and log map", title),
        Paragraph(
            "Use this table to connect a log token from IPMI, Redfish, syslog, SMART, or the BMC to a component on the chassis drawing.",
            body,
        ),
        _table(
            [
                ["Log token", "Component", "Location"],
                ["Memory #0xa1", "DIMM_A1", "Channel A slot 1"],
                ["DIMM#0", "DIMM_A1", "Channel A slot 1"],
                ["Power Supply #0x02", "PSU2", "Rear right bay"],
                ["PSU2_STATUS", "PSU2", "Rear right bay"],
                ["FAN3", "FAN3", "Front fan row bay 3"],
                ["CPU0", "CPU0", "Center socket"],
                ["NIC1", "NIC1", "Rear mezzanine"],
                ["Reallocated_Sector_Ct", "DRIVE0", "Front drive bay 0"],
            ],
            [170, 110, 220],
        ),
    ]
    _write_story(path, story)


def _server_chassis(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=letter)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(48, 740, "Chassis top view, front to the left. Acme RackServer RS-1U Rev B")
    c.setFont("Helvetica", 9)
    c.drawString(48, 722, "Silk labels match the sensor map. This drawing is fictional.")
    labels = [
        ("DIMM_A1", 70, 560),
        ("DIMM_A2", 190, 560),
        ("CPU0", 130, 500),
        ("DRIVE0", 70, 420),
        ("PSU1", 400, 420),
        ("PSU2", 490, 420),
        ("FAN3", 300, 560),
        ("NIC1", 430, 520),
    ]
    for name, x, y in labels:
        c.setStrokeColor(colors.black)
        c.rect(x - 6, y - 6, 78, 22, stroke=1, fill=0)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(x, y, name)
    c.save()


def _server_notes(path: Path) -> None:
    title, body = _styles()
    story = [
        Paragraph("DIMM replacement", title),
        Paragraph(
            "DIMM_A1 sits in channel A slot 1, nearest CPU0. Power the server off. "
            "Replace the module with the same fictional DDR type. The silk label reads DIMM_A1.",
            body,
        ),
        PageBreak(),
        Paragraph("PSU replacement", title),
        Paragraph(
            "LOCKOUT/TAGOUT the rack feed before replacing PSU2. "
            "Release the rear right bay latch. The bay is marked PSU2. Install a matching fictional supply.",
            body,
        ),
    ]
    _write_story(path, story)


def write_server_guide(dest: Path) -> None:
    front = dest.with_suffix(".front.pdf")
    chassis = dest.with_suffix(".chassis.pdf")
    notes = dest.with_suffix(".notes.pdf")
    _server_text_front(front)
    _server_chassis(chassis)
    _server_notes(notes)
    _merge([front, chassis, notes], dest)
    for part in (front, chassis, notes):
        part.unlink(missing_ok=True)


def write_literature(dest: Path) -> None:
    from docx import Document

    document = Document()
    document.add_heading("Acme XR-4100 Product Literature", 0)
    document.add_paragraph("Revision A")
    document.add_paragraph(
        "FICTIONAL SAMPLE. Synthetic product literature for the enterprise librarian demo. "
        "This is not a real product brochure."
    )
    document.add_paragraph("The fictional Acme XR-4100 inspects printed circuit boards for voids.")
    document.add_paragraph(
        "A company must authorize uploading its own documents. This file contains no proprietary manual."
    )
    document.save(str(dest))


def write_nameplate(dest: Path) -> None:
    image = Image.new("RGB", (1000, 360), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((16, 16, 984, 344), outline="black", width=4)
    draw.multiline_text(
        (40, 40),
        "ACME XR-4100\nFICTIONAL NAMEPLATE\nSN SYNTH-0001\nNot a real product",
        fill="black",
        font=_font(36),
        spacing=8,
    )
    image.save(dest)


def write_samples(dest: Path) -> dict[str, Path]:
    dest.mkdir(parents=True, exist_ok=True)
    paths = {
        "manual": dest / "acme-xr4100-service-manual.pdf",
        "server": dest / "acme-rs1u-service-guide.pdf",
        "literature": dest / "acme-xr4100-literature.docx",
        "nameplate": dest / "acme-xr4100-nameplate.png",
        "sel_dimm": dest / "sel-dimm.txt",
        "sel_psu": dest / "sel-psu.txt",
        "bmc_psu": dest / "bmc-psu.txt",
        "syslog_dimm": dest / "syslog-dimm.txt",
        "redfish_dimm": dest / "redfish-dimm.json",
        "smart_drive": dest / "smart-drive.txt",
    }
    write_manual(paths["manual"])
    write_server_guide(paths["server"])
    write_literature(paths["literature"])
    write_nameplate(paths["nameplate"])
    paths["sel_dimm"].write_text(SEL_DIMM, encoding="utf-8")
    paths["sel_psu"].write_text(SEL_PSU, encoding="utf-8")
    paths["bmc_psu"].write_text(BMC_PSU, encoding="utf-8")
    paths["syslog_dimm"].write_text(SYSLOG_DIMM, encoding="utf-8")
    paths["redfish_dimm"].write_text(REDFISH_DIMM, encoding="utf-8")
    paths["smart_drive"].write_text(SMART_DRIVE, encoding="utf-8")
    return paths
