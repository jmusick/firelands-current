from hashlib import sha256
import json
from pathlib import Path
import sys
from uuid import NAMESPACE_URL, uuid5

from PIL import Image, ImageDraw, ImageFont, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from project_library import REPOSITORY_DIRECTORY, campaign_directory


HERE = campaign_directory("2026-12-albums")
SOURCE = REPOSITORY_DIRECTORY.parent
PROJECTS = SOURCE.parent / "Projects"
SIZES = {"leaderboard": (728, 90), "mobile": (320, 100), "rectangle": (300, 250), "billboard": (970, 250)}
FONT_ROOT = Path("C:/Windows/Fonts")
CAMPAIGNS = [
    {
        "slug": "reverie", "brand": "Pneumaris", "title": "Reverie", "old_title": "Anathema",
        "business_id": "2adf961c-e24d-1dbc-ee14-19801f18f5e2", "old_id": "a717f87e-dadf-8584-cbc4-8bbd0945754d",
        "href": "https://pneumarisband.com/music/#reverie",
        "cover": PROJECTS / "pneumaris/assets/albums/reverie/artwork/reverie-cover-distribution-5016x5016.jpg",
        "body": "18 songs blending gothic metal, industrial pop and piano ballads.",
        "line": "Gothic metal, industrial pop and piano ballads",
        "bg": "#111826", "fg": "#fbf1de", "accent": "#e7bf7d", "font": "georgia.ttf",
    },
    {
        "slug": "second-nature", "brand": "Dorian Black", "title": "Second Nature", "old_title": "After Tonight",
        "business_id": "a4e4a955-e75f-09db-977b-0e4a1b46c3fe", "old_id": "2d1715f8-f131-c8fc-2652-1761791ea5bc",
        "href": "https://dorianblack.com/music/#second-nature",
        "cover": SOURCE / "dorian-black/src/assets/second-nature-cover.jpg",
        "body": "12 synth-pop songs about the love that outlasts last call.",
        "line": "Synth-pop about the love that outlasts last call",
        "bg": "#211321", "fg": "#fff0f1", "accent": "#ffb3c6", "font": "segoeuib.ttf",
    },
]


def campaign_id(key):
    return str(uuid5(NAMESPACE_URL, f"https://firelandscurrent.com/ad-creatives/2026-12-albums/{key}"))


def render(ad, cover, size):
    w, h = SIZES[size]
    canvas = Image.new("RGB", (w * 2, h * 2), ad["bg"])
    draw = ImageDraw.Draw(canvas)

    def text(x, y, value, points, filename, color, anchor="lt"):
        font = ImageFont.truetype(str(FONT_ROOT / filename), points * 2)
        bounds = draw.textbbox((2 * x, 2 * y), value, font=font, anchor=anchor)
        if bounds[0] < 0 or bounds[2] > 2 * w or bounds[1] < 0 or bounds[3] > 2 * h:
            raise ValueError(f"{ad['title']} {size}: text outside banner: {value}")
        draw.text((2 * x, 2 * y), value, font=font, fill=color, anchor=anchor)

    def artwork(x, y, edge):
        draw.rectangle((2 * x - 1, 2 * y - 1, 2 * (x + edge), 2 * (y + edge)), fill=ad["accent"])
        canvas.paste(ImageOps.contain(cover, (2 * edge, 2 * edge), Image.Resampling.LANCZOS), (2 * x, 2 * y))

    def button(x, y, width, height, points):
        draw.rounded_rectangle((2 * x, 2 * y, 2 * (x + width), 2 * (y + height)), radius=6, fill=ad["accent"])
        text(x + width / 2, y + height / 2, "Listen now", points, "segoeuib.ttf", ad["bg"], "mm")

    brand, title = ad["brand"].upper(), ad["title"]
    fg, accent, title_font = ad["fg"], ad["accent"], ad["font"]
    ui = "segoeuib.ttf"
    if size == "rectangle":
        artwork(83, 13, 134)
        text(150, 157, brand, 12, ui, accent, "mt")
        text(150, 175, title, 31, title_font, fg, "mt")
        button(100, 214, 100, 25, 13)
    elif size == "mobile":
        artwork(9, 9, 82)
        text(104, 13, brand, 11, ui, accent)
        text(104, 30, title, 26, title_font, fg)
        button(104, 65, 86, 24, 12)
    elif size == "leaderboard":
        artwork(9, 9, 72)
        text(101, 16, brand, 12, ui, accent)
        text(101, 37, title, 33, title_font, fg)
        button(596, 28, 110, 34, 15)
    else:
        artwork(717, 16, 218)
        text(42, 33, brand, 19, ui, accent)
        text(42, 67, title, 60, title_font, fg)
        text(43, 139, ad["line"], 20, "segoeui.ttf", fg)
        button(43, 183, 132, 39, 16)
    return canvas


def main():
    output = HERE / "webp"
    output.mkdir(parents=True, exist_ok=True)
    manifest = []
    sheet = Image.new("RGB", (1018, 1584), "#f4f1ea")
    labels = ImageDraw.Draw(sheet)
    font = ImageFont.truetype(str(FONT_ROOT / "segoeuib.ttf"), 19)
    for index, ad in enumerate(CAMPAIGNS):
        cover = Image.open(ad["cover"]).convert("RGB")
        if cover.width != cover.height:
            raise ValueError(f"Expected square cover for {ad['title']}")
        record = {**ad, "cover": ad["cover"].as_posix(), "id": campaign_id(ad["slug"]), "images": []}
        offset = index * 780
        labels.text((24, 15 + offset), f"{ad['brand']} / {ad['title']}", font=font, fill="#20232a")
        positions = {"billboard": (24, 52), "leaderboard": (24, 324), "mobile": (24, 436), "rectangle": (368, 436)}
        for size, (w, h) in SIZES.items():
            art = render(ad, cover, size)
            file = output / f"{ad['slug']}-{size}.webp"
            art.save(file, "WEBP", quality=91, method=6)
            content = file.read_bytes()
            if len(content) >= 1024 * 1024:
                raise ValueError(f"{file} exceeds the 1 MB upload limit")
            digest = sha256(content).hexdigest()
            media_id = campaign_id(f"{ad['slug']}/{size}/{digest}")
            record["images"].append({
                "size": size, "file": file.relative_to(HERE).as_posix(), "bytes": len(content), "sha256": digest,
                "width": w, "height": h, "media_id": media_id, "key": f"library/{media_id}.webp",
            })
            with Image.open(file) as exported:
                if exported.size != (2 * w, 2 * h) or exported.format != "WEBP":
                    raise ValueError(f"Unexpected image dimensions or format in {file}")
                sheet.paste(exported.resize((w, h), Image.Resampling.LANCZOS), (positions[size][0], positions[size][1] + offset))
        manifest.append(record)
    sheet.crop((0, 0, 1018, 1490)).save(HERE / "preview.png")
    (HERE / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Created eight WebP ads and a preview in {HERE}")


if __name__ == "__main__":
    main()
