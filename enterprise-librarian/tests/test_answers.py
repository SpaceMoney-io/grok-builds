import base64
import io

from PIL import Image


def _red_pixels(image_b64: str) -> int:
    image = Image.open(io.BytesIO(base64.b64decode(image_b64)))
    return sum(1 for pixel in image.getdata() if pixel[0] > 200 and pixel[1] < 90 and pixel[2] < 90)


def test_ghb_components_citation_and_highlight(client, tech_headers, library):
    response = client.post("/api/ask", headers=tech_headers, json={"question": "what components are in the GHB circuit"})
    assert response.status_code == 200
    body = response.json()
    assert body["refused"] is False
    by_ref = {item["refdes"]: item for item in body["components"]}
    assert by_ref["R101"]["value"] == "10k"
    assert by_ref["R101"]["block_name"] == "GHB"
    assert by_ref["C201"]["value"] == "100nF"
    assert by_ref["U301"]["part_number"] == "PN-AMP-17"
    assert "R11" not in by_ref
    assert "DS1" not in by_ref
    assert any(item["needs_review"] for item in body["components"])
    assert "BIAS_OUT" in body["nets"]
    assert any(item["refdes"] == "J501" for item in body["connectors"])
    assert "Sheet 2" in body["answer"]
    citation = body["citations"][0]
    assert citation["revision"] == "C"
    assert "Acme XR-4100" in citation["title"]
    assert citation["page"] == by_ref["R101"]["page"]
    page = library.page_row(citation["document_id"], citation["page"])
    excerpt = citation["excerpt"].split("…")[0]
    assert excerpt in page["text"]
    assert body["images"]
    assert _red_pixels(body["images"][0]["png_base64"]) > 20
    warnings = " ".join(item["text"] for item in body["safety_warnings"]).upper()
    assert "HIGH VOLTAGE" in warnings
    assert "flux capacitor" not in body["answer"].lower()


def test_error_e217_steps_safety_and_no_invented_cause(client, tech_headers, grok):
    before = len(grok.calls)
    response = client.post("/api/ask", headers=tech_headers, json={"question": "error E-217 on the Acme system"})
    body = response.json()
    causes = [item["cause"] for item in body["causes"]]
    assert causes[0] == "DS1 open"
    assert "PN-HV-44" in causes[1]
    assert all("flux" not in cause.lower() for cause in causes)
    assert "flux" not in body["answer"].lower()
    assert any("lockout/tagout" in step.lower() or "DS1" in step for step in body["steps"])
    warnings = " ".join(item["text"] for item in body["safety_warnings"]).upper()
    assert "HIGH VOLTAGE" in warnings
    assert "X-RAY" in warnings
    assert "LOCKOUT/TAGOUT" in warnings
    assert any(item["revision"] == "C" and item["title"].startswith("Acme XR-4100") for item in body["citations"])
    assert all(item["document_id"] != "hallucinated-doc" for item in body["citations"])
    assert any(call["name"] == "librarian_answer" for call in grok.calls[before:])
    assert "flux capacitor" in (body.get("model_notes") or "").lower()
    assert any(item["refdes"] == "DS1" for item in body["components"])
    assert "PN-HV-44" in body["parts_not_on_schematic"]
    assert _red_pixels(body["images"][0]["png_base64"]) > 10


def test_literature_citation_is_from_the_page(client, tech_headers, library):
    response = client.post("/api/ask", headers=tech_headers, json={"question": "What does the Acme XR-4100 inspect?"})
    body = response.json()
    assert body["refused"] is False
    assert body["citations"]
    assert all(item["document_id"] != "hallucinated-doc" for item in body["citations"])
    for citation in body["citations"]:
        doc = library.document_row(citation["document_id"])
        page = library.page_row(citation["document_id"], citation["page"])
        assert citation["revision"] == doc["revision"]
        assert citation["title"] == doc["title"]
        assert citation["excerpt"].split("…")[0] in (page["text"] or "")
    joined = body["answer"] + " " + " ".join(item["excerpt"] for item in body["citations"])
    assert "printed circuit boards" in joined or "inspection" in joined.lower()


def test_not_in_the_docs(client, tech_headers, grok):
    before = [call["name"] for call in grok.calls]
    missing = client.post(
        "/api/ask",
        headers=tech_headers,
        json={"question": "What is the torque spec for the lunar antenna mast?"},
    )
    body = missing.json()
    assert body["refused"] is True
    assert "do not cover" in body["answer"]
    assert body["citations"] == []
    assert body["images"] == []
    assert "librarian_answer" not in [call["name"] for call in grok.calls[len(before):]]
    unknown = client.post("/api/ask", headers=tech_headers, json={"question": "error E-999 on the Acme system"})
    assert unknown.json()["refused"] is True
    assert "E-999" in unknown.json()["answer"]
    assert "librarian_answer" not in [call["name"] for call in grok.calls]


def test_verify_low_confidence_read(client, admin_headers, library):
    review = client.get("/api/review", headers=admin_headers)
    assert review.status_code == 200
    flagged = next(item for item in review.json()["components"] if "?" in item["refdes"])
    updated = client.post(
        f"/api/components/{flagged['id']}/verify",
        headers={**admin_headers, "Content-Type": "application/json"},
        json={"refdes": "R103"},
    )
    assert updated.status_code == 200
    assert updated.json()["needs_review"] is False
    assert updated.json()["refdes"] == "R103"
    assert updated.json()["source"] == "human"
