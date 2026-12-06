"""xAI API client.

Vision and CAD use the Responses API:
  POST {base}/responses
  model grok-4.7 (override with XAI_VISION_MODEL)
  image input type input_image, text format json_schema

Multi-view images use Grok Imagine image edits:
  POST {base}/images/edits
  model grok-imagine-image-2.0 (override with XAI_IMAGE_MODEL)
  one source uses `image`; two to five sources use `images`

Documented at https://docs.x.ai/developers/model-capabilities/images/understanding
and https://docs.x.ai/developers/model-capabilities/images/generation
and https://docs.x.ai/developers/model-capabilities/images/editing
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any

import httpx

from photo_to_print.config import Settings
from photo_to_print.errors import GrokError
from photo_to_print.prompts import CAD_SYSTEM, VISION_SYSTEM, imagine_prompt
from photo_to_print.spec import CAD_SCHEMA, VISION_SCHEMA

VIEW_ORDER = ("front", "side", "back", "three_quarter")


def parse_json_object(text: str) -> dict[str, Any]:
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GrokError(f"Grok did not return JSON ({exc.msg}).") from exc
    if not isinstance(value, dict):
        raise GrokError("Grok JSON was not an object.")
    return value


def output_text(payload: dict[str, Any]) -> str:
    direct = payload.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct
    chunks: list[str] = []
    for item in payload.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for content in item.get("content") or []:
            if isinstance(content, dict) and content.get("type") == "output_text":
                chunks.append(str(content.get("text") or ""))
    text = "".join(chunks).strip()
    if not text:
        raise GrokError("The response had no output text.")
    return text


def strip_code_fence(source: str) -> str:
    text = source.strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def data_url(image: bytes, mime: str) -> str:
    encoded = base64.b64encode(image).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def ensure_api_image(image: bytes) -> bytes:
    """Scale up tiny images so they meet the documented minimum (8 px sides, 512 px total)."""
    import io

    from PIL import Image

    with Image.open(io.BytesIO(image)) as opened:
        rgb = opened.convert("RGB")
        width, height = rgb.size
        if width >= 8 and height >= 8 and width * height >= 512:
            return image
        scale = max(8 / max(min(width, height), 1), (512 / max(width * height, 1)) ** 0.5, 1.0)
        resized = rgb.resize(
            (max(8, int(width * scale) + 1), max(8, int(height * scale) + 1)),
            Image.Resampling.LANCZOS,
        )
        buffer = io.BytesIO()
        resized.save(buffer, format="PNG")
        return buffer.getvalue()


def sniff_mime(image: bytes) -> str:
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image.startswith(b"RIFF") and image[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


class GrokClient:
    def __init__(self, settings: Settings, http: httpx.Client | None = None):
        self.settings = settings
        self._owns_http = http is None
        self.http = http or httpx.Client(base_url=settings.base_url, timeout=settings.timeout_s)

    def close(self) -> None:
        if self._owns_http:
            self.http.close()

    def _headers(self) -> dict[str, str]:
        key = self.settings.api_key.strip()
        if not key:
            raise GrokError(
                "XAI_API_KEY is not set. Add it to the environment or to photo-to-print/.env "
                "(see .env.example). The offline samples still run without a key."
            )
        return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    def _post_json(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self.http.post(path, headers=self._headers(), json=body)
        except httpx.HTTPError as exc:
            raise GrokError(f"Could not reach the xAI API at {self.settings.base_url}: {exc}") from exc
        if response.status_code >= 400:
            detail = response.text[:500].replace(self.settings.api_key, "[redacted]")
            raise GrokError(f"xAI API {response.status_code} on {path}: {detail}")
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise GrokError("xAI API returned a response that was not JSON.") from exc
        if not isinstance(payload, dict):
            raise GrokError("xAI API returned a JSON value that was not an object.")
        return payload

    def _response_json(
        self,
        *,
        system: str,
        user_content: list[dict[str, Any]] | str,
        schema_name: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        payload = self._post_json(
            "responses",
            {
                "model": self.settings.vision_model,
                "store": False,
                "reasoning": {"effort": self.settings.reasoning_effort},
                "input": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user_content},
                ],
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": schema_name,
                        "schema": schema,
                        "strict": True,
                    }
                },
            },
        )
        return parse_json_object(output_text(payload))

    def vision_spec(self, images: list[bytes], notes: str) -> dict[str, Any]:
        if not images:
            raise GrokError("Add at least one photo.")
        content: list[dict[str, Any]] = []
        for image in images[:8]:
            image = ensure_api_image(image)
            content.append(
                {
                    "type": "input_image",
                    "image_url": data_url(image, sniff_mime(image)),
                    "detail": "high",
                }
            )
        note = notes.strip() or "No extra notes."
        content.append(
            {
                "type": "input_text",
                "text": (
                    "Measure the object in these photos. "
                    f"Notes from the person: {note}"
                ),
            }
        )
        return self._response_json(
            system=VISION_SYSTEM,
            user_content=content,
            schema_name="part_spec",
            schema=VISION_SCHEMA,
        )

    def cad_program(
        self,
        spec: dict[str, Any],
        images: list[bytes],
        previous_source: str | None,
        error: str | None,
    ) -> dict[str, Any]:
        content: list[dict[str, Any]] = []
        for image in images[:4]:
            image = ensure_api_image(image)
            content.append(
                {
                    "type": "input_image",
                    "image_url": data_url(image, sniff_mime(image)),
                    "detail": "high",
                }
            )
        text = (
            "Write parametric CAD for this confirmed spec. Every size comes from dimensions[].value_mm "
            "via params[name].\n"
            + json.dumps(spec, indent=2)
        )
        if error:
            text += (
                "\n\nThe previous script failed. Fix it. Do not repeat the same mistake.\n"
                f"Error:\n{(error or '')[:4000]}\n"
            )
            if previous_source:
                text += f"\nPrevious source:\n{previous_source[:8000]}\n"
        content.append({"type": "input_text", "text": text})
        program = self._response_json(
            system=CAD_SYSTEM,
            user_content=content,
            schema_name="cad_program",
            schema=CAD_SCHEMA,
        )
        program["source"] = strip_code_fence(str(program.get("source") or ""))
        if program.get("language") not in ("cadquery", "openscad"):
            raise GrokError("CAD response used an unknown language.")
        if not program["source"].strip():
            raise GrokError("CAD response did not include source.")
        return program

    def _image_bytes(self, payload: dict[str, Any]) -> bytes:
        data = payload.get("data") or []
        if not data or not isinstance(data[0], dict):
            raise GrokError("Image response did not include data.")
        item = data[0]
        encoded = item.get("b64_json")
        if encoded:
            try:
                return base64.b64decode(encoded)
            except (ValueError, TypeError) as exc:
                raise GrokError("Image response base64 was invalid.") from exc
        url = item.get("url")
        if not url:
            raise GrokError("Image response had neither b64_json nor url.")
        try:
            downloaded = self.http.get(url, timeout=self.settings.timeout_s)
            downloaded.raise_for_status()
        except httpx.HTTPError as exc:
            raise GrokError(f"Could not download the generated image: {exc}") from exc
        return downloaded.content

    def _edit_image(self, body: dict[str, Any]) -> bytes:
        optional = ("response_format", "quality", "resolution")
        payload = self._post_image("images/edits", body, optional)
        return self._image_bytes(payload)

    def _post_image(self, path: str, body: dict[str, Any], optional: tuple[str, ...]) -> dict[str, Any]:
        try:
            response = self.http.post(path, headers=self._headers(), json=body)
        except httpx.HTTPError as exc:
            raise GrokError(f"Could not reach the xAI image API: {exc}") from exc
        if response.status_code == 400 and any(key in body for key in optional):
            slim = {key: value for key, value in body.items() if key not in optional}
            return self._post_json(path, slim)
        if response.status_code >= 400:
            detail = response.text[:500].replace(self.settings.api_key, "[redacted]")
            raise GrokError(f"xAI API {response.status_code} on {path}: {detail}")
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise GrokError("xAI image API returned a response that was not JSON.") from exc
        if not isinstance(payload, dict):
            raise GrokError("xAI image API returned a JSON value that was not an object.")
        return payload

    def imagine_views(self, images: list[bytes], description: str) -> dict[str, bytes]:
        """Ask Grok Imagine for front, side, back, and three-quarter views on white."""
        if not images:
            raise GrokError("Add at least one photo.")
        sources = [ensure_api_image(image) for image in images[:5]]
        urls = [data_url(image, sniff_mime(image)) for image in sources]
        views: dict[str, bytes] = {}
        for view in VIEW_ORDER:
            prompt = imagine_prompt(view, description, len(urls))
            body: dict[str, Any] = {
                "model": self.settings.image_model,
                "prompt": prompt,
                "aspect_ratio": "1:1",
                "resolution": self.settings.image_resolution,
                "quality": self.settings.image_quality,
                "response_format": "b64_json",
            }
            if len(urls) == 1:
                body["image"] = {"type": "image_url", "url": urls[0]}
            else:
                body["images"] = [{"type": "image_url", "url": url} for url in urls]
            views[view] = self._edit_image(body)
        return views
