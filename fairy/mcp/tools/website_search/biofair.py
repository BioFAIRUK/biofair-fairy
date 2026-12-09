import httpx2
from fastmcp.exceptions import ToolError

from .common import PageContent, SEARCH_LIMIT, SearchMatch, get_html, get_json, html_page, page_url, plain_text

HOSTS = ("biofair.uk", "www.biofair.uk")
SEARCH_URL = "https://biofair.uk/wp-json/wp/v2/search"


async def search(query: str) -> list[SearchMatch]:
    rows = await get_json(
        SEARCH_URL, params={"search": query, "per_page": SEARCH_LIMIT, "_embed": "self"}
    )
    if not isinstance(rows, list):
        raise ValueError("Expected a list of WordPress search results")
    results: list[SearchMatch] = []
    for row in rows:
        url = page_url(row["url"], HOSTS)
        post = next(iter(row.get("_embedded", {}).get("self", [])), {})
        match: SearchMatch = {
            "title": plain_text(row["title"]),
            "url": str(url),
            "excerpt": plain_text(post.get("excerpt", {}).get("rendered", "")),
        }
        if published_at := post.get("date_gmt"):
            match["published_at"] = f"{published_at}Z"
        results.append(match)
    return results


async def read(target: httpx2.URL) -> PageContent:
    target, document = await get_html(target, HOSTS)
    if canonical := document.select_one("link[rel=canonical][href]"):
        try:
            target = page_url(target.join(str(canonical["href"])), HOSTS).copy_with(
                fragment=target.fragment or None
            )
        except (ToolError, httpx2.InvalidURL):
            pass

    content = document.select_one("main, [role=main]") or document.body or document
    if target.fragment and (anchor := content.find(id=target.fragment)):
        section = anchor if anchor.name == "section" else anchor.find_parent("section")
        if section is not None and any(parent is content for parent in section.parents):
            content = section
    page = html_page(target, document, content)
    if published := document.select_one('meta[property="article:published_time"][content]'):
        page["published_at"] = str(published["content"])
    return page
