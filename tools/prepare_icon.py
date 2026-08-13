from __future__ import annotations

from pathlib import Path

from PIL import Image


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT_ROOT / "TaymerLogo.jpg"
ASSET_DIR = PROJECT_ROOT / "assets"
PNG_OUTPUT = ASSET_DIR / "TaymerLogo.png"
ICO_OUTPUT = ASSET_DIR / "TaymerLogo.ico"


def main() -> None:
    if not SOURCE.exists():
        if PNG_OUTPUT.exists() and ICO_OUTPUT.exists():
            try:
                with Image.open(PNG_OUTPUT) as prepared_png:
                    prepared_png.verify()
                with Image.open(ICO_OUTPUT) as prepared_icon:
                    prepared_icon.verify()
            except OSError as exc:
                raise FileNotFoundError(
                    "The source JPG is missing and an existing prepared logo "
                    f"asset is invalid: {exc}"
                ) from exc
            print(f"Logo source not present; reusing {PNG_OUTPUT}")
            print(f"Logo source not present; reusing {ICO_OUTPUT}")
            return
        raise FileNotFoundError(
            "Logo source and prepared icon assets are missing. Restore either "
            f"{SOURCE} or both {PNG_OUTPUT} and {ICO_OUTPUT}."
        )

    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    with Image.open(SOURCE) as source:
        source = source.convert("RGB")
        corners = (
            source.getpixel((0, 0)),
            source.getpixel((source.width - 1, 0)),
            source.getpixel((0, source.height - 1)),
            source.getpixel((source.width - 1, source.height - 1)),
        )
        background = tuple(
            round(sum(pixel[channel] for pixel in corners) / len(corners))
            for channel in range(3)
        )
        canvas = Image.new("RGB", (512, 512), background)
        available_width = 464
        available_height = 464
        scale = min(
            available_width / source.width,
            available_height / source.height,
        )
        resized = source.resize(
            (
                max(1, round(source.width * scale)),
                max(1, round(source.height * scale)),
            ),
            Image.Resampling.LANCZOS,
        )
        position = (
            (canvas.width - resized.width) // 2,
            (canvas.height - resized.height) // 2,
        )
        canvas.paste(resized, position)

    canvas.save(PNG_OUTPUT, format="PNG", optimize=True)
    canvas.save(
        ICO_OUTPUT,
        format="ICO",
        sizes=[
            (16, 16),
            (24, 24),
            (32, 32),
            (48, 48),
            (64, 64),
            (128, 128),
            (256, 256),
        ],
    )
    print(f"Created {PNG_OUTPUT}")
    print(f"Created {ICO_OUTPUT}")


if __name__ == "__main__":
    main()
