from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from guidezilla_annotator.dataset import DatasetError, load_dataset
from guidezilla_annotator.models import resolve_export_image
from guidezilla_annotator.related import RelatedDetectionIndex
from guidezilla_annotator.session import SessionState, SessionStore
from guidezilla_annotator.storage import (
    ANNOTATION_FIELDS,
    HISTORY_FIELDS,
    AnnotationStore,
)
from guidezilla_annotator.ui import (
    COLORS,
    MAX_ZOOM,
    MIN_ZOOM,
    adjusted_zoom_factor,
    clamp_pan_fraction,
    category_title,
    choose_label_position,
    customer_decision_for,
    expand_selection_box,
    hit_test_boxes,
    is_customer_review_candidate,
    pan_fraction_after_drag,
    queue_type_options,
    review_tier,
    review_tier_label,
    sort_queue_items,
    system_box_color,
    zoom_crop,
    _load_image,
)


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
HAS_SAMPLE_DATA = SAMPLE_ROOT.is_dir()


class SecurityInputTests(unittest.TestCase):
    def test_export_image_paths_cannot_escape_the_run_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            dataset_root = Path(temp_dir) / "export"
            run_dir = dataset_root / "run1"
            image_dir = run_dir / "images"
            image_dir.mkdir(parents=True)
            valid_png = image_dir / "frame.png"
            valid_png.write_bytes(b"placeholder")
            outside_png = dataset_root / "outside.png"
            outside_png.write_bytes(b"placeholder")
            wrong_type = image_dir / "frame.jpg"
            wrong_type.write_bytes(b"placeholder")

            self.assertEqual(
                resolve_export_image(run_dir, "images/frame.png"),
                valid_png.resolve(),
            )
            self.assertIsNone(
                resolve_export_image(run_dir, "../outside.png")
            )
            self.assertIsNone(
                resolve_export_image(run_dir, str(outside_png.resolve()))
            )
            self.assertIsNone(
                resolve_export_image(run_dir, "images/frame.jpg")
            )

    def test_dataset_rejects_traversal_paths_from_csv(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            dataset_root = Path(temp_dir) / "export"
            run_dir = dataset_root / "run1"
            run_dir.mkdir(parents=True)
            (dataset_root / "outside.png").write_bytes(b"placeholder")
            (run_dir / "defects.csv").write_text(
                "defect_id,trigger_id,camera,processed_image\n"
                "d1,1,1,../outside.png\n",
                encoding="utf-8",
            )
            (run_dir / "images.csv").write_text(
                "trigger_id,camera,image_kind,image_relative_path\n"
                "1,1,raw,../outside.png\n",
                encoding="utf-8",
            )

            dataset = load_dataset(dataset_root)
            item = dataset.defects[0]
            run = dataset.run_for(item)
            self.assertIsNone(run.image_for("1", 1))
            self.assertIsNone(run.processed_image_for(item))

    def test_image_loader_rejects_non_png_content(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            disguised_file = Path(temp_dir) / "disguised.png"
            disguised_file.write_bytes(b"MZ-not-a-png")
            _load_image.cache_clear()
            with self.assertRaisesRegex(ValueError, "Only PNG"):
                _load_image(str(disguised_file))


@unittest.skipUnless(
    HAS_SAMPLE_DATA,
    "FAT_samples is unavailable; set ANNOTATION_REVIEW_SAMPLE_ROOT",
)
class DatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dataset = load_dataset(SAMPLE_ROOT)

    def test_sample_dataset_counts(self) -> None:
        self.assertEqual(len(self.dataset.runs), 15)
        self.assertEqual(len(self.dataset.defects), 5145)
        self.assertEqual(
            sum(item.auto_decision == "review" for item in self.dataset.defects),
            2339,
        )

    def test_review_capture_resolves_all_five_raw_cameras(self) -> None:
        item = next(
            item
            for item in self.dataset.defects
            if item.auto_decision == "review"
        )
        run = self.dataset.run_for(item)
        paths = [
            run.image_for(item.trigger_id, camera) for camera in range(1, 6)
        ]
        self.assertTrue(all(path and path.exists() for path in paths))
        self.assertTrue(all("overlay" not in path.name.lower() for path in paths if path))

    def test_every_review_item_has_a_complete_five_camera_capture(self) -> None:
        missing: list[tuple[str, str, int]] = []
        for item in self.dataset.defects:
            if item.auto_decision != "review":
                continue
            run = self.dataset.run_for(item)
            for camera in range(1, 6):
                if run.image_for(item.trigger_id, camera) is None:
                    missing.append((item.run_key, item.defect_id, camera))
        self.assertEqual(missing, [])

    def test_fm_overlay_is_replaced_by_original_raw_frame(self) -> None:
        item = next(
            item
            for item in self.dataset.defects
            if item.kind == "fm" and "overlay" in item.center_image.lower()
        )
        run = self.dataset.run_for(item)
        raw_path = run.image_for(item.trigger_id, item.camera)
        self.assertIsNotNone(raw_path)
        assert raw_path is not None
        self.assertNotIn("overlay", raw_path.name.lower())
        self.assertTrue(raw_path.exists())

    def test_every_observed_defect_type_is_available(self) -> None:
        self.assertIn("exposed_braid", self.dataset.defect_types)
        self.assertIn("fm", self.dataset.defect_types)
        self.assertIn("exposed_marker_band", self.dataset.defect_types)
        self.assertIn("braid_boundary_overlap", self.dataset.defect_types)

    def test_invalid_folder_has_clear_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaisesRegex(DatasetError, "No defects.csv"):
                load_dataset(temp_dir)

    def test_related_index_finds_repeated_trigger_views(self) -> None:
        index = RelatedDetectionIndex.build(self.dataset)
        first = next(
            item
            for item in self.dataset.defects
            if item.defect_id
            == "scan32_trig45_cam5_exposed_collar_305"
        )
        related_ids = {
            item.defect_id for item in index.related_to(first)
        }
        self.assertIn(
            "scan32_trig46_cam5_exposed_collar_433",
            related_ids,
        )

    def test_customer_queue_sort_options_preserve_priority(self) -> None:
        items = [
            item
            for item in self.dataset.defects
            if is_customer_review_candidate(item)
        ][:100]
        ordered = sort_queue_items(items)
        ordering_keys = [
            (review_tier(item), float(item.pass_risk)) for item in ordered
        ]
        self.assertEqual(ordering_keys, sorted(ordering_keys))

        options = queue_type_options(items)
        expected_titles = sorted(
            {category_title(item.kind) for item in items},
            key=str.casefold,
        )
        self.assertEqual(options, ("Priority", *expected_titles))

        selected_kind = items[0].kind
        matching = sort_queue_items(
            [item for item in items if item.kind == selected_kind]
        )
        self.assertTrue(all(item.kind == selected_kind for item in matching))
        matching_keys = [
            (review_tier(item), float(item.pass_risk)) for item in matching
        ]
        self.assertEqual(matching_keys, sorted(matching_keys))

    def test_customer_review_filter_uses_scores_and_boundary_gate(self) -> None:
        item = next(
            item
            for item in self.dataset.defects
            if is_customer_review_candidate(item)
        )
        baseline = replace(
            item,
            pass_risk="0.200000",
            direct_clear_fail="0.800000",
            boundary_gate_status="none",
            auto_decision="review",
            production_decision="review",
        )
        self.assertTrue(is_customer_review_candidate(baseline))
        self.assertFalse(
            is_customer_review_candidate(replace(baseline, pass_risk="0.199999"))
        )
        self.assertFalse(
            is_customer_review_candidate(
                replace(baseline, direct_clear_fail="0.800001")
            )
        )
        self.assertFalse(
            is_customer_review_candidate(
                replace(baseline, boundary_gate_status="braid_outer_margin")
            )
        )
        self.assertFalse(
            is_customer_review_candidate(
                replace(baseline, auto_decision="auto_pass")
            )
        )

    def test_four_review_tiers_cover_boundaries_without_overlap(self) -> None:
        item = next(
            item
            for item in self.dataset.defects
            if is_customer_review_candidate(item)
        )
        cases = (
            ("0.200000", "0.800000", 1),
            ("0.399999", "0.800000", 1),
            ("0.400000", "0.000000", 2),
            ("0.799999", "0.800000", 2),
            ("0.800000", "0.099999", 3),
            ("1.000000", "0.000000", 3),
            ("0.800000", "0.100000", 4),
            ("1.000000", "0.800000", 4),
        )
        for risk, clear_fail, expected_tier in cases:
            self.assertEqual(
                review_tier(
                    replace(
                        item,
                        pass_risk=risk,
                        direct_clear_fail=clear_fail,
                    )
                ),
                expected_tier,
            )

        self.assertEqual(review_tier_label(1), "Tier 1 — Highest priority")
        self.assertEqual(review_tier_label(2), "Tier 2 — General uncertainty")
        self.assertEqual(review_tier_label(3), "Tier 3 — Needs attention")
        self.assertEqual(review_tier_label(4), "Tier 4 — Likely fail review")

    def test_customer_categories_map_to_legacy_decisions(self) -> None:
        self.assertEqual(customer_decision_for("hair"), "defect")
        self.assertEqual(customer_decision_for("not_fm"), "not_defect")
        self.assertEqual(
            customer_decision_for("uncertain"), "needs_taymer_review"
        )
        self.assertEqual(
            customer_decision_for("exposed_braid", "1"), "not_defect"
        )
        self.assertEqual(
            customer_decision_for("scratch", "3"),
            "needs_taymer_review",
        )
        self.assertEqual(
            customer_decision_for("exposed_collar", "5"), "defect"
        )

    def test_system_box_colors_match_machine_convention(self) -> None:
        expected = {
            "auto_fail": COLORS["defect"],
            "review": COLORS["needs_review"],
            "auto_pass": COLORS["not_defect"],
        }
        for decision, color in expected.items():
            item = next(
                item
                for item in self.dataset.defects
                if item.auto_decision == decision
            )
            self.assertEqual(system_box_color(item), color)

    def test_clicking_overlapping_boxes_selects_and_cycles(self) -> None:
        large_item, small_item = self.dataset.defects[:2]
        regions = [
            (0.0, 0.0, 100.0, 100.0, large_item),
            (20.0, 20.0, 40.0, 40.0, small_item),
        ]
        selected, count = hit_test_boxes(regions, 30, 30, None)
        self.assertEqual(selected, small_item)
        self.assertEqual(count, 2)

        selected, count = hit_test_boxes(
            regions, 30, 30, small_item.key
        )
        self.assertEqual(selected, large_item)
        self.assertEqual(count, 2)

        selected, count = hit_test_boxes(regions, 150, 150, None)
        self.assertIsNone(selected)
        self.assertEqual(count, 0)

    def test_dynamic_label_position_does_not_cover_small_boxes(self) -> None:
        canvas = (300.0, 200.0)
        label = (90.0, 20.0)
        boxes = (
            (120.0, 90.0, 130.0, 100.0),
            (120.0, 1.0, 130.0, 10.0),
            (100.0, 1.0, 120.0, 199.0),
            (250.0, 1.0, 290.0, 199.0),
        )
        for box in boxes:
            label_x, label_y = choose_label_position(box, label, canvas)
            label_box = (
                label_x,
                label_y,
                label_x + label[0],
                label_y + label[1],
            )
            self.assertGreaterEqual(label_x, 0)
            self.assertGreaterEqual(label_y, 0)
            self.assertLessEqual(label_box[2], canvas[0])
            self.assertLessEqual(label_box[3], canvas[1])
            overlaps = not (
                label_box[2] <= box[0]
                or label_box[0] >= box[2]
                or label_box[3] <= box[1]
                or label_box[1] >= box[3]
            )
            self.assertFalse(overlaps, (box, label_box))

    def test_selected_outline_expands_outside_semantic_box(self) -> None:
        inner = (50.0, 60.0, 80.0, 90.0)
        outer = expand_selection_box(inner, (300.0, 200.0))
        self.assertEqual(outer, (45.0, 55.0, 85.0, 95.0))
        self.assertLess(outer[0], inner[0])
        self.assertLess(outer[1], inner[1])
        self.assertGreater(outer[2], inner[2])
        self.assertGreater(outer[3], inner[3])

        edge_inner = (0.0, 0.0, 20.0, 20.0)
        edge_outer = expand_selection_box(edge_inner, (100.0, 100.0))
        self.assertEqual(edge_outer[:2], (1, 1))
        self.assertEqual(edge_outer[2:], (25.0, 25.0))

    def test_mouse_wheel_zoom_is_clamped_and_reversible(self) -> None:
        zoom = adjusted_zoom_factor(MIN_ZOOM, 1)
        self.assertGreater(zoom, MIN_ZOOM)
        self.assertEqual(adjusted_zoom_factor(zoom, -1), MIN_ZOOM)
        for _ in range(20):
            zoom = adjusted_zoom_factor(zoom, 1)
        self.assertEqual(zoom, MAX_ZOOM)
        for _ in range(20):
            zoom = adjusted_zoom_factor(zoom, -1)
        self.assertEqual(zoom, MIN_ZOOM)

    def test_zoom_crop_centers_on_detection_and_stays_in_bounds(self) -> None:
        base = (0, 200, 1000, 1200)
        crop = zoom_crop(base, (1000, 1500), (900, 300), 2.0)
        self.assertEqual(crop, (500, 200, 1000, 700))
        self.assertEqual(crop[2] - crop[0], 500)
        self.assertEqual(crop[3] - crop[1], 500)
        self.assertLessEqual(crop[0], 900)
        self.assertGreaterEqual(crop[2], 900)
        self.assertEqual(
            zoom_crop(base, (1000, 1500), (900, 300), MIN_ZOOM),
            base,
        )

    def test_pan_drag_moves_and_clamps_the_synchronized_center(self) -> None:
        moved = pan_fraction_after_drag(
            (0.5, 0.5),
            (100, -50),
            rendered_scale=0.5,
            base_size=(1000, 1000),
            zoom_factor=2.0,
        )
        self.assertEqual(moved, (0.3, 0.6))
        self.assertEqual(
            pan_fraction_after_drag(
                moved,
                (1000, -1000),
                rendered_scale=0.5,
                base_size=(1000, 1000),
                zoom_factor=2.0,
            ),
            (0.25, 0.75),
        )
        self.assertEqual(clamp_pan_fraction((0.1, 0.9), 1.0), (0.5, 0.5))


@unittest.skipUnless(
    HAS_SAMPLE_DATA,
    "FAT_samples is unavailable; set ANNOTATION_REVIEW_SAMPLE_ROOT",
)
class AnnotationStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        dataset = load_dataset(SAMPLE_ROOT)
        cls.item = next(
            item for item in dataset.defects if item.auto_decision == "review"
        )

    def test_annotations_round_trip_and_keep_history(self) -> None:
        source_csv = SAMPLE_ROOT / self.item.run_key / "defects.csv"
        source_before = (source_csv.stat().st_size, source_csv.stat().st_mtime_ns)
        with tempfile.TemporaryDirectory() as temp_dir:
            project_dir = Path(temp_dir) / "review_project"
            store = AnnotationStore(SAMPLE_ROOT, project_dir=project_dir)
            first = store.save(
                self.item,
                customer_decision="defect",
                customer_defect_type="fm",
                reviewer="Test Reviewer",
                comment="Possible foreign material.",
            )
            second = store.save(
                self.item,
                customer_decision="not_defect",
                customer_defect_type="exposed_braid",
                customer_severity="2",
                reviewer="Test Reviewer",
                comment="Reviewed again at full frame.",
                review_method="carried_over",
                carried_from_run_id="source/run",
                carried_from_defect_id="source_defect",
            )

            self.assertEqual(first.revision, 1)
            self.assertEqual(first.review_method, "direct")
            self.assertEqual(first.carried_from_run_id, "")
            self.assertEqual(first.carried_from_defect_id, "")
            self.assertEqual(second.revision, 2)
            reloaded = AnnotationStore(SAMPLE_ROOT, project_dir=project_dir)
            saved = reloaded.get(self.item)
            self.assertIsNotNone(saved)
            assert saved is not None
            self.assertEqual(saved.customer_decision, "not_defect")
            self.assertEqual(saved.customer_severity, "2")
            self.assertEqual(saved.review_method, "carried_over")
            self.assertEqual(saved.carried_from_run_id, "source/run")
            self.assertEqual(
                saved.carried_from_defect_id, "source_defect"
            )
            self.assertEqual(saved.revision, 2)
            self.assertEqual(len(reloaded.recent_history()), 2)

            reviewed_manifest = reloaded.write_reviewed_manifest(
                load_dataset(SAMPLE_ROOT)
            )
            with reviewed_manifest.open(
                "r", encoding="utf-8-sig", newline=""
            ) as handle:
                manifest_rows = list(csv.DictReader(handle))
            self.assertEqual(len(manifest_rows), 5145)
            reviewed_row = next(
                row
                for row in manifest_rows
                if row["run_id"] == self.item.run_key
                and row["defect_id"] == self.item.defect_id
            )
            self.assertEqual(reviewed_row["review_status"], "reviewed")
            self.assertEqual(
                reviewed_row["customer_decision"], "not_defect"
            )
            self.assertEqual(reviewed_row["customer_severity"], "2")
            self.assertEqual(reviewed_row["review_method"], "carried_over")
            self.assertEqual(
                reviewed_row["carried_from_run_id"], "source/run"
            )
            self.assertEqual(
                reviewed_row["carried_from_defect_id"], "source_defect"
            )
            self.assertEqual(reviewed_row["review_revision"], "2")

            with reloaded.annotations_path.open(
                "r", encoding="utf-8-sig", newline=""
            ) as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["original_kind"], self.item.kind)
            self.assertEqual(rows[0]["review_method"], "carried_over")
            project = json.loads(
                reloaded.manifest_path.read_text(encoding="utf-8")
            )
            self.assertEqual(project["schema_version"], 4)
            self.assertEqual(project["source_dataset_name"], SAMPLE_ROOT.name)
            self.assertNotIn("source_dataset", project)
        source_after = (source_csv.stat().st_size, source_csv.stat().st_mtime_ns)
        self.assertEqual(source_after, source_before)

    def test_legacy_annotation_and_history_gain_provenance_fields(self) -> None:
        provenance_fields = {
            "review_method",
            "carried_from_run_id",
            "carried_from_defect_id",
        }
        legacy_fields = [
            field for field in ANNOTATION_FIELDS if field not in provenance_fields
        ]
        legacy_row = {
            "run_id": self.item.run_key,
            "defect_id": self.item.defect_id,
            "original_kind": self.item.kind,
            "original_auto_decision": self.item.auto_decision,
            "original_production_decision": self.item.production_decision,
            "customer_decision": "defect",
            "customer_defect_type": self.item.kind,
            "customer_severity": "4",
            "reviewer": "Legacy Reviewer",
            "comment": "Created before grouped review.",
            "updated_at_utc": "2026-01-01T00:00:00+00:00",
            "revision": "1",
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            project_dir = Path(temp_dir) / "review_project"
            project_dir.mkdir()
            (project_dir / "project.json").write_text(
                json.dumps({"schema_version": 2}), encoding="utf-8"
            )
            with (project_dir / "annotations.csv").open(
                "w", encoding="utf-8-sig", newline=""
            ) as handle:
                writer = csv.DictWriter(handle, fieldnames=legacy_fields)
                writer.writeheader()
                writer.writerow(legacy_row)
            with (project_dir / "annotation_history.csv").open(
                "w", encoding="utf-8-sig", newline=""
            ) as handle:
                writer = csv.DictWriter(
                    handle, fieldnames=["change_id", *legacy_fields]
                )
                writer.writeheader()
                writer.writerow({"change_id": "legacy-change", **legacy_row})

            store = AnnotationStore(SAMPLE_ROOT, project_dir=project_dir)
            loaded = store.get(self.item)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.review_method, "direct")
            self.assertEqual(loaded.carried_from_run_id, "")
            self.assertEqual(loaded.carried_from_defect_id, "")
            self.assertEqual(
                json.loads(store.manifest_path.read_text(encoding="utf-8"))[
                    "schema_version"
                ],
                4,
            )

            store.save(
                self.item,
                customer_decision="not_defect",
                customer_defect_type=self.item.kind,
                customer_severity="2",
                reviewer="Current Reviewer",
                comment="Updated after upgrade.",
            )
            with store.history_path.open(
                "r", encoding="utf-8-sig", newline=""
            ) as handle:
                reader = csv.DictReader(handle)
                history_rows = list(reader)
                self.assertEqual(reader.fieldnames, HISTORY_FIELDS)
            self.assertEqual(len(history_rows), 2)
            self.assertEqual(history_rows[0]["review_method"], "direct")
            self.assertEqual(history_rows[1]["review_method"], "direct")


class SessionStoreTests(unittest.TestCase):
    def test_session_round_trip_and_invalid_file_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "settings" / "session.json"
            store = SessionStore(path)
            state = SessionState(
                dataset_path=str(SAMPLE_ROOT),
                filter_name="Annotated",
                sort_name="Borderline priority",
                view_mode="Full Frame",
                run_key="run-1",
                defect_id="defect-2",
                reviewer_name="BSCI Reviewer",
            )
            store.save(state)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("show_technical", payload["state"])
            self.assertEqual(
                payload["state"]["reviewer_name"], "BSCI Reviewer"
            )
            self.assertEqual(store.load(), state)
            self.assertEqual(store.load().selected_key, ("run-1", "defect-2"))

            path.write_text("{not valid JSON", encoding="utf-8")
            self.assertIsNone(store.load())

    def test_legacy_session_defaults_reviewer_to_bsci(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "session.json"
            store = SessionStore(path, machine_id="test-pc")
            path.write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "machine_id": "test-pc",
                        "state": {"dataset_path": str(SAMPLE_ROOT)},
                    }
                ),
                encoding="utf-8",
            )

            loaded = store.load()
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.reviewer_name, "BSCI")

    def test_session_from_another_machine_is_not_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "session.json"
            state = SessionState(dataset_path=str(SAMPLE_ROOT))
            SessionStore(path, machine_id="source-pc").save(state)

            copied_store = SessionStore(path, machine_id="destination-pc")
            self.assertIsNone(copied_store.load())

    def test_packaged_session_is_stored_next_to_executable(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            executable = Path(temp_dir) / "AnnotationReview-0.4.5.exe"
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
            ):
                self.assertEqual(
                    SessionStore.default_path(),
                    executable.parent / "session.json",
                )


if __name__ == "__main__":
    unittest.main()
