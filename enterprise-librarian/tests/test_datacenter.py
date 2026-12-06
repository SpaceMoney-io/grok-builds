import base64
import io

from PIL import Image

from enterprise_librarian.samples import BMC_PSU, SEL_DIMM, SEL_PSU, SMART_DRIVE, SYSLOG_DIMM


def _red(b64: str) -> int:
    image = Image.open(io.BytesIO(base64.b64decode(b64)))
    return sum(1 for pixel in image.getdata() if pixel[0] > 200 and pixel[1] < 90 and pixel[2] < 90)


def test_sel_localizes_dimm(client, tech_headers):
    response = client.post("/api/logs", headers={**tech_headers, "Content-Type": "application/json"}, json={"text": SEL_DIMM + SYSLOG_DIMM})
    body = response.json()
    assert response.status_code == 200
    assert body["hypotheses"][0]["component"] == "DIMM_A1"
    assert body["hypotheses"][0]["component_type"] == "DIMM"
    evidence = " ".join(body["hypotheses"][0]["evidence"])
    assert "Uncorrectable ECC" in evidence
    assert "Memory #0xa1" in evidence
    citation = next(item for item in body["citations"] if item["revision"] == "B")
    assert "RackServer" in citation["title"]
    assert body["images"]
    assert _red(body["images"][0]["png_base64"]) > 5
    warnings = " ".join(item["text"] for item in body["safety_warnings"]).upper()
    assert "X-RAY" not in warnings


def test_psu_and_smart(client, tech_headers):
    psu = client.post(
        "/api/logs",
        headers={**tech_headers, "Content-Type": "application/json"},
        json={"text": SEL_PSU + "\n" + BMC_PSU},
    ).json()
    assert psu["hypotheses"][0]["component"] == "PSU2"
    evidence = " ".join(psu["hypotheses"][0]["evidence"])
    assert "Failure detected" in evidence or "PSU2_STATUS" in evidence
    warnings = " ".join(item["text"] for item in psu["safety_warnings"]).upper()
    assert "LOCKOUT/TAGOUT" in warnings
    drive = client.post(
        "/api/logs",
        headers={**tech_headers, "Content-Type": "application/json"},
        json={"text": SMART_DRIVE},
    ).json()
    assert drive["hypotheses"][0]["component"] == "DRIVE0"
    assert "Reallocated_Sector" in " ".join(drive["hypotheses"][0]["evidence"])


def test_unmapped_log_is_not_a_guess(client, tech_headers):
    response = client.post(
        "/api/logs",
        headers={**tech_headers, "Content-Type": "application/json"},
        json={"text": "   9 | 12/06/2026 | 05:00:00 | Lunar Antenna | Overtemp | Asserted"},
    )
    body = response.json()
    assert body["hypotheses"] == []
    assert "do not map" in body["answer"] or "do not cover" in body["answer"]


def test_chat_routes_pasted_sel(client, tech_headers):
    response = client.post(
        "/api/ask",
        headers={**tech_headers, "Content-Type": "application/json"},
        json={"question": SEL_DIMM},
    )
    assert response.json()["mode"] == "datacenter"
    assert response.json()["hypotheses"][0]["component"] == "DIMM_A1"
