from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path

from guidezilla_annotator.models import Dataset, DefectItem
from guidezilla_annotator.return_package import (
    RETURN_FILE_NAMES,
    ReturnPackageError,
    create_return_package,
)
from guidezilla_annotator.storage import AnnotationStore


def _test_dataset(root: Path) -> tuple[Dataset, DefectItem]:
    item = DefectItem(
        run_key="part-a/run-1",
        part_name="part-a",
        run_name="run-1",
        defect_id="defect-1",
        kind="fm",
        trigger_id="1",
        camera=1,
        center_image="",
        processed_image="",
        box=(1, 2, 3, 4),
        boundary_gate_status="",
        auto_decision="review",
        production_decision="",
        predicted_class="fm",
        pass_risk="",
        direct_clear_fail="",
        detector_confidence="",
        fails_part=False,
        source_row={"defect_id": "defect-1", "kind": "fm"},
    )
    dataset = Dataset(
        root=root,
        runs=[],
        defects=[item],
        run_lookup={},
        defect_lookup={item.key: item},
        defect_types=["fm"],
    )
    return dataset, item


class ReturnPackageTests(unittest.TestCase):
    def test_existing_manifest_keeps_only_portable_batch_name(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "Original Batch"
            root.mkdir()
            project_dir = root.parent / "Original Batch_annotations"
            project_dir.mkdir()
            (project_dir / "project.json").write_text(
                json.dumps(
                    {
                        "schema_version": 3,
                        "source_dataset": (
                            r"C:\Users\PersonA\Desktop\Original Batch"
                        ),
                    }
                ),
                encoding="utf-8",
            )

            store = AnnotationStore(root)
            manifest = json.loads(
                store.manifest_path.read_text(encoding="utf-8")
            )

            self.assertEqual(manifest["schema_version"], 4)
            self.assertEqual(
                manifest["source_dataset_name"], "Original Batch"
            )
            self.assertNotIn("source_dataset", manifest)

    def test_creates_annotation_only_zip_with_standard_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "Original Batch"
            root.mkdir()
            dataset, item = _test_dataset(root)
            store = AnnotationStore(root)
            store.save(
                item,
                customer_decision="defect",
                customer_defect_type="hair",
                reviewer="BSCI",
                comment="",
            )
            (store.project_dir / "customer-note.txt").write_text(
                "not part of the standard return", encoding="utf-8"
            )

            result = create_return_package(
                dataset,
                store,
                created_at=datetime(2026, 9, 2, 14, 30, 45),
            )

            self.assertEqual(result.reviewed_count, 1)
            self.assertFalse(result.includes_original)
            self.assertEqual(
                result.archive_path.name,
                "Original Batch_ANNOTATIONS_ONLY_20260902_143045.zip",
            )
            with zipfile.ZipFile(result.archive_path) as archive:
                self.assertEqual(
                    sorted(archive.namelist()),
                    sorted(
                        f"Original Batch_annotations/{name}"
                        for name in RETURN_FILE_NAMES
                    ),
                )
                self.assertIsNone(archive.testzip())

    def test_full_return_zip_contains_original_and_annotation_siblings(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "Original Batch"
            original_file = root / "part-a" / "run-1" / "defects.csv"
            original_file.parent.mkdir(parents=True)
            original_file.write_text("defect_id,kind\ndefect-1,fm\n", encoding="utf-8")
            dataset, item = _test_dataset(root)
            store = AnnotationStore(root)
            store.save(
                item,
                customer_decision="defect",
                customer_defect_type="hair",
                reviewer="BSCI",
                comment="",
            )

            result = create_return_package(
                dataset,
                store,
                include_original=True,
                created_at=datetime(2026, 9, 2, 14, 30, 45),
            )

            self.assertTrue(result.includes_original)
            self.assertEqual(
                result.archive_path.name,
                "Original Batch_FULL_RETURN_20260902_143045.zip",
            )
            with zipfile.ZipFile(result.archive_path) as archive:
                names = set(archive.namelist())
                self.assertIn(
                    "Original Batch/part-a/run-1/defects.csv", names
                )
                self.assertEqual(
                    {
                        name
                        for name in names
                        if name.startswith("Original Batch_annotations/")
                    },
                    {
                        f"Original Batch_annotations/{name}"
                        for name in RETURN_FILE_NAMES
                    },
                )
                self.assertIsNone(archive.testzip())

    def test_rejects_annotation_project_for_a_different_batch(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "Original Batch"
            root.mkdir()
            dataset, item = _test_dataset(root)
            store = AnnotationStore(root)
            store.save(
                item,
                customer_decision="defect",
                customer_defect_type="hair",
                reviewer="BSCI",
                comment="",
            )
            manifest = json.loads(
                store.manifest_path.read_text(encoding="utf-8")
            )
            manifest["source_dataset_name"] = "Other Batch"
            store.manifest_path.write_text(
                json.dumps(manifest), encoding="utf-8"
            )

            with self.assertRaisesRegex(
                ReturnPackageError, "different original batch"
            ):
                create_return_package(dataset, store)

    def test_rejects_saved_reviews_missing_from_original_batch(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "Original Batch"
            root.mkdir()
            dataset, item = _test_dataset(root)
            store = AnnotationStore(root)
            store.save(
                item,
                customer_decision="defect",
                customer_defect_type="hair",
                reviewer="BSCI",
                comment="",
            )
            dataset.defect_lookup.clear()

            with self.assertRaisesRegex(
                ReturnPackageError, "did not match"
            ):
                create_return_package(dataset, store)

    def test_rejects_project_without_saved_reviews(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "Original Batch"
            root.mkdir()
            dataset, _item = _test_dataset(root)
            store = AnnotationStore(root)

            with self.assertRaisesRegex(ReturnPackageError, "no saved reviews"):
                create_return_package(dataset, store)


if __name__ == "__main__":
    unittest.main()
