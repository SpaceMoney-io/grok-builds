"""Page extraction: PDF vector text, tables, schematic blocks, highlights, and safety lines."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pdfplumber
import pypdfium2 as pdfium
from PIL import Image, ImageDraw

from enterprise_librarian.index import QREF_TOKEN, REF_TOKEN

SAFETY_SPLIT = re.compile(r"(?<=[.!])\s+")
SHEET_RE = re.compile(r"Sheet\s+(\d+)\s+of\s+(\d+)", re.I)
BLOCK_LABEL = re.compile(r"^[A-Z]{2,6}$")
BLOCK_STOP = {"DANGER", "WARNING", "VOLTAGE", "CIRCUIT", "SHEET", "HIGH", "REV", "PAGE", "CODE", "NET", "FICTIONAL", "SAMPLE"}
PN_TOKEN = re.compile(r"^PN-[A-Z0-9-]+$", re.I)
VOLT_TOKEN = re.compile(r"^[+-]?\d+(?:\.\d+)?V$")


@dataclass
class Word:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float


@dataclass
class Rect:
    x0: float
    top: float
    x1: float
    bottom: float


@dataclass
class Component:
    refdes: str
    part_number: str
    value: str
    description: str
    block_name: str
    confidence: float
    needs_review: bool
    bbox: list[float]
    source: str = "vector"


@dataclass
class Block:
    name: str
    description: str
    confidence: float
    needs_review: bool
    bbox: list[float]
    source: str = "vector"


@dataclass
class Net:
    name: str
    block_name: str
    confidence: float
    needs_review: bool
    bbox: list[float]


@dataclass
class Schematic:
    blocks: list[Block] = field(default_factory=list)
    components: list[Component] = field(default_factory=list)
    nets: list[Net] = field(default_factory=list)


def render_pdf_page(path: str, index: int, scale: float) -> Image.Image:
    pdf = pdfium.PdfDocument(path)
    try:
        page = pdf[index]
        bitmap = page.render(scale=scale)
        image = bitmap.to_pil().convert("RGB")
        page.close()
        return image
    finally:
        pdf.close()


def open_pdf_pages(path: str) -> list[dict]:
    pages: list[dict] = []
    with pdfplumber.open(path) as pdf:
        for index, page in enumerate(pdf.pages):
            words = [
                Word(w["text"], float(w["x0"]), float(w["top"]), float(w["x1"]), float(w["bottom"]))
                for w in (page.extract_words() or [])
            ]
            rects = []
            for rect in page.rects or []:
                width = float(rect["x1"]) - float(rect["x0"])
                height = float(rect["bottom"]) - float(rect["top"])
                if width < 40 or height < 30:
                    continue
                rects.append(Rect(float(rect["x0"]), float(rect["top"]), float(rect["x1"]), float(rect["bottom"])))
            try:
                tables = page.extract_tables() or []
            except Exception:
                tables = []
            text = page.extract_text() or ""
            pages.append(
                {
                    "index": index,
                    "width": float(page.width),
                    "height": float(page.height),
                    "text": text,
                    "words": words,
                    "rects": rects,
                    "tables": tables,
                }
            )
    return pages


def scale_box(x0: float, top: float, x1: float, bottom: float, sx: float, sy: float) -> list[float]:
    return [round(x0 * sx, 2), round(top * sy, 2), round(x1 * sx, 2), round(bottom * sy, 2)]


def _lines(words: list[Word], tol: float = 2.5) -> list[list[Word]]:
    ordered = sorted(words, key=lambda w: (w.top, w.x0))
    lines: list[list[Word]] = []
    for word in ordered:
        if lines and abs(word.top - lines[-1][0].top) <= tol:
            lines[-1].append(word)
        else:
            lines.append([word])
    for line in lines:
        line.sort(key=lambda w: w.x0)
    return lines


def _union(words: list[Word], sx: float, sy: float) -> list[float]:
    return scale_box(
        min(w.x0 for w in words),
        min(w.top for w in words),
        max(w.x1 for w in words),
        max(w.bottom for w in words),
        sx,
        sy,
    )


def _inside(rect: Rect, word: Word) -> bool:
    cx = (word.x0 + word.x1) / 2
    cy = (word.top + word.bottom) / 2
    return rect.x0 <= cx <= rect.x1 and rect.top <= cy <= rect.bottom


def _parse_component_line(line: list[Word], block: str, sx: float, sy: float, threshold: float) -> Component | None:
    texts = [w.text for w in line]
    ref = texts[0]
    questionable = bool(QREF_TOKEN.match(ref))
    if not questionable and not REF_TOKEN.match(ref):
        return None
    part = ""
    value = ""
    desc: list[str] = []
    for token in texts[1:]:
        if PN_TOKEN.match(token):
            part = token.upper()
            continue
        if not value and (re.search(r"\d", token) or "-" in token or (token.isupper() and token not in BLOCK_STOP)):
            value = token
            continue
        desc.append(token)
    confidence = 0.45 if questionable else 0.9
    return Component(
        refdes=ref,
        part_number=part,
        value=value,
        description=" ".join(desc).strip(),
        block_name=block,
        confidence=confidence,
        needs_review=confidence < threshold,
        bbox=_union(line, sx, sy),
        source="vector",
    )


def extract_schematic(page: dict, image_size: tuple[int, int], threshold: float) -> Schematic:
    sx = image_size[0] / page["width"] if page["width"] else 1.0
    sy = image_size[1] / page["height"] if page["height"] else 1.0
    words: list[Word] = page["words"]
    rects: list[Rect] = page["rects"]
    schematic = Schematic()
    used_lines: set[int] = set()
    for rect in rects:
        inside = [w for w in words if _inside(rect, w)]
        if len(inside) < 2:
            continue
        lines = _lines(inside)
        label = ""
        description = ""
        label_index = -1
        for i, line in enumerate(lines):
            if len(line) == 1 and BLOCK_LABEL.match(line[0].text) and line[0].text not in BLOCK_STOP:
                label = line[0].text
                label_index = i
                break
        if not label:
            continue
        if label_index + 1 < len(lines):
            nxt = lines[label_index + 1]
            if nxt and not REF_TOKEN.match(nxt[0].text) and not QREF_TOKEN.match(nxt[0].text) and nxt[0].text != "NET":
                description = " ".join(w.text for w in nxt)
        block_box = scale_box(rect.x0, rect.top, rect.x1, rect.bottom, sx, sy)
        components: list[Component] = []
        nets: list[Net] = []
        for line in lines:
            texts = [w.text for w in line]
            if texts[0] == "NET":
                for token in texts[1:]:
                    nets.append(
                        Net(token, label, 0.86, False, _union(line, sx, sy))
                    )
                continue
            for token in texts:
                if VOLT_TOKEN.match(token) and texts[0] != "NET":
                    nets.append(Net(token, label, 0.8, False, _union(line, sx, sy)))
            comp = _parse_component_line(line, label, sx, sy, threshold)
            if comp:
                components.append(comp)
        if not components:
            continue
        schematic.blocks.append(
            Block(label, description, 0.9, False, block_box, "vector")
        )
        schematic.components.extend(components)
        schematic.nets.extend(nets)
    return schematic


def sheet_label(text: str) -> str:
    match = SHEET_RE.search(text or "")
    if not match:
        return ""
    return f"Sheet {match.group(1)} of {match.group(2)}"


def safety_notices(text: str) -> list[tuple[str, str]]:
    notices: list[tuple[str, str]] = []
    if not text:
        return notices
    pieces = re.split(r"(?<=[.!])\s+|\n+", text.strip())
    for sentence in pieces:
        cleaned = " ".join(sentence.split())
        if not cleaned:
            continue
        lower = cleaned.lower()
        categories = []
        if "high voltage" in lower or "high-voltage" in lower:
            categories.append("high_voltage")
        if "x-ray" in lower or "radiation" in lower:
            categories.append("radiation")
        if "lockout/tagout" in lower or re.search(r"\bloto\b", lower):
            categories.append("loto")
        for category in categories:
            notices.append((category, cleaned))
    return notices


def header_key(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").replace("\n", " ").strip().lower())


def parse_error_table(rows: list[list[str | None]]) -> list[dict]:
    if not rows:
        return []
    headers = [header_key(cell) for cell in rows[0]]
    wanted = {"code": None, "meaning": None, "likely cause": None, "fix steps": None}
    aliases = {
        "code": "code",
        "error": "code",
        "error code": "code",
        "meaning": "meaning",
        "description": "meaning",
        "likely cause": "likely cause",
        "cause": "likely cause",
        "fix steps": "fix steps",
        "fix": "fix steps",
        "corrective action": "fix steps",
    }
    for index, header in enumerate(headers):
        mapped = aliases.get(header)
        if mapped:
            wanted[mapped] = index
    if wanted["code"] is None or wanted["meaning"] is None:
        return []
    parsed = []
    for row in rows[1:]:
        def cell(idx: int | None) -> str:
            if idx is None or idx >= len(row) or row[idx] is None:
                return ""
            return " ".join(str(row[idx]).replace("\n", " ").split())

        code = cell(wanted["code"]).upper()
        if not re.fullmatch(r"E-\d{2,4}", code):
            continue
        parsed.append(
            {
                "code": code,
                "meaning": cell(wanted["meaning"]),
                "likely_cause": cell(wanted["likely cause"]),
                "fix_steps": cell(wanted["fix steps"]),
            }
        )
    return parsed


def parse_sensor_table(rows: list[list[str | None]]) -> list[dict]:
    if not rows:
        return []
    headers = [header_key(cell) for cell in rows[0]]
    try:
        token_i = headers.index("log token")
        comp_i = headers.index("component")
        loc_i = headers.index("location")
    except ValueError:
        return []
    parsed = []
    for row in rows[1:]:
        if token_i >= len(row):
            continue
        token = " ".join(str(row[token_i] or "").replace("\n", " ").split())
        component = " ".join(str(row[comp_i] or "").replace("\n", " ").split()) if comp_i < len(row) else ""
        location = " ".join(str(row[loc_i] or "").replace("\n", " ").split()) if loc_i < len(row) else ""
        if token and component:
            parsed.append({"log_token": token, "component": component, "location": location})
    return parsed


def location_labels(words: list[Word], sx: float, sy: float) -> list[dict]:
    found = []
    for word in words:
        if re.fullmatch(r"(?:DIMM_[A-Z]\d|PSU\d|FAN\d|CPU\d|NIC\d|DRIVE\d)", word.text):
            found.append({"name": word.text, "bbox": scale_box(word.x0, word.top, word.x1, word.bottom, sx, sy)})
    return found


def merge_schematic(vector: Schematic, vision: dict, threshold: float) -> Schematic:
    """Keep vector geometry. Vision adjusts confidence and may add unverified items."""
    merged = Schematic(
        blocks=list(vector.blocks),
        components=list(vector.components),
        nets=list(vector.nets),
    )
    by_ref = {_norm_ref(item.refdes): item for item in merged.components}
    for raw in vision.get("components") or []:
        ref = str(raw.get("refdes") or "").strip()
        if not ref:
            continue
        try:
            confidence = float(raw.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        key = _norm_ref(ref)
        if key in by_ref:
            item = by_ref[key]
            if "?" in item.refdes and "?" not in ref and confidence >= 0.85:
                item.refdes = ref
                item.confidence = confidence
            else:
                item.confidence = round(min(item.confidence, confidence), 3)
            item.needs_review = item.confidence < threshold or "?" in item.refdes
            item.source = "merged"
            if raw.get("part_number") and not item.part_number:
                item.part_number = str(raw["part_number"])
            if raw.get("value") and not item.value:
                item.value = str(raw["value"])
        else:
            merged.components.append(
                Component(
                    refdes=ref,
                    part_number=str(raw.get("part_number") or ""),
                    value=str(raw.get("value") or ""),
                    description=str(raw.get("description") or ""),
                    block_name=str(raw.get("block") or ""),
                    confidence=confidence,
                    needs_review=True,
                    bbox=[0, 0, 0, 0],
                    source="vision",
                )
            )
    known_blocks = {b.name for b in merged.blocks}
    for raw in vision.get("blocks") or []:
        name = str(raw.get("name") or "").strip()
        if name and name not in known_blocks:
            try:
                confidence = float(raw.get("confidence") or 0.0)
            except (TypeError, ValueError):
                confidence = 0.0
            merged.blocks.append(
                Block(name, str(raw.get("description") or ""), confidence, True, [0, 0, 0, 0], "vision")
            )
    known_nets = {n.name for n in merged.nets}
    for raw in vision.get("nets") or []:
        name = str(raw.get("name") or "").strip()
        if name and name not in known_nets:
            try:
                confidence = float(raw.get("confidence") or 0.0)
            except (TypeError, ValueError):
                confidence = 0.0
            block = merged.components[0].block_name if merged.components else ""
            merged.nets.append(Net(name, block, confidence, confidence < threshold, [0, 0, 0, 0]))
    return merged


def _norm_ref(refdes: str) -> str:
    return refdes.upper().replace("?", "")


def schematic_prompt(filename: str, page_number: int, page_text: str, schematic: Schematic) -> str:
    hints = {
        "blocks": [{"name": b.name, "description": b.description} for b in schematic.blocks],
        "components": [
            {
                "refdes": c.refdes,
                "part_number": c.part_number,
                "value": c.value,
                "description": c.description,
                "block": c.block_name,
            }
            for c in schematic.components
        ],
        "nets": [{"name": n.name} for n in schematic.nets],
        "connectors": [
            {"refdes": c.refdes, "description": c.description}
            for c in schematic.components
            if c.refdes.startswith("J")
        ],
    }
    import json

    return (
        f"File: {filename}\nPage: {page_number}\n"
        "Read the schematic image. Use the vector-text hints as a checklist, "
        "correct uncertain reference designators, and add printed blocks, nets, or parts the text layer missed. "
        "Confidence is 0 to 1. Do not invent parts that are not printed.\n"
        f"VECTOR_HINTS\n{json.dumps(hints)}\nEND_HINTS\n"
        f"PAGE_TEXT\n{page_text[:4000]}\nEND_TEXT\n"
    )


SCHEMATIC_INSTRUCTIONS = (
    "You extract printed schematic structure for a field-service library. "
    "Return only what is visible on the page or supported by the vector-text hints. "
    "Reference designators, values, part numbers, block names, nets, and connectors. "
    "Set a low confidence when a designator is ambiguous."
)

OCR_INSTRUCTIONS = (
    "Transcribe this scanned manual page. Preserve error codes, part numbers, and safety warnings. "
    "If the page is blank, return an empty string and a low confidence."
)


def highlight_image(image: Image.Image, boxes: list[list[float]], block_boxes: list[list[float]] | None = None) -> Image.Image:
    canvas = image.convert("RGB").copy()
    draw = ImageDraw.Draw(canvas)
    for box in block_boxes or []:
        _stroke(draw, box, (230, 150, 0), 5, canvas.size)
    for box in boxes:
        _stroke(draw, box, (220, 30, 30), 3, canvas.size)
    return canvas


def _stroke(draw: ImageDraw.ImageDraw, box: list[float], color: tuple[int, int, int], width: int, size: tuple[int, int]) -> None:
    if len(box) != 4:
        return
    x0, y0, x1, y1 = box
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    if (x1 - x0) < 2 and (y1 - y0) < 2:
        return
    x0 = max(0, min(size[0] - 1, x0))
    x1 = max(0, min(size[0] - 1, x1))
    y0 = max(0, min(size[1] - 1, y0))
    y1 = max(0, min(size[1] - 1, y1))
    draw.rectangle([x0, y0, x1, y1], outline=color, width=width)


def crop_excerpt(image: Image.Image, boxes: list[list[float]], pad: int = 28) -> Image.Image:
    width, height = image.size
    valid = [b for b in boxes if len(b) == 4 and (b[2] - b[0]) > 2 and (b[3] - b[1]) > 2]
    if not valid:
        return image.crop((int(width * 0.2), int(height * 0.2), int(width * 0.8), int(height * 0.8)))
    x0 = max(0, int(min(b[0] for b in valid) - pad))
    y0 = max(0, int(min(b[1] for b in valid) - pad))
    x1 = min(width, int(max(b[2] for b in valid) + pad))
    y1 = min(height, int(max(b[3] for b in valid) + pad))
    if x1 - x0 < 32:
        x1 = min(width, x0 + 32)
    if y1 - y0 < 32:
        y1 = min(height, y0 + 32)
    return image.crop((x0, y0, x1, y1))


def png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def fit_image_bytes(image: Image.Image, max_bytes: int) -> tuple[bytes, str]:
    """Shrink a page excerpt until it fits the bridge blob cap."""
    current = image.convert("RGB")
    data = png_bytes(current)
    if len(data) <= max_bytes:
        return data, "image/png"
    for _ in range(8):
        current = current.resize((max(32, int(current.width * 0.75)), max(32, int(current.height * 0.75))))
        buffer = io.BytesIO()
        current.save(buffer, format="JPEG", quality=70)
        data = buffer.getvalue()
        if len(data) <= max_bytes:
            return data, "image/jpeg"
    return data, "image/jpeg"
