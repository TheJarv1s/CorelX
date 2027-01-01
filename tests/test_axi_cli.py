import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def cli(*args, cwd=ROOT, stdin=None):
    return subprocess.run([sys.executable, "-B", "-m", "corelx.axi", *args],
                          cwd=cwd, input=stdin, encoding="utf-8", capture_output=True,
                          env={**__import__("os").environ, "PYTHONPATH": str(ROOT),
                               "PYTHONUTF8": "1"}, timeout=30)

def document(*args, **kw):
    p = cli(*args, "--format", "json", **kw)
    return p, json.loads(p.stdout)

class AxiContract(unittest.TestCase):
    def test_version_fast_path(self):
        for flag in ("-v", "-V", "--version"):
            p = cli(flag)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertRegex(p.stdout.strip(), r"^\d+\.\d+\.\d+$")
            self.assertEqual(p.stderr, "")

    def test_catalog_page_fields_and_count(self):
        p, d = document("operations", "--limit", "3")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(d["total"], 141)
        self.assertEqual(d["count"], 3)
        self.assertEqual(set(d["items"][0]), {"name", "access", "description"})
        self.assertIn("help", d)
        p, d = document("operations", "--query", "impose_grid", "--fields", "name,access")
        self.assertEqual(d["total"], 1)
        self.assertEqual(d["items"], [{"name": "impose_grid", "access": "write"}])

    def test_empty_unknown_and_schema(self):
        p, d = document("operations", "--query", "not-a-real-op")
        self.assertEqual((p.returncode, d["total"], d["items"]), (0, 0, []))
        p, d = document("operations", "--lim", "1")
        self.assertEqual((p.returncode, d["error"]["code"]), (2, "INVALID_USAGE"))
        p, d = document("schema", "create_document", "--full")
        self.assertEqual(p.returncode, 0)
        self.assertIn("width_mm", d["schema"]["properties"])
        p = cli("schema", "--help")
        self.assertEqual(p.returncode, 0)
        self.assertIn("--full", p.stdout)

    def test_toon_is_real_lossless_output(self):
        import toon_format
        p = cli("operations", "--limit", "8")
        self.assertEqual(p.returncode, 0, p.stderr)
        decoded = toon_format.loads(p.stdout)
        self.assertEqual(decoded["count"], 8)
        self.assertTrue(p.stdout.startswith("ok: true"))
        self.assertIn("items[8]", p.stdout)

    def test_preview_validates_without_com_or_workspace_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = json.dumps([{"operation":"create_document","args":{"width_mm":80,"height_mm":50}},
                               {"operation":"save_as","args":{"doc_id":"@last","stem":"proof"}}])
            p, d = document("batch", "--stdin", cwd=tmp, stdin=plan)
            self.assertEqual((p.returncode, d["mode"], d["count"]), (0, "preview", 2))
            self.assertFalse((Path(tmp)/".corelx-axi").exists())
            p, d = document("batch", "--stdin", "--confirm", cwd=tmp, stdin=plan)
            self.assertEqual((p.returncode, d["error"]["code"]), (2, "KEY_REQUIRED"))
            self.assertFalse((Path(tmp)/".corelx-axi").exists())
            p, d = document("batch", "--stdin", cwd=tmp, stdin='[{"operation":"fake","args":{}}]')
            self.assertEqual(p.returncode, 2)

    def test_read_refuses_owned_handle_and_bad_flags_before_com(self):
        p, d = document("read", "create_document")
        self.assertEqual((p.returncode, d["error"]["code"]), (2, "READ_ONLY"))
        p, d = document("read", "inspect_owned_shape", "--args", '{"doc_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","revision":0,"shape_id":1}')
        self.assertEqual((p.returncode, d["error"]["code"]), (2, "SESSION"))
        p, d = document("documents", "--offset", "-1")
        self.assertEqual((p.returncode, d["error"]["code"]), (2, "INVALID"))

    def test_ledger_replay_conflict_unknown(self):
        from corelx.axi_receipts import Receipts, ReceiptError
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Receipts(Path(tmp)/".corelx-axi")
            self.assertIsNone(ledger.reserve("req", "hash"))
            with self.assertRaisesRegex(ReceiptError, "Inspect"):
                ledger.reserve("req", "hash")
            with self.assertRaisesRegex(ReceiptError, "different"):
                ledger.reserve("req", "other")
            ledger.finish("req", {"ok": True, "steps": []})
            self.assertEqual(ledger.reserve("req", "hash"), {"ok":True,"steps":[]})

    def test_setup_idempotent_when_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, d = document("setup", "--target", "skill", cwd=tmp)
            self.assertEqual(p.returncode, 0, p.stdout)
            self.assertEqual(d["mode"], "preview")
            self.assertFalse((Path(tmp)/".agents").exists())
            p, d = document("setup", "--target", "skill", "--confirm", cwd=tmp)
            self.assertEqual(p.returncode, 0, p.stdout)
            skill = Path(tmp)/".agents"/"skills"/"corelx-axi"/"SKILL.md"
            self.assertTrue(skill.exists())
            self.assertIn("corelx-axi", skill.read_text(encoding="utf-8"))
            before = skill.read_bytes()
            p, d = document("setup", "--target", "skill", "--confirm", cwd=tmp)
            self.assertEqual(p.returncode, 0)
            self.assertEqual(skill.read_bytes(), before)

class AdditionalAxiContract(unittest.TestCase):
    def test_version_cannot_silently_ignore_extra_flags(self):
        p,d=document("--version","--bogus")
        self.assertEqual((p.returncode,d["error"]["code"]),(2,"INVALID_USAGE"))

    def test_exact_flags_error_lists_subcommand_flags(self):
        p, d = document("operations", "--lim", "1")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--limit", d["error"]["message"])
        self.assertIn("--fields", d["error"]["message"])

    def test_preview_rejects_ignored_revision_and_shows_parameters(self):
        plan = [{"operation":"create_document","args":{"width_mm":80,"height_mm":50}},
                {"operation":"save_as","args":{"doc_id":"@last","revision":99,"stem":"proof"}}]
        p, d = document("batch","--stdin",stdin=json.dumps(plan))
        self.assertEqual(p.returncode,2)
        p, d = document("batch","--stdin",stdin=json.dumps(plan[:1]))
        self.assertEqual(p.returncode,0)
        self.assertEqual(d["steps"][0]["args"],plan[0]["args"])

    def test_full_escape_and_unicode_toon(self):
        from types import SimpleNamespace
        from corelx.axi_commands import render_report
        from toon_format import dumps, loads
        raw={"ok":True,"text":"Русский, colon: hello\n"*200,"items":list(range(220))}
        d=render_report(raw,SimpleNamespace(full=False))
        self.assertLess(len(d["text"]),len(raw["text"]))
        self.assertEqual(d["truncated"][0]["total_chars"],len(raw["text"]))
        self.assertEqual(d["truncated"][1]["total_items"],220)
        self.assertEqual(loads(dumps(render_report(raw,SimpleNamespace(full=True)))),raw)

    def test_concurrent_reservations_fail_closed(self):
        from concurrent.futures import ThreadPoolExecutor
        from corelx.axi_receipts import Receipts, ReceiptError
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/".corelx-axi"
            ledger=Receipts(root)
            def reserve(_):
                try:
                    return ledger.reserve("same","body")
                except ReceiptError as exc:
                    return exc.code
            with ThreadPoolExecutor(max_workers=8) as pool:
                results=list(pool.map(reserve,range(16)))
            self.assertEqual(results.count(None),1)
            self.assertEqual(results.count("OUTCOME_UNKNOWN"),15)

    def test_hook_merge_repair_and_no_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings=Path(tmp)/".claude"/"settings.local.json"
            settings.parent.mkdir()
            existing={"hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"other-tool"}]}]},"env":{"OTHER":"value"}}
            settings.write_text(json.dumps(existing),encoding="utf-8")
            for _ in range(2):
                p,d=document("setup","--target","claude-code","--confirm",cwd=tmp)
                self.assertEqual(p.returncode,0,p.stdout)
            modified=json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(modified["env"],existing["env"])
            self.assertEqual(modified["hooks"]["SessionStart"][0],existing["hooks"]["SessionStart"][0])
            self.assertEqual(len(modified["hooks"]["SessionStart"]),2)
            managed=modified["hooks"]["SessionStart"][1]["hooks"][0]
            self.assertIn(" context --hook-json",managed["command"])

    def test_hook_output_and_opencode_variant_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=cli("context","--hook-json",cwd=tmp)
            self.assertEqual(p.returncode,0,p.stderr)
            h=json.loads(p.stdout)["hookSpecificOutput"]
            self.assertEqual(h["hookEventName"],"SessionStart")
            self.assertIn("operations: 141",h["additionalContext"])
            self.assertFalse((Path(tmp)/".corelx-axi").exists())
            p,d=document("setup","--target","opencode","--confirm",cwd=tmp)
            self.assertEqual(p.returncode,0)
            p,d=document("setup","--target","opencode-v1","--confirm",cwd=tmp)
            self.assertEqual((p.returncode,d["error"]["code"]),(2,"CONFIG"))


if __name__ == "__main__":
    unittest.main()
