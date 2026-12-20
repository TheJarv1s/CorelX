"""Six acceptance scenarios, including independent checks on the exported artifacts."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops, ImageStat
from pypdf import PdfReader


SUITE_READ = {"list_assets", "list_fonts", "document_tree", "preflight_document", "inspect_nodes"}
SUITE_WRITE = {"create_layer", "move_to_layer", "group_shapes", "ungroup_shapes", "arrange_shapes",
               "import_asset", "open_template_copy", "name_shape", "powerclip", "add_page",
               "activate_page", "create_paragraph", "format_text", "move_node", "boolean_shapes",
               "offset_contour", "gradient_fill", "set_transparency", "set_pen_style", "rasterize_copy",
               "bitmap_effect_copy", "replace_fields", "publish_pdf", "publish_series",
               "set_rectangle_corners", "mirror_shape", "convert_to_curves_copy",
               "format_word", "create_guide", "export_svg", "outline_to_object_copy",
               "break_apart_curve_copy", "define_symbol", "place_symbol", "set_symbol_fill",
               "skew_shape", "create_blend", "set_blend_steps", "set_overprint",
               "extend_text_frame", "set_text_tracking", "set_gradient_stops",
               "set_frame_columns", "set_drop_shadow", "set_envelope"}


async def suite_checks(session, outcomes):
    with TemporaryDirectory() as folder:
        root = Path(folder)
        Image.new("RGB", (240, 160), (10, 70, 180)).save(root / "photo.png")
        (root / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="60" height="50" viewBox="0 0 60 50"><path fill="#ad4422" d="M0 0 L60 15 L20 50 Z"/></svg>')
        (root / "assets.json").write_text(json.dumps({"photo": "photo.png", "logo": "logo.svg"}))
        hashes = [sha256(f.read_bytes()).digest() for f in sorted(root.iterdir())]
        async with session(True, outcomes, {"CORELX_ASSET_MANIFEST": str(root / "assets.json")}) as call:
            for name in sorted(SUITE_READ | SUITE_WRITE):
                await call(name, {"invalid": True}, "INVALID")
            health = await call("health", {})
            assert (await call("list_assets", {}))["assets"] == {"photo": ".png", "logo": ".svg"}
            assert "Arial" in (await call("list_fonts", {"query": "Arial"}))["fonts"]
            state = {}

            async def tool(operation, /, **args):
                result = await call(operation, {**state, **args})
                state["revision"] = result["revision"]
                return result

            async def fresh():
                doc = await call("create_document", {"width_mm": 100, "height_mm": 70})
                state.update(doc_id=doc["doc_id"], revision=0)

            async def rect(x, y, w=10, h=10):
                return (await tool("create_rectangle", x_mm=x, y_mm=y, width_mm=w, height_mm=h))["shape_id"]

            await fresh()
            ids = [await rect(5, 5), (await tool("create_ellipse", x_mm=20, y_mm=7, width_mm=10, height_mm=9))["shape_id"],
                   (await tool("create_text", x_mm=50, y_mm=9, text="Item"))["shape_id"]]
            alignment = await tool("arrange_shapes", shape_ids=ids, mode="top", reference="first")
            assert all(abs(r["bounds_mm"][1] - 5) < .02 for r in alignment["objects"])
            spaced = (await tool("arrange_shapes", shape_ids=ids, mode="space_x", reference="extent"))["objects"]
            boxes = [r["bounds_mm"] for r in spaced]
            assert abs((boxes[1][0]-boxes[0][0]-boxes[0][2]) - (boxes[2][0]-boxes[1][0]-boxes[1][2])) < .02
            group = await tool("group_shapes", shape_ids=ids)
            assert set(group["members"]) == set(ids)
            assert set((await tool("ungroup_shapes", shape_id=group["shape_id"]))["members"]) == set(ids)
            group = await tool("group_shapes", shape_ids=ids)
            await tool("create_layer", name="Cards")
            assert (await tool("move_to_layer", shape_id=group["shape_id"], name="Cards"))["layer"] == "Cards"
            template = await tool("save_as", stem="template")
            original = sha256(Path(template["path"]).read_bytes()).digest()
            copy = await call("open_template_copy", {"asset": template["template_asset"]})
            state.update(doc_id=copy["doc_id"], revision=0)
            tree = await tool("document_tree")
            assert sum(row["relation"] == "group" for row in tree["pages"][0]["shapes"]) == 3
            pic = await tool("import_asset", asset="photo", x_mm=4, y_mm=30, width_mm=24, height_mm=16)
            logo = await tool("import_asset", asset="logo", x_mm=60, y_mm=30, width_mm=12, height_mm=10)
            assert pic["type"] == 5 and logo["type"] != 5
            frame = await rect(6, 32, 18, 12)
            assert pic["shape_id"] in (await tool("powerclip", shape_id=pic["shape_id"], target_id=frame))["members"]
            rejected_dpi = await tool("preflight_document", minimum_dpi=600)
            assert any(r["shape_id"] == pic["shape_id"] and r["issue"] == "linked_or_low_dpi"
                       for r in rejected_dpi["issues"])
            card = await tool("save_as", stem="card")
            assert original == sha256(Path(template["path"]).read_bytes()).digest()

            await fresh()
            panel = await rect(4, 5, 40, 20)
            await call("create_guide", {**state, "orientation": "horizontal", "position_mm": 80}, "BOUNDS")
            guide = await tool("create_guide", orientation="vertical", position_mm=7)
            assert abs(guide["position_mm"] - 7) < .02 and not guide["printable"]
            label = await tool("create_text", x_mm=4, y_mm=45, text="Item Item")
            await call("format_word", {**state, "shape_id": label["shape_id"], "word": "Item",
                                       "occurrence": 3, "bold": True}, "NOT_FOUND")
            word = await tool("format_word", shape_id=label["shape_id"], word="Item", occurrence=2, italic=True)
            assert word["italic"] and word["word"] == "Item"
            pic_svg = await tool("export_svg", shape_id=panel, stem="panel")
            assert pic_svg["size_mm"] == [40, 20]
            await call("export_svg", {**state, "stem": "panel"}, "EXISTS")
            await rect(60, 10, 4, 4)  # Keep a different shape selected before editing the panel.
            await call("set_rectangle_corners", {**state, "shape_id": panel, "radius_mm": 14, "style": "round"}, "GEOMETRY")
            for style in ("chamfer", "scallop", "round"):
                corners = await tool("set_rectangle_corners", shape_id=panel, radius_mm=4, style=style)
                assert all(abs(n - 4) < .02 for n in corners["radii_mm"])
            outlined = await tool("convert_to_curves_copy", shape_id=panel, x_mm=4, y_mm=30)
            assert outlined["type"] == 3 and outlined["source_id"] == panel and outlined["shape_id"] != panel
            for axis in ("horizontal", "vertical", "both"):
                mirrored = await tool("mirror_shape", shape_id=outlined["shape_id"], axis=axis)
                assert mirrored["bounds_mm"] == outlined["bounds_mm"]
            await call("convert_to_curves_copy", {**state, "shape_id": outlined["shape_id"], "x_mm": 0, "y_mm": 0}, "SHAPE_TYPE")

            await fresh()
            badge = await rect(5, 5, 10, 10)
            await tool("set_outline", shape_id=badge, color=None)
            await call("outline_to_object_copy", {**state, "shape_id": badge, "x_mm": 30, "y_mm": 5}, "OUTLINE")
            await tool("set_outline", shape_id=badge, width_mm=2, color={"r":30,"g":70,"b":110})
            ink = await tool("outline_to_object_copy", shape_id=badge, x_mm=30, y_mm=5)
            assert ink["subpaths"] == 2 and ink["shape_id"] != badge
            pieces = (await tool("break_apart_curve_copy", shape_id=ink["shape_id"]))["parts"]
            assert len(pieces) == 2
            await call("break_apart_curve_copy", {**state, "shape_id": pieces[0]["shape_id"]}, "SUBPATHS")
            first = await tool("define_symbol", name="Pulse", shape_id=badge)
            assert first["type"] == 23 and first["instance_count"] == 1
            await call("define_symbol", {**state, "shape_id": pieces[0]["shape_id"], "name": "Pulse"}, "SYMBOL")
            placement = dict(name="Pulse", x_mm=52, y_mm=18, width_mm=10, height_mm=10)
            await call("place_symbol", {**state, **placement, "name": "Missing"}, "SYMBOL")
            second = await tool("place_symbol", **placement)
            assert second["instance_count"] == 2
            teal = {"r":20,"g":130,"b":105}
            await call("set_symbol_fill", {**state, "name":"Absent", "color":teal}, "SYMBOL")
            assert (await tool("set_symbol_fill", name="Pulse", color=teal))["instance_count"] == 2
            assert (await tool("inspect_owned_shape", shape_id=second["shape_id"]))["symbol"] == "Pulse"

            await fresh()
            outer = await rect(10, 10, 26, 26)
            inner = (await tool("create_ellipse", x_mm=18, y_mm=18, width_mm=8, height_mm=8))["shape_id"]
            for op in ("trim", "weld", "intersect", "combine"):
                result = await tool("boolean_shapes", shape_id=inner, target_id=outer, operation=op)
                assert result["shape_id"] not in (inner, outer)
                if op == "trim":
                    hole = result["shape_id"]
                    assert result["subpaths"] == 2
            nodes = await tool("inspect_nodes", shape_id=hole)
            assert nodes["subpaths"] == 2 and nodes["closed"]
            n = nodes["nodes"][0]
            moved = await tool("move_node", shape_id=hole, node=1, x_mm=n["x_mm"]+1, y_mm=n["y_mm"])
            assert abs(moved["x_mm"] - n["x_mm"] - 1) < .02
            contour = await tool("offset_contour", shape_id=outer, direction="outside", offset_mm=2)
            assert abs(contour["bounds_mm"][2] - 30) < .04
            assert {outer, inner} <= {r["shape_id"] for r in (await tool("document_tree"))["pages"][0]["shapes"]}

            await fresh()
            s = await rect(10, 10, 35, 18)
            colors = {"start": {"r": 240, "g": 10, "b": 10}, "end": {"r": 10, "g": 10, "b": 240}}
            grad = await tool("gradient_fill", shape_id=s, kind="linear", angle_deg=0, **colors)
            assert all(grad[k] == v for k,v in colors.items())
            assert (await tool("set_transparency", shape_id=s, percent=20))["percent"] == 20
            pen = await tool("set_pen_style", shape_id=s, caps="round", join="bevel")
            assert [pen["caps"], pen["join"]] == [1, 2]
            bitmap = await tool("rasterize_copy", shape_id=s, dpi=144, mode="rgb")
            assert bitmap["type"] == 5 and bitmap["dpi"] == [144, 144]
            baseline = await tool("export_preview", stem="before-effect", dpi=96)
            effect = await tool("bitmap_effect_copy", shape_id=bitmap["shape_id"], effect="invert")
            assert effect["shape_id"] != bitmap["shape_id"]
            effects = await tool("save_as", stem="effects")
            preview = await tool("export_preview", stem="effects", dpi=96)
            with Image.open(preview["path"]) as im:
                w, h = im.size
                assert im.getpixel((int(.17*w),int(.25*h))) != im.getpixel((int(.37*w),int(.25*h)))
                with Image.open(baseline["path"]) as source:
                    diff = ImageChops.difference(im.convert("RGB"), source.convert("RGB"))
                    assert max(ImageStat.Stat(diff).mean) > 1
            copy = await call("open_template_copy", {"asset": effects["template_asset"]})
            state.update(doc_id=copy["doc_id"], revision=0)
            rendered = await tool("export_preview", stem="reopened", dpi=96)
            with Image.open(preview["path"]) as expected, Image.open(rendered["path"]) as actual:
                diff = ImageChops.difference(expected.convert("RGB"), actual.convert("RGB"))
                mean_change = ImageStat.Stat(diff).mean
                assert max(mean_change) < 1, mean_change
            tree = (await tool("document_tree"))["pages"][0]["shapes"]
            bitmap_id = next(r["shape_id"] for r in tree if r["type"] == 5)
            poster = await tool("bitmap_effect_copy", shape_id=bitmap_id, effect="posterize", levels=4)
            assert poster["type"] == 5 and poster["shape_id"] != bitmap_id

            await fresh()
            style = dict(font="Arial", size_pt=13, bold=False, italic=False, alignment="left")
            box = dict(x_mm=5, y_mm=5, width_mm=80, height_mm=32)
            heading = await tool("create_paragraph", text="First page", **style, **box)
            assert not heading["overflow"]
            await tool("name_shape", shape_id=heading["shape_id"], name="Title")
            await tool("replace_fields", fields={"Title":"Front page"})
            formatted = await tool("format_text", shape_id=heading["shape_id"], **{**style,"bold":True,"alignment":"center"})
            assert formatted["bold"] and formatted["alignment"] == 3
            await tool("add_page", width_mm=95, height_mm=65, name="Second")
            await tool("create_paragraph", text="Second page", **style, **box)
            assert (await tool("activate_page", page=1))["page"] == 1
            report = await tool("preflight_document", minimum_dpi=120)
            assert report["pages"] == 2 and "Arial" in report["fonts"] and not report["issues"]
            profile = dict(minimum_dpi=120, rgb_profile=report["rgb_profile"], cmyk_profile=report["cmyk_profile"],
                           color_mode="cmyk", crop_marks=False, bleed_mm=2, embed_fonts=True, text_as_curves=False,
                           pdf_standard="pdf-x4", output_icc_profile=report["cmyk_profile"])
            await call("publish_pdf", {**state,"stem":"reject","profile":{**profile,"rgb_profile":"other"}}, "PROFILE")
            pdf = await tool("publish_pdf", stem="brochure", profile=profile)
            assert pdf["pdfx_marker"] == "PDF/X-4" and pdf["output_conditions"]
            assert report["cmyk_profile"] in pdf["output_icc_profiles"]
            def pages(path):
                return [p.extract_text().strip() for p in PdfReader(path).pages]
            assert pages(pdf["path"]) == ["Front page","Second page"]
            book = await tool("save_as", stem="brochure")
            assert book["pages"] == 2
            rows = [{"stem":"first","fields":{"Title":"Variant A"}},{"stem":"second","fields":{"Title":"Variant B"}}]
            series = await tool("publish_series", rows=rows, profile=profile)
            assert series["complete"]
            for spec, result in zip(rows,series["rows"]):
                assert pages(result["path"]) == [spec["fields"]["Title"],"Second page"]
            assert (await tool("inspect_owned_shape", shape_id=heading["shape_id"]))["text"].strip() == "Front page"
            left, right = await rect(8, 41), await rect(75, 41)
            await call("skew_shape", {**state, "shape_id":right, "axis":"horizontal", "angle_deg":75}, "BOUNDS")
            skew = await tool("skew_shape", shape_id=left, axis="vertical", angle_deg=-45)
            assert all(abs(v-e)<.02 for v,e in zip(skew["bounds_mm"], [8,41,10,20]))
            await call("create_blend", {**state,"shape_id":left,"target_id":left,"steps":2}, "GEOMETRY")
            await tool("set_outline", shape_id=right, color=None)
            await call("set_overprint", {**state,"shape_id":right,"outline":True}, "NO_PAINT")
            ink = dict(c=100,m=0,y=0,k=0)
            await tool("set_fill", shape_id=right, color=ink)
            await tool("set_outline", shape_id=right, color=ink, width_mm=1)
            await tool("set_overprint", shape_id=right, fill=True, outline=True)
            flags = await tool("set_overprint", shape_id=right, fill=False)
            assert not flags["overprint_fill"] and flags["overprint_outline"]
            blend = await tool("create_blend", shape_id=left, target_id=right, steps=3)
            await call("set_blend_steps", {**state,"shape_id":left,"steps":2}, "SHAPE_TYPE")
            updated = await tool("set_blend_steps", shape_id=blend["shape_id"], steps=5)
            assert (updated["start_id"],updated["end_id"],updated["steps"]) == (left,right,5)
            box = dict(x_mm=50,y_mm=45,width_mm=32,height_mm=20)
            next_frame = await tool("extend_text_frame", shape_id=heading["shape_id"], **box)
            assert next_frame["previous_id"] == heading["shape_id"]
            await call("extend_text_frame", {**state,"shape_id":heading["shape_id"],**box}, "FRAME")
            await call("set_text_tracking", {**state,"shape_id":next_frame["shape_id"],"spacing":20}, "SHAPE_TYPE")
            title = await tool("create_text", x_mm=5, y_mm=5, text="Folio")
            track = await tool("set_text_tracking", shape_id=title["shape_id"], spacing=30)
            assert track["bounds_mm"][2] > track["previous_width_mm"]
            bar = await rect(6, 34, 24, 3)
            stops = [{"position":40,"color":{"c":0,"m":100,"y":0,"k":0}}]
            await call("set_gradient_stops", {**state,"shape_id":bar,"stops":stops}, "FILL")
            await tool("gradient_fill", shape_id=bar, kind="linear", angle_deg=0, **colors)
            points = (await tool("set_gradient_stops", shape_id=bar, stops=stops))["gradient_points"]
            assert points[1:-1] == stops
            assert len((await tool("set_gradient_stops", shape_id=bar, stops=[]))["gradient_points"]) == 2
            frame = await tool("create_paragraph", x_mm=4,y_mm=4,width_mm=80,height_mm=20,text="ONE\rTWO",**style)
            fk = {"shape_id":frame["shape_id"]}
            await call("set_frame_columns", {**state,**fk,"columns":3,"gutter_mm":45}, "GEOMETRY")
            columns = await tool("set_frame_columns", **fk,columns=3,gutter_mm=4)
            assert all(abs(w-24)<.02 for w in columns["widths_mm"])
            assert (await tool("set_frame_columns", **fk,columns=1,gutter_mm=0))["gutters_mm"] == []
            shadow = dict(shape_id=bar,offset_x_mm=3,offset_y_mm=2,opacity=60,feather=5,color=ink)
            await call("set_drop_shadow", {**state,**shadow,"offset_x_mm":-60}, "BOUNDS")
            sid = (await tool("set_drop_shadow", **shadow))["shadow_id"]
            changed = await tool("set_drop_shadow", **{**shadow,"opacity":45,"color":{"r":30,"g":40,"b":80}})
            assert changed["shadow_id"]==sid and changed["opacity"]==45
            mark = await rect(32,34,10,8)
            pts = [dict(x_mm=x,y_mm=y) for x,y in [(34,34),(40,34),(42,42),(32,42)]]
            await call("set_envelope", {**state,"shape_id":bar,"corners":pts}, "CONTEXT")
            await tool("set_envelope", shape_id=mark, corners=pts)
            pts[0]["x_mm"]=33
            await tool("set_envelope", shape_id=mark, corners=pts)
            observed = await tool("inspect_owned_shape", shape_id=mark)
            assert len(observed["envelope"]["corners_mm"])==4
        assert hashes == [sha256(f.read_bytes()).digest() for f in sorted(root.iterdir())]
        async with session(False, outcomes) as call:
            assert (await call("health", {})) == health
        return dict(card=card, template=template, effects=effects, preview=preview, preflight=report,
                    reopened_preview=rendered, mean_rgb_change=mean_change, brochure=book, pdf=pdf, series=series)
