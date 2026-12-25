import unittest
from types import SimpleNamespace
from pydantic import ValidationError

from corelx.cdr_edits import (MODELS, HANDLERS, layer_changes, moved_order, page_name_preserved,
                              shifted_boxes, check_fit_size, check_trim, command_group,
                              missing_split_character, check_clip_members, verify_page_objects)
from corelx.model import Fault

DOC = {"doc_id": "a" * 32, "revision": 0}


class RoadmapCdrTests(unittest.TestCase):
    def model(self, name, **args):
        return MODELS[name].model_validate({**DOC, **args})

    def test_strict_owned_models_and_handlers(self):
        names = {"extract_powerclip_copy", "reposition_powerclip_content", "fit_text_to_frame",
                 "link_text_frames", "resize_page", "move_page", "set_layer_state", "reorder_layer"}
        self.assertEqual(set(MODELS), names)
        self.assertEqual(set(HANDLERS), names)
        for name, model in MODELS.items():
            schema = model.model_json_schema()
            self.assertFalse(schema["additionalProperties"], name)
            self.assertTrue({"doc_id", "revision"} <= set(schema["required"]), name)
        with self.assertRaises(ValidationError):
            self.model("resize_page", page=2, width_mm=-10, height_mm=50)
        with self.assertRaises(ValidationError):
            self.model("fit_text_to_frame", shape_id=1, min_size_pt=0)
        with self.assertRaises(ValidationError):
            self.model("link_text_frames", shape_id=1, target_id=1, mode="link")
        with self.assertRaises(ValidationError):
            self.model("reorder_layer", layer_name="A", reference_layer="A", position="below")
        with self.assertRaises(ValidationError):
            self.model("set_layer_state", layer_name="A")
        with self.assertRaises(ValidationError):
            self.model("set_layer_state", layer_name="A", visible=1)
        with self.assertRaises(ValidationError):
            self.model("reposition_powerclip_content", shape_id=1, offset_x_mm=float("inf"), offset_y_mm=0)
        with self.assertRaises(ValidationError):
            self.model("extract_powerclip_copy", shape_id=1, arbitrary_path="unexpected.cdr")

    def test_shift_mm_down_and_preserve_sizes(self):
        self.assertEqual(shifted_boxes([(3, 5, 6, 8), (9, 2, 1, 2)], 4, -2),
                         [(7, 3, 6, 8), (13, 0, 1, 2)])

    def test_trim_rejects_artwork_outside_page(self):
        check_trim([(0, 0, 32, 30), (10, 4, 4, 3)], 32, 30)
        for box in ((-1, 0, 2, 2), (0, 0, 33, 2), (0, 29, 1, 2)):
            with self.assertRaises(Fault) as failed:
                check_trim([box], 32, 30)
            self.assertEqual(failed.exception.code, "BOUNDS")

    def test_fit_never_enlarges_or_violates_floor(self):
        self.assertEqual(check_fit_size(9.5, 14, 9), 9.5)
        for invalid in (8, 15, 0, float("nan")):
            with self.assertRaises(Fault):
                check_fit_size(invalid, 14, 9)
        with self.assertRaises(Fault):
            check_fit_size(7, 7, 8)

    def test_local_layer_state_guard_checks_active_layer(self):
        a = self.model("set_layer_state", layer_name="A", printable=False)
        self.assertEqual(layer_changes(a, active=True), {"Printable": False})
        a = self.model("set_layer_state", layer_name="A", visible=False, editable=False)
        self.assertEqual(layer_changes(a, active=False), {"Visible": False, "Editable": False})
        with self.assertRaises(Fault) as failed:
            layer_changes(a, active=True)
        self.assertEqual(failed.exception.code, "CONTEXT")

    def test_mutation_failure_is_never_recoverable_as_plain_fault(self):
        actions = []
        doc = SimpleNamespace(BeginCommandGroup=lambda label: actions.append("begin"),
                              EndCommandGroup=lambda: actions.append("end"))
        with self.assertRaises(Fault) as failed:
            with command_group(doc, "mutation"):
                raise Fault("VERIFY", "unexpected readback")
        self.assertEqual(failed.exception.code, "MUTATION_UNCERTAIN")
        self.assertEqual(actions, ["begin", "end"])

    def test_native_unlink_single_character_repair_is_exact(self):
        self.assertEqual(missing_split_character("A. B", "A.", "B"), " ")
        self.assertEqual(missing_split_character("A.", "A", ""), ".")
        self.assertEqual(missing_split_character("ABC", "A", "BC"), "")
        for left, right in (("A", "D"), ("AB", "ABC"), ("AX", "C")):
            with self.assertRaises(Fault):
                missing_split_character("ABC", left, right)

    def test_nested_clip_or_effect_is_rejected_before_mutation(self):
        def obj(clip=None, effects=0):
            return SimpleNamespace(Locked=False, PowerClip=clip, Effects=SimpleNamespace(Count=effects))
        check_clip_members([(obj(), 1, 1, None, "clip")])
        for member in (obj(clip=object()), obj(effects=1)):
            with self.assertRaises(Fault):
                check_clip_members([(member, 1, 1, None, "clip")])

    def test_page_reorder_detects_geometry_parent_and_id_changes(self):
        expected = [(1, 7, None, "page", "Group", "Art", (4, 5, 6, 8)),
                    (2, 1, 1, "group", "Child", "Art", (5, 6, 3, 4))]
        verify_page_objects(expected, expected, positions=True, preserve_ids=True)
        for changed in (
            [(1, 7, None, "page", "Group", "Art", (7, 5, 6, 8)), expected[1]],
            [expected[0], (2, 1, 99, "group", "Child", "Art", (5, 6, 3, 4))],
            [expected[0], (3, 1, 1, "group", "Child", "Art", (5, 6, 3, 4))],
        ):
            with self.assertRaises(Fault):
                verify_page_objects(changed, expected, positions=True, preserve_ids=True)

    def test_native_order_model_for_pages_and_layers(self):
        self.assertEqual(moved_order(["A","B","C","D"], 0, 2), ["B","C","A","D"])
        self.assertEqual(moved_order(["A","B","C","D"], 3, 0), ["D","A","B","C"])
        self.assertEqual(moved_order(["A","B"], 1, 1), ["A","B"])

    def test_move_page_allows_default_renumbering_but_rejects_unexpected_renames(self):
        self.assertTrue(page_name_preserved("Alpha", 1, "Alpha", 2))
        self.assertTrue(page_name_preserved("Page 1", 1, "Page 2", 2))
        self.assertTrue(page_name_preserved("Страница 1", 1, "Страница 3", 3))
        self.assertTrue(page_name_preserved("Page 10", 10, "Page 2", 2))
        self.assertTrue(page_name_preserved("Cover 1", 1, "Cover 1", 2))
        self.assertFalse(page_name_preserved("Alpha", 1, "Beta", 2))
        self.assertFalse(page_name_preserved("Page 1", 1, "Page 3", 2))
        self.assertFalse(page_name_preserved("Page 1", 1, "Page 2", 1))
        self.assertFalse(page_name_preserved("Page 11", 1, "Page 12", 2))


if __name__ == "__main__":
    unittest.main()
