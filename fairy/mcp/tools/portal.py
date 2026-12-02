from typing import Annotated, Any, Literal

import httpx2
from fastmcp.exceptions import ToolError
from pydantic import Field

PORTAL_SEARCH = "https://www.ebi.ac.uk/ena/portal/api/search"
XrefTag = Literal[
    "xref:arrayexpress", "xref:europepmc", "xref:pubmed", "xref:unieuk", "xref:worms"
]
RESULT_TYPES: dict[XrefTag, str] = {
    "xref:arrayexpress": "study",
    "xref:europepmc": "study",
    "xref:pubmed": "study",
    "xref:unieuk": "sequence",
    "xref:worms": "taxon",
}


async def search_ena_cross_reference_tags(
    *,
    tag: XrefTag,
    limit: Annotated[int, Field(ge=1, le=100)] = 25,
) -> dict[str, Any]:
    """Find ENA record identifiers carrying a supported cross-reference tag.

    The tag determines whether the Portal searches studies, sequences, or taxa.
    """
    result = RESULT_TYPES[tag]
    params = {
        "result": result,
        "query": f'tag="{tag}"',
        "format": "json",
        "fields": "tax_id" if result == "taxon" else "accession",
        "limit": limit,
    }
    try:
        async with httpx2.AsyncClient(timeout=20) as client:
            response = await client.get(PORTAL_SEARCH, params=params)
            response.raise_for_status()
            rows = response.json()
    except httpx2.HTTPStatusError as exc:
        raise ToolError(f"ENA Portal returned HTTP {exc.response.status_code}.") from exc
    except (httpx2.RequestError, ValueError) as exc:
        raise ToolError("Unable to retrieve JSON from ENA Portal.") from exc

    if not isinstance(rows, list):
        raise ToolError("ENA Portal returned an unexpected response.")
    return {"tag": tag, "result": result, "results": rows, "limit": limit}
