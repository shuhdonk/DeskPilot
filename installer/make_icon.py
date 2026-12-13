"""Package the approved DeskPilot Apex artwork for Windows and preview it."""
from pathlib import Path
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent


def main() -> None:
    img = Image.open(HERE / "DeskPilot-Apex.png").convert("RGBA")
    sizes = [(n,n) for n in (16,20,24,32,40,48,64,96,128,256)]
    out = HERE / "app_icon.ico"
    img.save(out, format="ICO", sizes=sizes)

    # previews for the user to eyeball (the sizes that actually matter)
    for s in (256, 64, 32, 16):
        img.resize((s, s), Image.LANCZOS).save(HERE / f"preview_{s}.png")

    # contact sheet: icon at real display sizes on light AND dark desktops
    sheet_w, sheet_h = 1000, 340
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sheet)
    sd.rectangle((0, 0, sheet_w // 2, sheet_h), fill=(225, 228, 232, 255))
    sd.rectangle((sheet_w // 2, 0, sheet_w, sheet_h), fill=(23, 23, 23, 255))
    x = 40
    for s in (256, 64, 32, 16):
        tile_img = img.resize((s, s), Image.LANCZOS)
        sheet.alpha_composite(tile_img, (x, 40))
        sheet.alpha_composite(tile_img, (x + sheet_w // 2, 40))
        x += s + 20
    sheet.save(HERE / "preview_sheet.png")

    print(f"wrote {out}  ({out.stat().st_size} bytes)")
    print("sizes in ico:", sizes)
    print("previews:", [p.name for p in sorted(HERE.glob('preview_*.png'))])


if __name__ == "__main__":
    main()


