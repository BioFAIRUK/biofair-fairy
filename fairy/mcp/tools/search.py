import json
from typing import Annotated, Literal, NotRequired, TypedDict

import httpx2
from bs4 import BeautifulSoup, Tag
from fastmcp.exceptions import ToolError
from pydantic import Field

Site = Literal["ena-docs", "biofair"]
ENA_SEARCH = "https://app.readthedocs.org/api/v3/search/"
ENA_EMBED = "https://app.readthedocs.org/api/v3/embed/"
BIOFAIR_SEARCH = "https://biofair.uk/wp-json/wp/v2/search"
SITES: dict[str, Site] = {
    "ena-docs.readthedocs.io": "ena-docs",
    "biofair.uk": "biofair",
    "www.biofair.uk": "biofair",
}
SEARCH_LIMIT = 10
RESPONSE_LIMIT = 2 * 1024 * 1024
PAGE_LIMIT = 16_000


class PageReference(TypedDict):
    title: str
    url: str
    version: NotRequired[str]
    published_at: NotRequired[str]


class SearchMatch(PageReference):
    excerpt: str


class SearchResults(TypedDict):
    site: Site
    query: str
    results: list[SearchMatch]


class Page(PageReference):
    site: Site
    text: str
    truncated: bool


def _page_url(value: str | httpx2.URL, site: Site | None = None) -> httpx2.URL:
    try:
        url = httpx2.URL(value)
    except (httpx2.InvalidURL, ValueError) as exc:
        raise ToolError("Provide a valid HTTPS URL on ENA Docs or BioFAIR.") from exc
    owner = SITES.get(url.host)
    if (
        url.scheme != "https"
        or owner is None
        or (site is not None and owner != site)
        or url.userinfo
        or url.port not in (None, 443)
    ):
        raise ToolError("Provide a valid HTTPS URL on ENA Docs or BioFAIR.")
    return url


async def _get(
    url: httpx2.URL,
    *,
    params: dict[str, str | int] | None = None,
    page_site: Site | None = None,
) -> tuple[httpx2.URL, bytes, str]:
    accept = "application/json" if page_site is None else "text/html, application/xhtml+xml"
    headers = {"Accept": accept, "User-Agent": "BioFAIR-FAIRy/0.1"}
    try:
        async with httpx2.AsyncClient(timeout=15, follow_redirects=False) as client:
            for _ in range(5):
                async with client.stream("GET", url, params=params, headers=headers) as response:
                    if page_site is not None and response.has_redirect_location:
                        target = url.join(response.headers["location"])
                        if url.fragment and "#" not in response.headers["location"]:
                            target = target.copy_with(fragment=url.fragment)
                        url = _page_url(target, page_site)
                        continue
                    response.raise_for_status()
                    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    if page_site is not None and content_type not in ("text/html", "application/xhtml+xml"):
                        raise ToolError("read_page supports HTML pages.")
                    body = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                        if len(body) + len(chunk) > RESPONSE_LIMIT:
                            raise ToolError("The site response exceeds 2 MiB.")
                        body.extend(chunk)
                    return url, bytes(body), response.encoding
    except httpx2.HTTPStatusError as exc:
        raise ToolError(f"The site returned HTTP {exc.response.status_code}.") from exc
    except (httpx2.RequestError, httpx2.InvalidURL) as exc:
        raise ToolError("Unable to retrieve the site response.") from exc
    raise ToolError("The page exceeded the redirect limit.")


def _plain(value: str) -> str:
    return " ".join(BeautifulSoup(value, "html.parser").get_text().split())


async def _search_ena(query: str) -> list[SearchMatch]:
    # The search API interprets unescaped colons as filter syntax.
    terms = query.replace("\\", "\\\\").replace(":", "\\:")
    _, body, _ = await _get(
        httpx2.URL(ENA_SEARCH),
        params={"q": f"project:ena-docs/latest {terms}", "page_size": SEARCH_LIMIT},
    )
    results: list[SearchMatch] = []
    for row in json.loads(body)["results"]:
        if row["project"]["slug"] != "ena-docs" or row["version"]["slug"] != "latest":
            continue
        url = _page_url(httpx2.URL(row["domain"]).join(row["path"]), "ena-docs")
        section = next(iter(row.get("blocks", [])), {})
        if section.get("id"):
            url = url.copy_with(fragment=section["id"])
        highlights = section.get("highlights", {}).get("content", [])
        excerpt = _plain(" ".join(highlights)) if highlights else section.get("content", "")
        results.append(
            {"title": row["title"], "url": str(url), "excerpt": excerpt[:500], "version": "latest"}
        )
    return results


async def _search_biofair(query: str) -> list[SearchMatch]:
    _, body, _ = await _get(
        httpx2.URL(BIOFAIR_SEARCH),
        params={"search": query, "per_page": SEARCH_LIMIT, "_embed": "self"},
    )
    results: list[SearchMatch] = []
    rows = json.loads(body)
    if not isinstance(rows, list):
        raise ValueError("Expected a list of WordPress search results")
    for row in rows:
        url = _page_url(row["url"], "biofair")
        post = next(iter(row.get("_embedded", {}).get("self", [])), {})
        match: SearchMatch = {
            "title": _plain(row["title"]),
            "url": str(url),
            "excerpt": _plain(post.get("excerpt", {}).get("rendered", ""))[:500],
        }
        if published_at := post.get("date_gmt"):
            match["published_at"] = f"{published_at}Z"
        results.append(match)
    return results


async def search_site(
    *, site: Site, query: Annotated[str, Field(min_length=1, max_length=300)]
) -> SearchResults:
    """Search public pages on ena-docs (latest documentation) or biofair.

    Return up to ten matching pages with their URLs and excerpts. Pass a result
    URL to read_page to retrieve the page or matching documentation section.
    """
    query = query.strip()
    if not query:
        raise ToolError("Enter a search query.")
    try:
        results = await (_search_ena(query) if site == "ena-docs" else _search_biofair(query))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ToolError("The site returned an unexpected search response.") from exc
    return {"site": site, "query": query, "results": results[:SEARCH_LIMIT]}


def _page_text(content: Tag) -> str:
    for element in content.select("nav, aside, footer, script, style, noscript, svg, form, .headerlink"):
        element.decompose()
    for block in content.select("h1, h2, h3, h4, h5, h6, p, li, dt, dd, tr, pre, br"):
        block.insert_before("\n")
        block.append("\n")
    return "\n".join(
        line.strip() for line in content.get_text(" ", strip=True).splitlines() if line.strip()
    )


async def read_page(*, url: Annotated[str, Field(min_length=1, max_length=2048)]) -> Page:
    """Read a public HTML page from ENA Docs or BioFAIR, including a section URL.

    Returns the page title, source URL and plain text, capped at 16,000 characters.
    """
    target = _page_url(url)
    site = SITES[target.host]
    if site == "ena-docs":
        target, document = await _read_ena(target)
        content = document.select_one("[role=main]") or document
    else:
        target, document = await _read_biofair(target)
        content = document.select_one("main, [role=main]") or document.body or document
        if target.fragment and (anchor := content.find(id=target.fragment)):
            section = anchor if anchor.name == "section" else anchor.find_parent("section")
            if section is not None and any(parent is content for parent in section.parents):
                content = section

    heading = content.find(["h1", "h2"]) or document.title
    text = _page_text(content)
    if not text:
        raise ToolError("The site returned a page without readable content.")
    page: Page = {
        "site": site,
        "title": heading.get_text(" ", strip=True) if heading else str(target),
        "url": str(target),
        "text": text[:PAGE_LIMIT],
        "truncated": len(text) > PAGE_LIMIT,
    }
    if site == "ena-docs" and target.path.startswith("/en/"):
        page["version"] = target.path.split("/")[2]
    if published := document.select_one('meta[property="article:published_time"][content]'):
        page["published_at"] = str(published["content"])
    return page


async def _read_ena(target: httpx2.URL) -> tuple[httpx2.URL, BeautifulSoup]:
    _, body, _ = await _get(
        httpx2.URL(ENA_EMBED), params={"url": str(target), "maincontent": "div[role=main]"}
    )
    try:
        payload = json.loads(body)
        if payload["external"] or not isinstance(payload["content"], str):
            raise ValueError("Expected embedded ENA documentation")
        canonical = _page_url(payload["url"], "ena-docs")
    except (ValueError, KeyError, TypeError) as exc:
        raise ToolError("Read the Docs returned an unexpected page response.") from exc
    return canonical, BeautifulSoup(payload["content"], "html.parser")


async def _read_biofair(target: httpx2.URL) -> tuple[httpx2.URL, BeautifulSoup]:
    target, body, encoding = await _get(target, page_site="biofair")
    document = BeautifulSoup(body, "html.parser", from_encoding=encoding)
    if canonical := document.select_one("link[rel=canonical][href]"):
        try:
            target = _page_url(target.join(str(canonical["href"])), "biofair").copy_with(
                fragment=target.fragment or None
            )
        except (ToolError, httpx2.InvalidURL):
            pass
    return target, document
