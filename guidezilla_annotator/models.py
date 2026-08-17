from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping


ALLOWED_EXPORT_IMAGE_SUFFIXES = frozenset({".png"})


def resolve_export_image(
    run_directory: Path,
    relative_path: str,
) -> Path | None:
    """Resolve a machine-export PNG without allowing path traversal."""
    path_text = relative_path.strip()
    if not path_text:
        return None
    candidate = Path(path_text)
    if candidate.is_absolute():
        return None
    try:
        run_root = run_directory.resolve(strict=True)
        resolved = run_root.joinpath(
            *path_text.replace("\\", "/").split("/")
        ).resolve(strict=True)
        resolved.relative_to(run_root)
    except (OSError, ValueError):
        return None
    if (
        not resolved.is_file()
        or resolved.suffix.lower() not in ALLOWED_EXPORT_IMAGE_SUFFIXES
    ):
        return None
    return resolved


@dataclass(frozen=True)
class ImageRecord:
    trigger_id: str
    camera: int
    sequence: str
    position_in: str
    relative_path: str
    absolute_path: Path
    image_kind: str


@dataclass(frozen=True)
class DefectItem:
    run_key: str
    part_name: str
    run_name: str
    defect_id: str
    kind: str
    trigger_id: str
    camera: int
    center_image: str
    processed_image: str
    box: tuple[int, int, int, int]
    boundary_gate_status: str
    auto_decision: str
    production_decision: str
    predicted_class: str
    pass_risk: str
    direct_clear_fail: str
    detector_confidence: str
    fails_part: bool
    source_row: Mapping[str, str] = field(repr=False, compare=False)

    @property
    def key(self) -> tuple[str, str]:
        return self.run_key, self.defect_id

    @property
    def display_run(self) -> str:
        return f"{self.part_name} / {self.run_name}"


@dataclass
class RunData:
    key: str
    part_name: str
    run_name: str
    directory: Path
    summary: dict[str, str]
    images: dict[tuple[str, int], ImageRecord]
    defects: list[DefectItem]
    defects_by_capture: dict[tuple[str, int], list[DefectItem]]

    def image_for(self, trigger_id: str, camera: int) -> Path | None:
        record = self.images.get((trigger_id, camera))
        return record.absolute_path if record else None

    def processed_image_for(self, item: DefectItem) -> Path | None:
        """Resolve a saved processed/stitched image from the machine export."""
        return resolve_export_image(self.directory, item.processed_image)


@dataclass
class Dataset:
    root: Path
    runs: list[RunData]
    defects: list[DefectItem]
    run_lookup: dict[str, RunData]
    defect_lookup: dict[tuple[str, str], DefectItem]
    defect_types: list[str]

    def run_for(self, item: DefectItem) -> RunData:
        return self.run_lookup[item.run_key]
