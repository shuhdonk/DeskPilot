"""Package the approved DeskPilot Sunrise artwork for Windows and Linux, and preview it. Tiny sizes have a simpler drawing."""
from pathlib import Path
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
SIZES = (256, 128, 96, 64, 48, 40, 32, 24, 20, 16)
SMALL = 24                       # up to this size the simpler drawing is used


def picture(size: int) -> Image.Image:
    art = "DeskPilot-Sunrise-small.png" if size <= SMALL else "DeskPilot-Sunrise.png"
    return Image.open(HERE / art).convert("RGBA").resize((size, size), Image.LANCZOS)


def main() -> None:
    first, *rest = [picture(n) for n in SIZES]
    out = HERE / "app_icon.ico"
    first.save(out, format="ICO", sizes=[(n, n) for n in SIZES], append_images=rest)
    first.save(HERE.parent / "app" / "deskpilot.png")          # the window and the menu entry on Linux

    # previews to eyeball, alone and on light and dark desktops
    sheet = Image.new("RGBA", (1000, 340), (23, 23, 23, 255))
    ImageDraw.Draw(sheet).rectangle((0, 0, 500, 340), fill=(225, 228, 232, 255))
    x = 40
    for n in (256, 64, 32, 16):
        tile = picture(n)
        tile.save(HERE / f"preview_{n}.png")
        sheet.alpha_composite(tile, (x, 40))
        sheet.alpha_composite(tile, (x + 500, 40))
        x += n + 20
    sheet.save(HERE / "preview_sheet.png")
    print(f"wrote {out}  ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
