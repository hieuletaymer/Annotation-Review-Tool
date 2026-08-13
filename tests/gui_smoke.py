"""Small live-Tk smoke check for focus-sensitive H-key behavior."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ROOT = Path(
    os.environ.get(
        "ANNOTATION_REVIEW_SAMPLE_ROOT",
        PROJECT_ROOT / "FAT_samples",
    )
)
if not SAMPLE_ROOT.is_dir() and (
    PROJECT_ROOT.parent / "FAT_samples"
).is_dir():
    SAMPLE_ROOT = PROJECT_ROOT.parent / "FAT_samples"
sys.path.insert(0, str(PROJECT_ROOT))

from guidezilla_annotator.ui import (
    APP_LOGO_MAX_HEIGHT,
    APP_LOGO_MAX_WIDTH,
    AnnotatorApp,
    COLORS,
    EXPOSURE_KIND_ORDER,
    EXPOSURE_KINDS,
    EXPOSURE_RESELECT_KEY,
    FILTERS,
    NAV_BUTTON_WIDTH,
    QUEUE_CAMERA_COLUMN_WIDTH,
    QUEUE_STATUS_COLUMN_WIDTH,
    QUEUE_TREE_INDENT,
    QUEUE_TREE_ROW_HEIGHT,
    category_options,
    category_title,
    hit_test_boxes,
    is_customer_review_candidate,
    queue_type_options,
    review_tier,
)
from guidezilla_annotator.session import SessionStore
from guidezilla_annotator.single_instance import _restore_existing_window
from guidezilla_annotator.storage import AnnotationStore


def main() -> None:
    if not SAMPLE_ROOT.is_dir():
        raise FileNotFoundError(
            "FAT_samples is unavailable. Set ANNOTATION_REVIEW_SAMPLE_ROOT "
            "to the machine-export sample folder."
        )
    session_temp = tempfile.TemporaryDirectory()
    session_store = SessionStore(Path(session_temp.name) / "session.json")
    root = tk.Tk()
    app = AnnotatorApp(
        root,
        session_store=session_store,
        resume_last_session=False,
    )
    app.open_dataset(SAMPLE_ROOT)
    root.update()

    assert root.title().startswith("Annotation Review ")
    assert "Guidezilla" not in root.title()
    if os.name == "nt":
        assert _restore_existing_window()
    assert app.header_logo_label is not None
    assert app.header_logo_label.winfo_manager() == "pack"
    assert app.header_logo_label.winfo_x() < app.import_button.winfo_x()
    assert app._header_logo_image.width() <= APP_LOGO_MAX_WIDTH
    assert app._header_logo_image.height() <= APP_LOGO_MAX_HEIGHT

    if os.name == "nt":
        root.state("normal")
    root.geometry("1180x720")
    root.update()
    assert app.save_annotation_button.winfo_ismapped()
    assert app.save_annotation_button.winfo_height() > 1
    assert (
        app.save_annotation_button.winfo_rooty()
        + app.save_annotation_button.winfo_height()
        <= root.winfo_rooty() + root.winfo_height()
    )
    footer_y = app.review_footer.winfo_rooty()
    app.review_canvas.yview_moveto(1.0)
    root.update()
    assert app.review_footer.winfo_rooty() == footer_y
    assert app.save_annotation_button.winfo_ismapped()
    app.review_canvas.yview_moveto(0.0)
    root.update()

    assert app.previous_button.winfo_manager() == "pack"
    assert app.next_button.winfo_manager() == "pack"
    assert app.previous_button.master is app.next_button.master
    assert app.previous_button.master.master is app.navigation_row
    assert int(app.previous_button.cget("width")) == NAV_BUTTON_WIDTH
    assert int(app.next_button.cget("width")) == NAV_BUTTON_WIDTH

    tree_style = ttk.Style(root)
    assert int(tree_style.lookup("Treeview", "indent")) == QUEUE_TREE_INDENT
    assert (
        int(tree_style.lookup("Treeview", "rowheight"))
        == QUEUE_TREE_ROW_HEIGHT
    )
    assert (
        int(app.queue_tree.column("cam", "width"))
        == QUEUE_CAMERA_COLUMN_WIDTH
    )
    assert (
        int(app.queue_tree.column("decision", "width"))
        == QUEUE_STATUS_COLUMN_WIDTH
    )

    app.filter_combo.event_generate(
        "<Button-1>",
        x=max(app.filter_combo.winfo_width() - 4, 1),
        y=max(app.filter_combo.winfo_height() // 2, 1),
    )
    root.update()
    popdown = app.filter_combo.tk.call(
        "ttk::combobox::PopdownWindow", str(app.filter_combo)
    )
    assert int(app.filter_combo.tk.call("winfo", "ismapped", popdown)) == 1
    app.filter_combo.tk.call(
        "ttk::combobox::Unpost", str(app.filter_combo)
    )
    assert app.filter_var.get() == "Review Queue"
    assert app.dataset is not None
    expected_review_count = sum(
        is_customer_review_candidate(item) for item in app.dataset.defects
    )
    assert len(app.filtered_items) == expected_review_count
    queue_keys = [
        (review_tier(item), float(item.pass_risk))
        for item in app.filtered_items
    ]
    assert queue_keys == sorted(queue_keys)
    tier_nodes = app.queue_tree.get_children("")
    assert tier_nodes == ("tier_1", "tier_2", "tier_3", "tier_4")
    assert [app.queue_tree.item(node, "text") for node in tier_nodes] == [
        "Tier 1 — Highest priority",
        "Tier 2 — General uncertainty",
        "Tier 3 — Needs attention",
        "Tier 4 — Likely fail review",
    ]
    assert app.queue_sort_var.get() == "Priority"
    queue_options = tuple(app.queue_sort_combo.cget("values"))
    assert queue_options == queue_type_options(app.dataset.defects)
    assert queue_options[0] == "Priority"
    assert app.clear_sort_button.instate(("disabled",))
    assert app.clear_sort_button.master is app.queue_sort_combo.master
    assert not hasattr(app, "history_list")
    assert app.import_button.cget("text") == "Open inspection data"
    assert "Capture " in app.queue_tree.item("defect_0", "text")
    assert " • T" not in app.queue_tree.item("defect_0", "text")
    assert "Capture " in app.selected_status_var.get()
    assert "Trigger " not in app.selected_status_var.get()

    eligible_kind_counts: dict[str, int] = {}
    for item in app.dataset.defects:
        if is_customer_review_candidate(item):
            eligible_kind_counts[item.kind] = (
                eligible_kind_counts.get(item.kind, 0) + 1
            )
    selected_kind = max(
        eligible_kind_counts,
        key=lambda kind: (eligible_kind_counts[kind], category_title(kind)),
    )
    assert eligible_kind_counts[selected_kind] >= 2
    selected_type = category_title(selected_kind)
    app.queue_sort_combo.current(queue_options.index(selected_type))
    app.queue_sort_combo.event_generate("<<ComboboxSelected>>")
    root.update()
    assert app.clear_sort_button.instate(("!disabled",))
    assert app.queue_sort_var.get() == selected_type
    assert all(item.kind == selected_kind for item in app.filtered_items)
    type_priority_keys = [
        (review_tier(item), float(item.pass_risk))
        for item in app.filtered_items
    ]
    assert type_priority_keys == sorted(type_priority_keys)
    selected_filtered_key = app.current_item.key

    app.clear_sort_button.invoke()
    root.update()
    assert app.queue_sort_var.get() == "Priority"
    assert app.clear_sort_button.instate(("disabled",))
    assert app.current_item.key == selected_filtered_key
    assert app.queue_tree.get_children("") == (
        "tier_1",
        "tier_2",
        "tier_3",
        "tier_4",
    )

    assert not app.show_technical_var.get()
    customer_detail = app.detail_text.get("1.0", "end")
    assert "Review task:" in customer_detail
    for forbidden in (
        "Pass risk:",
        "Auto decision:",
        "Production decision:",
        "Detector confidence:",
        "System suggestion:",
        "Machine result:",
    ):
        assert forbidden not in customer_detail
    existing_comment = app.comment_text.get("1.0", "end-1c")
    assert app.root.bind_all("<Control-Shift-KeyPress-D>")
    assert app._toggle_developer_scores() == "break"
    assert app.show_technical_var.get()
    app.render_all()
    score_text = (
        f"Pass risk: {float(app.current_item.pass_risk):.6f}"
        f"\nClear fail: {float(app.current_item.direct_clear_fail):.6f}"
    )
    canvas_text = [
        canvas.itemcget(canvas_item, "text")
        for canvas in app.camera_canvases
        for canvas_item in canvas.find_all()
        if canvas.type(canvas_item) == "text"
    ]
    assert any(score_text in text for text in canvas_text)
    assert "Pass risk:" not in app.detail_text.get("1.0", "end")
    assert app.overlay_hint_var.get().startswith("DEV SCORES ON")
    assert app.comment_text.get("1.0", "end-1c") == existing_comment
    assert app._toggle_developer_scores() == "break"
    assert not app.show_technical_var.get()
    app.render_all()
    canvas_text = [
        canvas.itemcget(canvas_item, "text")
        for canvas in app.camera_canvases
        for canvas_item in canvas.find_all()
        if canvas.type(canvas_item) == "text"
    ]
    assert all("Pass risk:" not in text for text in canvas_text)
    assert app.overlay_hint_var.get() == "Hold H to hide overlays"

    assert app.dataset is not None
    repeated_item = next(
        item
        for item in app.dataset.defects
        if item.defect_id == "scan32_trig45_cam1_exposed_collar_192"
    )
    app.select_item(repeated_item)
    root.update()
    eligible_group = [
        item
        for item in app.related_index.group_for(repeated_item)
        if is_customer_review_candidate(item)
    ]
    assert len(eligible_group) > 1
    assert len(app.related_items) == len(eligible_group)
    assert any(item.key == repeated_item.key for item in app.related_items)
    assert any(
        item.defect_id == "scan32_trig44_cam1_exposed_collar_69"
        for item in app.related_items
    )
    assert all(is_customer_review_candidate(item) for item in app.related_items)
    repeated_index = next(
        index
        for index, item in enumerate(app.related_items)
        if item.key == repeated_item.key
    )
    assert app.related_list.curselection() == (repeated_index,)
    assert "matching detections" in app.related_status_var.get()
    assert app.apply_related_var.get()
    assert app.apply_related_checkbox.instate(("!disabled",))
    assert str(len(eligible_group)) in app.apply_related_text_var.get()
    assert all(
        app.related_list.get(index).startswith("Capture ")
        for index in range(app.related_list.size())
    )

    app.comment_text.insert("1.0", "Comment with h")
    app.comment_text.focus_set()
    root.update()
    input_event = SimpleNamespace(widget=app.comment_text)
    assert app._hide_overlays(input_event) is None
    assert not app.overlays_hidden

    before = app.comment_text.get("1.0", "end-1c")
    canvas_event = SimpleNamespace(widget=app.camera_canvases[0])
    app._clear_input_focus(canvas_event)
    root.update()
    assert root.focus_get() is not app.comment_text
    assert app._hide_overlays(canvas_event) == "break"
    assert app.overlays_hidden
    assert app.comment_text.get("1.0", "end-1c") == before
    assert app._show_overlays(canvas_event) == "break"
    assert not app.overlays_hidden

    app.render_all()
    populated_camera = next(
        camera
        for camera, regions in enumerate(app.canvas_hit_regions, start=1)
        if regions
    )
    regions = app.canvas_hit_regions[populated_camera - 1]
    x1, y1, x2, y2, _item = regions[0]
    click_x = (x1 + x2) / 2
    click_y = (y1 + y2) / 2
    expected, _count = hit_test_boxes(
        regions,
        click_x,
        click_y,
        app.current_item.key if app.current_item else None,
    )
    assert expected is not None
    click_event = SimpleNamespace(
        widget=app.camera_canvases[populated_camera - 1],
        x=click_x,
        y=click_y,
    )
    assert (
        app._on_camera_button_press(click_event, populated_camera) is None
    )
    assert (
        app._on_camera_button_release(click_event, populated_camera) == "break"
    )
    assert app.current_item is not None
    assert app.current_item.key == expected.key

    assert app.dataset is not None
    with tempfile.TemporaryDirectory() as temp_dir:
        app.store = AnnotationStore(
            app.dataset.root,
            project_dir=Path(temp_dir) / "annotations",
        )
        app.filter_combo.current(FILTERS.index("Review Queue"))
        app.filter_combo.event_generate("<<ComboboxSelected>>")
        root.update()

        app.select_item(repeated_item)
        root.update()
        assert app.apply_related_var.get()
        assert app.apply_related_checkbox.instate(("!disabled",))
        assert app.category_var.get() == repeated_item.kind
        app.comment_text.insert("1.0", "One decision for matching views")
        app.severity_buttons["4"].invoke()
        root.update()
        assert app.current_item is not None
        assert app.current_item.key == repeated_item.key
        assert app.save_status_var.get().startswith(
            f"Applied to {len(eligible_group)} matching views"
        )
        for candidate in eligible_group:
            carried = app.store.get(candidate)
            assert carried is not None
            assert carried.customer_defect_type == repeated_item.kind
            assert carried.customer_severity == "4"
            assert carried.comment == "One decision for matching views"
            if candidate.key == repeated_item.key:
                assert carried.review_method == "direct"
                assert carried.carried_from_run_id == ""
                assert carried.carried_from_defect_id == ""
            else:
                assert carried.review_method == "carried_over"
                assert carried.carried_from_run_id == repeated_item.run_key
                assert (
                    carried.carried_from_defect_id
                    == repeated_item.defect_id
                )

        single_item = next(
            item for item in eligible_group if item.key != repeated_item.key
        )
        previous_revisions = {
            item.key: app.store.get(item).revision for item in eligible_group
        }
        app.apply_related_var.set(False)
        app.select_item(single_item)
        root.update()
        app.comment_text.delete("1.0", "end")
        app.comment_text.insert("1.0", "Single-view correction")
        app.severity_buttons["2"].invoke()
        root.update()
        assert app.current_item is not None
        assert app.current_item.key == single_item.key
        assert app.save_status_var.get().startswith("Saved:")
        for candidate in eligible_group:
            saved = app.store.get(candidate)
            assert saved is not None
            expected_revision = previous_revisions[candidate.key]
            if candidate.key == single_item.key:
                assert saved.revision == expected_revision + 1
                assert saved.review_method == "direct"
                assert saved.customer_severity == "2"
                assert saved.comment == "Single-view correction"
            else:
                assert saved.revision == expected_revision
                assert saved.customer_severity == "4"
        app.apply_related_var.set(True)

        assert repeated_item.kind in EXPOSURE_KINDS
        exposure_options = tuple(
            category
            for category in category_options(repeated_item)
            if category in EXPOSURE_KINDS
        )
        assert exposure_options[0] == repeated_item.kind
        assert set(exposure_options) == EXPOSURE_KINDS

        app.select_item(repeated_item)
        root.update()
        assert app.category_var.get() == repeated_item.kind
        reselect_button = app.category_buttons[EXPOSURE_RESELECT_KEY]
        assert reselect_button.cget("text") == (
            f"0  {category_title(repeated_item.kind)} ▾"
        )

        opened_options: list[tuple[str, ...]] = []
        app._open_exposure_reselect_menu = (
            lambda options=None: opened_options.append(
                options or app._exposure_reselect_options(repeated_item)
            )
        )
        zero_event = SimpleNamespace(widget=app.camera_canvases[0], char="0")
        assert app._on_classification_hotkey(zero_event) == "break"
        assert opened_options and set(opened_options[0]) == EXPOSURE_KINDS
        del app._open_exposure_reselect_menu

        reselected_kind = next(
            kind for kind in EXPOSURE_KIND_ORDER if kind != repeated_item.kind
        )
        app.comment_text.delete("1.0", "end")
        app.comment_text.insert("1.0", "Reselected exposure type")
        app._choose_category(reselected_kind)
        root.update()
        assert app.category_var.get() == reselected_kind
        assert app.severity_var.get() == ""
        assert reselect_button.cget("text") == (
            f"0  {category_title(reselected_kind)} ▾"
        )
        assert app.save_status_var.get().startswith(
            f"{category_title(reselected_kind)} selected"
        )
        unsaved_check = app.store.get(repeated_item)
        assert unsaved_check is not None
        assert unsaved_check.customer_defect_type == repeated_item.kind

        app.severity_buttons["5"].invoke()
        root.update()
        assert app.save_status_var.get().startswith(
            f"Applied to {len(eligible_group)} matching views"
        )
        for candidate in eligible_group:
            updated = app.store.get(candidate)
            assert updated is not None
            assert updated.customer_defect_type == reselected_kind
            assert updated.customer_severity == "5"
            assert updated.comment == "Reselected exposure type"

        review_item = app.filtered_items[0]
        app.select_item(review_item)
        root.update()
        assert app.zoom_factor == 1.0
        wheel_event = SimpleNamespace(
            widget=app.camera_canvases[0],
            delta=120,
            num=0,
        )
        assert app._on_camera_mousewheel(wheel_event) == "break"
        app.render_all()
        assert app.zoom_factor > 1.0
        pan_canvas = app.camera_canvases[0]
        press_event = SimpleNamespace(widget=pan_canvas, x=80, y=100)
        drag_event = SimpleNamespace(widget=pan_canvas, x=30, y=60)
        assert app._on_camera_button_press(press_event, 1) == "break"
        assert app._on_camera_pan(drag_event, 1) == "break"
        assert app.pan_fraction is not None
        assert app._on_camera_button_release(drag_event, 1) == "break"
        assert app.current_item is not None
        assert app.current_item.key == review_item.key
        down_event = SimpleNamespace(
            widget=app.camera_canvases[0], char=""
        )
        assert app._on_queue_navigation_hotkey(down_event, 1) == "break"
        root.update()
        assert app.current_item is not None
        assert app.current_item.key != review_item.key
        assert app.zoom_factor == 1.0
        assert app.pan_fraction is None
        assert app._on_queue_navigation_hotkey(down_event, -1) == "break"
        root.update()
        assert app.current_item is not None
        assert app.current_item.key == review_item.key
        comment_navigation_event = SimpleNamespace(
            widget=app.comment_text, char=""
        )
        assert (
            app._on_queue_navigation_hotkey(comment_navigation_event, 1)
            is None
        )
        assert app.current_item.key == review_item.key
        app.select_item(review_item)
        root.update()
        assert app.category_var.get() == review_item.kind
        assert len(app.category_buttons) == 5
        assert len(app.severity_buttons) == 5
        assert app.severity_buttons["4"].cget("state") == "normal"
        hotkey_event = SimpleNamespace(
            widget=app.camera_canvases[0], char="4"
        )
        assert app._on_classification_hotkey(hotkey_event) == "break"
        root.update()
        assert app.current_item is not None
        assert app.current_item.key == review_item.key
        assert app.save_annotation_button.cget("text").startswith("✓")
        assert (
            app.save_annotation_button_frame.cget("background")
            == COLORS["selected"]
        )
        saved_review = app.store.get(review_item)
        assert saved_review is not None
        assert saved_review.customer_severity == "4"
        assert app.store.reviewed_manifest_path.is_file()

        app.filter_combo.current(FILTERS.index("Unannotated"))
        app.filter_combo.event_generate("<<ComboboxSelected>>")
        root.update()
        unannotated_item = app.filtered_items[0]
        app.select_item(unannotated_item)
        root.update()
        assert app.category_var.get() == unannotated_item.kind
        scratch_event = SimpleNamespace(
            widget=app.camera_canvases[0], char="6"
        )
        assert app._on_classification_hotkey(scratch_event) == "break"
        assert app.category_var.get() == "scratch"
        assert app.store.get(unannotated_item) is None
        app.severity_buttons["1"].invoke()
        root.update()
        assert app.current_item is not None
        assert app.current_item.key == unannotated_item.key
        assert unannotated_item not in app.filtered_items
        assert app.save_annotation_button.cget("text").startswith("✓")
        assert (
            app.save_annotation_button_frame.cget("background")
            == COLORS["selected"]
        )
        saved_pass = app.store.get(unannotated_item)
        assert saved_pass is not None
        assert saved_pass.customer_defect_type == "scratch"
        assert saved_pass.customer_decision == "not_defect"
        assert saved_pass.customer_severity == "1"

        app.select_item(review_item)
        root.update()
        assert app.save_annotation_button.cget("text").startswith("✓")
        assert app.category_var.get() == review_item.kind
        assert app.severity_var.get() == "4"

    app.filter_combo.current(FILTERS.index("Review Queue"))
    app.filter_combo.event_generate("<<ComboboxSelected>>")
    queue_options = tuple(app.queue_sort_combo.cget("values"))
    app.queue_sort_combo.current(queue_options.index(selected_type))
    app.queue_sort_combo.event_generate("<<ComboboxSelected>>")
    root.update()
    resume_item = app.filtered_items[1]
    app.select_item(resume_item)
    root.update()
    app._on_close()

    saved_session = session_store.load()
    assert saved_session is not None
    assert Path(saved_session.dataset_path) == SAMPLE_ROOT
    assert saved_session.selected_key == resume_item.key
    assert saved_session.sort_name == selected_type

    resumed_root = tk.Tk()
    resumed_app = AnnotatorApp(
        resumed_root,
        session_store=session_store,
    )
    resumed_root.after(1200, resumed_root.quit)
    resumed_root.mainloop()
    assert resumed_app.dataset is not None
    assert resumed_app.dataset.root == SAMPLE_ROOT
    assert resumed_app.current_item is not None
    assert resumed_app.current_item.key == resume_item.key
    assert resumed_app.queue_sort_var.get() == selected_type
    assert all(item.kind == selected_kind for item in resumed_app.filtered_items)
    resumed_app._on_close()
    session_temp.cleanup()
    print(
        "GUI session resume, priority/defect filtering and clear reset, customer capture wording, hidden box-score toggle, compact/global-key four-tier queue, scrollable review panel with fixed save button, related views, visible label buttons, "
        "hotkey auto-save, customer-only details, "
        "centered navigation, focus/H-key, clickable-box, zoom/pan/reset, "
        "stay-on-save, matching-view carry-over/single-view override, "
        "exposure-type reselect hotkey, category/severity storage, "
        "reviewed manifest, and saved-choice highlight checks passed."
    )


if __name__ == "__main__":
    main()
