"""Offline unit and 4-transport parity tests for v1.1.0 operations and core reliability fixes (141 ops)."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

import httpx

from corelx import object_ops, service as service_mod
from corelx.__main__ import batch_input
from corelx.catalog import catalog
from corelx.jobs import Jobs
from corelx.model import Fault, MODELS, OBJECT_OPS_MODELS, READ, validate
from corelx.rest import application
from corelx.service import Service
from corelx.worker import Ticket, Worker

ROOT = Path(__file__).resolve().parents[1]
DOC = {"doc_id": "a" * 32, "revision": 0}
V11_OPS = set(OBJECT_OPS_MODELS)
V11_READ = {"convert_colors", "list_arrowheads", "diff_page"}
V11_WRITE = V11_OPS - V11_READ


class _FakeCollection:
    def __init__(self, items_list):
        self._items = list(items_list)

    @property
    def Count(self):
        return len(self._items)

    def Item(self, idx):
        return self._items[idx - 1]

    def FindShape(self, name, stype, sid, recursive):
        for sh in self._items:
            if getattr(sh, "StaticID", None) == sid:
                return sh
        return None


class _FakeArrowHeads:
    def __init__(self, names):
        self._none = SimpleNamespace(Index=0, Name="")
        self._heads = [SimpleNamespace(Index=i + 1, Name=n) for i, n in enumerate(names)]

    @property
    def Count(self):
        return len(self._heads)

    def Item(self, idx):
        if idx == 0:
            return self._none
        return self._heads[idx - 1]


def _make_layer(name="Layer 1", *, master=False, special=False, visible=True, editable=True, shapes=None):
    layer = MagicMock()
    layer._oleobj_ = object()
    layer.Name = name
    layer.Master = master
    layer.IsSpecialLayer = special
    layer.Visible = visible
    layer.Editable = editable
    layer.Shapes = _FakeCollection(shapes or [])
    return layer


def _make_shape(sid, kind=1, *, left=10.0, top=90.0, width=30.0, height=20.0, layer=None, locked=False, name="", text=None):
    sh = MagicMock()
    sh._oleobj_ = object()
    sh.StaticID = sid
    sh.Type = kind
    sh.Name = name
    sh.Locked = locked
    sh.Layer = layer or _make_layer()
    sh.LeftX = left
    sh.TopY = top
    sh.SizeWidth = width
    sh.SizeHeight = height
    sh.CenterX = left + width / 2.0
    sh.CenterY = top - height / 2.0
    sh.Effects = _FakeCollection([])
    sh.Shapes = _FakeCollection([])
    sh.PowerClip = None
    if text is not None:
        story = SimpleNamespace(Text=text)
        sh.Text = MagicMock()
        sh.Text.Story = story
        sh.Text.IsArtisticText = True
    return sh


def _make_doc(shapes=None, layers=None, guides=None, width=200.0, height=100.0):
    page = MagicMock()
    page._oleobj_ = object()
    page.Index = 1
    page.Name = "Page 1"
    page.LeftX = 0.0
    page.TopY = height
    page.SizeWidth = width
    page.SizeHeight = height
    page.Shapes = _FakeCollection(shapes or [])
    layer_list = layers or [_make_layer("Layer 1", shapes=shapes or [])]
    page.Layers = _FakeCollection(layer_list)
    page.ActiveLayer = layer_list[0]
    page.GuidesLayer = SimpleNamespace(Shapes=_FakeCollection(guides or []))

    doc = MagicMock()
    doc._oleobj_ = object()
    doc.ActivePage = page
    doc.ActiveLayer = layer_list[0]
    doc.Pages = _FakeCollection([page])
    doc.ActiveWindow.ActiveView.Zoom = 100.0
    return doc, page


class EnumAndCatalogTests(unittest.TestCase):
    def test_verified_vgcore_v26_enum_constants(self):
        self.assertEqual(object_ops._GUIDE_TYPES, {"horizontal": 0, "vertical": 1, "slanted": 2})
        self.assertEqual(object_ops._EXTRUDE_TYPES, {
            "small_back": 0, "small_front": 1, "big_back": 2,
            "big_front": 3, "back_parallel": 4, "front_parallel": 5,
        })
        self.assertEqual(object_ops._EFFECT_TYPES["blend"], 0)
        self.assertEqual(object_ops._EFFECT_TYPES["extrude"], 1)
        self.assertEqual(object_ops._EFFECT_TYPES["drop_shadow"], 5)
        self.assertEqual(object_ops._EFFECT_TYPES["contour"], 6)
        self.assertEqual(object_ops._EFFECT_TYPES["distortion"], 7)
        self.assertEqual(object_ops._EFFECT_TYPES["lens"], 9)

    def test_catalog_counts_and_read_write_quarantine(self):
        rows = {r["name"]: r for r in catalog()}
        self.assertEqual(len(rows), 141)
        self.assertEqual(len(MODELS), 141)
        self.assertEqual(len(READ), 21)
        self.assertEqual(len(MODELS) - len(READ), 120)
        self.assertEqual(len(V11_OPS), 19)
        for op in V11_OPS:
            self.assertIn(op, rows)
            self.assertTrue(rows[op]["description"])
            self.assertFalse(rows[op]["inputSchema"]["additionalProperties"])
        for op in V11_READ:
            self.assertTrue(rows[op]["read_only"], op)
        for op in V11_WRITE:
            self.assertFalse(rows[op]["read_only"], op)
            with self.assertRaises(Fault) as ctx:
                validate(op, {}, write=False)
            self.assertEqual(ctx.exception.code, "READ_ONLY")


class ObjectOpsUnitTests(unittest.TestCase):
    def test_convert_colors_and_invalid_specs(self):
        app = MagicMock()

        def make_rgb(r, g, b):
            col = MagicMock()
            col.Type = 5
            col.RGBRed, col.RGBGreen, col.RGBBlue = r, g, b

            def to_cmyk():
                col.Type = 2
                col.CMYKCyan, col.CMYKMagenta, col.CMYKYellow, col.CMYKBlack = 0, 100, 100, 0

            col.ConvertToCMYK.side_effect = to_cmyk
            return col

        app.CreateRGBColor.side_effect = make_rgb
        a = validate("convert_colors", {"values": ["#FF0000"], "target": "cmyk"}, False)
        res = object_ops.convert_colors(app, a)
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["results"][0]["output"]["spec"], "cmyk:0,100,100,0")

        bad = validate("convert_colors", {"values": ["cmyk:101,0,0,0"], "target": "rgb"}, False)
        with self.assertRaises(Fault) as ctx:
            object_ops.convert_colors(app, bad)
        self.assertEqual(ctx.exception.code, "INVALID")

    def test_list_arrowheads_filter_and_slice(self):
        app = SimpleNamespace(ArrowHeads=_FakeArrowHeads(["Arrowhead 1", "Circle Dot", "Arrowhead 3"]))
        a = validate("list_arrowheads", {"query": "arrow", "offset": 0, "limit": 10}, False)
        res = object_ops.list_arrowheads(app, a)
        self.assertEqual(res["total"], 2)
        self.assertEqual([r["index"] for r in res["arrowheads"]], [1, 3])

    def test_diff_page_snapshot_and_diff_isolated_per_session(self):
        layer = _make_layer()
        s1 = _make_shape(1, kind=1, left=10.0, top=90.0, width=20.0, height=10.0, layer=layer)
        s2 = _make_shape(2, kind=6, left=40.0, top=80.0, width=30.0, height=10.0, layer=layer, text="Before")
        doc, page = _make_doc(shapes=[s1, s2], layers=[layer])
        snapshots = {}
        ctx = SimpleNamespace(doc=doc, doc_id=DOC["doc_id"], page_snapshots=snapshots)

        snap = object_ops.diff_page(ctx, validate("diff_page", {**DOC, "action": "snapshot"}, False))
        self.assertEqual(snap["shape_count"], 2)
        self.assertTrue(snap["baseline_saved"])

        # Mutate page: move s1, edit s2 text, add s3
        s1.LeftX = 25.0
        s2.Text.Story.Text = "After"
        s3 = _make_shape(3, kind=2, left=70.0, top=70.0, width=15.0, height=15.0, layer=layer)
        page.Shapes = _FakeCollection([s1, s2, s3])

        diff = object_ops.diff_page(ctx, validate("diff_page", {**DOC, "action": "diff", "update_baseline": True}, False))
        self.assertEqual([x["shape_id"] for x in diff["added"]], [3])
        self.assertEqual(diff["removed"], [])
        self.assertEqual([x["shape_id"] for x in diff["moved_or_resized"]], [1])
        self.assertEqual(diff["text_changed"], [{"shape_id": 2, "before": "Before", "after": "After"}])

    def test_delete_guides_uses_real_v26_enum_values(self):
        guides = [
            SimpleNamespace(Guide=SimpleNamespace(Type=0), Delete=Mock()),
            SimpleNamespace(Guide=SimpleNamespace(Type=1), Delete=Mock()),
            SimpleNamespace(Guide=SimpleNamespace(Type=2), Delete=Mock()),
        ]
        doc, page = _make_doc(guides=guides)

        def remove_guide(g):
            guides.remove(g)
            page.GuidesLayer.Shapes = _FakeCollection(guides)

        for g in list(guides):
            g.Delete.side_effect = lambda obj=g: remove_guide(obj)

        ctx = SimpleNamespace(doc=doc)
        res = object_ops.delete_guides(ctx, validate("delete_guides", {**DOC, "scope": "horizontal"}, True))
        self.assertEqual(res, {"scope": "horizontal", "removed": 1, "remaining": 2})
        self.assertEqual([g.Guide.Type for g in guides], [1, 2])

    def test_zoom_view_uses_percent_directly(self):
        doc, _ = _make_doc()
        view = doc.ActiveWindow.ActiveView
        app = SimpleNamespace(ActiveSelectionRange=_FakeCollection([]))
        ctx = SimpleNamespace(app=app, doc=doc)

        res = object_ops.zoom_view(ctx, validate("zoom_view", {**DOC, "target": "percent", "percent": 150.0}, True))
        self.assertEqual(view.Zoom, 150.0)
        self.assertEqual(res["zoom_percent"], 150.0)

        with self.assertRaises(Fault) as ctx_err:
            object_ops.zoom_view(ctx, validate("zoom_view", {**DOC, "target": "selection"}, True))
        self.assertEqual(ctx_err.exception.code, "INVALID")

    def test_replace_text_calls_ivgtext_replace_with_1_based_start_index(self):
        layer = _make_layer()
        sh = _make_shape(10, kind=6, layer=layer, text="Alpha World and World")

        def fake_replace(old, new, case_sens, start_idx, replace_all):
            self.assertEqual(start_idx, 1)
            self.assertTrue(replace_all)
            sh.Text.Story.Text = sh.Text.Story.Text.replace(old, new)

        sh.Text.Replace.side_effect = fake_replace
        doc, _ = _make_doc(shapes=[sh], layers=[layer])
        ctx = SimpleNamespace(doc=doc)

        res = object_ops.replace_text(ctx, validate("replace_text", {
            **DOC, "find": "World", "replacement": "CorelX", "case_sensitive": True,
        }, True))
        self.assertEqual(res["replacements"], 2)
        sh.Text.Replace.assert_called_once_with("World", "CorelX", True, 1, True)

    def test_set_outline_arrow_applies_and_clears_via_item_0(self):
        layer = _make_layer()
        sh = _make_shape(5, kind=3, layer=layer)
        heads = _FakeArrowHeads(["Arrowhead 1", "Arrowhead 2"])
        sh.Outline = SimpleNamespace(Type=0, Width=0.0, StartArrow=heads.Item(0), EndArrow=heads.Item(0))
        doc, _ = _make_doc(shapes=[sh], layers=[layer])
        app = SimpleNamespace(ArrowHeads=heads)
        ctx = SimpleNamespace(app=app, doc=doc)

        res = object_ops.set_outline_arrow(ctx, validate("set_outline_arrow", {
            **DOC, "shape_id": 5, "start_arrow": 2, "end_arrow": "Arrowhead 1",
        }, True))
        self.assertEqual(res["start_arrow_index"], 2)
        self.assertEqual(res["end_arrow_index"], 1)
        self.assertEqual(sh.Outline.Type, 1)

        cleared = object_ops.set_outline_arrow(ctx, validate("set_outline_arrow", {
            **DOC, "shape_id": 5, "start_arrow": "none", "end_arrow": 0,
        }, True))
        self.assertEqual(cleared["start_arrow_index"], 0)
        self.assertEqual(cleared["end_arrow_index"], 0)

    def test_extrude_and_clear_effect_use_real_enums_and_effect_methods(self):
        layer = _make_layer()
        sh = _make_shape(8, kind=1, layer=layer)
        eff_list = []

        def fake_extrude(*args):
            self.assertEqual(len(args), 12)
            self.assertEqual(args[0], 0)  # cdrExtrudeSmallBack
            self.assertEqual(args[1], 0)  # cdrVPLockedToShape
            eff = SimpleNamespace(Type=1, Clear=Mock(), Separate=Mock())

            def _clear_eff(e=eff):
                eff_list.remove(e)
                sh.Effects = _FakeCollection(eff_list)

            eff.Clear.side_effect = _clear_eff
            eff_list.append(eff)
            sh.Effects = _FakeCollection(eff_list)
            return eff

        sh.CreateExtrude.side_effect = fake_extrude
        doc, _ = _make_doc(shapes=[sh], layers=[layer])
        ctx = SimpleNamespace(doc=doc)

        ext = object_ops.extrude_shape(ctx, validate("extrude_shape", {
            **DOC, "shape_id": 8, "extrude_type": "small_back", "depth": 15.0,
        }, True))
        self.assertTrue(ext["applied"])

        # Requesting an absent specific effect must fail closed with NOT_FOUND
        with self.assertRaises(Fault) as nf:
            object_ops.clear_effect(ctx, validate("clear_effect", {**DOC, "shape_id": 8, "effect": "drop_shadow"}, True))
        self.assertEqual(nf.exception.code, "NOT_FOUND")

        clr = object_ops.clear_effect(ctx, validate("clear_effect", {**DOC, "shape_id": 8, "effect": "all"}, True))
        self.assertEqual(clr["cleared_count"], 1)
        self.assertEqual(clr["cleared_effects"], ["extrude"])
        self.assertEqual(clr["remaining_effects"], 0)

    def test_delete_layer_activates_fallback_and_refuses_last_layer(self):
        l1 = _make_layer("Layer 1")
        l2 = _make_layer("Layer 2")
        layers = [l1, l2]
        doc, page = _make_doc(layers=layers)
        doc.ActiveLayer = l2

        def activate_l1():
            doc.ActiveLayer = l1

        def delete_l2():
            layers.remove(l2)
            page.Layers = _FakeCollection(layers)

        l1.Activate.side_effect = activate_l1
        l2.Delete.side_effect = delete_l2
        ctx = SimpleNamespace(doc=doc)

        res = object_ops.delete_layer(ctx, validate("delete_layer", {**DOC, "name": "Layer 2"}, True))
        self.assertEqual(res["deleted_layer"], "Layer 2")
        self.assertEqual(res["active_layer"], "Layer 1")

        with self.assertRaises(Fault) as err:
            object_ops.delete_layer(ctx, validate("delete_layer", {**DOC, "name": "Layer 1"}, True))
        self.assertEqual(err.exception.code, "INVALID")


class InfrastructureReliabilityTests(unittest.TestCase):
    def test_worker_queued_timeout_does_not_stop_worker(self):
        started = threading.Event()
        release = threading.Event()

        class _FakeSvc:
            def execute(self, op, args):
                if op == "document_tree":
                    started.set()
                    release.wait(1.5)
                    return {"pages": 1}
                return {"ok": True}

            def close(self):
                pass

        w = Worker(make_service=_FakeSvc, timeout=0.15)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                f_long = pool.submit(w.call, "document_tree", {})
                started.wait(1.0)
                f_queued = pool.submit(w.call, "health", {})
                r_queued = f_queued.result(timeout=2.0)
                release.set()
                r_long = f_long.result(timeout=2.0)
            self.assertFalse(r_queued["ok"])
            self.assertEqual(r_queued["error"]["code"], "TIMEOUT")
            self.assertIn("Queued", r_queued["error"]["message"])
            self.assertTrue(r_long["ok"])
            self.assertFalse(w.stopped)
            self.assertTrue(w.call("health", {})["ok"])
        finally:
            release.set()
            w.close()

    def test_retry_com_busy_retries_only_transient_busy_hresults(self):
        calls = {"n": 0}

        class _BusyErr(Exception):
            def __init__(self, hr):
                self.hresult = hr

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise _BusyErr(-2147418111)  # RPC_E_CALL_REJECTED
            return "recovered"

        with patch.object(service_mod, "sleep"):
            self.assertEqual(service_mod._retry_com_busy(flaky), "recovered")
        self.assertEqual(calls["n"], 3)

        def non_busy():
            raise _BusyErr(-2147467259)  # E_FAIL

        with patch.object(service_mod, "sleep") as slp:
            with self.assertRaises(_BusyErr):
                service_mod._retry_com_busy(non_busy)
            slp.assert_not_called()

    def test_fast_gdi_windows_fonts_and_com_fallback(self):
        fonts = service_mod._windows_fonts()
        if sys.platform == "win32":
            self.assertIsInstance(fonts, list)
            self.assertGreater(len(fonts), 10)
            self.assertTrue(all(not f.startswith("@") for f in fonts))

        from corelx.draw import Draw

        class _FakeDraw(Draw):
            def __init__(self):
                self.app = SimpleNamespace(FontList=_FakeCollection(["CustomOnlyInCom"]))

        with tempfile.TemporaryDirectory() as tmp:
            svc = Service(factory=Mock(), root=tmp, write=False)
            svc.adapter = _FakeDraw()
            with patch.dict("os.environ", {"CORELX_FONT_SOURCE": "fast"}), \
                 patch.object(service_mod, "_windows_fonts", return_value=["Arial", "Calibri"]):
                self.assertEqual(svc.installed_fonts(), ["Arial", "Calibri"])
                self.assertTrue(svc._font_available("Arial"))
                self.assertFalse(svc._com_fonts_loaded)
                # Unknown font triggers lazy COM fallback
                self.assertTrue(svc._font_available("CustomOnlyInCom"))
                self.assertTrue(svc._com_fonts_loaded)
                self.assertFalse(svc._font_available("DefinitelyMissingFont"))


class FourTransportParityV11Tests(unittest.IsolatedAsyncioTestCase):
    async def test_all_141_operations_match_across_mcp_http_json_cli_and_axi(self):
        core_rows = {op["name"]: op for op in catalog()}
        self.assertEqual(len(core_rows), 141)
        self.assertEqual(len(MODELS), 141)
        self.assertEqual(len(READ), 21)
        self.assertEqual(len(MODELS) - len(READ), 120)
        self.assertTrue(V11_OPS <= set(core_rows))

        # 1. HTTP REST transport (/v1/operations)
        jobs = Jobs(Mock(), write=False)
        jobs.worker.submit.side_effect = lambda *_: Ticket()
        secret = "v11-parity-secret-" * 2
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1",
            transport=httpx.ASGITransport(app=application(jobs, secret), client=("127.0.0.1", 10)),
            headers={"Authorization": "Bearer " + secret},
        ) as client:
            resp = await client.get("/v1/operations")
            self.assertEqual(resp.status_code, 200)
            http_rows = {op["name"]: op for op in resp.json()["operations"]}
        self.assertEqual(set(http_rows), set(core_rows))
        for name, r in core_rows.items():
            self.assertEqual(http_rows[name]["inputSchema"], r["inputSchema"], name)
            self.assertEqual(http_rows[name]["read_only"], r["read_only"], name)

        # 2. MCP transport
        from mcp import types
        mcp_tools = {
            t["name"]: types.Tool(
                name=t["name"],
                description=t["description"],
                inputSchema=t["inputSchema"],
                annotations=types.ToolAnnotations(readOnlyHint=t["read_only"], openWorldHint=False),
            )
            for t in catalog()
        }
        self.assertEqual(set(mcp_tools), set(core_rows))
        for name, r in core_rows.items():
            self.assertEqual(mcp_tools[name].inputSchema, r["inputSchema"], name)
            self.assertEqual(mcp_tools[name].annotations.readOnlyHint, r["read_only"], name)

        # 3. JSON CLI batch_input validation including @last chaining
        plan = [
            {"operation": "create_document", "args": {"width_mm": 160, "height_mm": 100}},
            {"operation": "create_rectangle", "args": {"doc_id": "@last", "x_mm": 10, "y_mm": 10, "width_mm": 30, "height_mm": 20}},
            {"operation": "clone_shape", "args": {"doc_id": "@last", "shape_id": "@last", "offset_x_mm": 40, "offset_y_mm": 0}},
            {"operation": "set_outline_arrow", "args": {"doc_id": "@last", "shape_id": "@last", "start_arrow": 1}},
            {"operation": "extrude_shape", "args": {"doc_id": "@last", "shape_id": "@last", "depth": 10}},
            {"operation": "clear_effect", "args": {"doc_id": "@last", "shape_id": "@last", "effect": "all"}},
            {"operation": "distort_shape", "args": {"doc_id": "@last", "shape_id": "@last", "distort_type": "push_pull"}},
            {"operation": "diff_page", "args": {"doc_id": "@last", "action": "snapshot"}},
            {"operation": "select_shapes", "args": {"doc_id": "@last", "action": "all"}},
            {"operation": "zoom_view", "args": {"doc_id": "@last", "target": "page"}},
        ]
        self.assertEqual(len(batch_input(plan, True)), len(plan))

        # 4. AXI CLI paginated operations + schema for all 19 new ops
        axi_items = []
        total = None
        for offset in (0, 100):
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "corelx.axi", "operations", "--offset", str(offset), "--limit", "100", "--format", "json"],
                cwd=ROOT, encoding="utf-8", capture_output=True, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            page_data = json.loads(proc.stdout)
            total = page_data["total"]
            axi_items.extend(page_data["items"])
        self.assertEqual(total, 141)
        axi_names = {item["name"]: item["access"] for item in axi_items}
        self.assertEqual(set(axi_names), set(core_rows))
        for name, r in core_rows.items():
            self.assertEqual(axi_names[name], "read" if r["read_only"] else "write", name)
        for op in sorted(V11_OPS):
            sproc = subprocess.run(
                [sys.executable, "-B", "-m", "corelx.axi", "schema", op, "--full", "--format", "json"],
                cwd=ROOT, encoding="utf-8", capture_output=True, timeout=30,
            )
            self.assertEqual(sproc.returncode, 0, (op, sproc.stderr))
            schema_data = json.loads(sproc.stdout)
            self.assertEqual(schema_data["name"], op)
            self.assertEqual(schema_data["schema"], core_rows[op]["inputSchema"], op)


if __name__ == "__main__":
    unittest.main()
