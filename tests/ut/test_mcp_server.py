import logging
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx2
from fastmcp import Client
from fastmcp.skills import SkillsClientExtension

from fairy.mcp.server import mcp

SEARCH = "search_ena_cross_references"
COUNT = "count_ena_cross_references"
SOURCES = "list_ena_cross_reference_sources"
TARGETS = "list_ena_cross_reference_targets"
TAGS = "search_ena_cross_reference_tags"
SEARCH_SITE = "search_site"
READ_PAGE = "read_page"
XREF_PATH = "/ena/xref/rest/json"
SKILL_NAMES = {"ena-cross-reference-search", "ena-cross-reference-tags"}
SKILLS_DIR = Path(__file__).resolve().parents[2] / "fairy" / "skills"


class TestMcpServer(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = await self.enterAsyncContext(Client(mcp))

    async def call_tool_expecting_error(self, name, arguments):
        logger = logging.getLogger("fastmcp.server.server")
        with patch.object(logger, "disabled", True):
            result = await self.client.call_tool(name, arguments, raise_on_error=False)
        self.assertTrue(result.is_error, result)
        return result

    def mock_upstream(self, handler):
        requests = []
        async_client = httpx2.AsyncClient

        def handle(request):
            requests.append(request)
            return handler(request)

        self.enterContext(
            patch.object(
                httpx2,
                "AsyncClient",
                side_effect=lambda **options: async_client(
                    transport=httpx2.MockTransport(handle), **options
                ),
            )
        )
        return requests

    async def test_tool_discovery_and_ping(self):
        tools = {tool.name: tool for tool in await self.client.list_tools()}
        read_only_tools = {SEARCH, COUNT, SOURCES, TARGETS, TAGS, SEARCH_SITE, READ_PAGE}
        self.assertEqual(set(tools), read_only_tools | {"ping"})
        for name in read_only_tools:
            with self.subTest(tool=name):
                self.assertTrue(tools[name].annotations.read_only_hint)
        for name in (SEARCH, COUNT):
            with self.subTest(tool=name):
                properties = tools[name].input_schema["properties"]
                self.assertIn("from", properties)
                self.assertIn("to", properties)
                self.assertNotIn("from_", properties)
        ping = await self.client.call_tool("ping")
        self.assertEqual(ping.content[0].text, "pong")

    async def test_website_search_and_read(self):
        ena_host = "ena-docs.readthedocs.io"
        ena_path = "/en/latest/example.html"
        biofair_url = "https://biofair.uk/example/"

        def respond(request):
            if request.url.path == "/api/v3/embed/":
                url = f"https://{ena_host}{ena_path}#example"
                self.assertEqual(request.url.params["url"], url)
                return httpx2.Response(200, json={
                    "external": False,
                    "url": url,
                    "content": '<section id="example"><h2>Example</h2><p>Example text.</p></section>',
                })
            if request.url.host == "app.readthedocs.org":
                self.assertEqual(request.url.params["q"], "project:ena-docs/latest example")
                return httpx2.Response(200, json={"results": [{
                    "project": {"slug": "ena-docs"},
                    "version": {"slug": "latest"},
                    "domain": f"https://{ena_host}",
                    "path": ena_path,
                    "title": "ENA example",
                    "blocks": [{
                        "id": "example",
                        "highlights": {"content": ["An <span>example</span> section."]},
                    }],
                }]})
            if request.url.path.startswith("/wp-json/"):
                self.assertEqual(request.url.params["search"], "example")
                return httpx2.Response(200, json=[{
                    "title": "BioFAIR &amp; example",
                    "url": biofair_url,
                    "_embedded": {"self": [{"excerpt": {"rendered": "<p>An example post.</p>"}}]},
                }])
            return httpx2.Response(200, html=(
                '<main><h1>Example page</h1><nav>Site navigation</nav>'
                '<p>Introduction</p><section id="example"><h2>Example</h2>'
                '<p>Example text.</p></section></main>'
            ))

        self.mock_upstream(respond)
        for site, url, excerpt in (
            ("ena-docs", f"https://{ena_host}{ena_path}#example", "An example section."),
            ("biofair", biofair_url, "An example post."),
        ):
            with self.subTest(site=site):
                search = await self.client.call_tool(SEARCH_SITE, {"site": site, "query": "example"})
                match = search.structured_content["results"][0]
                self.assertEqual((match["url"], match["excerpt"]), (url, excerpt))
                read = await self.client.call_tool(READ_PAGE, {"url": url})
                page = read.structured_content
                self.assertEqual((page["site"], page["url"]), (site, url))
                self.assertIn("Example text.", page["text"])
                self.assertNotIn("Site navigation", page["text"])
                self.assertEqual("Introduction" in page["text"], site == "biofair")

    async def test_read_page_rejects_other_hosts_in_urls_and_redirects(self):
        requests = self.mock_upstream(
            lambda _: httpx2.Response(302, headers={"Location": "https://example.org/page"})
        )
        for url in ("https://example.org/page", "https://biofair.uk/example/"):
            await self.call_tool_expecting_error(READ_PAGE, {"url": url})
        self.assertEqual([request.url.host for request in requests], ["biofair.uk"])

    async def test_skill_discovery_and_read(self):
        async with Client(mcp, extensions=[SkillsClientExtension()]) as client:
            entries = await client.list_skills()
            self.assertEqual({entry.frontmatter.name for entry in entries}, SKILL_NAMES)
            for entry in entries:
                name = entry.frontmatter.name
                with self.subTest(skill=name):
                    skill = await client.read_skill(entry.uri)
                    self.assertEqual(
                        skill.files["SKILL.md"],
                        (SKILLS_DIR / name / "SKILL.md").read_bytes(),
                    )

    async def test_skills_are_readable_as_resources(self):
        resources = {str(resource.uri) for resource in await self.client.list_resources()}
        for name in SKILL_NAMES:
            with self.subTest(skill=name):
                uri = f"skill://{name}/SKILL.md"
                self.assertIn(uri, resources)
                contents = await self.client.read_resource(uri)
                self.assertEqual(
                    contents[0].text,
                    (SKILLS_DIR / name / "SKILL.md").read_text(encoding="utf-8"),
                )

    async def test_xref_search_forwards_filters_and_pagination(self):
        rows = [{"Source": "MGnify", "Target Primary Accession": "PRJEB12345"}]
        requests = self.mock_upstream(lambda _: httpx2.Response(200, json=rows))
        result = await self.client.call_tool(
            SEARCH,
            {
                "accession": "PRJEB12345",
                "source": "MGnify",
                "source_accession": "MGYS00000001",
                "target": "study",
                "expanded": True,
                "from": "2025-01-01T00:00:00Z",
                "to": "2025-02-01T00:00:00+01:00",
                "limit": 5,
                "offset": 10,
            },
        )
        self.assertEqual(result.structured_content, {"results": rows, "limit": 5, "offset": 10})
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.url.host, "www.ebi.ac.uk")
        self.assertEqual(request.url.path, f"{XREF_PATH}/search")
        self.assertEqual(
            dict(request.url.params),
            {
                "accession": "PRJEB12345",
                "source": "MGnify",
                "source_accession": "MGYS00000001",
                "target": "study",
                "expanded": "true",
                "from": "2025-01-01T00:00:00+00:00",
                "to": "2025-02-01T00:00:00+01:00",
                "limit": "5",
                "offset": "10",
            },
        )

    async def test_xref_search_returns_empty_page_with_defaults(self):
        requests = self.mock_upstream(lambda _: httpx2.Response(200, json=[]))
        result = await self.client.call_tool(SEARCH, {"source": "MGnify"})
        self.assertEqual(result.structured_content, {"results": [], "limit": 25, "offset": 0})
        self.assertEqual(
            dict(requests[0].url.params),
            {"source": "MGnify", "expanded": "false", "limit": "25", "offset": "0"},
        )

    async def test_xref_catalog_tools_use_their_own_endpoints(self):
        sources = [{"Source": "MGnify", "Active": True}]
        targets = [{"Target": "study", "Description": "Studies"}]
        catalogs = {f"{XREF_PATH}/source": sources, f"{XREF_PATH}/target": targets}
        requests = self.mock_upstream(
            lambda request: httpx2.Response(200, json=catalogs[request.url.path])
        )
        source_result = await self.client.call_tool(SOURCES)
        target_result = await self.client.call_tool(TARGETS)
        self.assertEqual(source_result.structured_content, {"sources": sources})
        self.assertEqual(target_result.structured_content, {"targets": targets})
        self.assertEqual([request.url.path for request in requests], list(catalogs))
        self.assertTrue(all(request.method == "GET" for request in requests))

    async def test_xref_count_returns_integer_and_accepts_one_date_bound(self):
        requests = self.mock_upstream(lambda _: httpx2.Response(200, json={"Count": "0"}))
        result = await self.client.call_tool(
            COUNT, {"source": "MGnify", "to": "2025-02-01T00:00:00Z"}
        )
        self.assertEqual(result.structured_content, {"count": 0})
        self.assertEqual(requests[0].method, "GET")
        self.assertEqual(requests[0].url.path, f"{XREF_PATH}/searchcount")
        self.assertEqual(
            dict(requests[0].url.params),
            {"source": "MGnify", "to": "2025-02-01T00:00:00+00:00"},
        )

    async def test_portal_search_maps_tags_to_result_types(self):
        def respond(request):
            field = request.url.params["fields"]
            return httpx2.Response(200, json=[{field: "example-identifier"}])

        requests = self.mock_upstream(respond)
        for tag, result_type, field in (
            ("xref:arrayexpress", "study", "accession"),
            ("xref:europepmc", "study", "accession"),
            ("xref:pubmed", "study", "accession"),
            ("xref:unieuk", "sequence", "accession"),
            ("xref:worms", "taxon", "tax_id"),
        ):
            with self.subTest(tag=tag):
                result = await self.client.call_tool(TAGS, {"tag": tag, "limit": 1})
                self.assertEqual(
                    result.structured_content,
                    {
                        "tag": tag,
                        "result": result_type,
                        "results": [{field: "example-identifier"}],
                        "limit": 1,
                    },
                )
                request = requests[-1]
                self.assertEqual(request.method, "GET")
                self.assertEqual(request.url.path, "/ena/portal/api/search")
                self.assertEqual(
                    dict(request.url.params),
                    {
                        "result": result_type,
                        "query": f'tag="{tag}"',
                        "format": "json",
                        "fields": field,
                        "limit": "1",
                    },
                )
        self.assertEqual(len(requests), 5)

    async def test_invalid_tool_arguments_do_not_reach_ena(self):
        requests = self.mock_upstream(lambda _: httpx2.Response(500))
        reversed_dates = {"from": "2025-02-01T00:00:00Z", "to": "2025-01-01T00:00:00Z"}
        for name, arguments in (
            (SEARCH, reversed_dates),
            (COUNT, reversed_dates),
            (COUNT, {"to": "2025-01-01T00:00:00"}),
            (SEARCH, {"limit": 0}),
            (SEARCH, {"limit": 101}),
            (SEARCH, {"offset": -1}),
            (TAGS, {"tag": "xref:unknown"}),
            (TAGS, {"tag": "xref:worms", "limit": 101}),
        ):
            with self.subTest(tool=name, arguments=arguments):
                await self.call_tool_expecting_error(name, arguments)
        self.assertEqual(requests, [])

    async def test_upstream_errors_are_reported_as_tool_errors(self):
        def respond(request):
            if request.url.path.endswith("/searchcount"):
                return httpx2.Response(200, json={"Count": "invalid"})
            if request.url.path.endswith("/source"):
                return httpx2.Response(503)
            if request.url.path.endswith("/target"):
                return httpx2.Response(200, text="invalid JSON")
            return httpx2.Response(200, json={"message": "Error in search"})

        self.mock_upstream(respond)
        for name, arguments, message in (
            (SEARCH, {}, "ENA Xref returned an unexpected response."),
            (SOURCES, {}, "ENA Xref returned HTTP 503."),
            (TARGETS, {}, "Unable to retrieve JSON from ENA Xref."),
            (COUNT, {}, "ENA Xref returned an unexpected count response."),
            (TAGS, {"tag": "xref:worms"}, "ENA Portal returned an unexpected response."),
        ):
            with self.subTest(tool=name):
                result = await self.call_tool_expecting_error(name, arguments)
                self.assertIn(message, result.content[0].text)
