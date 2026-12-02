from typing import Annotated, Any

import httpx2
from fastmcp.exceptions import ToolError
from pydantic import AwareDatetime, Field

XREF_JSON = "https://www.ebi.ac.uk/ena/xref/rest/json"
FromDate = Annotated[AwareDatetime | None, Field(alias="from")]


async def _get_xref_json(
    endpoint: str, params: dict[str, str | int | bool | None] | None = None
) -> Any:
    query = {key: value for key, value in (params or {}).items() if value is not None}
    try:
        async with httpx2.AsyncClient(timeout=20) as client:
            response = await client.get(f"{XREF_JSON}/{endpoint}", params=query)
            response.raise_for_status()
            return response.json()
    except httpx2.HTTPStatusError as exc:
        raise ToolError(f"ENA Xref returned HTTP {exc.response.status_code}.") from exc
    except (httpx2.RequestError, ValueError) as exc:
        raise ToolError("Unable to retrieve JSON from ENA Xref.") from exc


def _xref_filters(
    accession: str | None,
    source: str | None,
    source_accession: str | None,
    target: str | None,
    from_: AwareDatetime | None,
    to: AwareDatetime | None,
) -> dict[str, str | int | bool | None]:
    if from_ is not None and to is not None and from_ > to:
        raise ToolError("'from' must be at or before 'to'.")
    return {
        "accession": accession,
        "source": source,
        "source_accession": source_accession,
        "target": target,
        "from": from_.isoformat() if from_ is not None else None,
        "to": to.isoformat() if to is not None else None,
    }


async def _get_xref_rows(
    endpoint: str, params: dict[str, str | int | bool | None] | None = None
) -> list[dict[str, Any]]:
    rows = await _get_xref_json(endpoint, params)
    if not isinstance(rows, list):
        raise ToolError("ENA Xref returned an unexpected response.")
    return rows


async def list_ena_cross_reference_sources() -> dict[str, Any]:
    """List registered ENA cross-reference sources and their metadata."""
    return {"sources": await _get_xref_rows("source")}


async def list_ena_cross_reference_targets() -> dict[str, Any]:
    """List ENA record types that can be cross-reference targets."""
    return {"targets": await _get_xref_rows("target")}


async def count_ena_cross_references(
    *,
    accession: str | None = None,
    source: str | None = None,
    source_accession: str | None = None,
    target: str | None = None,
    from_: FromDate = None,
    to: AwareDatetime | None = None,
) -> dict[str, int]:
    """Count ENA cross-reference mappings that match the supplied filters.

    The optional from and to bounds are ISO 8601 timestamps with a timezone.
    """
    params = _xref_filters(accession, source, source_accession, target, from_, to)
    payload = await _get_xref_json("searchcount", params)
    count = payload.get("Count") if isinstance(payload, dict) else None
    if not isinstance(count, str) or not count.isdecimal():
        raise ToolError("ENA Xref returned an unexpected count response.")
    return {"count": int(count)}


async def search_ena_cross_references(
    *,
    accession: str | None = None,
    source: str | None = None,
    source_accession: str | None = None,
    target: str | None = None,
    from_: FromDate = None,
    to: AwareDatetime | None = None,
    expanded: bool = False,
    limit: Annotated[int, Field(ge=1, le=100)] = 25,
    offset: Annotated[int, Field(ge=0)] = 0,
) -> dict[str, Any]:
    """Find external records linked to ENA records.

    Filter by ENA accession, external source name or accession, or ENA
    record type. Set expanded to include extra metadata when available.
    Use limit and offset to page through the results. The optional from and
    to bounds are ISO 8601 timestamps with a timezone.
    """
    params = _xref_filters(accession, source, source_accession, target, from_, to)
    params.update(expanded=expanded, limit=limit, offset=offset)
    rows = await _get_xref_rows("search", params)
    return {"results": rows, "limit": limit, "offset": offset}
