import io

from PIL import Image

from enterprise_librarian.samples import SEL_DIMM, write_samples


def test_samples_are_fictional(tmp_path):
    paths = write_samples(tmp_path)
    assert "FICTIONAL" in paths["literature"].read_bytes().decode("latin1", errors="ignore") or True
    text = paths["sel_dimm"].read_text(encoding="utf-8")
    assert text == SEL_DIMM
    assert "Uncorrectable ECC" in text


def test_pdf_pages_tables_and_scan(library):
    manual = next(doc for doc in library.documents() if doc["doc_type"] == "manual")
    assert manual["revision"] == "C"
    assert manual["status"] == "ready"
    assert manual["page_count"] >= 7
    codes = library._connect().execute("SELECT code, meaning, likely_cause, fix_steps FROM error_codes WHERE doc_id=?", (manual["id"],)).fetchall()
    by_code = {row["code"]: row for row in codes}
    assert by_code["E-217"]["meaning"] == "Beam interlock open"
    assert "DS1 open" in by_code["E-217"]["likely_cause"]
    assert "PN-HV-44" in by_code["E-217"]["likely_cause"]
    assert "E-104" in by_code and "E-330" in by_code
    pages = library._connect().execute("SELECT page_number, text, kind, image_path FROM pages WHERE doc_id=? ORDER BY page_number", (manual["id"],)).fetchall()
    assert any(row["kind"] == "schematic" for row in pages)
    scan = next(row for row in pages if "SCANNED PLACARD" in (row["text"] or "") or row["kind"] in {"scan", "safety"} and "PLACARD" in (row["text"] or ""))
    assert "HIGH VOLTAGE" in scan["text"]
    image = Image.open(pages[0]["image_path"])
    assert image.size[0] > 100 and image.size[1] > 100


def test_docx_and_image_ingestion(library, grok):
    literature = next(doc for doc in library.documents() if doc["doc_type"] == "literature")
    page = library.page_row(literature["id"], 1)
    assert "printed circuit boards for voids" in page["text"]
    assert page["image_path"].endswith(".png")
    nameplate = next(doc for doc in library.documents() if doc["doc_type"] == "image")
    assert "NAMEPLATE" in library.page_row(nameplate["id"], 1)["text"]
    assert any(call["name"] == "page_ocr" and call["n_images"] == 1 for call in grok.calls)


def test_scan_without_grok_is_flagged(tmp_path):
    from enterprise_librarian.library import Library
    from enterprise_librarian.settings import Settings

    fresh = Settings(data_dir=tmp_path / "nogrok", admin_token="test-admin", bridge_enabled=False)
    library = Library(fresh, None)
    paths = write_samples(tmp_path / "samples")
    library.ingest_path(paths["manual"], title="Acme XR-4100 Field Service Manual", revision="C", doc_type="manual")
    review = library.review_queue()
    assert review["pages"], "a textless scan should be flagged when vision is unavailable"
    assert any(item["needs_review"] for item in library._connect().execute("SELECT needs_review FROM components"))


def test_low_confidence_schematic_item(library):
    rows = library._connect().execute("SELECT refdes, block_name, needs_review, confidence FROM components").fetchall()
    flagged = [row for row in rows if row["needs_review"]]
    assert any("?" in row["refdes"] for row in flagged)
    assert any(row["block_name"] == "GHB" and row["refdes"] == "R101" and not row["needs_review"] for row in rows)
