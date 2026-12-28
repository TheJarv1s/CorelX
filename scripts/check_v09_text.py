"""Live CorelDRAW v26 verification for the 8 v0.9.0 text & typography operations.

Run strictly sequentially with exclusive CorelX COM access.
All outputs and artifacts are written under test-output/v0.9-text/.
"""
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
import shutil
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from corelx.draw import Draw, bounds, items
from corelx.editing import color_values
from corelx.model import Fault
from corelx.service import Service
from corelx.vectors import doc_to_mm

OUT_DIR = ROOT / "test-output" / "v0.9-text"


def sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def close_doc_quietly(doc):
    try:
        doc.Dirty = False
        doc.Close()
    except Exception:
        pass


def close_service(svc: Service):
    draw = svc.adapter
    try:
        for rec in reversed(list(svc.documents.values())):
            close_doc_quietly(rec.doc)
        svc.documents.clear()
        svc.adapter = None
    finally:
        if draw is not None:
            try:
                draw.lease.Close()
            except Exception:
                pass


def pick_font(installed: list[str], candidates: list[str]) -> str:
    lookup = {f.casefold(): f for f in installed}
    for cand in candidates:
        if cand.casefold() in lookup:
            return lookup[cand.casefold()]
    raise RuntimeError(f"None of candidate fonts {candidates} found in installed fonts.")


def build_fixture(fixture_path: Path, base_font: str, ot_font: str) -> Path:
    """Create a synthetic CDR fixture with base text and curve shapes for v0.9.0 live checks."""
    draw = Draw("activate")
    app = draw.app
    doc = draw.create(240, 200)
    try:
        page = doc.ActivePage
        layer = doc.ActiveLayer

        # 1. Curve arc for fit_text_to_path (open cubic curve)
        curve = app.CreateCurve(doc)
        sp = curve.CreateSubPath(page.LeftX + 20, page.TopY - 40)
        sp.AppendCurveSegment2(
            page.LeftX + 120, page.TopY - 40,
            page.LeftX + 50, page.TopY - 15,
            page.LeftX + 90, page.TopY - 15,
        )
        arc = layer.CreateCurve(curve)
        arc.Name = "path_arc"
        arc.Outline.Width = 0.3
        arc.Outline.Color.RGBAssign(80, 80, 180)

        # 2. Artistic Cyrillic text for fit_text_to_path
        t_fit = layer.CreateArtisticText(
            page.LeftX + 20, page.TopY - 60,
            "Привет, мир CorelX 2025!",
        )
        t_fit.Text.Story.Font = base_font
        t_fit.Text.Story.Size = 14
        t_fit.Name = "art_fit"

        # 3. Multiline Artistic Cyrillic text for convert_text_kind
        t_conv = layer.CreateArtisticText(
            page.LeftX + 20, page.TopY - 85,
            "Первая строка   с пробелами\rВторая строка кириллицы",
        )
        t_conv.Text.Story.Font = base_font
        t_conv.Text.Story.Size = 12
        t_conv.Name = "art_convert"

        # 4. Multiline Paragraph Cyrillic text for format_text_range
        t_fmt = layer.CreateParagraphText(
            page.LeftX + 135, page.TopY - 15, page.LeftX + 230, page.TopY - 65,
            "Начало текста\rСредний фрагмент кириллицы\rФинал строки",
        )
        t_fmt.Text.Story.Font = base_font
        t_fmt.Text.Story.Size = 11
        t_fmt.Name = "para_format"
        t_fmt.Fill.ApplyUniformFill(app.CreateRGBColor(20, 20, 20))

        # 5. Multi-paragraph text for set_paragraph_spacing
        t_space = layer.CreateParagraphText(
            page.LeftX + 15, page.TopY - 105, page.LeftX + 115, page.TopY - 185,
            "Первый абзац для проверки интерлиньяжа и отступов в CorelDRAW.\r"
            "Второй абзац получает индивидуальные отступы и интервалы.\r"
            "Третий абзац остаётся контрольным для проверки границ.",
        )
        t_space.Text.Story.Font = base_font
        t_space.Text.Story.Size = 10
        t_space.Name = "para_spacing"

        # 6. Paragraph text for vertical alignment, bullets, drop cap
        t_effects = layer.CreateParagraphText(
            page.LeftX + 130, page.TopY - 75, page.LeftX + 230, page.TopY - 140,
            "Первый пункт списка с кириллическим текстом для проверки.\r"
            "Второй пункт списка для проверки маркеров и буквицы.",
        )
        t_effects.Text.Story.Font = base_font
        t_effects.Text.Story.Size = 10
        t_effects.Name = "para_effects"

        # 7. OpenType text (Calibri/Cambria) for set_opentype_features
        t_ot = layer.CreateArtisticText(
            page.LeftX + 130, page.TopY - 160,
            "Office 12345 fi fl Small Caps",
        )
        t_ot.Text.Story.Font = ot_font
        t_ot.Text.Story.Size = 14
        t_ot.Name = "art_opentype"

        # 8. Overflowing tiny paragraph frame for convert_text_kind rejection
        long_text = ("Переполнение текстового фрейма CorelDRAW " * 18).strip()
        t_over = layer.CreateParagraphText(
            page.LeftX + 130, page.TopY - 170, page.LeftX + 165, page.TopY - 185,
            long_text,
        )
        t_over.Text.Story.Font = base_font
        t_over.Text.Story.Size = 12
        t_over.Name = "para_overflow"

        # 9. Small paragraph frame + empty second frame to test linked frames rejection
        t_link1 = layer.CreateParagraphText(
            page.LeftX + 175, page.TopY - 170, page.LeftX + 200, page.TopY - 185,
            "Связанный текст первого фрейма и продолжение во второй фрейм цепочки.",
        )
        t_link1.Text.Story.Font = base_font
        t_link1.Text.Story.Size = 10
        t_link1.Name = "para_link_1"
        t_link2 = layer.CreateParagraphText(
            page.LeftX + 205, page.TopY - 170, page.LeftX + 230, page.TopY - 185,
            "",
        )
        t_link2.Text.Story.Font = base_font
        t_link2.Text.Story.Size = 10
        t_link2.Name = "para_link_2"

        doc.SaveAs(str(fixture_path), draw.cdr_options())
        assert fixture_path.is_file(), "Fixture CDR was not saved."
        return fixture_path
    finally:
        close_doc_quietly(doc)
        draw.lease.Close()


def run_checks():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Probe installed fonts once via Service before building fixture
    probe_svc = Service(write=False, activate=True, discard=True, root=OUT_DIR)
    try:
        installed = probe_svc.installed_fonts()
        base_font = pick_font(installed, ["Arial", "Calibri", "Tahoma", "Times New Roman"])
        alt_font = pick_font(installed, ["Georgia", "Cambria", "Times New Roman", "Verdana", "Calibri"])
        if alt_font.casefold() == base_font.casefold():
            alt_font = pick_font([f for f in installed if f.casefold() != base_font.casefold()],
                                 ["Georgia", "Cambria", "Calibri", "Verdana", "Times New Roman"])
        ot_font = pick_font(installed, ["Calibri", "Cambria", "Georgia", "Constantia", "Arial"])
        supported_ot_tags = sorted(str(t) for t in (probe_svc.draw.app.GetSupportedOpenTypeFeatures() or ()))
    finally:
        close_service(probe_svc)

    fixture_path = OUT_DIR / "fixture.cdr"
    build_fixture(fixture_path, base_font, ot_font)
    fixture_sha = sha256_file(fixture_path)

    report = {
        "fixture": str(fixture_path),
        "fixture_sha256": fixture_sha,
        "fonts": {
            "base_font": base_font,
            "alt_font": alt_font,
            "ot_font": ot_font,
            "installed_count": len(installed),
            "supported_ot_count": len(supported_ot_tags),
        },
        "operations": {},
        "undo": {},
        "save_reopen": {},
        "ok": False,
    }

    svc = Service(write=True, activate=True, discard=True, root=OUT_DIR, cdr_file=fixture_path)
    try:
        health_before = svc.execute("health", {})
        report["health_before"] = health_before

        def open_fresh():
            res = svc.execute("open_template_copy", {"asset": "local-cdr"})
            state = {"doc_id": res["doc_id"], "revision": res["revision"]}
            tree = svc.execute("document_tree", state)
            ids = {s["name"]: s["shape_id"] for s in tree["pages"][0]["shapes"] if s.get("name")}
            rec = svc.documents[res["doc_id"]]
            return state, ids, rec

        def call_op(state, op, **kwargs):
            res = svc.execute(op, {**state, **kwargs})
            state["revision"] = res["revision"]
            return res

        def expect_fault(state, op, expected_codes, **kwargs):
            if isinstance(expected_codes, str):
                expected_codes = {expected_codes}
            try:
                call_op(state, op, **kwargs)
            except Fault as exc:
                assert exc.code in expected_codes, f"{op}: expected {expected_codes}, got {exc.code}: {exc}"
                return exc.code, str(exc)
            raise AssertionError(f"{op}: expected Fault {expected_codes}, but call succeeded")

        def find_native(rec, sid):
            for s in items(rec.doc.ActivePage.Shapes):
                if s.StaticID == sid:
                    return s
            # Also search inside groups in case an operation creates one
            for s in items(rec.doc.ActivePage.Shapes):
                if s.Type == 7:
                    for child in items(s.Shapes):
                        if child.StaticID == sid:
                            return child
            raise AssertionError(f"Native shape {sid} not found")

        def close_one(state):
            doc_id = state["doc_id"]
            rec = svc.documents.pop(doc_id)
            close_doc_quietly(rec.doc)

        # ------------------------------------------------------------------
        # 1. fit_text_to_path
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_text = ids["art_fit"]
            sid_path = ids["path_arc"]
            native_text = find_native(rec, sid_text)
            before_text = native_text.Text.Story.Text
            before_box = list(bounds(page, native_text))

            r_fit = call_op(
                state, "fit_text_to_path",
                shape_id=sid_text, path_id=sid_path,
                distance_from_path_mm=3.5, offset_mm=12.0,
                orientation="rotate", placement="center", vert_placement="baseline",
            )
            assert r_fit["fitted_to_path"] is True, r_fit
            assert r_fit["text_type"] == "artistic_fitted", r_fit
            assert r_fit["path_id"] == sid_path, r_fit
            assert isclose(r_fit["distance_from_path_mm"], 3.5, abs_tol=0.05), r_fit
            assert isclose(r_fit["offset_mm"], 12.0, abs_tol=0.05), r_fit
            assert r_fit["placement"] == "center", r_fit
            assert r_fit["vert_placement"] == "baseline", r_fit

            # Native readback
            assert int(native_text.Text.Type) == 2, native_text.Text.Type
            eff = native_text.Effects.TextOnPathEffect
            assert eff is not None, "TextOnPathEffect is None"
            tp = eff.TextOnPath
            assert tp.Path.StaticID == sid_path
            assert isclose(doc_to_mm(rec.doc, tp.DistanceFromPath), 3.5, abs_tol=0.05)
            assert isclose(doc_to_mm(rec.doc, tp.Offset), 12.0, abs_tol=0.05)
            assert int(tp.Placement) == 2
            assert int(tp.VertPlacement) == 1
            assert native_text.Text.Story.Text == before_text
            after_box = list(bounds(page, native_text))
            assert all(isclose(a, b, abs_tol=0.05) for a, b in zip(after_box, r_fit["bounds_mm"])), (after_box, r_fit["bounds_mm"])
            assert not all(isclose(a, b, abs_tol=0.5) for a, b in zip(before_box, after_box)), (before_box, after_box)

            # Atomic Undo check
            rec.doc.Undo()
            assert int(native_text.Text.Type) == 0, f"Expected Text.Type==0 after Undo, got {native_text.Text.Type}"
            assert getattr(native_text.Effects, "TextOnPathEffect", None) is None
            assert native_text.Text.Story.Text == before_text
            report["undo"]["fit_text_to_path"] = "PASS"
            report["operations"]["fit_text_to_path"] = {
                "status": "PASS",
                "text_type": r_fit["text_type"],
                "distance_from_path_mm": round(r_fit["distance_from_path_mm"], 3),
                "offset_mm": round(r_fit["offset_mm"], 3),
                "placement": r_fit["placement"],
                "vert_placement": r_fit["vert_placement"],
                "bounds_mm": [round(v, 2) for v in r_fit["bounds_mm"]],
                "cyrillic_preserved": native_text.Text.Story.Text == before_text,
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 2. convert_text_kind (round-trip + 3 rejection guards + Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_conv = ids["art_convert"]
            native_conv = find_native(rec, sid_conv)
            orig_story = native_conv.Text.Story.Text
            assert bool(native_conv.Text.IsArtisticText) is True

            # Artistic -> Paragraph (v26.2 translates artistic \r breaks into soft \x0b breaks)
            r_to_para = call_op(state, "convert_text_kind", shape_id=sid_conv, target="paragraph")
            assert r_to_para["changed"] is True and r_to_para["is_artistic"] is False, r_to_para
            assert r_to_para["text_type"] == "paragraph", r_to_para
            assert r_to_para["text"].replace("\x0b", "\r") == orig_story
            assert native_conv.Text.Story.Text == r_to_para["text"]
            assert bool(native_conv.Text.IsArtisticText) is False

            # Paragraph -> Artistic (round-trip restores exact \r breaks)
            r_to_art = call_op(state, "convert_text_kind", shape_id=sid_conv, target="artistic")
            assert r_to_art["changed"] is True and r_to_art["is_artistic"] is True, r_to_art
            assert r_to_art["text_type"] == "artistic", r_to_art
            assert r_to_art["text"] == orig_story and native_conv.Text.Story.Text == orig_story
            assert bool(native_conv.Text.IsArtisticText) is True

            # Atomic Undo: undo para->art, then art->para
            rec.doc.Undo()
            assert bool(native_conv.Text.IsArtisticText) is False
            assert native_conv.Text.Story.Text.replace("\x0b", "\r") == orig_story
            rec.doc.Undo()
            assert bool(native_conv.Text.IsArtisticText) is True and native_conv.Text.Story.Text == orig_story
            # Resync revision after raw Undo by opening a fresh doc for rejection guards
            report["undo"]["convert_text_kind"] = "PASS"
        finally:
            close_one(state)

        # Rejection guards for convert_text_kind
        state, ids, rec = open_fresh()
        try:
            # 2a. Reject IsFittedToPath
            call_op(state, "fit_text_to_path", shape_id=ids["art_fit"], path_id=ids["path_arc"])
            err_fitted = expect_fault(state, "convert_text_kind", "FRAME", shape_id=ids["art_fit"], target="paragraph")

            # 2b. Reject linked chain (Frames.Count > 1)
            call_op(state, "link_text_frames", shape_id=ids["para_link_1"], target_id=ids["para_link_2"], mode="link")
            native_link1 = find_native(rec, ids["para_link_1"])
            assert native_link1.Text.Frames.Count > 1, native_link1.Text.Frames.Count
            err_linked = expect_fault(state, "convert_text_kind", "FRAME", shape_id=ids["para_link_1"], target="artistic")

            # 2c. Reject Overflow
            native_over = find_native(rec, ids["para_overflow"])
            assert bool(native_over.Text.Overflow) is True, "Fixture para_overflow is not overflowing!"
            err_overflow = expect_fault(state, "convert_text_kind", "FRAME", shape_id=ids["para_overflow"], target="artistic")

            report["operations"]["convert_text_kind"] = {
                "status": "PASS",
                "roundtrip_preserved": True,
                "story_repr": repr(orig_story),
                "rejected_fitted": err_fitted[0],
                "rejected_linked": err_linked[0],
                "rejected_overflow": err_overflow[0],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 3. format_text_range (middle Cyrillic range + boundary preservation + bad font + Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_fmt = ids["para_format"]
            native_fmt = find_native(rec, sid_fmt)
            full_text = native_fmt.Text.Story.Text
            target_word = "фрагмент"
            start = full_text.index(target_word)
            end = start + len(target_word)
            assert start > 0 and end < len(full_text)

            # Capture BEFORE formatting outside [start, end)
            pre_before = native_fmt.Text.Range(0, start)
            post_before = native_fmt.Text.Range(end, len(full_text))
            orig_font = pre_before.Font
            orig_size = float(pre_before.Size)
            orig_bold = bool(pre_before.Bold)
            orig_italic = bool(pre_before.Italic)
            orig_under = int(pre_before.Underline)
            orig_strike = int(pre_before.Strikethru)
            orig_fill = color_values(pre_before.Fill.UniformColor) if pre_before.Fill.Type == 1 else None

            # Verify nonexistent font rejected
            err_font = expect_fault(
                state, "format_text_range", "FONT",
                shape_id=sid_fmt, start=start, end=end, font="NoSuchFontCorelX999",
            )

            # Format middle range only
            r_fmt = call_op(
                state, "format_text_range",
                shape_id=sid_fmt, start=start, end=end,
                bold=True, italic=True, underline="single_thin", strikethru="single_thick",
                size_pt=16.0, font=alt_font, fill={"r": 210, "g": 30, "b": 40},
            )
            assert r_fmt["text"] == target_word, r_fmt
            assert r_fmt["bold"] is True and r_fmt["italic"] is True, r_fmt
            assert r_fmt["underline"] == "single_thin" and r_fmt["strikethru"] == "single_thick", r_fmt
            assert isclose(r_fmt["size_pt"], 16.0, abs_tol=0.02), r_fmt
            assert r_fmt["font"].casefold() == alt_font.casefold(), r_fmt
            assert r_fmt["fill"] == {"r": 210, "g": 30, "b": 40}, r_fmt

            # MANDATORY: Verify full text unchanged AND chars BEFORE start and AFTER end untouched
            assert native_fmt.Text.Story.Text == full_text, "Full text was modified!"
            from corelx.text_ops import _read_range_fill
            for label, r_start, r_end in (("before", 0, start), ("after", end, len(full_text))):
                rng = native_fmt.Text.Range(r_start, r_end)
                assert rng.Font.casefold() == orig_font.casefold(), (label, rng.Font, orig_font)
                assert isclose(float(rng.Size), orig_size, abs_tol=0.02), (label, rng.Size, orig_size)
                assert bool(rng.Bold) == orig_bold, (label, rng.Bold, orig_bold)
                assert bool(rng.Italic) == orig_italic, (label, rng.Italic, orig_italic)
                assert int(rng.Underline) == orig_under, (label, rng.Underline, orig_under)
                assert int(rng.Strikethru) == orig_strike, (label, rng.Strikethru, orig_strike)
                obs_fill = _read_range_fill(native_fmt.Text, r_start, rng)
                assert obs_fill == orig_fill, (label, obs_fill, orig_fill)

            # Atomic Undo check
            rec.doc.Undo()
            mid_undone = native_fmt.Text.Range(start, end)
            assert mid_undone.Font.casefold() == orig_font.casefold()
            assert isclose(float(mid_undone.Size), orig_size, abs_tol=0.02)
            assert bool(mid_undone.Bold) == orig_bold and bool(mid_undone.Italic) == orig_italic
            assert int(mid_undone.Underline) == orig_under and int(mid_undone.Strikethru) == orig_strike
            report["undo"]["format_text_range"] = "PASS"
            report["operations"]["format_text_range"] = {
                "status": "PASS",
                "range": [start, end],
                "target_word": target_word,
                "applied_font": r_fmt["font"],
                "before_after_preserved": True,
                "full_text_preserved": True,
                "rejected_bad_font": err_font[0],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 4. set_paragraph_spacing (paragraph_index + whole Story + percent_char_height & pt + Artistic indent rejection + Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_sp = ids["para_spacing"]
            native_sp = find_native(rec, sid_sp)
            p1_before_line = float(native_sp.Text.Story.Paragraphs.Item(1).LineSpacing)
            p1_before_left = doc_to_mm(rec.doc, native_sp.Text.Story.Paragraphs.Item(1).LeftIndent)

            # Reject indents on Artistic text
            err_art_indent = expect_fault(
                state, "set_paragraph_spacing", "SHAPE_TYPE",
                shape_id=ids["art_convert"], first_line_indent_mm=5.0,
            )

            # 4a. Specific paragraph_index=2 with pt + indents
            r_p2 = call_op(
                state, "set_paragraph_spacing",
                shape_id=sid_sp, paragraph_index=2,
                line_spacing_type="pt", line_spacing=15.0,
                para_before=4.0, para_after=6.0,
                first_line_indent_mm=6.0, left_indent_mm=3.0, right_indent_mm=2.0,
            )
            assert r_p2["line_spacing_type"] == "pt" and isclose(r_p2["line_spacing"], 15.0, abs_tol=0.05), r_p2
            assert isclose(r_p2["para_before"], 4.0, abs_tol=0.05) and isclose(r_p2["para_after"], 6.0, abs_tol=0.05), r_p2
            assert isclose(r_p2["first_line_indent_mm"], 6.0, abs_tol=0.02), r_p2
            assert isclose(r_p2["left_indent_mm"], 3.0, abs_tol=0.02), r_p2
            assert isclose(r_p2["right_indent_mm"], 2.0, abs_tol=0.02), r_p2
            # Verify paragraph 1 was untouched
            assert isclose(float(native_sp.Text.Story.Paragraphs.Item(1).LineSpacing), p1_before_line, abs_tol=0.05)
            assert isclose(doc_to_mm(rec.doc, native_sp.Text.Story.Paragraphs.Item(1).LeftIndent), p1_before_left, abs_tol=0.02)

            # 4b. Whole Story with partial params (para_before omitted -> tests v26.2 -1.0 sentinel fix)
            r_partial = call_op(
                state, "set_paragraph_spacing",
                shape_id=sid_sp,
                line_spacing_type="pt", line_spacing=16.0, para_after=5.0,
            )
            assert r_partial["line_spacing_type"] == "pt" and isclose(r_partial["line_spacing"], 16.0, abs_tol=0.05), r_partial
            assert isclose(r_partial["para_after"], 5.0, abs_tol=0.05), r_partial
            for idx in (1, 2, 3):
                assert isclose(float(native_sp.Text.Story.Paragraphs.Item(idx).LineSpacing), 16.0, abs_tol=0.05)

            # 4c. Whole Story with percent_char_height + indents
            r_all = call_op(
                state, "set_paragraph_spacing",
                shape_id=sid_sp,
                line_spacing_type="percent_char_height", line_spacing=125.0,
                para_before=20.0, para_after=35.0,
                first_line_indent_mm=4.0, left_indent_mm=1.5, right_indent_mm=1.0,
            )
            assert r_all["line_spacing_type"] == "percent_char_height" and isclose(r_all["line_spacing"], 125.0, abs_tol=0.05), r_all
            assert isclose(r_all["para_before"], 20.0, abs_tol=0.05) and isclose(r_all["para_after"], 35.0, abs_tol=0.05), r_all
            assert isclose(r_all["first_line_indent_mm"], 4.0, abs_tol=0.02), r_all
            assert isclose(r_all["left_indent_mm"], 1.5, abs_tol=0.02), r_all
            assert isclose(r_all["right_indent_mm"], 1.0, abs_tol=0.02), r_all

            # Atomic Undo (3 operations)
            rec.doc.Undo()
            assert isclose(float(native_sp.Text.Story.Paragraphs.Item(2).LineSpacing), 16.0, abs_tol=0.05)
            rec.doc.Undo()
            assert isclose(float(native_sp.Text.Story.Paragraphs.Item(2).LineSpacing), 15.0, abs_tol=0.05)
            rec.doc.Undo()
            assert isclose(float(native_sp.Text.Story.Paragraphs.Item(2).LineSpacing), p1_before_line, abs_tol=0.05)
            assert isclose(doc_to_mm(rec.doc, native_sp.Text.Story.Paragraphs.Item(2).LeftIndent), p1_before_left, abs_tol=0.02)
            report["undo"]["set_paragraph_spacing"] = "PASS"
            report["operations"]["set_paragraph_spacing"] = {
                "status": "PASS",
                "para2_pt": {
                    "line_spacing": r_p2["line_spacing"],
                    "para_before": r_p2["para_before"],
                    "para_after": r_p2["para_after"],
                    "indents_mm": [round(r_p2["first_line_indent_mm"], 2), round(r_p2["left_indent_mm"], 2), round(r_p2["right_indent_mm"], 2)],
                },
                "story_percent": {
                    "line_spacing": r_all["line_spacing"],
                    "para_before": r_all["para_before"],
                    "para_after": r_all["para_after"],
                    "indents_mm": [round(r_all["first_line_indent_mm"], 2), round(r_all["left_indent_mm"], 2), round(r_all["right_indent_mm"], 2)],
                },
                "rejected_artistic_indent": err_art_indent[0],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 5. set_text_frame_alignment (top, center, bottom, full + Artistic rejection + Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_ef = ids["para_effects"]
            native_ef = find_native(rec, sid_ef)
            initial_va = int(native_ef.Text.Frame.VerticalAlignment)

            err_art_va = expect_fault(
                state, "set_text_frame_alignment", "SHAPE_TYPE",
                shape_id=ids["art_convert"], alignment="center",
            )

            expected_enum = {"top": 0, "center": 1, "bottom": 2, "full": 3}
            tested_va = []
            for align in ("center", "bottom", "full", "top"):
                res_va = call_op(state, "set_text_frame_alignment", shape_id=sid_ef, alignment=align)
                assert res_va["vertical_alignment"] == align, res_va
                assert int(native_ef.Text.Frame.VerticalAlignment) == expected_enum[align]
                tested_va.append(align)

            # Undo back to initial
            for _ in range(4):
                rec.doc.Undo()
            assert int(native_ef.Text.Frame.VerticalAlignment) == initial_va
            report["undo"]["set_text_frame_alignment"] = "PASS"
            report["operations"]["set_text_frame_alignment"] = {
                "status": "PASS",
                "alignments_verified": tested_va,
                "rejected_artistic": err_art_va[0],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 6. set_opentype_features (Story + [start, end), on & off, unsupported tag rejection + Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_ot = ids["art_opentype"]
            native_ot = find_native(rec, sid_ot)
            ot_text = native_ot.Text.Story.Text

            # Pick tags confirmed in App.GetSupportedOpenTypeFeatures()
            supported_set = set(supported_ot_tags)
            desired_tags = [t for t in ("liga", "onum", "tnum", "smcp") if t in supported_set]
            assert len(desired_tags) >= 2, f"Too few desired OT tags supported: {desired_tags}"

            # Reject unsupported tag
            bad_tag = "zzzz"
            assert bad_tag not in supported_set
            err_bad_tag = expect_fault(
                state, "set_opentype_features", "OPENTYPE",
                shape_id=sid_ot, features={bad_tag: 1},
            )

            # Story enable & disable
            story_tags = desired_tags[:2]
            r_ot_on = call_op(
                state, "set_opentype_features",
                shape_id=sid_ot, features={t: 1 for t in story_tags},
            )
            for t in story_tags:
                assert r_ot_on["features"][t] == 1 and int(native_ot.Text.Story.GetOpenTypeFeature(t)) == 1

            r_ot_off = call_op(
                state, "set_opentype_features",
                shape_id=sid_ot, features={t: 0 for t in story_tags},
            )
            for t in story_tags:
                assert r_ot_off["features"][t] == 0 and int(native_ot.Text.Story.GetOpenTypeFeature(t)) == 0

            # Range [start, end) enable & disable
            range_tags = desired_tags[2:4] if len(desired_tags) >= 4 else desired_tags[:2]
            rng_start = ot_text.index("12345")
            rng_end = rng_start + len("12345")
            r_ot_rng_on = call_op(
                state, "set_opentype_features",
                shape_id=sid_ot, start=rng_start, end=rng_end,
                features={t: 1 for t in range_tags},
            )
            native_rng = native_ot.Text.Range(rng_start, rng_end)
            for t in range_tags:
                assert r_ot_rng_on["features"][t] == 1 and int(native_rng.GetOpenTypeFeature(t)) == 1

            r_ot_rng_off = call_op(
                state, "set_opentype_features",
                shape_id=sid_ot, start=rng_start, end=rng_end,
                features={t: 0 for t in range_tags},
            )
            for t in range_tags:
                assert r_ot_rng_off["features"][t] == 0 and int(native_rng.GetOpenTypeFeature(t)) == 0

            # Undo: undo range_off -> range should be ON again, then undo range_on -> OFF
            rec.doc.Undo()
            for t in range_tags:
                assert int(native_ot.Text.Range(rng_start, rng_end).GetOpenTypeFeature(t)) == 1
            rec.doc.Undo()
            for t in range_tags:
                assert int(native_ot.Text.Range(rng_start, rng_end).GetOpenTypeFeature(t)) == 0
            report["undo"]["set_opentype_features"] = "PASS"
            report["operations"]["set_opentype_features"] = {
                "status": "PASS",
                "font": ot_font,
                "story_tags": story_tags,
                "range_tags": range_tags,
                "rejected_unsupported_tag": err_bad_tag[0],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 7. set_bullets (enabled=True without font, mixed-font without font, explicit font, enabled=False, Artistic rejection, Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_ef = ids["para_effects"]
            native_ef = find_native(rec, sid_ef)

            # Reject on Artistic text
            err_art_bul = expect_fault(
                state, "set_bullets", "SHAPE_TYPE",
                shape_id=ids["art_convert"], enabled=True,
            )

            # 7a. Call WITHOUT explicit font on uniform-font paragraph
            r_bul_nofont = call_op(
                state, "set_bullets",
                shape_id=sid_ef, enabled=True,
                symbol="\u2022", size_pt=11.0, baseline_shift_pt=0.5,
                horizontal_position_mm=4.5, hanging_indent=True,
            )
            assert r_bul_nofont["enabled"] is True and r_bul_nofont["effect"] == "bullet", r_bul_nofont
            assert int(native_ef.Text.Story.Effect) == 1
            assert native_ef.Text.Story.BulletSymbol == "\u2022"
            assert bool(native_ef.Text.Story.BulletHangingIndent) is True
            assert isclose(doc_to_mm(rec.doc, native_ef.Text.Story.BulletHorizontalPosition), 4.5, abs_tol=0.05)

            # 7b. Disable bullets
            r_bul_off = call_op(state, "set_bullets", shape_id=sid_ef, enabled=False)
            assert r_bul_off["enabled"] is False and r_bul_off["effect"] == "none", r_bul_off
            assert int(native_ef.Text.Story.Effect) == 0

            # 7c. Make paragraph mixed-font so rng.Font == "" -> tests empty BSTR handling in ApplyBulletEffect
            call_op(state, "format_text_range", shape_id=sid_ef, start=0, end=6, font=alt_font)
            mixed_font_val = native_ef.Text.Story.Font
            r_bul_mixed = call_op(
                state, "set_bullets",
                shape_id=sid_ef, enabled=True,
                symbol="-", horizontal_position_mm=3.0, hanging_indent=False,
            )
            assert r_bul_mixed["enabled"] is True and int(native_ef.Text.Story.Effect) == 1, r_bul_mixed
            assert bool(native_ef.Text.Story.BulletHangingIndent) is False

            # Atomic Undo on set_bullets (undoing mixed bullet restores Effect==0)
            rec.doc.Undo()
            assert int(native_ef.Text.Story.Effect) == 0, native_ef.Text.Story.Effect
            report["undo"]["set_bullets"] = "PASS"
            report["operations"]["set_bullets"] = {
                "status": "PASS",
                "without_font_resolved": r_bul_nofont["font"],
                "mixed_story_font_raw": repr(mixed_font_val),
                "mixed_without_font_resolved": r_bul_mixed["font"],
                "horizontal_position_mm": round(r_bul_nofont["horizontal_position_mm"], 2),
                "hanging_indent_true_and_false": True,
                "disabled_effect_0": True,
                "rejected_artistic": err_art_bul[0],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 8. set_drop_cap (enabled=True, readback Effect==2 & DropCap*, enabled=False, Artistic rejection, Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_ef = ids["para_effects"]
            native_ef = find_native(rec, sid_ef)

            err_art_dc = expect_fault(
                state, "set_drop_cap", "SHAPE_TYPE",
                shape_id=ids["art_convert"], enabled=True,
            )

            r_dc_on = call_op(
                state, "set_drop_cap",
                shape_id=sid_ef, enabled=True, paragraph_index=1,
                lines_dropped=3, distance_from_text_mm=1.8, hanging_indent=True,
            )
            p1 = native_ef.Text.Story.Paragraphs.Item(1)
            assert r_dc_on["enabled"] is True and r_dc_on["effect"] == "drop_cap", r_dc_on
            assert int(p1.Effect) == 2
            assert int(p1.DropCapLinesDropped) == 3 and r_dc_on["lines_dropped"] == 3
            assert isclose(doc_to_mm(rec.doc, p1.DropCapDistanceFromText), 1.8, abs_tol=0.05)
            assert bool(p1.DropCapHangingIndent) is True and r_dc_on["hanging_indent"] is True

            r_dc_off = call_op(state, "set_drop_cap", shape_id=sid_ef, enabled=False, paragraph_index=1)
            assert r_dc_off["enabled"] is False and r_dc_off["effect"] == "none", r_dc_off
            assert int(p1.Effect) == 0

            # Atomic Undo: undo disable -> Effect==2, undo enable -> Effect==0
            rec.doc.Undo()
            assert int(p1.Effect) == 2 and int(p1.DropCapLinesDropped) == 3
            rec.doc.Undo()
            assert int(p1.Effect) == 0
            report["undo"]["set_drop_cap"] = "PASS"
            report["operations"]["set_drop_cap"] = {
                "status": "PASS",
                "lines_dropped": r_dc_on["lines_dropped"],
                "distance_from_text_mm": round(r_dc_on["distance_from_text_mm"], 3),
                "hanging_indent": r_dc_on["hanging_indent"],
                "disabled_effect_0": True,
                "rejected_artistic": err_art_dc[0],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 9. Combined save_as -> open_template_copy (with Service.check_template)
        #    containing fit_text_to_path, format_text_range, set_bullets, set_drop_cap
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            # 1) fit_text_to_path
            call_op(
                state, "fit_text_to_path",
                shape_id=ids["art_fit"], path_id=ids["path_arc"],
                distance_from_path_mm=2.5, offset_mm=10.0,
                placement="center", vert_placement="baseline",
            )
            # 2) format_text_range
            native_fmt = find_native(rec, ids["para_format"])
            fmt_story = native_fmt.Text.Story.Text
            fmt_word = "фрагмент"
            fmt_s = fmt_story.index(fmt_word)
            fmt_e = fmt_s + len(fmt_word)
            call_op(
                state, "format_text_range",
                shape_id=ids["para_format"], start=fmt_s, end=fmt_e,
                bold=True, italic=True, underline="single_thin",
                size_pt=15.0, font=alt_font, fill={"r": 180, "g": 20, "b": 30},
            )
            # 3) set_bullets on para_spacing
            call_op(
                state, "set_bullets",
                shape_id=ids["para_spacing"], enabled=True,
                symbol="\u2022", horizontal_position_mm=4.0, hanging_indent=True,
            )
            # 4) set_drop_cap on para_effects paragraph 1
            call_op(
                state, "set_drop_cap",
                shape_id=ids["para_effects"], enabled=True, paragraph_index=1,
                lines_dropped=3, distance_from_text_mm=1.5, hanging_indent=False,
            )

            saved = call_op(state, "save_as", stem="v09-text-combined")
            saved_path = Path(saved["path"])
            assert saved_path.is_file()
            saved_sha = saved["sha256"]
            close_one(state)
        except Exception:
            if state["doc_id"] in svc.documents:
                close_one(state)
            raise
    finally:
        close_service(svc)

    # Reopen via a fresh Service pointed at saved_path as local-cdr so Service.check_template runs!
    reopen_svc = Service(write=True, activate=True, discard=True, root=OUT_DIR, cdr_file=saved_path)
    try:
        reopened = reopen_svc.execute("open_template_copy", {"asset": "local-cdr"})
        r_state = {"doc_id": reopened["doc_id"], "revision": reopened["revision"]}
        r_rec = reopen_svc.documents[reopened["doc_id"]]
        # Explicitly confirm check_template passes cleanly
        Service.check_template(r_rec.doc)

        def find_native_reopen(rec, sid):
            for s in items(rec.doc.ActivePage.Shapes):
                if s.StaticID == sid:
                    return s
            for s in items(rec.doc.ActivePage.Shapes):
                if s.Type == 7:
                    for child in items(s.Shapes):
                        if child.StaticID == sid:
                            return child
            raise AssertionError(f"Native shape {sid} not found in reopened doc")

        tree_after = reopen_svc.execute("document_tree", r_state)
        r_ids = {s["name"]: s["shape_id"] for s in tree_after["pages"][0]["shapes"] if s.get("name")}

        # Verify fit_text_to_path survived
        r_fit_shape = find_native_reopen(r_rec, r_ids["art_fit"])
        assert int(r_fit_shape.Text.Type) == 2
        assert r_fit_shape.Effects.TextOnPathEffect is not None
        assert isclose(doc_to_mm(r_rec.doc, r_fit_shape.Effects.TextOnPathEffect.TextOnPath.DistanceFromPath), 2.5, abs_tol=0.05)
        assert "Привет" in r_fit_shape.Text.Story.Text

        # Verify format_text_range survived
        r_fmt_shape = find_native_reopen(r_rec, r_ids["para_format"])
        assert r_fmt_shape.Text.Story.Text == fmt_story
        r_mid = r_fmt_shape.Text.Range(fmt_s, fmt_e)
        assert bool(r_mid.Bold) is True and bool(r_mid.Italic) is True
        assert r_mid.Font.casefold() == alt_font.casefold()
        assert isclose(float(r_mid.Size), 15.0, abs_tol=0.02)
        r_pre = r_fmt_shape.Text.Range(0, fmt_s)
        assert bool(r_pre.Bold) is False and r_pre.Font.casefold() == base_font.casefold()

        # Verify set_bullets survived
        r_bul_shape = find_native_reopen(r_rec, r_ids["para_spacing"])
        r_bul_paras = r_bul_shape.Text.Story.Paragraphs
        assert r_bul_paras.Count == 3
        assert all(int(r_bul_paras.Item(i).Effect) == 1 for i in range(1, r_bul_paras.Count + 1))
        assert r_bul_shape.Text.Story.BulletSymbol == "\u2022"
        assert bool(r_bul_shape.Text.Story.BulletHangingIndent) is True

        # Verify set_drop_cap survived
        r_dc_shape = find_native_reopen(r_rec, r_ids["para_effects"])
        r_dc_p1 = r_dc_shape.Text.Story.Paragraphs.Item(1)
        assert int(r_dc_p1.Effect) == 2
        assert int(r_dc_p1.DropCapLinesDropped) == 3
        assert isclose(doc_to_mm(r_rec.doc, r_dc_p1.DropCapDistanceFromText), 1.5, abs_tol=0.05)

        assert sha256_file(saved_path) == saved_sha
        close_doc_quietly(reopen_svc.documents.pop(reopened["doc_id"]).doc)

        report["save_reopen"] = {
            "status": "PASS",
            "saved_path": str(saved_path),
            "saved_sha256": saved_sha,
            "check_template_passed": True,
            "fit_text_to_path_persisted": True,
            "format_text_range_persisted": True,
            "bullets_persisted": True,
            "drop_cap_persisted": True,
        }

        assert sha256_file(fixture_path) == fixture_sha, "Fixture CDR was modified!"
        health_after = reopen_svc.execute("health", {})
        report["health_after"] = health_after
        assert health_after["documents"] == 0, f"Expected 0 open documents, got {health_after['documents']}"
        report["ok"] = True
    finally:
        close_service(reopen_svc)

    report_path = OUT_DIR / "report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    try:
        run_checks()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
