from typing import Annotated, Literal, TypedDict, cast

from fastmcp.exceptions import ToolError
from pydantic import Field

from fairy.mcp.tools.website_search import biofair, ena
from fairy.mcp.tools.website_search.common import (
    EXCERPT_LIMIT,
    PAGE_LIMIT,
    SEARCH_LIMIT,
    PageContent,
    SearchMatch,
    SiteBackend,
    page_url,
    upstream_errors,
)

Site = Literal["ena-docs", "biofair"]
BACKENDS: dict[Site, SiteBackend] = {
    "ena-docs": SiteBackend(ena.HOSTS, ena.search, ena.read),
    "biofair": SiteBackend(biofair.HOSTS, biofair.search, biofair.read),
}
SITES_BY_HOST = {host: site for site, backend in BACKENDS.items() for host in backend.hosts}


class SearchResults(TypedDict):
    site: Site
    query: str
    results: list[SearchMatch]


class Page(PageContent):
    site: Site
    truncated: bool


async def search_site(
    *, site: Site, query: Annotated[str, Field(min_length=1, max_length=300)]
) -> SearchResults:
    """Search ENA Docs, BioFAIR, ClinPGx records, or the PharmVar gene catalogue.

    ClinPGx accepts gene symbols, drug names, and variant symbols such as rsIDs.
    Use gene:, drug:, or variant: to specify the record type. A typed lookup
    also accepts a ClinPGx accession such as gene:PA124.
    PharmVar accepts a gene symbol or words from its name.

    Returns up to ten results. Pass a result URL to read_page for its content.
    """
    query = query.strip()
    if not query:
        raise ToolError("Enter a search query.")
    with upstream_errors():
        matches = await BACKENDS[site].search(query)
        results: list[SearchMatch] = []
        for match in matches[:SEARCH_LIMIT]:
            result = match.copy()
            result["excerpt"] = match["excerpt"][:EXCERPT_LIMIT]
            results.append(result)
    return {"site": site, "query": query, "results": results}


async def read_page(*, url: Annotated[str, Field(min_length=1, max_length=2048)]) -> Page:
    """Read a result URL from a supported site.

    Reads ENA Docs and BioFAIR pages, ClinPGx gene, drug or variant records,
    and PharmVar gene records. Returns plain text capped at 16,000 characters.
    """
    target = page_url(url, tuple(SITES_BY_HOST))
    site: Site = cast(Site, SITES_BY_HOST[target.host])
    with upstream_errors():
        page = await BACKENDS[site].read(target)
    text = page["text"]
    if not text:
        raise ToolError("The site returned a page without readable content.")
    result: Page = {
        "site": site,
        "title": page["title"],
        "url": page["url"],
        "text": text[:PAGE_LIMIT],
        "truncated": len(text) > PAGE_LIMIT,
    }
    if "version" in page:
        result["version"] = page["version"]
    if "published_at" in page:
        result["published_at"] = page["published_at"]
    return result
