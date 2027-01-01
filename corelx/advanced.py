from . import bitmap_ops, cdr_edits, color_ops, diagnostics, geometry, layout, object_ops, publication, graphics, vectors, effects, editorial, shaping, sheet, text_ops


HANDLERS = {fn.__name__: fn for fn in (
    shaping.set_frame_columns, shaping.set_drop_shadow, shaping.set_envelope,
    editorial.extend_text_frame, editorial.set_text_tracking, editorial.set_gradient_stops,
    effects.skew_shape, effects.create_blend, effects.set_blend_steps, effects.set_overprint,
    effects.create_contour_effect, effects.set_lens_effect,
    vectors.outline_to_object_copy, vectors.break_apart_curve_copy, vectors.define_symbol,
    vectors.place_symbol, vectors.set_symbol_fill,
    vectors.reverse_curve, vectors.join_subpaths, vectors.reduce_nodes_copy,
    vectors.remove_overlaps_copy, vectors.insert_curve_node, vectors.set_bezier_handles,
    vectors.round_curve_corners, vectors.create_boundary_copy,
    graphics.create_guide, graphics.create_angled_guide, graphics.format_word, graphics.export_svg,
    geometry.create_polygon, geometry.create_spiral, geometry.create_grid_boxes,
    geometry.create_dimension, geometry.create_connector,
    layout.mirror_shape, layout.set_rectangle_corners, layout.convert_to_curves_copy,
    layout.repeat_shapes, layout.set_rotation_center,
    sheet.sort_named_groups, layout.document_tree, layout.create_layer, layout.move_to_layer, layout.group_shapes,
    layout.ungroup_shapes, layout.arrange_shapes, layout.name_shape, layout.import_asset,
    layout.powerclip, layout.add_page, layout.activate_page, layout.create_paragraph,
    layout.format_text, layout.inspect_nodes, layout.move_node, layout.boolean_shapes,
    layout.offset_contour, layout.gradient_fill, layout.set_transparency, layout.set_pen_style,
    layout.rasterize_copy, layout.bitmap_effect_copy, publication.preflight_document,
    publication.publish_pdf, publication.publish_series, publication.replace_fields,
)}
HANDLERS.update(diagnostics.HANDLERS)
HANDLERS.update(cdr_edits.HANDLERS)
HANDLERS.update(text_ops.HANDLERS)
HANDLERS.update(color_ops.HANDLERS)
HANDLERS.update(bitmap_ops.HANDLERS)
HANDLERS.update(object_ops.HANDLERS)
DESCRIPTIONS = {name: fn.__doc__ for name, fn in HANDLERS.items()}
DESCRIPTIONS.update(convert_colors=object_ops.convert_colors.__doc__,
                    list_arrowheads=object_ops.list_arrowheads.__doc__,
                    create_contour_effect="Create a live interactive contour effect on a plain vector shape or artistic text. Note: in to_center mode, CorelDRAW computes the step count automatically from shape geometry and offset_mm, ignoring the passed steps value.",
                    create_dimension="Create a native editable linear (horizontal, vertical, slanted) or angular dimension (type 14) on the active page. Note: CorelDRAW v26.2 COM ignores formatting parameters (prefix, suffix, precision, show_units, boxed_text) and uses document defaults.",
                    impose_grid="Copy pages onto separate editable CDR sheets at original scale. Explicit row-major slots and counterclockwise rotation.",
                    list_assets="List approved session asset IDs and kinds, including saved CDR templates.",
                    list_fonts="Search installed Corel fonts by substring and paginate the matches.",
                    open_template_copy="Clone a CDR returned by save_as, or a saved local CDR approved by the operator via --cdr-file or manifest ID.",
                    set_spot_color="Apply a fixed-palette, named spot, or registration color to fill, outline, or both on a vector or text shape. Note: in by_name mode, palette_identifier expects a CorelDRAW palette GUID (PaletteIdentifier, e.g. fc6ccd74-10a8-4152-8901-a51facb47785 for PANTONE Coated), not a display name.")
