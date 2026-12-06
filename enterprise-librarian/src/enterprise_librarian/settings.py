"""Runtime settings. The xAI key is read from the environment and never stored in the repo."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    data_dir: Path
    admin_token: str = "demo-admin"
    xai_api_key: str = ""
    xai_base_url: str = "https://api.x.ai/v1"
    xai_model: str = "grok-4.7"
    reasoning_effort: str = "low"
    bridge_enabled: bool = False
    excerpt_cap: int = 1200
    confidential_excerpt_cap: int = 400
    max_images: int = 2
    confidential_max_images: int = 1
    rate_limit: int = 30
    rate_window_s: int = 60
    low_confidence: float = 0.72
    blob_max_bytes: int = 262_144
    project_id: str = "acme-demo"
    org: str = "Acme Inspection"
    tenant_id: str = "acme-demo"
    render_scale: float = 2.0
    host: str = "0.0.0.0"
    port: int = 8080

    @classmethod
    def from_env(cls) -> "Settings":
        data = Path(os.environ.get("LIBRARIAN_DATA", "./data")).resolve()
        bridge = os.environ.get("BRIDGE_ADAPTER", "0").strip().lower() in {"1", "true", "yes", "on"}
        return cls(
            data_dir=data,
            admin_token=os.environ.get("LIBRARIAN_ADMIN_TOKEN", "demo-admin"),
            xai_api_key=os.environ.get("XAI_API_KEY", "").strip(),
            xai_base_url=os.environ.get("XAI_BASE_URL", "https://api.x.ai/v1").rstrip("/"),
            xai_model=os.environ.get("XAI_MODEL", "grok-4.7"),
            reasoning_effort=os.environ.get("XAI_REASONING_EFFORT", "low"),
            bridge_enabled=bridge,
            project_id=os.environ.get("LIBRARIAN_PROJECT_ID", "acme-demo"),
            org=os.environ.get("LIBRARIAN_ORG", "Acme Inspection"),
            tenant_id=os.environ.get("LIBRARIAN_TENANT_ID", os.environ.get("LIBRARIAN_PROJECT_ID", "acme-demo")),
            host=os.environ.get("LIBRARIAN_HOST", "0.0.0.0"),
            port=int(os.environ.get("LIBRARIAN_PORT", "8080")),
        )

    @property
    def grok_configured(self) -> bool:
        return bool(self.xai_api_key)
