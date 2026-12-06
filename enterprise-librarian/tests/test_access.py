def test_visitor_cannot_export_or_review(client, visitor_headers, admin_headers, library):
    docs = client.get("/api/documents", headers=visitor_headers)
    assert docs.status_code == 200
    payload = docs.json()["documents"]
    assert payload
    assert "text" not in payload[0]
    assert "stored_path" not in payload[0]
    manual = next(doc for doc in payload if doc["doc_type"] == "manual")
    exported = client.get(f"/api/documents/{manual['id']}/original", headers=visitor_headers)
    assert exported.status_code == 403
    assert exported.json()["error"]["code"] == "export_denied"
    review = client.get("/api/review", headers=visitor_headers)
    assert review.status_code == 403
    original = client.get(f"/api/documents/{manual['id']}/original", headers=admin_headers)
    assert original.status_code == 200
    assert original.content[:4] == b"%PDF"


def test_confidential_excerpt_cap(client, visitor_headers, admin_headers, library, settings):
    manual = next(doc for doc in library.documents() if doc["doc_type"] == "manual")
    relabel = client.patch(
        f"/api/documents/{manual['id']}",
        headers={**admin_headers, "Content-Type": "application/json"},
        json={"confidentiality": "confidential"},
    )
    assert relabel.status_code == 200
    response = client.post(
        "/api/ask",
        headers=visitor_headers,
        json={"question": "what components are in the GHB circuit"},
    )
    body = response.json()
    assert response.status_code == 200
    assert len(body["answer"]) <= settings.confidential_excerpt_cap
    assert body["excerpt_capped"] is True
    assert "R101" in body["answer"]
    assert len(body["images"]) <= settings.confidential_max_images
    image = body["images"][0]
    assert image["excerpt"] is True
    page = library.page_row(image["document_id"], image["page"])
    full = __import__("PIL").Image.open(page["image_path"])
    shown = __import__("PIL").Image.open(__import__("io").BytesIO(__import__("base64").b64decode(image["png_base64"])))
    assert shown.size[0] < full.size[0] or shown.size[1] < full.size[1]
    for citation in body["citations"]:
        assert len(citation["excerpt"]) <= settings.confidential_excerpt_cap


def test_revoke_and_rate_limit(client, library, settings):
    denied = client.post("/api/ask", json={"question": "what components are in the GHB circuit"})
    assert denied.status_code == 401
    revoked = client.post(
        "/api/members/bot-field-1/revoke",
        headers={"Authorization": "Bearer test-admin"},
    )
    assert revoked.status_code == 200
    blocked = client.post(
        "/api/ask",
        headers={"X-Bot-Id": "bot-field-1", "X-Owner-Id": "owner-ada"},
        json={"question": "what components are in the GHB circuit"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "revoked"
    settings.rate_limit = 2
    headers = {"X-Member-Id": "tech-demo"}
    for _ in range(2):
        ok = client.post("/api/ask", headers=headers, json={"question": "what components are in the GHB circuit"})
        assert ok.status_code == 200
    limited = client.post("/api/ask", headers=headers, json={"question": "what components are in the GHB circuit"})
    assert limited.status_code == 429
    audit = client.get("/api/audit", headers={"Authorization": "Bearer test-admin"})
    assert audit.status_code == 200
    assert any("GHB" in row["question"] for row in audit.json()["audit"])
    hidden = client.get("/api/audit", headers=headers)
    assert hidden.status_code == 403
