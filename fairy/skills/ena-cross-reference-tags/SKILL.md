---
name: ena-cross-reference-tags
description: Search for public ENA records carrying a documented xref classification tag and retrieve their accessions. Use for tag membership queries such as xref:worms, xref:pubmed, and xref:unieuk.
---

# Search ENA cross-reference tags

An `xref:...` tag is a classification on an ENA record. Use the ENA Portal API to find tagged records. Use the ENA Xref search workflow when the user needs individual linked records, external accessions, or URLs.

| Documented tag | Portal result type |
| --- | --- |
| `xref:worms` | `taxon` |
| `xref:arrayexpress`, `xref:europepmc`, `xref:pubmed` | `study` |
| `xref:unieuk` | `sequence` |

1. Use the complete tag token and its documented record type. For other tags or result types, check current ENA docs and confirm the `tag` field via `GET /searchFields?result=...` before querying. A resource listed by the Xref service can have mappings without a corresponding tag.
2. For a tag in the table, call `search_ena_cross_reference_tags` with the full tag and an optional `limit` of 1 to 100. FAIRy selects the result type and returns accessions or taxon IDs. For other tags or additional fields, send `GET /search` under `https://www.ebi.ac.uk/ena/portal/api` with `result`, `query`, `format=json`, and a small positive `limit`. For example, use `result=study` and the query expression `tag="xref:arrayexpress"`. URL-encode the query parameter. Check `GET /returnFields?result=...` before requesting additional output fields.
3. Report the tag, result type, and returned ENA identifiers. Give the number of records returned and identify a limited response as a sample. Describe an empty response as zero matches for that Portal query. If the API errors or times out, report it separately.
4. For an external link requested for a returned record, use its identifier in the FAIRy cross-reference search. Check the registered Xref source name before adding a source filter.

[ENA cross-reference tags](https://ena-docs.readthedocs.io/en/latest/retrieval/programmatic-access/tag_querying.html#cross-reference-tags) · [ENA Portal search guide](https://ena-docs.readthedocs.io/en/latest/retrieval/programmatic-access/advanced-search.html)
