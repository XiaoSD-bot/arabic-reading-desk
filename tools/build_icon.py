"""Build the monochrome 阿语阅读台 desktop icon without external design assets."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "assets"
FONT = Path(r"C:\Windows\Fonts\segoeuib.ttf")


def build_master() -> Image.Image:
    size = 1024
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (44, 44, size - 44, size - 44),
        radius=210,
        fill=(27, 27, 27, 255),
    )
    font = ImageFont.truetype(str(FONT), 690)
    text = "ت"
    bbox = draw.textbbox((0, 0), text, font=font, direction="rtl", language="ar")
    width = bbox[2] - bbox[0]
    height = bbox[3] - bbox[1]
    x = (size - width) / 2 - bbox[0]
    y = (size - height) / 2 - bbox[1] - 8
    draw.text(
        (x, y),
        text,
        font=font,
        fill=(250, 250, 248, 255),
        direction="rtl",
        language="ar",
    )
    return image


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    master = build_master()
    preview = master.resize((256, 256), Image.Resampling.LANCZOS)
    preview.save(OUTPUT / "nur-icon.png")
    master.save(
        OUTPUT / "nur.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Wrote {OUTPUT / 'nur.ico'}")
    print(f"Wrote {OUTPUT / 'nur-icon.png'}")


if __name__ == "__main__":
    main()
