import httpx2
from bs4 import BeautifulSoup

from .common import PageContent, SEARCH_LIMIT, SearchMatch, get_json, html_page, page_url, plain_text

HOSTS = ("ena-docs.readthedocs.io",)
API = "https://app.readthedocs.org/api/v3"


async def search(query: str) -> list[SearchMatch]:
    # The search API interprets unescaped colons as filter syntax.
    terms = query.replace("\\", "\\\\").replace(":", "\\:")
    payload = await get_json(
        f"{API}/search/",
        params={"q": f"project:ena-docs/latest {terms}", "page_size": SEARCH_LIMIT},
    )
    results: list[SearchMatch] = []
    for row in payload["results"]:
        if row["project"]["slug"] != "ena-docs" or row["version"]["slug"] != "latest":
            continue
        url = page_url(httpx2.URL(row["domain"]).join(row["path"]), HOSTS)
        section = next(iter(row.get("blocks", [])), {})
        if section.get("id"):
            url = url.copy_with(fragment=section["id"])
        highlights = section.get("highlights", {}).get("content", [])
        excerpt = plain_text(" ".join(highlights)) if highlights else section.get("content", "")
        results.append({"title": row["title"], "url": str(url), "excerpt": excerpt, "version": "latest"})
    return results


async def read(target: httpx2.URL) -> PageContent:
    params: dict[str, str | int] = {"url": str(target), "maincontent": "div[role=main]"}
    payload = await get_json(f"{API}/embed/", params=params)
    if payload["external"] or not isinstance(payload["content"], str):
        raise ValueError("Expected embedded ENA documentation")
    canonical = page_url(payload["url"], HOSTS)
    document = BeautifulSoup(payload["content"], "html.parser")
    page = html_page(canonical, document, document.select_one("[role=main]") or document)
    if canonical.path.startswith("/en/"):
        page["version"] = canonical.path.split("/")[2]
    return page
