---
name: ena-cross-reference-search
description: Find public ENA cross-reference mappings, linked external accessions and URLs, or registered Xref sources and target types. Use for lookups by ENA accession, external accession, source, or target type.
---

# Search ENA cross-references

Use this workflow when the requested output is the links between external records and ENA records. For membership in a named `xref:...` tag, use the ENA cross-reference tags workflow.

- Prefer the FAIRy MCP tool `search_ena_cross_references` when available. Pass `accession` for an ENA or INSDC accession and `source_accession` for an external identifier. Pass `source` for the registered external resource and `target` for the ENA record type. Combine filters when the request supplies them. Use `expanded=true` when extra source metadata is requested.
- Use `list_ena_cross_reference_sources` and `list_ena_cross_reference_targets` when the caller needs available options or exact spelling. The corresponding REST endpoints are `GET /json/source` and `GET /json/target` under `https://www.ebi.ac.uk/ena/xref/rest`.
- Use `from` and `to` for a requested time window. Supply ISO 8601 timestamps with a timezone, such as `2025-01-01T00:00:00Z`. Either bound can be used on its own.
- If the MCP search is unavailable, use `GET /json/search` with the same query parameters. URL-encode filter values. Supply a positive `limit` because the REST default is 100,000.
- FAIRy defaults to 25 rows and accepts up to 100 per call. Preserve the filters and advance `offset` by the number of returned rows when fetching another page. For an exact count, call `count_ena_cross_references` with the same accession, source, target, and date filters, or use `GET /json/searchcount`. A full page only tells you how many rows that call returned.
- Report the relevant source and target identifiers and link to the returned URLs when present. Keep one-to-many mappings visible. Describe an empty result as zero mappings for the supplied filters and distinguish it from an API error.

[ENA cross-reference guide](https://ena-docs.readthedocs.io/en/latest/retrieval/programmatic-access/cross-reference.html) · [ENA Xref OpenAPI](https://www.ebi.ac.uk/ena/xref/rest/v3/api-docs)
