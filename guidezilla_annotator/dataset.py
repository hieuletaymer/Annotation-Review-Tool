from __future__ import annotations

import csv
import re
from collections import defaultdict
from pathlib import Path

from .models import (
    Dataset,
    DefectItem,
    ImageRecord,
    RunData,
    resolve_export_image,
)


STANDARD_DEFECT_TYPES = {
    "exposed_braid",
    "exposed_collar",
    "fm",
    "exposed_marker_band",
    "braid_overlap",
    "braid_boundary_overlap",
    "braid_gap",
}


class DatasetError(ValueError):
    """Raised when a selected folder is not a supported machine export."""


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _read_summary(path: Path) -> dict[str, str]:
    return {
        row.get("Key", ""): row.get("Value", "")
        for row in _read_csv(path)
        if row.get("Key")
    }


def _resolved_file_within(root: Path, path: Path) -> Path | None:
    """Return an existing file only when its resolved path stays in root."""
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError):
        return None
    return resolved if resolved.is_file() else None


def _as_int(value: str | None, default: int = 0) -> int:
    try:
        return int(float(value or ""))
    except (TypeError, ValueError):
        return default


def _as_bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "y"}


def _relative_run_key(root: Path, run_dir: Path) -> str:
    try:
        return run_dir.relative_to(root).as_posix()
    except ValueError:
        return run_dir.as_posix()


def _fallback_raw_image(run_dir: Path, trigger_id: str, camera: int) -> Path | None:
    image_dir = run_dir / "images"
    if not image_dir.is_dir():
        return None
    pattern = re.compile(
        rf"^trig{re.escape(trigger_id)}_cam{camera}(?:_|$)", re.IGNORECASE
    )
    candidates = [
        path
        for path in image_dir.glob("*.png")
        if pattern.search(path.name) and "overlay" not in path.name.lower()
    ]
    return (
        sorted(candidates, key=lambda path: (len(path.name), path.name))[0]
        if candidates
        else None
    )


def _load_images(run_dir: Path) -> dict[tuple[str, int], ImageRecord]:
    images: dict[tuple[str, int], ImageRecord] = {}
    for row in _read_csv(run_dir / "images.csv"):
        if (row.get("image_kind") or "raw").strip().lower() != "raw":
            continue
        trigger_id = (row.get("trigger_id") or "").strip()
        camera = _as_int(row.get("camera"))
        relative_path = (row.get("image_relative_path") or "").strip()
        if not trigger_id or camera not in range(1, 6) or not relative_path:
            continue
        absolute_path = resolve_export_image(run_dir, relative_path)
        if absolute_path is None:
            continue
        record = ImageRecord(
            trigger_id=trigger_id,
            camera=camera,
            sequence=(row.get("sequence") or "").strip(),
            position_in=(row.get("position_in") or "").strip(),
            relative_path=relative_path,
            absolute_path=absolute_path,
            image_kind=(row.get("image_kind") or "raw").strip(),
        )
        images.setdefault((trigger_id, camera), record)
    return images


def _load_run(root: Path, defects_csv: Path) -> RunData:
    run_dir = defects_csv.parent
    run_key = _relative_run_key(root, run_dir)
    part_name = run_dir.parent.name if run_dir.parent != root else root.name
    run_name = run_dir.name
    image_records = _load_images(run_dir)
    defects: list[DefectItem] = []
    by_capture: dict[tuple[str, int], list[DefectItem]] = defaultdict(list)

    for row in _read_csv(defects_csv):
        defect_id = (row.get("defect_id") or "").strip()
        trigger_id = (row.get("trigger_id") or "").strip()
        camera = _as_int(row.get("camera"))
        if not defect_id or not trigger_id or camera not in range(1, 6):
            continue
        item = DefectItem(
            run_key=run_key,
            part_name=part_name,
            run_name=run_name,
            defect_id=defect_id,
            kind=(row.get("kind") or "unknown").strip() or "unknown",
            trigger_id=trigger_id,
            camera=camera,
            center_image=(row.get("center_image") or "").strip(),
            processed_image=(row.get("processed_image") or "").strip(),
            box=(
                _as_int(row.get("box_x1")),
                _as_int(row.get("box_y1")),
                _as_int(row.get("box_x2")),
                _as_int(row.get("box_y2")),
            ),
            boundary_gate_status=(
                row.get("boundary_gate_status") or ""
            ).strip(),
            auto_decision=(row.get("auto_decision") or "").strip(),
            production_decision=(
                row.get("production_review_decision") or ""
            ).strip(),
            predicted_class=(row.get("predicted_class") or "").strip(),
            pass_risk=(row.get("pass_risk") or "").strip(),
            direct_clear_fail=(
                row.get("direct_clear_fail") or ""
            ).strip(),
            detector_confidence=(row.get("detector_confidence") or "").strip(),
            fails_part=_as_bool(row.get("fails_part")),
            source_row=row,
        )
        defects.append(item)
        by_capture[(trigger_id, camera)].append(item)

    for trigger_id in {item.trigger_id for item in defects}:
        for camera in range(1, 6):
            if (trigger_id, camera) in image_records:
                continue
            fallback = _fallback_raw_image(run_dir, trigger_id, camera)
            if fallback:
                image_records[(trigger_id, camera)] = ImageRecord(
                    trigger_id=trigger_id,
                    camera=camera,
                    sequence="",
                    position_in="",
                    relative_path=fallback.relative_to(run_dir).as_posix(),
                    absolute_path=fallback,
                    image_kind="raw",
                )

    return RunData(
        key=run_key,
        part_name=part_name,
        run_name=run_name,
        directory=run_dir,
        summary=_read_summary(run_dir / "scan_summary.csv"),
        images=image_records,
        defects=defects,
        defects_by_capture=dict(by_capture),
    )


def load_dataset(folder: str | Path) -> Dataset:
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise DatasetError(f"Folder does not exist: {root}")

    defect_files = sorted(
        {
            resolved
            for path in root.rglob("defects.csv")
            if (resolved := _resolved_file_within(root, path)) is not None
        },
        key=lambda path: str(path).casefold(),
    )
    if not defect_files:
        raise DatasetError(
            "No defects.csv files were found. Select a machine-export folder "
            "containing one or more run folders."
        )

    runs = [_load_run(root, path) for path in defect_files]
    runs = [run for run in runs if run.defects or (run.directory / "images.csv").exists()]
    defects = [item for run in runs for item in run.defects]
    if not defects:
        raise DatasetError("The selected export contains no detection records.")

    run_lookup = {run.key: run for run in runs}
    defect_lookup = {item.key: item for item in defects}
    defect_types = sorted(
        {item.kind for item in defects} | STANDARD_DEFECT_TYPES,
        key=lambda value: value.replace("_", " ").lower(),
    )
    return Dataset(
        root=root,
        runs=runs,
        defects=defects,
        run_lookup=run_lookup,
        defect_lookup=defect_lookup,
        defect_types=defect_types,
    )
