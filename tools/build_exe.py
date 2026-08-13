from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from guidezilla_annotator import __version__  # noqa: E402


def _version_tuple(version: str) -> tuple[int, int, int, int]:
    numbers = []
    for part in version.split("."):
        digits = "".join(character for character in part if character.isdigit())
        numbers.append(int(digits or 0))
    return tuple((numbers + [0, 0, 0, 0])[:4])  # type: ignore[return-value]


def _write_version_file(path: Path) -> None:
    version_tuple = _version_tuple(__version__)
    dotted_version = ".".join(str(value) for value in version_tuple)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={version_tuple},
    prodvers={version_tuple},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [
          StringStruct('CompanyName', 'Taymer International'),
          StringStruct('FileDescription', 'Annotation Review'),
          StringStruct('FileVersion', '{dotted_version}'),
          StringStruct('InternalName', 'AnnotationReview'),
          StringStruct('OriginalFilename', 'AnnotationReview-{__version__}.exe'),
          StringStruct('ProductName', 'Annotation Review'),
          StringStruct('ProductVersion', '{dotted_version}')
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""",
        encoding="utf-8",
    )


def _release_file_is_locked(path: Path) -> bool:
    if not path.exists() or os.name != "nt":
        return False

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create_file.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    generic_read = 0x80000000
    open_existing = 3
    file_attribute_normal = 0x80
    invalid_handle = ctypes.c_void_p(-1).value
    handle = create_file(
        str(path),
        generic_read,
        0,
        None,
        open_existing,
        file_attribute_normal,
        None,
    )
    if handle == invalid_handle:
        return ctypes.get_last_error() in (5, 32, 33)
    close_handle(handle)
    return False


def _ensure_release_is_replaceable(path: Path) -> None:
    for attempt in range(5):
        if not _release_file_is_locked(path):
            return
        time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(
        f"Close {path.name} before rebuilding it, then run build_exe.bat again."
    )


def _publish_release(staged_output: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    _ensure_release_is_replaceable(output)
    pending_output = output.with_name(output.name + ".new")
    try:
        shutil.copy2(staged_output, pending_output)
        for attempt in range(5):
            try:
                os.replace(pending_output, output)
                return
            except PermissionError:
                if attempt == 4:
                    raise RuntimeError(
                        f"Windows could not replace {output.name}. Close the "
                        "running app and pause OneDrive sync, then retry."
                    ) from None
                time.sleep(0.5 * (attempt + 1))
    finally:
        if pending_output.exists():
            try:
                pending_output.unlink()
            except OSError:
                pass


def main() -> None:
    icon_path = PROJECT_ROOT / "assets" / "TaymerLogo.ico"
    png_path = PROJECT_ROOT / "assets" / "TaymerLogo.png"
    in_app_logo_path = PROJECT_ROOT / "assets" / "TaymerLogoInApp-header.png"
    if not all(
        path.exists() for path in (icon_path, png_path, in_app_logo_path)
    ):
        raise FileNotFoundError(
            "Prepared logo assets are missing. Run tools/prepare_icon.py first."
        )

    executable_name = f"AnnotationReview-{__version__}"
    output = PROJECT_ROOT / "dist" / f"{executable_name}.exe"
    _ensure_release_is_replaceable(output)

    temporary_root = Path(
        tempfile.mkdtemp(prefix=f"{executable_name}-build-")
    )
    version_file = temporary_root / "windows_version_info.txt"
    spec_path = temporary_root / "spec"
    work_path = temporary_root / "work"
    staged_dist = temporary_root / "dist"
    spec_path.mkdir(parents=True, exist_ok=True)
    _write_version_file(version_file)
    add_data_separator = os.pathsep
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        executable_name,
        "--icon",
        str(icon_path),
        "--version-file",
        str(version_file),
        "--add-data",
        f"{png_path}{add_data_separator}assets",
        "--add-data",
        f"{in_app_logo_path}{add_data_separator}assets",
        "--distpath",
        str(staged_dist),
        "--workpath",
        str(work_path),
        "--specpath",
        str(spec_path),
        str(PROJECT_ROOT / "main.py"),
    ]
    try:
        print(f"Building Annotation Review {__version__}...", flush=True)
        subprocess.run(command, cwd=PROJECT_ROOT, check=True)
        staged_output = staged_dist / f"{executable_name}.exe"
        if not staged_output.exists():
            raise FileNotFoundError(
                f"PyInstaller did not create {staged_output}"
            )
        _publish_release(staged_output, output)
        print(f"Release created: {output}", flush=True)
    finally:
        shutil.rmtree(temporary_root, ignore_errors=True)


if __name__ == "__main__":
    main()
