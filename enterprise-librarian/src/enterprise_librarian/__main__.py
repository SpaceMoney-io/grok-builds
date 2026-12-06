"""Serve the librarian, or generate the fictional sample set."""

from __future__ import annotations

import sys
from pathlib import Path

from enterprise_librarian.grok_client import GrokClient
from enterprise_librarian.library import Library
from enterprise_librarian.samples import write_samples
from enterprise_librarian.settings import Settings


def build_grok(settings: Settings):
    if not settings.grok_configured:
        return None
    return GrokClient(
        settings.xai_api_key,
        base_url=settings.xai_base_url,
        model=settings.xai_model,
        effort=settings.reasoning_effort,
    )


def seed_samples(library: Library, settings: Settings) -> None:
    if library.documents():
        return
    paths = write_samples(settings.data_dir / "samples")
    library.ingest_path(
        paths["manual"],
        title="Acme XR-4100 Field Service Manual",
        revision="C",
        doc_type="manual",
    )
    library.ingest_path(
        paths["server"],
        title="Acme RackServer RS-1U Service Guide",
        revision="B",
        doc_type="server_guide",
    )
    library.ingest_path(
        paths["literature"],
        title="Acme XR-4100 Product Literature",
        revision="A",
        doc_type="literature",
    )
    library.ingest_path(
        paths["nameplate"],
        title="Acme XR-4100 Nameplate",
        revision="A",
        doc_type="image",
    )


def main() -> None:
    settings = Settings.from_env()
    if len(sys.argv) > 1 and sys.argv[1] == "samples":
        dest = Path(sys.argv[2]) if len(sys.argv) > 2 else settings.data_dir / "samples"
        paths = write_samples(dest)
        for name, path in paths.items():
            print(f"{name}: {path}")
        return
    library = Library(settings, build_grok(settings))
    if len(sys.argv) > 1 and sys.argv[1] == "mcp":
        from enterprise_librarian.mcp_server import serve_stdio

        seed_samples(library, settings)
        serve_stdio(library)
        return
    seed_samples(library, settings)
    from enterprise_librarian.web import create_app
    import uvicorn

    app = create_app(settings, library.grok, library=library)
    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
