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
    "review_method",
    "carried_from_run_id",
    "carried_from_defect_id",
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
    "review_method",
    "carried_from_run_id",
    "carried_from_defect_id",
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
    review_method: str
    carried_from_run_id: str
    carried_from_defect_id: str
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
        payload: dict[str, object]
        if self.manifest_path.exists():
            try:
                current = json.loads(
                    self.manifest_path.read_text(encoding="utf-8")
                )
            except (OSError, json.JSONDecodeError):
                return
            if not isinstance(current, dict):
                return
            try:
                schema_version = int(current.get("schema_version", 0))
            except (TypeError, ValueError):
                schema_version = 0
            source_dataset_name = current.get("source_dataset_name")
            if not isinstance(source_dataset_name, str):
                source_dataset_name = ""
            source_dataset_name = source_dataset_name.strip()
            if not source_dataset_name:
                source_dataset = current.get("source_dataset")
                if isinstance(source_dataset, str):
                    normalized = (
                        source_dataset.strip()
                        .replace("\\", "/")
                        .rstrip("/")
                    )
                    source_dataset_name = (
                        normalized.rsplit("/", 1)[-1]
                        if normalized
                        else ""
                    )
            if (
                schema_version >= 4
                and source_dataset_name
                and "source_dataset" not in current
            ):
                return
            payload = current
            payload["schema_version"] = 4
            payload["source_dataset_name"] = (
                source_dataset_name or self.dataset_root.name
            )
            payload.pop("source_dataset", None)
        else:
            payload = {
                "schema_version": 4,
                "source_dataset_name": self.dataset_root.name,
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "note": (
                    "The source machine export remains read-only. "
                    "Labels are stored here."
                ),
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
                        review_method=(
                            row.get("review_method", "") or "direct"
                        ),
                        carried_from_run_id=row.get(
                            "carried_from_run_id", ""
                        ),
                        carried_from_defect_id=row.get(
                            "carried_from_defect_id", ""
                        ),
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
        review_method: str = "direct",
        carried_from_run_id: str = "",
        carried_from_defect_id: str = "",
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
            review_method=review_method.strip() or "direct",
            carried_from_run_id=carried_from_run_id.strip(),
            carried_from_defect_id=carried_from_defect_id.strip(),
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
        self._upgrade_history_schema_if_needed()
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

    def _upgrade_history_schema_if_needed(self) -> None:
        if not self.history_path.exists():
            return
        with self.history_path.open(
            "r", encoding="utf-8-sig", newline=""
        ) as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames == HISTORY_FIELDS:
                return
            rows = list(reader)
        for row in rows:
            row["review_method"] = row.get("review_method") or "direct"
            row.setdefault("carried_from_run_id", "")
            row.setdefault("carried_from_defect_id", "")
        fd, temp_name = tempfile.mkstemp(
            prefix="annotation_history_",
            suffix=".tmp",
            dir=self.project_dir,
            text=True,
        )
        try:
            with os.fdopen(
                fd, "w", encoding="utf-8-sig", newline=""
            ) as handle:
                writer = csv.DictWriter(
                    handle, fieldnames=HISTORY_FIELDS, extrasaction="ignore"
                )
                writer.writeheader()
                writer.writerows(rows)
            os.replace(temp_name, self.history_path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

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
                            "review_method": (
                                annotation.review_method
                                if annotation
                                else ""
                            ),
                            "carried_from_run_id": (
                                annotation.carried_from_run_id
                                if annotation
                                else ""
                            ),
                            "carried_from_defect_id": (
                                annotation.carried_from_defect_id
                                if annotation
                                else ""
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
