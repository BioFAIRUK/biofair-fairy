import re
from html.parser import HTMLParser
from typing import Annotated, NamedTuple, TypedDict, cast
from urllib.parse import SplitResult, unquote, urljoin, urlsplit, urlunsplit

import httpx2
from fastmcp.exceptions import ToolError
from pydantic import Field


class _Site(NamedTuple):
    base_url: str
    hosts: tuple[str, ...]
    path_prefix: str
    scope: str


_ENA = _Site(
    "https://ena-docs.readthedocs.io/en/latest/",
    ("ena-docs.readthedocs.io",),
    "/en/latest/",
    "an ENA documentation page under /en/latest/",
)
_BIOFAIR = _Site(
    "https://biofair.uk/", ("biofair.uk", "www.biofair.uk"), "/", "a public page on biofair.uk",
)
_CHUNK_SIZE = 8_000
_MAX_HTML_BYTES = 2 * 1024 * 1024
_REDIRECTS = {301, 302, 303, 307, 308}
_HEADINGS = {f"h{level}": "#" * level + " " for level in range(1, 7)}
_BLOCKS = {*_HEADINGS, "article", "blockquote", "div", "li", "p", "section", "tr"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
         "param", "source", "track", "wbr"}
_SKIP = {"aside", "footer", "form", "head", "header", "nav", "noscript", "script", "style",
         "svg", "template"}


class _Page(TypedDict):
    url: str
    title: str
    text: str
    links: list[str]
    next_offset: int | None


class _PageParser(HTMLParser):
    def __init__(self, *, main_only: bool = True):
        super().__init__()
        self.main_only = main_only
        self.found_main = False
        self.title: list[str] = []
        self.lines: list[str] = []
        self.links: list[str] = []
        self.all_links: list[str] = []
        self._stack: list[tuple[str, bool, bool]] = []
        self._line: list[str] = []

    def _visible(self) -> bool:
        return not any(skip for _, _, skip in self._stack) and (
            not self.main_only or any(main for _, main, _ in self._stack)
        )

    def _flush(self, *, preformatted: bool = False) -> None:
        line = "".join(self._line)
        self._line.clear()
        line = line.strip("\n") if preformatted else " ".join(line.split())
        if line:
            self.lines.append(line)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        main = tag == "main" or attributes.get("role") == "main"
        self.found_main |= main
        href = attributes.get("href")
        if tag == "a" and href:
            self.all_links.append(href)
        skip = (
            tag in _SKIP or "hidden" in attributes or attributes.get("aria-hidden") == "true"
            or "headerlink" in (attributes.get("class") or "").split()
        )
        if tag not in _VOID:
            self._stack.append((tag, main, skip))
        if not self._visible():
            return
        if tag in _BLOCKS or tag in {"br", "pre"}:
            if tag == "br" and any(name == "pre" for name, _, _ in self._stack):
                self._line.append("\n")
                return
            self._flush()
        if tag in _HEADINGS:
            self._line.append(_HEADINGS[tag])
        if tag == "a" and href:
            self.links.append(href)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                if self._visible() and tag in _BLOCKS | {"main", "pre"}:
                    self._flush(preformatted=tag == "pre")
                del self._stack[index:]
                break

    def handle_data(self, data):
        if self._stack and self._stack[-1][0] == "title":
            self.title.append(data)
        if self._visible():
            self._line.append(data)

    def close(self):
        super().close()
        self._flush()


def _scoped_url(site: _Site, base: str, reference: str) -> str:
    error = f"Expected {site.scope}."
    if re.search(r"[\x00-\x20\x7f\\]", reference):
        raise ToolError(error)
    try:
        joined_url: str = urljoin(base, reference)
        url: SplitResult = urlsplit(joined_url)
    except ValueError as exc:
        raise ToolError(error) from exc
    path = url.path or "/"
    decoded = unquote(path)
    if (
        url.scheme != "https"
        or url.netloc.lower() not in site.hosts
        or not path.startswith(site.path_prefix)
        or re.search(r"%2f|%5c", path, re.IGNORECASE)
        or re.search(r"[\x00-\x1f\x7f\\]|%[\da-fA-F]{2}", decoded)
        or any(part in {".", ".."} for part in decoded.split("/"))
    ):
        raise ToolError(error)
    components = cast(tuple[str, str, str, str | None, str], ("https", url.netloc.lower(), path, url.query, ""))
    return urlunsplit(components)


async def _fetch_html(site: _Site, url: str) -> tuple[str, str]:
    try:
        async with httpx2.AsyncClient(timeout=20, follow_redirects=False) as client:
            for _ in range(6):
                async with client.stream("GET", url) as response:
                    if response.status_code in _REDIRECTS and "location" in response.headers:
                        url = _scoped_url(site, url, response.headers["location"])
                        continue
                    response.raise_for_status()
                    content_type = response.headers.get("content-type", "").split(";", 1)[0]
                    if content_type.strip().lower() not in {"text/html", "application/xhtml+xml"}:
                        raise ToolError("The requested page did not return HTML.")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > _MAX_HTML_BYTES:
                            raise ToolError("The HTML page exceeds the 2 MiB size limit.")
                        body.extend(chunk)
                    return url, body.decode(response.encoding or "utf-8", errors="replace")
    except httpx2.HTTPStatusError as exc:
        raise ToolError(f"The site returned HTTP {exc.response.status_code}.") from exc
    except (httpx2.RequestError, httpx2.InvalidURL) as exc:
        raise ToolError("Unable to retrieve the requested page.") from exc
    raise ToolError("The site returned too many redirects.")


async def _read_page(site: _Site, path: str, offset: int) -> _Page:
    url = _scoped_url(site, site.base_url, path)
    url, html = await _fetch_html(site, url)
    page = _PageParser()
    page.feed(html)
    page.close()
    if not page.found_main:
        page = _PageParser(main_only=False)
        page.feed(html)
        page.close()

    links = {}
    references = page.all_links if site == _BIOFAIR and urlsplit(url).path == "/" else page.links
    for href in references:
        if href.startswith("#"):
            continue
        try:
            target: SplitResult = urlsplit(_scoped_url(site, url, href))
        except ToolError:
            continue
        relative = target.path.removeprefix(site.path_prefix)
        components = cast(tuple[str, str, str, str | None, str], ("", "", relative, target.query, ""))
        candidate = urlunsplit(components)
        if candidate and not relative.startswith("/"):
            links[candidate] = None

    text = "\n".join(page.lines)
    end = offset + _CHUNK_SIZE
    return {
        "url": url,
        "title": " ".join("".join(page.title).split()),
        "text": text[offset:end],
        "links": list(links)[:100],
        "next_offset": end if end < len(text) else None,
    }


async def read_ena_docs(
    *,
    path: Annotated[str, Field(description="Page path relative to /en/latest/. Empty opens the index.")] = "",
    offset: Annotated[int, Field(ge=0, description="Character offset from next_offset.")] = 0,
) -> _Page:
    """Read an HTML page from the ENA documentation and discover related documentation paths."""
    return await _read_page(_ENA, path, offset)


async def read_biofair_page(
    *,
    path: Annotated[str, Field(description="Page path such as news/ or publications/. Empty opens the home page.")] = "",
    offset: Annotated[int, Field(ge=0, description="Character offset from next_offset.")] = 0,
) -> _Page:
    """Read a public BioFAIR HTML page and discover links to other BioFAIR pages."""
    return await _read_page(_BIOFAIR, path, offset)
