from __future__ import annotations

import csv
import json
import os
import tempfile
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path

from .models import Dataset, DefectItem


ANNOTATION_FIELDS = [
    "run_id",
    "defect_id",
    "original_kind",
    "original_auto_decision",
    "original_production_decision",
    "customer_decision",
    "customer_defect_type",
    "customer_severity",
    "reviewer",
    "comment",
    "updated_at_utc",
    "revision",
]
HISTORY_FIELDS = ["change_id", *ANNOTATION_FIELDS]
REVIEW_MANIFEST_FIELDS = [
    "review_status",
    "customer_decision",
    "customer_defect_type",
    "customer_severity",
    "reviewer",
    "review_comment",
    "reviewed_at_utc",
    "review_revision",
]


@dataclass(frozen=True)
class Annotation:
    run_id: str
    defect_id: str
    original_kind: str
    original_auto_decision: str
    original_production_decision: str
    customer_decision: str
    customer_defect_type: str
    customer_severity: str
    reviewer: str
    comment: str
    updated_at_utc: str
    revision: int

    @property
    def key(self) -> tuple[str, str]:
        return self.run_id, self.defect_id


class AnnotationStore:
    def __init__(self, dataset_root: Path, project_dir: Path | None = None):
        self.dataset_root = dataset_root.resolve()
        self.project_dir = (
            project_dir.resolve()
            if project_dir
            else self.dataset_root.parent / f"{self.dataset_root.name}_annotations"
        )
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self.annotations_path = self.project_dir / "annotations.csv"
        self.history_path = self.project_dir / "annotation_history.csv"
        self.reviewed_manifest_path = self.project_dir / "reviewed_manifest.csv"
        self.manifest_path = self.project_dir / "project.json"
        self.annotations: dict[tuple[str, str], Annotation] = {}
        self._write_manifest_if_needed()
        self._load()

    def _write_manifest_if_needed(self) -> None:
        if self.manifest_path.exists():
            return
        payload = {
            "schema_version": 2,
            "source_dataset": str(self.dataset_root),
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "note": "The source machine export remains read-only. Labels are stored here.",
        }
        self.manifest_path.write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )

    def _load(self) -> None:
        if not self.annotations_path.exists():
            return
        with self.annotations_path.open(
            "r", encoding="utf-8-sig", newline=""
        ) as handle:
            for row in csv.DictReader(handle):
                try:
                    annotation = Annotation(
                        run_id=row["run_id"],
                        defect_id=row["defect_id"],
                        original_kind=row.get("original_kind", ""),
                        original_auto_decision=row.get(
                            "original_auto_decision", ""
                        ),
                        original_production_decision=row.get(
                            "original_production_decision", ""
                        ),
                        customer_decision=row.get("customer_decision", ""),
                        customer_defect_type=row.get(
                            "customer_defect_type", ""
                        ),
                        customer_severity=row.get(
                            "customer_severity", ""
                        ),
                        reviewer=row.get("reviewer", ""),
                        comment=row.get("comment", ""),
                        updated_at_utc=row.get("updated_at_utc", ""),
                        revision=int(row.get("revision") or 1),
                    )
                except (KeyError, ValueError):
                    continue
                self.annotations[annotation.key] = annotation

    def get(self, item: DefectItem) -> Annotation | None:
        return self.annotations.get(item.key)

    def save(
        self,
        item: DefectItem,
        customer_decision: str,
        customer_defect_type: str,
        reviewer: str,
        comment: str,
        customer_severity: str = "",
    ) -> Annotation:
        previous = self.get(item)
        annotation = Annotation(
            run_id=item.run_key,
            defect_id=item.defect_id,
            original_kind=item.kind,
            original_auto_decision=item.auto_decision,
            original_production_decision=item.production_decision,
            customer_decision=customer_decision,
            customer_defect_type=customer_defect_type,
            customer_severity=customer_severity.strip(),
            reviewer=reviewer.strip(),
            comment=comment.strip(),
            updated_at_utc=datetime.now(timezone.utc).isoformat(),
            revision=(previous.revision + 1) if previous else 1,
        )
        self.annotations[annotation.key] = annotation
        self._write_current()
        self._append_history(annotation)
        return annotation

    def _write_current(self) -> None:
        rows = [
            _annotation_row(annotation)
            for annotation in sorted(
                self.annotations.values(),
                key=lambda value: (value.run_id, value.defect_id),
            )
        ]
        fd, temp_name = tempfile.mkstemp(
            prefix="annotations_",
            suffix=".tmp",
            dir=self.project_dir,
            text=True,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=ANNOTATION_FIELDS)
                writer.writeheader()
                writer.writerows(rows)
            os.replace(temp_name, self.annotations_path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def _append_history(self, annotation: Annotation) -> None:
        new_file = not self.history_path.exists()
        with self.history_path.open(
            "a", encoding="utf-8-sig", newline=""
        ) as handle:
            writer = csv.DictWriter(handle, fieldnames=HISTORY_FIELDS)
            if new_file:
                writer.writeheader()
            writer.writerow(
                {"change_id": str(uuid.uuid4()), **_annotation_row(annotation)}
            )

    def recent_history(self, limit: int = 10) -> list[dict[str, str]]:
        if not self.history_path.exists():
            return []
        with self.history_path.open(
            "r", encoding="utf-8-sig", newline=""
        ) as handle:
            rows = list(csv.DictReader(handle))
        return rows[-limit:][::-1]

    def write_reviewed_manifest(self, dataset: Dataset) -> Path:
        """Merge source detection rows with current customer review fields.

        This is a convenience handoff file modeled after the mentor review
        tool. The original machine export remains read-only.
        """
        source_fields: list[str] = []
        seen_fields: set[str] = set()
        for item in dataset.defects:
            for field_name in item.source_row:
                if field_name not in seen_fields:
                    source_fields.append(field_name)
                    seen_fields.add(field_name)

        fieldnames = ["run_id", *source_fields]
        fieldnames.extend(
            field_name
            for field_name in REVIEW_MANIFEST_FIELDS
            if field_name not in fieldnames
        )
        fd, temp_name = tempfile.mkstemp(
            prefix="reviewed_manifest_",
            suffix=".tmp",
            dir=self.project_dir,
            text=True,
        )
        try:
            with os.fdopen(
                fd, "w", encoding="utf-8-sig", newline=""
            ) as handle:
                writer = csv.DictWriter(
                    handle, fieldnames=fieldnames, extrasaction="ignore"
                )
                writer.writeheader()
                for item in dataset.defects:
                    annotation = self.get(item)
                    row = {"run_id": item.run_key, **dict(item.source_row)}
                    row.update(
                        {
                            "review_status": (
                                "reviewed" if annotation else "unreviewed"
                            ),
                            "customer_decision": (
                                annotation.customer_decision
                                if annotation
                                else ""
                            ),
                            "customer_defect_type": (
                                annotation.customer_defect_type
                                if annotation
                                else ""
                            ),
                            "customer_severity": (
                                annotation.customer_severity
                                if annotation
                                else ""
                            ),
                            "reviewer": (
                                annotation.reviewer if annotation else ""
                            ),
                            "review_comment": (
                                annotation.comment if annotation else ""
                            ),
                            "reviewed_at_utc": (
                                annotation.updated_at_utc
                                if annotation
                                else ""
                            ),
                            "review_revision": (
                                annotation.revision if annotation else ""
                            ),
                        }
                    )
                    writer.writerow(row)
            os.replace(temp_name, self.reviewed_manifest_path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        return self.reviewed_manifest_path


def _annotation_row(annotation: Annotation) -> dict[str, str | int]:
    return {field: value for field, value in asdict(annotation).items()}
