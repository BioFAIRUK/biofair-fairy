import json
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, NotRequired, TypedDict

import httpx2
from bs4 import BeautifulSoup, Tag
from fastmcp.exceptions import ToolError

SEARCH_LIMIT = 10
EXCERPT_LIMIT = 500
PAGE_LIMIT = 16_000
RESPONSE_LIMIT = 2 * 1024 * 1024


class PageReference(TypedDict):
    title: str
    url: str
    version: NotRequired[str]
    published_at: NotRequired[str]


class SearchMatch(PageReference):
    excerpt: str


class PageContent(PageReference):
    text: str


@dataclass(frozen=True)
class SiteBackend:
    hosts: tuple[str, ...]
    search: Callable[[str], Awaitable[list[SearchMatch]]]
    read: Callable[[httpx2.URL], Awaitable[PageContent]]


def page_url(value: str | httpx2.URL, hosts: tuple[str, ...]) -> httpx2.URL:
    try:
        url = httpx2.URL(value)
    except (httpx2.InvalidURL, ValueError) as exc:
        raise ToolError("Provide a valid HTTPS URL on a supported site.") from exc
    if url.scheme != "https" or url.host not in hosts or url.userinfo or url.port not in (None, 443):
        raise ToolError("Provide a valid HTTPS URL on a supported site.")
    return url


@contextmanager
def upstream_errors():
    try:
        yield
    except httpx2.HTTPStatusError as exc:
        raise ToolError(f"The site returned HTTP {exc.response.status_code}.") from exc
    except (httpx2.RequestError, httpx2.InvalidURL) as exc:
        raise ToolError("Unable to retrieve the site response.") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ToolError("The site returned an unexpected response.") from exc


async def _get(
    url: httpx2.URL,
    *,
    params: dict[str, str | int] | None = None,
    html_hosts: tuple[str, ...] = (),
) -> tuple[httpx2.URL, bytes, str]:
    accept = "text/html, application/xhtml+xml" if html_hosts else "application/json"
    headers = {"Accept": accept, "User-Agent": "BioFAIR-FAIRy/0.1"}
    async with httpx2.AsyncClient(timeout=15, follow_redirects=False) as client:
        for _ in range(5):
            async with client.stream("GET", url, params=params, headers=headers) as response:
                if html_hosts and response.has_redirect_location:
                    location = response.headers["location"]
                    target = url.join(location)
                    if url.fragment and "#" not in location:
                        target = target.copy_with(fragment=url.fragment)
                    url = page_url(target, html_hosts)
                    continue
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                if html_hosts and content_type not in ("text/html", "application/xhtml+xml"):
                    raise ToolError("read_page supports HTML pages on this site.")
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                    if len(body) + len(chunk) > RESPONSE_LIMIT:
                        raise ToolError("The site response exceeds 2 MiB.")
                    body.extend(chunk)
                return url, bytes(body), response.encoding
    raise ToolError("The page exceeded the redirect limit.")


async def get_json(url: str, *, params: dict[str, str | int] | None = None) -> Any:
    _, body, _ = await _get(httpx2.URL(url), params=params)
    return json.loads(body)


async def get_html(url: httpx2.URL, hosts: tuple[str, ...]) -> tuple[httpx2.URL, BeautifulSoup]:
    target, body, encoding = await _get(url, html_hosts=hosts)
    return target, BeautifulSoup(body, "html.parser", from_encoding=encoding)


def plain_text(value: str) -> str:
    return " ".join(BeautifulSoup(value, "html.parser").get_text().split())


def html_page(url: httpx2.URL, document: BeautifulSoup, content: Tag) -> PageContent:
    heading = content.find(["h1", "h2"]) or document.title
    for element in content.select("nav, aside, footer, script, style, noscript, svg, form, .headerlink"):
        element.decompose()
    for block in content.select("h1, h2, h3, h4, h5, h6, p, li, dt, dd, tr, pre, br"):
        block.insert_before("\n")
        block.append("\n")
    text = "\n".join(
        line.strip() for line in content.get_text(" ", strip=True).splitlines() if line.strip()
    )
    return {"title": heading.get_text(" ", strip=True) if heading else str(url), "url": str(url), "text": text}
