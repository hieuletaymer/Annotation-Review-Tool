"""Small per-user session file for reopening the last review position."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path


SESSION_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class SessionState:
    dataset_path: str
    filter_name: str = "Review Queue"
    sort_name: str = "Priority"
    view_mode: str = "Defect Focus"
    show_technical: bool = False
    run_key: str = ""
    defect_id: str = ""

    @property
    def selected_key(self) -> tuple[str, str] | None:
        if self.run_key and self.defect_id:
            return self.run_key, self.defect_id
        return None


class SessionStore:
    def __init__(self, path: str | Path | None = None):
        self._custom_path = path is not None
        self.path = Path(path) if path else self.default_path()

    @staticmethod
    def _data_root() -> Path:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data)
        return Path.home() / ".local" / "share"

    @classmethod
    def default_path(cls) -> Path:
        return cls._data_root() / "Taymer" / "AnnotationReview" / "session.json"

    @classmethod
    def legacy_path(cls) -> Path:
        return cls._data_root() / "Taymer" / "GuidezillaReview" / "session.json"

    def load(self) -> SessionState | None:
        state = self._load_path(self.path)
        if state is not None:
            return state
        if self._custom_path or self.path.exists():
            return None

        legacy_state = self._load_path(self.legacy_path())
        if legacy_state is not None:
            try:
                self.save(legacy_state)
            except OSError:
                pass
        return legacy_state

    @staticmethod
    def _load_path(path: Path) -> SessionState | None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if (
                not isinstance(payload, dict)
                or payload.get("schema_version") != SESSION_SCHEMA_VERSION
            ):
                return None
            state = payload.get("state")
            if not isinstance(state, dict):
                return None
            dataset_path = state.get("dataset_path")
            if not isinstance(dataset_path, str) or not dataset_path.strip():
                return None
            return SessionState(
                dataset_path=dataset_path,
                filter_name=str(state.get("filter_name", "Review Queue")),
                sort_name=str(
                    state.get("sort_name", "Priority")
                ),
                view_mode=str(state.get("view_mode", "Defect Focus")),
                show_technical=bool(state.get("show_technical", False)),
                run_key=str(state.get("run_key", "")),
                defect_id=str(state.get("defect_id", "")),
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            return None

    def save(self, state: SessionState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(self.path.suffix + ".tmp")
        payload = {
            "schema_version": SESSION_SCHEMA_VERSION,
            "state": asdict(state),
        }
        temporary_path.write_text(
            json.dumps(payload, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(self.path)
