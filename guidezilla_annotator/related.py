"""Find repeated detections that may show the same physical issue.

The inspection machine can capture overlapping views of one part. A physical
issue may therefore appear more than once in the review queue. This module
uses the machine-reported axial position and camera-space X coordinate to
group nearby detections without changing or automatically copying labels.
"""

from __future__ import annotations

from collections import defaultdict

from .models import Dataset, DefectItem


PIXELS_PER_INCH = 3681.16
POSITION_TOLERANCE_PX = 20.0
X_TOLERANCE_PX = 20.0


def _safe_float(value: object) -> float | None:
    try:
        if value is None or str(value).strip() == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _center_x(item: DefectItem) -> float:
    return (item.box[0] + item.box[2]) / 2.0


def _effective_position_px(dataset: Dataset, item: DefectItem) -> float | None:
    """Return a global-ish axial location suitable for duplicate matching."""
    defect_position = _safe_float(item.source_row.get("position_in"))
    if defect_position is not None:
        return defect_position * PIXELS_PER_INCH

    run = dataset.run_for(item)
    image = run.images.get((item.trigger_id, item.camera))
    image_position = _safe_float(image.position_in) if image else None
    if image_position is None:
        return None
    center_y = (item.box[1] + item.box[3]) / 2.0
    return image_position * PIXELS_PER_INCH + center_y


def _bounded_groups(
    rows: list[tuple[DefectItem, float, float]],
) -> list[list[DefectItem]]:
    """Greedy complete-link clustering that cannot form long match chains."""
    clusters: list[list[tuple[DefectItem, float, float]]] = []
    for row in sorted(rows, key=lambda value: (value[2], value[1])):
        compatible: list[
            tuple[float, list[tuple[DefectItem, float, float]]]
        ] = []
        for cluster in clusters:
            if not all(
                abs(existing[1] - row[1]) <= X_TOLERANCE_PX
                and abs(existing[2] - row[2]) <= POSITION_TOLERANCE_PX
                for existing in cluster
            ):
                continue
            center_x = sum(existing[1] for existing in cluster) / len(cluster)
            center_position = (
                sum(existing[2] for existing in cluster) / len(cluster)
            )
            distance = abs(center_x - row[1]) + abs(
                center_position - row[2]
            )
            compatible.append((distance, cluster))
        if compatible:
            min(compatible, key=lambda value: value[0])[1].append(row)
        else:
            clusters.append([row])
    return [[row[0] for row in cluster] for cluster in clusters]


class RelatedDetectionIndex:
    """Lookup for detections likely to represent one physical location."""

    def __init__(self) -> None:
        self.by_detection: dict[
            tuple[str, str], tuple[DefectItem, ...]
        ] = {}

    @classmethod
    def build(cls, dataset: Dataset) -> "RelatedDetectionIndex":
        index = cls()
        buckets: dict[
            tuple[str, int], list[tuple[DefectItem, float, float]]
        ] = defaultdict(list)
        manifest_order = {
            item.key: order for order, item in enumerate(dataset.defects)
        }

        for item in dataset.defects:
            position = _effective_position_px(dataset, item)
            if position is None:
                continue
            buckets[(item.run_key, item.camera)].append(
                (item, _center_x(item), position)
            )

        for rows in buckets.values():
            for group in _bounded_groups(rows):
                if len(group) < 2:
                    continue
                group.sort(key=lambda item: manifest_order[item.key])
                frozen_group = tuple(group)
                for item in group:
                    index.by_detection[item.key] = frozen_group
        return index

    def group_for(self, item: DefectItem) -> tuple[DefectItem, ...]:
        return self.by_detection.get(item.key, (item,))

    def related_to(self, item: DefectItem) -> tuple[DefectItem, ...]:
        return tuple(
            candidate
            for candidate in self.group_for(item)
            if candidate.key != item.key
        )
