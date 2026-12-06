"""Shared fixtures. Live calls to api.x.ai are blocked."""

from __future__ import annotations

import httpx
import pytest

from enterprise_librarian.library import Library
from enterprise_librarian.samples import write_samples
from enterprise_librarian.settings import Settings
from enterprise_librarian.web import create_app
from tests.mock_grok import MockGrok


@pytest.fixture(autouse=True)
def block_live_xai(monkeypatch):
    original = httpx.Client.send

    def send(self, request, **kwargs):
        host = request.url.host or ""
        transport = getattr(self, "_transport", None)
        if "x.ai" in host and not isinstance(transport, httpx.MockTransport):
            raise AssertionError(f"live xAI call blocked: {request.url}")
        return original(self, request, **kwargs)

    monkeypatch.setattr(httpx.Client, "send", send)


@pytest.fixture
def settings(tmp_path):
    return Settings(
        data_dir=tmp_path / "tenant",
        admin_token="test-admin",
        xai_api_key="",
        bridge_enabled=True,
        rate_limit=30,
    )


@pytest.fixture
def grok():
    return MockGrok()


@pytest.fixture
def app(settings, grok):
    application = create_app(settings, grok)
    library: Library = application.state.library
    paths = write_samples(settings.data_dir / "samples")
    library.ingest_path(paths["manual"], title="Acme XR-4100 Field Service Manual", revision="C", doc_type="manual")
    library.ingest_path(paths["server"], title="Acme RackServer RS-1U Service Guide", revision="B", doc_type="server_guide")
    library.ingest_path(paths["literature"], title="Acme XR-4100 Product Literature", revision="A", doc_type="literature")
    library.ingest_path(paths["nameplate"], title="Acme XR-4100 Nameplate", revision="A", doc_type="image")
    application.state.samples = paths
    return application


@pytest.fixture
def library(app) -> Library:
    return app.state.library


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient

    return TestClient(app)


@pytest.fixture
def admin_headers():
    return {"Authorization": "Bearer test-admin"}


@pytest.fixture
def tech_headers():
    return {"X-Member-Id": "tech-demo"}


@pytest.fixture
def visitor_headers():
    return {"X-Bot-Id": "bot-field-1", "X-Owner-Id": "owner-ada"}
