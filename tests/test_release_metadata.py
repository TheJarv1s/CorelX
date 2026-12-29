"""Offline tests for PyPI, MCP Registry, and Glama release metadata."""
import json
import re
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from corelx.catalog import catalog
from corelx.config import parser as corelx_parser
from corelx.draw import Draw
from corelx.model import Fault
from corelx.service import Service
from corelx.worker import Apartment, Worker

ROOT = Path(__file__).resolve().parents[1]
SERVER_NAME = "io.github.TheJarv1s/corelx"
MCP_MARKER = f"mcp-name: {SERVER_NAME}"
REPO_URL = "https://github.com/TheJarv1s/CorelX"


class ReleaseMetadataTests(unittest.TestCase):
    def test_server_json_structure_and_version_sync(self):
        with (ROOT / "pyproject.toml").open("rb") as f:
            pyproject = tomllib.load(f)
        project = pyproject["project"]
        pkg_version = project["version"]

        server_path = ROOT / "server.json"
        self.assertTrue(server_path.is_file(), "server.json must exist at repository root")
        data = json.loads(server_path.read_text(encoding="utf-8"))

        self.assertEqual(
            data.get("$schema"),
            "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
        )
        self.assertEqual(data.get("name"), SERVER_NAME)
        self.assertEqual(data.get("version"), pkg_version)

        description = data.get("description")
        self.assertIsInstance(description, str)
        self.assertGreaterEqual(len(description), 1)
        self.assertLessEqual(len(description), 100)
        self.assertIn("CorelDRAW 2025", description)
        self.assertIn("Windows", description)

        self.assertEqual(data.get("repository"), {"url": REPO_URL, "source": "github"})

        packages = data.get("packages")
        self.assertIsInstance(packages, list)
        self.assertGreaterEqual(len(packages), 1)
        pkg = packages[0]
        self.assertEqual(pkg.get("registryType"), "pypi")
        self.assertEqual(pkg.get("registryBaseUrl"), "https://pypi.org")
        self.assertEqual(pkg.get("identifier"), project["name"])
        self.assertEqual(pkg.get("version"), pkg_version)
        self.assertEqual(pkg.get("runtimeHint"), "uvx")
        self.assertEqual(pkg.get("transport"), {"type": "stdio"})

    def test_readme_contains_mcp_ownership_marker(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(MCP_MARKER, readme)

    def test_readme_has_no_relative_links_or_images(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        relative = [
            url
            for url in re.findall(r"\]\(([^)]+)\)", readme)
            if not url.startswith(("http://", "https://", "#"))
        ]
        self.assertEqual(relative, [], f"Relative URLs break on PyPI: {relative}")
        self.assertIn(
            "https://raw.githubusercontent.com/TheJarv1s/CorelX/main/docs/corelx-agent-cover.jpg",
            readme,
        )
        self.assertIn(
            "https://github.com/TheJarv1s/CorelX/blob/main/README.ru.md",
            readme,
        )

    def test_pyproject_scripts_preserve_axi_and_expose_mcp(self):
        with (ROOT / "pyproject.toml").open("rb") as f:
            pyproject = tomllib.load(f)
        project = pyproject["project"]
        scripts = project["scripts"]

        self.assertEqual(scripts.get("corelx-axi"), "corelx.axi:main")
        self.assertEqual(scripts.get("corelx"), "corelx.mcp_server:main")
        self.assertEqual(scripts.get("corelx-mcp"), "corelx.mcp_server:main")

        classifiers = project.get("classifiers", [])
        self.assertIn("Development Status :: 5 - Production/Stable", classifiers)
        self.assertIn("Operating System :: Microsoft :: Windows", classifiers)

        urls = project.get("urls", {})
        for key in ("Homepage", "Repository", "Issues", "Changelog"):
            self.assertIn(key, urls)

    def test_mcp_entrypoint_defaults_are_read_only_and_attach_only(self):
        args = corelx_parser("CorelX local MCP stdio server").parse_args([])
        self.assertFalse(args.allow_test_write)
        self.assertFalse(args.activate)
        self.assertFalse(args.discard_tests)
        self.assertIsNone(args.cdr_file)
        self.assertEqual(len(catalog()), 122)

    def test_glama_json_structure(self):
        glama_path = ROOT / "glama.json"
        self.assertTrue(glama_path.is_file(), "glama.json must exist at repository root")
        data = json.loads(glama_path.read_text(encoding="utf-8"))
        self.assertEqual(data.get("$schema"), "https://glama.ai/mcp/schemas/server.json")
        self.assertEqual(data.get("maintainers"), ["TheJarv1s"])

    def test_claude_plugin_and_marketplace_manifests(self):
        with (ROOT / "pyproject.toml").open("rb") as f:
            pkg_version = tomllib.load(f)["project"]["version"]
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        marketplace = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))

        self.assertEqual(plugin.get("name"), "corelx")
        self.assertEqual(plugin.get("version"), pkg_version)
        self.assertEqual(plugin.get("mcpServers"), {"corelx": {"command": "uvx", "args": ["corelx"]}})
        self.assertTrue((ROOT / plugin["skills"]).is_dir())

        self.assertEqual(marketplace.get("name"), "corelx")
        self.assertEqual(len(marketplace.get("plugins", [])), 1)
        entry = marketplace["plugins"][0]
        self.assertEqual(entry.get("name"), "corelx")
        self.assertEqual(entry.get("version"), pkg_version)
        self.assertEqual(entry.get("source"), "./")

    def test_non_windows_worker_and_draw_fail_gracefully_for_tool_inspection(self):
        with patch("corelx.worker.sys.platform", "linux"), patch("corelx.draw.sys.platform", "linux"):
            with Apartment() as sta:
                sta.pump()
            with self.assertRaises(Fault) as ctx:
                Draw("attach")
            self.assertEqual(ctx.exception.code, "PLATFORM")
            worker = Worker(lambda: Service(write=False, activate=False), Apartment)
            try:
                result = worker.call("health", {})
            finally:
                worker.close(wait=True)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"]["code"], "PLATFORM")


if __name__ == "__main__":
    unittest.main()
