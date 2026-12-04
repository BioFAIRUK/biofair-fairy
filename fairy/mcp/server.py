from os import getenv
from pathlib import Path

from fastmcp import FastMCP
from fastmcp.skills.provider import SkillsDirectoryProvider

from fairy.mcp.tools.assets import read_document_asset
from fairy.mcp.tools.docs import read_biofair_page, read_ena_docs
from fairy.mcp.tools.portal import search_ena_cross_reference_tags
from fairy.mcp.tools.xref import (
    count_ena_cross_references,
    list_ena_cross_reference_sources,
    list_ena_cross_reference_targets,
    search_ena_cross_references,
)

mcp = FastMCP("FAIRy")
mcp.add_provider(SkillsDirectoryProvider(Path(__file__).resolve().parents[1] / "skills"))
for tool in (
    search_ena_cross_references,
    list_ena_cross_reference_sources,
    list_ena_cross_reference_targets,
    count_ena_cross_references,
    search_ena_cross_reference_tags,
    read_ena_docs,
    read_biofair_page,
    read_document_asset,
):
    mcp.tool(tool, annotations={"readOnlyHint": True})


@mcp.tool
def ping() -> str:
    """Check that the MCP server FAIRy is responding."""
    return "pong"


if __name__ == "__main__":
    mcp.run(transport="http", host=getenv("FAIRY_MCP_HOST", "127.0.0.1"), port=8000)
