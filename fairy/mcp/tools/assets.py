import asyncio
import json
import re
import subprocess
from contextlib import closing
from html.parser import HTMLParser
from io import BytesIO
from pathlib import PurePosixPath
from threading import Lock
from typing import Annotated, Literal
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx2
import pypdfium2
from fastmcp.exceptions import ToolError
from fastmcp.tools import ToolResult
from fastmcp.utilities.types import File, Image
from mcp.types import ContentBlock, TextContent
from PIL import Image as PillowImage
from pydantic import Field
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from fairy.mcp.tools.docs import _BIOFAIR, _ENA, _REDIRECTS, _Site, _fetch_html, _scoped_url

_ZENODO = _Site("https://zenodo.org/", ("zenodo.org",), "/api/records/", "a Zenodo record API URL")
_IMAGE_SUFFIXES = {".png", ".jpeg", ".jpg", ".webp", ".gif", ".tif", ".tiff"}
_DOWNLOAD_LIMIT = 20 * 1024 * 1024
_ATTACHMENT_LIMIT = 5 * 1024 * 1024
_IMAGE_EDGE = 1600
_TEXT_LIMIT = 8_000
_PDFIUM_LOCK = Lock()


class _AssetReferences(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references: list[tuple[str, str, str]] = []
        self._anchor_index: int | None = None
        self._anchor_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "img" and (src := attrs.get("src")):
            self.references.append((tag, src, (attrs.get("alt") or "")[:300]))
        elif tag == "a":
            self.handle_endtag("a")
            if href := attrs.get("href"):
                self._anchor_index = len(self.references)
                self.references.append((tag, href, ""))

    def handle_data(self, data):
        if self._anchor_index is not None:
            self._anchor_text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._anchor_index is not None:
            index = self._anchor_index
            _, href, _ = self.references[index]
            label = " ".join("".join(self._anchor_text).split())[:300]
            self.references[index] = ("a", href, label)
            self._anchor_index = None
            self._anchor_text.clear()


def _asset_choices(site: _Site, page_url: str, html: str) -> dict[str, dict[str, str]]:
    parser = _AssetReferences()
    parser.feed(html)
    parser.close()
    assets = {}
    for tag, reference, label in parser.references:
        try:
            parsed = urlsplit(urljoin(page_url, reference))
        except ValueError:
            continue
        if tag == "a" and site == _BIOFAIR and parsed.scheme == "https":
            record = None
            if parsed.netloc.lower() == "zenodo.org":
                record = re.fullmatch(r"/records?/([0-9]+)/?", parsed.path)
            elif parsed.netloc.lower() == "doi.org":
                record = re.fullmatch(r"/10\.5281/zenodo\.([0-9]+)/?", parsed.path)
            if record:
                url = f"https://zenodo.org/records/{record[1]}"
                assets[url] = {"url": url, "kind": "zenodo_record", "label": label}
                continue
        try:
            url = _scoped_url(site, page_url, reference)
        except ToolError:
            continue
        suffix = PurePosixPath(unquote(parsed.path)).suffix.lower()
        if (tag == "img" and suffix != ".svg") or suffix in _IMAGE_SUFFIXES:
            alt = label if tag == "img" else ""
            if url not in assets or alt:
                assets[url] = {"url": url, "kind": "image", "alt": alt}
        elif suffix == ".pdf":
            assets[url] = {"url": url, "kind": "pdf", "label": label}
    return assets


async def _download(
    client: httpx2.AsyncClient, site: _Site, url: str, limit: int,
) -> tuple[str, str, bytes]:
    url = _scoped_url(site, site.base_url, url)
    for _ in range(6):
        async with client.stream("GET", url) as response:
            if response.status_code in _REDIRECTS and "location" in response.headers:
                url = _scoped_url(site, url, response.headers["location"])
                continue
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > limit:
                    raise ToolError(f"The asset exceeds the {limit // (1024 * 1024)} MiB download limit.")
                body.extend(chunk)
            media_types = {
                value.partition(";")[0].strip().lower()
                for value in response.headers.get("content-type", "").split(",")
            }
            mime_type = media_types.pop() if len(media_types) == 1 else ""
            return url, mime_type, bytes(body)
    raise ToolError("The asset returned too many redirects.")


async def _zenodo_file(
    client: httpx2.AsyncClient, url: str, filename: str | None,
) -> tuple[str, str]:
    record_id = url.rsplit("/", 1)[-1]
    record_url, _, data = await _download(
        client, _ZENODO, f"https://zenodo.org/api/records/{record_id}", 2 * 1024 * 1024,
    )
    try:
        files = json.loads(data)["files"]
        choices: list[str] = [
            item["key"] for item in files
            if isinstance(item, dict) and isinstance(item.get("key"), str)
            and item["key"].lower().endswith(".pdf")
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise ToolError("Zenodo returned an unreadable record.") from exc
    if filename is None and len(choices) == 1:
        filename = choices[0]
    if filename is None or filename not in choices:
        if not choices:
            raise ToolError("The linked Zenodo record has no PDF files.")
        raise ToolError(f"Choose a PDF using filename. Available files include {', '.join(choices[:10])[:600]}.")
    return f"{record_url.rstrip('/')}/files/{quote(filename, safe='')}/content", filename


def _ocr(image: bytes) -> str:
    try:
        result = subprocess.run(
            ["tesseract", "stdin", "stdout"], input=image, capture_output=True, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.decode("utf-8", errors="replace").strip() if result.returncode == 0 else ""


def _png(image: PillowImage.Image) -> bytes:
    image.thumbnail((_IMAGE_EDGE, _IMAGE_EDGE))
    mode = "RGBA" if image.has_transparency_data else "RGB"
    with BytesIO() as output, image.convert(mode) as normalized:
        normalized.save(output, format="PNG")
        return output.getvalue()


def _render_pdf(data: bytes, first: int, end: int) -> list[bytes]:
    # PDFium calls, including closing its handles, must be serialized across threads.
    with _PDFIUM_LOCK, pypdfium2.PdfDocument(data) as document:
        images = []
        for index in range(first, end):
            page: pypdfium2.PdfPage = document[index]
            with closing(page):
                size: tuple[float, float] = page.get_size()
                bitmap: pypdfium2.PdfBitmap = page.render(scale=_IMAGE_EDGE / max(size))
                with closing(bitmap):
                    with bitmap.to_pil() as image:
                        images.append(_png(image))
        return images


def _read_pdf(data: bytes, start: int, count: int, mode: str):
    reader = PdfReader(BytesIO(data))
    total = len(reader.pages)
    if start > total:
        raise ToolError(f"The PDF has {total} pages. Choose a valid start_page.")
    first = start - 1
    end = min(first + count, total)
    texts = [reader.pages[index].extract_text().strip() if mode != "image" else ""
             for index in range(first, end)]
    images = _render_pdf(data, first, end) if mode != "text" or not all(texts) else []
    pages = []
    for index, text in enumerate(texts):
        image = images[index] if images else None
        source = "pdf" if text else None
        if mode != "image" and not text and image:
            text = _ocr(image)
            source = "ocr" if text else None
        pages.append((start + index, text, source, image if mode != "text" else None))
    return total, pages


def _read_image(data: bytes, alt: str, mode: str):
    with PillowImage.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP", "GIF", "TIFF"]) as image:
        if image.width * image.height > 20_000_000:
            raise ToolError("The image exceeds the 20 megapixel limit.")
        png = _png(image)
    text = _ocr(png) if mode != "image" else ""
    source = "ocr" if text else None
    if alt and mode != "image":
        text = f"{alt}\n\n{text}" if text else alt
        source = source or "alt"
    return 1, [(1, text, source, png if mode != "text" else None)]


async def read_document_asset(
    *,
    site: Literal["ena", "biofair"],
    page_path: Annotated[str, Field(description="Path to the HTML page that links or embeds the asset.")] = "",
    asset_url: Annotated[str | None, Field(description="URL from the assets list. Omit to discover assets.")] = None,
    filename: Annotated[str | None, Field(description="PDF filename when a linked Zenodo record has multiple PDFs.")] = None,
    start_page: Annotated[int, Field(ge=1)] = 1,
    page_count: Annotated[int, Field(ge=1, le=3)] = 1,
    mode: Literal["text", "image", "both"] = "both",
    include_original: bool = False,
) -> ToolResult:
    """Discover diagrams and PDFs on an ENA or BioFAIR page, then read one asset.

    PDFs support selected pages with extracted text, rendered images, or both.
    BioFAIR Zenodo links support PDF files. include_original attaches the full PDF.
    """
    source = _ENA if site == "ena" else _BIOFAIR
    page_url, html = await _fetch_html(source, _scoped_url(source, source.base_url, page_path))
    choices = _asset_choices(source, page_url, html)
    if asset_url is None:
        assets = list(choices.values())[:100]
        listing = "\n".join(
            f"{asset['kind']} {asset.get('label') or asset.get('alt') or ''} {asset['url']}"
            for asset in assets
        )
        return ToolResult(
            content=[TextContent(type="text", text=listing or "No supported assets found.")],
            structured_content={"source_url": page_url, "assets": assets, "truncated": len(choices) > len(assets)},
        )
    if asset_url not in choices:
        raise ToolError("Choose an asset URL returned for this source page.")
    asset = choices[asset_url]
    is_pdf = asset["kind"] != "image"
    if not is_pdf and (include_original or start_page != 1):
        raise ToolError("Images have one page. include_original is available for PDFs.")
    try:
        async with asyncio.timeout(45), httpx2.AsyncClient(timeout=20, follow_redirects=False) as client:
            if asset["kind"] == "zenodo_record":
                download_url, name = await _zenodo_file(client, asset_url, filename)
                asset_site = _ZENODO
            else:
                download_url = asset_url
                name = PurePosixPath(unquote(urlsplit(asset_url).path)).name
                asset_site = source
            limit = _ATTACHMENT_LIMIT if include_original else _DOWNLOAD_LIMIT
            file_url, mime_type, data = await _download(client, asset_site, download_url, limit)
    except httpx2.HTTPStatusError as exc:
        raise ToolError(f"The asset provider returned HTTP {exc.response.status_code}.") from exc
    except (httpx2.RequestError, httpx2.InvalidURL, TimeoutError) as exc:
        raise ToolError("Unable to retrieve the requested asset.") from exc
    if is_pdf and mime_type not in {"application/pdf", "application/octet-stream"}:
        raise ToolError("The asset did not return a PDF.")
    if not is_pdf and not (mime_type.startswith("image/") or mime_type == "application/octet-stream"):
        raise ToolError("The asset did not return a supported raster image.")
    try:
        if is_pdf:
            total, pages = await asyncio.to_thread(_read_pdf, data, start_page, page_count, mode)
        else:
            total, pages = await asyncio.to_thread(_read_image, data, asset["alt"], mode)
    except ToolError:
        raise
    except (ValueError, OSError, pypdfium2.PdfiumError, PyPdfError) as exc:
        raise ToolError("Unable to decode the requested asset.") from exc

    content: list[ContentBlock] = [
        TextContent(type="text", text=f"Source: {page_url}\nFile: {file_url}"),
    ]
    page_metadata = []
    for number, text, text_source, image in pages:
        page_metadata.append({"page": number, "text_source": text_source, "truncated": len(text) > _TEXT_LIMIT})
        if mode != "image":
            content.append(TextContent(type="text", text=f"Page {number}\n{text[:_TEXT_LIMIT] or 'No text available.'}"))
        if image is not None:
            content.append(Image(data=image, format="png").to_image_content())
    if include_original:
        content.append(File(data=data, format="pdf", name=name or "document.pdf").to_resource_content())
    last_page = pages[-1][0]
    return ToolResult(content=content, structured_content={
        "source_url": page_url,
        "asset_url": asset_url,
        "file_url": file_url,
        "total_pages": total,
        "pages": page_metadata,
        "next_page": last_page + 1 if last_page < total else None,
    })
