import logging
from base64 import b64decode
from io import BytesIO
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx2
from fastmcp import Client
from fastmcp.skills import SkillsClientExtension
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import ContentStream, DictionaryObject, NameObject

from fairy.mcp.server import mcp

SEARCH = "search_ena_cross_references"
COUNT = "count_ena_cross_references"
SOURCES = "list_ena_cross_reference_sources"
TARGETS = "list_ena_cross_reference_targets"
TAGS = "search_ena_cross_reference_tags"
BIOFAIR_PAGE = "read_biofair_page"
ENA_DOCS = "read_ena_docs"
ASSET = "read_document_asset"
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

    def mock_http(self, handler):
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
        read_only_tools = {SEARCH, COUNT, SOURCES, TARGETS, TAGS, BIOFAIR_PAGE, ENA_DOCS, ASSET}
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

    async def test_ena_docs_reads_main_content_and_lists_internal_paths(self):
        requests = self.mock_http(lambda _: httpx2.Response(
            200,
            html=(
                "<title>ENA Documentation</title><nav>Sidebar</nav>"
                '<div role="main"><section><h1>ENA Documentation'
                '<a class="headerlink" href="#ena">Permalink</a></h1>'
                '<div><p>Read the <a href="submit/samples.html#intro">sample guide</a>.</p></div>'
                '<p>More details <a href="submit/samples.html">here</a>.</p>'
                '<a href="../stable/">Stable</a><a href="https://biofair.uk/">BioFAIR</a>'
                "</section></div><footer>Footer</footer>"
            ),
        ))
        result = await self.client.call_tool(ENA_DOCS, {})
        data = result.structured_content
        self.assertEqual(data["title"], "ENA Documentation")
        self.assertEqual(data["url"], "https://ena-docs.readthedocs.io/en/latest/")
        self.assertIn("# ENA Documentation", data["text"])
        self.assertIn("Read the sample guide.", data["text"])
        self.assertIn("More details here.", data["text"])
        for excluded in ("Sidebar", "Permalink", "Footer"):
            self.assertNotIn(excluded, data["text"])
        self.assertEqual(data["links"], ["submit/samples.html"])
        self.assertIsNone(data["next_offset"])
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].url.path, "/en/latest/")

    async def test_ena_docs_rejects_redirect_outside_latest(self):
        requests = self.mock_http(lambda _: httpx2.Response(
            302, headers={"location": "/en/latest/%2e%2e/stable/"},
        ))
        result = await self.call_tool_expecting_error(ENA_DOCS, {"path": "submit/samples.html"})
        self.assertIn("under /en/latest/", result.content[0].text)
        self.assertEqual(len(requests), 1)

    async def test_ena_docs_continues_long_pages_with_next_offset(self):
        self.mock_http(lambda _: httpx2.Response(
            200, html="<main><p>" + "a" * 8_000 + "end</p></main>",
        ))
        first = (await self.client.call_tool(ENA_DOCS, {})).structured_content
        following = await self.client.call_tool(ENA_DOCS, {"offset": first["next_offset"]})
        self.assertEqual(len(first["text"]), 8_000)
        self.assertEqual(following.structured_content["text"], "end")
        self.assertIsNone(following.structured_content["next_offset"])

    async def test_biofair_page_reads_news_and_discovers_article_and_archive_paths(self):
        requests = self.mock_http(lambda _: httpx2.Response(
            200,
            html=(
                "<title>News - BioFAIR</title><header>Site menu</header>"
                '<main id="main" class="site-main hfeed"><h1>News</h1>'
                '<article><h2><a href="/updates/announcement/">An announcement</a></h2>'
                '<p>Article excerpt.</p></article>'
                '<a href="https://www.biofair.uk/news/page/2/">Older news</a>'
                '<a href="https://zenodo.org/records/12345">Report</a>'
                "</main><footer>Site footer</footer>"
            ),
        ))
        result = await self.client.call_tool(BIOFAIR_PAGE, {"path": "news/"})
        data = result.structured_content
        self.assertEqual(data["url"], "https://biofair.uk/news/")
        self.assertEqual(data["title"], "News - BioFAIR")
        self.assertIn("## An announcement", data["text"])
        self.assertIn("Article excerpt.", data["text"])
        self.assertNotIn("Site menu", data["text"])
        self.assertNotIn("Site footer", data["text"])
        self.assertEqual(data["links"], ["updates/announcement/", "news/page/2/"])
        self.assertEqual(len(requests), 1)

    async def test_biofair_homepage_lists_navigation_paths(self):
        requests = self.mock_http(lambda _: httpx2.Response(
            200,
            html=(
                '<nav><a href="/news/">News</a></nav>'
                '<main><h1>BioFAIR</h1><p>Research infrastructure.</p></main>'
            ),
        ))
        result = await self.client.call_tool(BIOFAIR_PAGE, {})
        data = result.structured_content
        self.assertEqual(data["url"], "https://biofair.uk/")
        self.assertEqual(data["text"], "# BioFAIR\nResearch infrastructure.")
        self.assertEqual(data["links"], ["news/"])
        self.assertEqual([request.url.path for request in requests], ["/"])

    async def test_biofair_page_rejects_offsite_redirect(self):
        requests = self.mock_http(lambda _: httpx2.Response(
            302, headers={"location": "https://zenodo.org/records/7924339"},
        ))
        result = await self.call_tool_expecting_error(BIOFAIR_PAGE, {"path": "publications/"})
        self.assertIn("public page on biofair.uk", result.content[0].text)
        self.assertEqual([request.url.host for request in requests], ["biofair.uk"])

    async def test_document_asset_discovers_and_returns_an_ena_figure(self):
        buffer = BytesIO()
        with Image.new("RGB", (12, 9), "white") as image:
            image.save(buffer, format="PNG")
        url = "https://ena-docs.readthedocs.io/en/latest/_images/model.png"
        responses = {
            "/en/latest/submit/samples.html": httpx2.Response(
                200, html='<img src="../_images/model.png" alt="Sample model">'
                '<img src="https://example.org/other.png">',
            ),
            "/en/latest/_images/model.png": httpx2.Response(
                200, headers={"content-type": "image/png"}, content=buffer.getvalue(),
            ),
        }
        requests = self.mock_http(lambda request: responses[request.url.path])
        args = {"site": "ena", "page_path": "submit/samples.html"}
        result = await self.client.call_tool(ASSET, args)
        self.assertEqual(result.structured_content["assets"], [{
            "url": url, "kind": "image", "alt": "Sample model",
        }])
        self.assertEqual(len(requests), 1)
        with patch("fairy.mcp.tools.assets._ocr", return_value="Recognized figure label"):
            result = await self.client.call_tool(ASSET, args | {"asset_url": url})
        self.assertEqual(result.structured_content["pages"], [
            {"page": 1, "text_source": "ocr", "truncated": False},
        ])
        self.assertIn("Sample model", result.content[1].text)
        self.assertIn("Recognized figure label", result.content[1].text)
        self.assertEqual(result.content[2].type, "image")
        self.assertEqual(result.content[2].mime_type, "image/png")
        with Image.open(BytesIO(b64decode(result.content[2].data))) as output:
            self.assertEqual(output.size, (12, 9))

    async def test_document_asset_returns_selected_zenodo_pdf_page_and_original(self):
        buffer = BytesIO()
        writer = PdfWriter()
        for _ in range(3):
            writer.add_blank_page(width=200, height=100)
        writer.write(buffer)
        pdf = buffer.getvalue()
        responses = {
            "/publications/": httpx2.Response(
                200, html='<a href="https://doi.org/10.5281/zenodo.12345">Report</a>',
            ),
            "/api/records/12345": httpx2.Response(200, json={"files": [{"key": "Final report.pdf"}]}),
            "/api/records/12345/files/Final report.pdf/content": httpx2.Response(
                200, headers=[("content-type", "application/octet-stream")] * 2, content=pdf,
            ),
        }
        requests = self.mock_http(lambda request: responses[request.url.path])
        args = {"site": "biofair", "page_path": "publications/"}
        discovery = await self.client.call_tool(ASSET, args)
        asset = discovery.structured_content["assets"][0]
        self.assertEqual(asset, {
            "url": "https://zenodo.org/records/12345", "kind": "zenodo_record", "label": "Report",
        })
        with patch("fairy.mcp.tools.assets._ocr", return_value="Scanned report text"):
            result = await self.client.call_tool(
                ASSET, args | {"asset_url": asset["url"], "start_page": 2, "include_original": True},
            )
        self.assertEqual(result.structured_content["total_pages"], 3)
        self.assertEqual(result.structured_content["next_page"], 3)
        self.assertEqual(result.structured_content["pages"], [
            {"page": 2, "text_source": "ocr", "truncated": False},
        ])
        self.assertEqual([block.type for block in result.content], ["text", "text", "image", "resource"])
        self.assertEqual(result.content[1].text, "Page 2\nScanned report text")
        self.assertEqual(result.content[2].mime_type, "image/png")
        self.assertEqual(result.content[3].resource.mime_type, "application/pdf")
        self.assertEqual(b64decode(result.content[3].resource.blob), pdf)
        self.assertEqual([request.url.host for request in requests], [
            "biofair.uk", "biofair.uk", "zenodo.org", "zenodo.org",
        ])
        result = await self.client.call_tool(
            ASSET, args | {"asset_url": asset["url"], "start_page": 3, "mode": "image"},
        )
        self.assertIsNone(result.structured_content["next_page"])
        self.assertEqual([block.type for block in result.content], ["text", "image"])

    async def test_document_asset_rejects_unlisted_urls_and_offsite_redirects(self):
        responses = {
            "/publications/": httpx2.Response(200, html='<a href="/report.pdf">Report</a>'),
            "/report.pdf": httpx2.Response(302, headers={"location": "https://example.org/report.pdf"}),
        }
        requests = self.mock_http(lambda request: responses[request.url.path])
        args = {"site": "biofair", "page_path": "publications/"}
        unlisted = await self.call_tool_expecting_error(
            ASSET, args | {"asset_url": "https://biofair.uk/unlisted.pdf"},
        )
        self.assertIn("Choose an asset URL", unlisted.content[0].text)
        self.assertEqual([request.url.path for request in requests], ["/publications/"])
        redirect = await self.call_tool_expecting_error(
            ASSET, args | {"asset_url": "https://biofair.uk/report.pdf"},
        )
        self.assertIn("public page on biofair.uk", redirect.content[0].text)
        self.assertTrue(all(request.url.host == "biofair.uk" for request in requests))

    async def test_document_asset_returns_pdf_text_without_rendering(self):
        buffer = BytesIO()
        writer = PdfWriter()
        page = writer.add_blank_page(width=200, height=100)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = ContentStream(None, writer)
        stream.set_data(b"BT /F1 12 Tf 10 50 Td (Text from the report) Tj ET")
        page.replace_contents(stream)
        writer.write(buffer)
        responses = {
            "/publications/": httpx2.Response(200, html='<a href="/report.pdf">Report</a>'),
            "/report.pdf": httpx2.Response(
                200, headers={"content-type": "application/pdf"}, content=buffer.getvalue(),
            ),
        }
        self.mock_http(lambda request: responses[request.url.path])
        with (
            patch("fairy.mcp.tools.assets._render_pdf") as render,
            patch("fairy.mcp.tools.assets._ocr") as ocr,
        ):
            result = await self.client.call_tool(ASSET, {
                "site": "biofair",
                "page_path": "publications/",
                "asset_url": "https://biofair.uk/report.pdf",
                "mode": "text",
            })
        render.assert_not_called()
        ocr.assert_not_called()
        self.assertEqual([block.type for block in result.content], ["text", "text"])
        self.assertEqual(result.content[1].text, "Page 1\nText from the report")
        self.assertEqual(result.structured_content["pages"], [
            {"page": 1, "text_source": "pdf", "truncated": False},
        ])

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
        requests = self.mock_http(lambda _: httpx2.Response(200, json=rows))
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
        requests = self.mock_http(lambda _: httpx2.Response(200, json=[]))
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
        requests = self.mock_http(
            lambda request: httpx2.Response(200, json=catalogs[request.url.path])
        )
        source_result = await self.client.call_tool(SOURCES)
        target_result = await self.client.call_tool(TARGETS)
        self.assertEqual(source_result.structured_content, {"sources": sources})
        self.assertEqual(target_result.structured_content, {"targets": targets})
        self.assertEqual([request.url.path for request in requests], list(catalogs))
        self.assertTrue(all(request.method == "GET" for request in requests))

    async def test_xref_count_returns_integer_and_accepts_one_date_bound(self):
        requests = self.mock_http(lambda _: httpx2.Response(200, json={"Count": "0"}))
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
        def respond(_request):
            _field = _request.url.params["fields"]
            return httpx2.Response(200, json=[{_field: "example-identifier"}])

        requests = self.mock_http(respond)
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
        requests = self.mock_http(lambda _: httpx2.Response(500))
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

        self.mock_http(respond)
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
