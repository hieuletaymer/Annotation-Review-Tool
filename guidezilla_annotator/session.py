"""Small machine-local session file for reopening the last review position."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path


SESSION_SCHEMA_VERSION = 2
SESSION_FILE_NAME = "session.json"
DEFAULT_REVIEWER_NAME = "BSCI"


def _application_directory() -> Path:
    """Return the folder containing the packaged EXE (or source checkout)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _windows_machine_guid() -> str:
    if os.name != "nt":
        return ""
    try:
        import winreg

        access = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            0,
            access,
        ) as key:
            value, _value_type = winreg.QueryValueEx(key, "MachineGuid")
        return str(value).strip()
    except (ImportError, OSError):
        return ""


def _machine_fingerprint() -> str:
    """Return a one-way machine identifier without storing raw OS identifiers."""
    identity = _windows_machine_guid()
    if not identity:
        identity = f"{platform.node()}|{uuid.getnode():012x}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SessionState:
    dataset_path: str
    filter_name: str = "Review Queue"
    sort_name: str = "Priority"
    view_mode: str = "Defect Focus"
    run_key: str = ""
    defect_id: str = ""
    reviewer_name: str = DEFAULT_REVIEWER_NAME

    @property
    def selected_key(self) -> tuple[str, str] | None:
        if self.run_key and self.defect_id:
            return self.run_key, self.defect_id
        return None


class SessionStore:
    def __init__(
        self,
        path: str | Path | None = None,
        *,
        machine_id: str | None = None,
    ):
        self.path = Path(path) if path else self.default_path()
        self.machine_id = machine_id or _machine_fingerprint()

    @classmethod
    def default_path(cls) -> Path:
        return _application_directory() / SESSION_FILE_NAME

    def load(self) -> SessionState | None:
        return self._load_path(self.path)

    def _load_path(self, path: Path) -> SessionState | None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if (
                not isinstance(payload, dict)
                or payload.get("schema_version") != SESSION_SCHEMA_VERSION
                or payload.get("machine_id") != self.machine_id
            ):
                return None
            state = payload.get("state")
            if not isinstance(state, dict):
                return None
            dataset_path = state.get("dataset_path")
            if not isinstance(dataset_path, str) or not dataset_path.strip():
                return None
            reviewer_name = state.get(
                "reviewer_name", DEFAULT_REVIEWER_NAME
            )
            if not isinstance(reviewer_name, str) or not reviewer_name.strip():
                reviewer_name = DEFAULT_REVIEWER_NAME
            return SessionState(
                dataset_path=dataset_path,
                filter_name=str(state.get("filter_name", "Review Queue")),
                sort_name=str(
                    state.get("sort_name", "Priority")
                ),
                view_mode=str(state.get("view_mode", "Defect Focus")),
                run_key=str(state.get("run_key", "")),
                defect_id=str(state.get("defect_id", "")),
                reviewer_name=reviewer_name.strip(),
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            return None

    def save(self, state: SessionState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(self.path.suffix + ".tmp")
        payload = {
            "schema_version": SESSION_SCHEMA_VERSION,
            "machine_id": self.machine_id,
            "state": asdict(state),
        }
        temporary_path.write_text(
            json.dumps(payload, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(self.path)
