import argparse

from guidezilla_annotator.single_instance import (
    SingleInstanceGuard,
    notify_already_running,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Review and classify multi-camera inspection detections."
    )
    parser.add_argument(
        "folder",
        nargs="?",
        help="Optional machine-export folder to open at startup.",
    )
    args = parser.parse_args()

    instance = SingleInstanceGuard()
    if not instance.acquire():
        notify_already_running()
        return 0
    try:
        # Delay the heavier UI import until this process owns the app mutex.
        from guidezilla_annotator.ui import run

        run(args.folder)
    finally:
        instance.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
