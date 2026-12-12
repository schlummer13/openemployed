"""KI-Anbieter für optionale Belegerkennung – ohne Ollama (KI erfolgt primär über zuschaltbare MCP-Module).

- ``none`` (Standard): keine eingebaute KI – E-Rechnungen (ZUGFeRD/XRechnung) werden immer deterministisch gelesen;
  externe KI-Assistenten lassen sich über feste, einzeln zuschaltbare MCP-Module (/api/mcp) verbinden.
- ``anthropic``: optionale Belegerkennung per Claude-API (nur auf ausdrückliche Aktivierung).
"""

from __future__ import annotations

import base64
import io
import json
import logging
from typing import Any, Protocol, cast

log = logging.getLogger("openemployed.ai")


class AIError(RuntimeError):
    pass


class AIProvider(Protocol):
    kind: str
    model: str

    @property
    def label(self) -> str: ...

    async def complete_json(self, *, system: str, text: str, file: tuple[bytes, str] | None, schema: dict[str, Any]) -> dict[str, Any]: ...

    async def status(self) -> tuple[bool, str | None]: ...


MAX_IMAGE_SIDE = 1024


def shrink_image(data: bytes, max_side: int = MAX_IMAGE_SIDE) -> bytes:
    """Verkleinert ein Bild (PNG/JPEG) auf max_side Pixel an der längsten Seite; kleinere Bilder bleiben unverändert."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as src:
        if max(src.size) <= max_side:
            return data
        img = src.convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def extract_pdf_text(content: bytes, max_pages: int = 20) -> str:
    """Liest ausschließlich den Text eines PDFs (ohne teures Seiten-Rendering)."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        return "\n".join((p.extract_text() or "") for p in reader.pages[:max_pages]).strip()
    except Exception:
        log.debug("PDF-Text nicht lesbar", exc_info=True)
        return ""


def render_pdf_images(content: bytes, max_pages: int = 3) -> list[bytes]:
    """Rendert PDF-Seiten als PNG-Bilder."""
    images: list[bytes] = []
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(content)
        for i in range(min(len(pdf), max_pages)):
            bitmap = pdf[i].render(scale=150 / 72)
            img = bitmap.to_pil()
            img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            images.append(buf.getvalue())
    except Exception:
        log.debug("PDF-Seiten nicht renderbar", exc_info=True)
    return images


def pdf_to_text_and_images(content: bytes, max_pages: int = 3) -> tuple[str, list[bytes]]:
    """Text aus PDF und PNG-Seitenbilder."""
    return extract_pdf_text(content, max_pages=max_pages), render_pdf_images(content, max_pages=max_pages)


class AnthropicProvider:
    kind = "anthropic"

    def __init__(self, api_key: str, model: str) -> None:
        import anthropic

        self._anthropic = anthropic
        self.client = anthropic.AsyncAnthropic(api_key=api_key, timeout=120.0, max_retries=2)
        self.model = model

    @property
    def label(self) -> str:
        return f"Claude ({self.model})"

    async def status(self) -> tuple[bool, str | None]:
        return True, None

    async def complete_json(self, *, system: str, text: str, file: tuple[bytes, str] | None, schema: dict[str, Any]) -> dict[str, Any]:
        from anthropic.types.beta import BetaMessageParam, BetaOutputConfigParam

        anthropic = self._anthropic
        content: list[dict[str, Any]] = []
        if file is not None:
            data, mime = file
            b64 = base64.b64encode(data).decode("ascii")
            if mime == "application/pdf":
                content.append({"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": b64}})
            elif mime in ("image/png", "image/jpeg"):
                content.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
        content.append({"type": "text", "text": text})
        messages = cast("list[BetaMessageParam]", [{"role": "user", "content": content}])
        output_config: BetaOutputConfigParam = {"effort": "medium", "format": {"type": "json_schema", "schema": schema}}
        try:
            response = await self.client.beta.messages.create(
                model=self.model, max_tokens=4000, system=system, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                output_config=output_config, messages=messages)
        except anthropic.AuthenticationError as exc:
            raise AIError("Anthropic-API-Schlüssel ungültig") from exc
        except anthropic.RateLimitError as exc:
            raise AIError("KI-Dienst ausgelastet – bitte später erneut versuchen") from exc
        except anthropic.APIStatusError as exc:
            raise AIError(f"KI-Dienst meldet Fehler {exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise AIError("KI-Dienst nicht erreichbar") from exc
        if response.stop_reason in ("refusal", "max_tokens"):
            raise AIError("Die KI konnte das Dokument nicht verarbeiten – bitte manuell erfassen")
        block = next((b for b in response.content if b.type == "text"), None)
        if block is None:
            raise AIError("Keine Antwort der KI")
        try:
            return cast(dict[str, Any], json.loads(block.text))
        except ValueError as exc:
            raise AIError("Antwort der KI nicht lesbar") from exc


def build_provider(settings: Any) -> AIProvider | None:
    if settings.ai_provider == "anthropic" and settings.anthropic_api_key.get_secret_value():
        return AnthropicProvider(settings.anthropic_api_key.get_secret_value(), settings.extraction_model)
    return None
