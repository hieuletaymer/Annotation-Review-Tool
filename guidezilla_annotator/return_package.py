from __future__ import annotations

import json
import os
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .models import Dataset
from .storage import AnnotationStore


RETURN_FILE_NAMES = (
    "annotations.csv",
    "annotation_history.csv",
    "reviewed_manifest.csv",
    "project.json",
)


class ReturnPackageError(ValueError):
    """Raised when the open batch and saved reviews cannot be packaged safely."""


@dataclass(frozen=True)
class ReturnPackageResult:
    archive_path: Path
    reviewed_count: int
    includes_original: bool


def _manifest_dataset_name(payload: dict[str, object]) -> str:
    explicit_name = payload.get("source_dataset_name")
    if isinstance(explicit_name, str) and explicit_name.strip():
        return explicit_name.strip()
    source_path = payload.get("source_dataset")
    if not isinstance(source_path, str):
        return ""
    normalized = source_path.strip().replace("\\", "/").rstrip("/")
    return normalized.rsplit("/", 1)[-1] if normalized else ""


def validate_return_package(dataset: Dataset, store: AnnotationStore) -> int:
    """Confirm that saved reviews belong to the currently open source batch."""
    dataset_root = dataset.root.resolve()
    expected_project_dir = (
        dataset_root.parent / f"{dataset_root.name}_annotations"
    ).resolve()
    if store.dataset_root.resolve() != dataset_root:
        raise ReturnPackageError(
            "The saved reviews were not opened with the current original batch."
        )
    if store.project_dir.resolve() != expected_project_dir:
        raise ReturnPackageError(
            "The annotation folder must be beside the original batch and named "
            f"{expected_project_dir.name}."
        )

    try:
        manifest = json.loads(store.manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReturnPackageError(
            "The annotation project information is missing or unreadable."
        ) from exc
    if not isinstance(manifest, dict):
        raise ReturnPackageError(
            "The annotation project information is not valid."
        )
    saved_dataset_name = _manifest_dataset_name(manifest)
    if (
        not saved_dataset_name
        or saved_dataset_name.casefold() != dataset_root.name.casefold()
    ):
        raise ReturnPackageError(
            "The annotation folder identifies a different original batch."
        )

    if not store.annotations:
        raise ReturnPackageError(
            "There are no saved reviews to include in a return ZIP."
        )

    missing_keys: list[tuple[str, str]] = []
    changed_keys: list[tuple[str, str]] = []
    for key, annotation in store.annotations.items():
        item = dataset.defect_lookup.get(key)
        if item is None:
            missing_keys.append(key)
            continue
        original_fields = (
            (annotation.original_kind, item.kind),
            (annotation.original_auto_decision, item.auto_decision),
            (
                annotation.original_production_decision,
                item.production_decision,
            ),
        )
        if any(saved and saved != current for saved, current in original_fields):
            changed_keys.append(key)

    if missing_keys or changed_keys:
        problem_count = len(missing_keys) + len(changed_keys)
        raise ReturnPackageError(
            f"The annotation folder does not match the open original batch "
            f"({problem_count} saved review record(s) did not match)."
        )
    return len(store.annotations)


def _available_archive_path(
    dataset: Dataset,
    store: AnnotationStore,
    stamp: str,
    include_original: bool,
) -> Path:
    package_label = (
        "FULL_RETURN" if include_original else "ANNOTATIONS_ONLY"
    )
    base_name = f"{dataset.root.name}_{package_label}_{stamp}"
    candidate = store.project_dir.parent / f"{base_name}.zip"
    sequence = 2
    while candidate.exists():
        candidate = (
            store.project_dir.parent / f"{base_name}_{sequence}.zip"
        )
        sequence += 1
    return candidate


def _original_batch_files(dataset_root: Path) -> list[tuple[Path, str]]:
    resolved_root = dataset_root.resolve()
    files: list[tuple[Path, str]] = []
    for path in sorted(
        dataset_root.rglob("*"), key=lambda value: str(value).casefold()
    ):
        if path.is_symlink():
            raise ReturnPackageError(
                "The original batch contains a linked file or folder that "
                "cannot be included safely."
            )
        if not path.is_file():
            continue
        try:
            resolved_path = path.resolve(strict=True)
            relative_path = resolved_path.relative_to(resolved_root)
        except (OSError, ValueError) as exc:
            raise ReturnPackageError(
                "A file in the original batch could not be verified."
            ) from exc
        files.append(
            (
                resolved_path,
                f"{dataset_root.name}/{relative_path.as_posix()}",
            )
        )
    return files


def create_return_package(
    dataset: Dataset,
    store: AnnotationStore,
    *,
    include_original: bool = False,
    created_at: datetime | None = None,
) -> ReturnPackageResult:
    """Validate and create a ZIP containing the standard annotation files."""
    reviewed_count = validate_return_package(dataset, store)
    store.write_reviewed_manifest(dataset)

    files = [store.project_dir / name for name in RETURN_FILE_NAMES]
    missing_files = [path.name for path in files if not path.is_file()]
    if missing_files:
        raise ReturnPackageError(
            "The annotation folder is incomplete. Missing: "
            + ", ".join(missing_files)
        )

    timestamp = (created_at or datetime.now()).strftime("%Y%m%d_%H%M%S")
    archive_path = _available_archive_path(
        dataset,
        store,
        timestamp,
        include_original,
    )
    archive_files: list[tuple[Path, str]] = []
    if include_original:
        archive_files.extend(_original_batch_files(dataset.root))
    archive_files.extend(
        (path, f"{store.project_dir.name}/{path.name}") for path in files
    )
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{archive_path.stem}_",
        suffix=".tmp",
        dir=archive_path.parent,
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        with zipfile.ZipFile(
            temporary_path,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as archive:
            for path, archive_name in archive_files:
                archive.write(path, arcname=archive_name)
        with zipfile.ZipFile(temporary_path, mode="r") as archive:
            if bad_file := archive.testzip():
                raise OSError(f"Could not verify {bad_file} in the return ZIP.")
        os.replace(temporary_path, archive_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()

    return ReturnPackageResult(
        archive_path=archive_path,
        reviewed_count=reviewed_count,
        includes_original=include_original,
    )
