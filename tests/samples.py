"""Makes one small, real file of every kind the tests feed to the app."""

from __future__ import annotations

import io
import json
import struct
import subprocess
import tarfile
import zipfile
import zlib
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from converter.core import tool

SRT = "1\n00:00:00,000 --> 00:00:01,000\nHello there\n\n2\n00:00:01,000 --> 00:00:02,000\nCafé <i>time</i>\n"
MARKDOWN = """# Title

Some **bold** text with an accent: café. And a list:
- one
- two

| Name | Age |
|------|-----|
| Ann  | 31  |

![a picture](picture.png)
"""
PEOPLE = [
    {"name": "Ann", "age": 31, "code": "007"},
    {"name": "Zoë", "age": 4.5, "code": "=1+1"},
]


def ffmpeg(*args):
    subprocess.run([tool("ffmpeg"), "-y", "-loglevel", "error", *map(str, args)], check=True)


def picture(size=(160, 100)) -> Image.Image:
    """Red, green, blue and see-through quarters with a dot, so mistakes are easy to spot."""
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    w, h = size[0] // 2, size[1] // 2
    draw.rectangle((0, 0, w - 1, h - 1), "red")
    draw.rectangle((w, 0, size[0], h - 1), "lime")
    draw.rectangle((0, h, w - 1, size[1]), "blue")
    return im


def make_all(folder: Path) -> dict[str, Path]:
    made = {}

    def new(name: str) -> Path:
        path = folder / name
        made[name] = path
        return path

    images(new)
    raw_photo(new("photo.dng"))
    media(new)
    documents(new, folder)
    data(new)
    archives(new)
    fonts(new)
    return made


def images(new):
    import pillow_heif
    import pillow_jxl  # noqa: F401

    pillow_heif.register_heif_opener()
    im = picture()
    rgb = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im).convert("RGB")
    for name in "png webp avif heic tiff tga ico icns jp2 dds qoi jxl sgi".split():
        im.save(new(f"image.{name}"), {"heic": "HEIF", "tga": "TGA", "jp2": "JPEG2000"}.get(name))
    for name in "jpg bmp pcx ppm".split():
        rgb.save(new(f"image.{name}"))
    rgb.convert("L").save(new("image.pgm"))
    rgb.convert("1").save(new("image.pbm"))
    rgb.convert("1").save(new("image.xbm"))
    rgb.quantize(256).save(new("image.blp"))
    from psd_tools import PSDImage

    PSDImage.frompil(im).save(new("image.psd"))
    base = new("image.png")
    for name in "exr hdr dpx ras jls wbmp xwd pfm fits".split():
        codec = {"ras": ["-c:v", "sunrast"]}.get(name, [])
        ffmpeg("-i", base, "-frames:v", 1, "-update", 1, *codec, new(f"image.{name}"))
    new("image.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="10">'
        '<rect width="8" height="5" fill="red"/><rect x="8" width="8" height="5" fill="lime"/>'
        '<rect y="5" width="8" height="5" fill="blue"/></svg>'
    )
    frames = []
    for step in range(6):
        frame = im.copy()
        ImageDraw.Draw(frame).ellipse((step * 20, 40, step * 20 + 20, 60), fill="black")
        frames.append(frame)
    moving = {"save_all": True, "append_images": frames[1:], "duration": 100, "loop": 0}
    frames[0].save(new("moving.gif"), disposal=2, **moving)
    frames[0].save(new("moving.webp"), lossless=True, **moving)
    frames[0].save(new("moving.apng"), "PNG", **moving)
    rgb.save(new("scan.tiff"), save_all=True, append_images=[rgb.rotate(180), rgb])


def raw_photo(path: Path):
    """A tiny but valid camera RAW file: a TIFF holding raw sensor values."""
    height, width = 96, 128
    sensor = np.full((height, width), 3000, "<u2")  # green
    sensor[0::2, 0::2] = 12000  # red
    sensor[1::2, 1::2] = 3000  # blue
    entries = [
        (254, 4, [0]), (256, 4, [width]), (257, 4, [height]), (258, 3, [16]), (259, 3, [1]),
        (262, 3, [32803]), (271, 2, b"Test\0"), (272, 2, b"Camera\0"), (273, 4, ["data"]), (274, 3, [1]),
        (277, 3, [1]), (278, 4, [height]), (279, 4, [width * height * 2]), (284, 3, [1]),
        (33421, 3, [2, 2]), (33422, 1, bytes([0, 1, 1, 2])), (50706, 1, bytes([1, 4, 0, 0])),
        (50707, 1, bytes([1, 1, 0, 0])), (50708, 2, b"Test Camera\0"), (50714, 3, [0]), (50717, 4, [16383]),
        (50721, 10, [(1, 1), (0, 1), (0, 1), (0, 1), (1, 1), (0, 1), (0, 1), (0, 1), (1, 1)]),
        (50728, 5, [(1, 1), (1, 1), (1, 1)]), (50778, 3, [21]),
    ]  # fmt: skip
    table_size = 8 + 2 + 12 * len(entries) + 4
    packed, extra = [], b""
    values = {}
    for tag, kind, value in entries:
        if isinstance(value, bytes):
            raw = value
            count = len(value)
        else:
            count = len(value)
            code = {3: "H", 4: "I", 5: "II", 10: "ii"}[kind]
            flat = [n for v in value for n in (v if isinstance(v, tuple) else (v,))]
            raw = None if flat == ["data"] else struct.pack("<" + code[0] * len(flat), *flat)
        values[tag] = (kind, count, raw)
    total_extra = sum(len(r) + len(r) % 2 for _, _, r in values.values() if r and len(r) > 4)
    for tag, (kind, count, raw) in values.items():
        if raw is None:
            raw = struct.pack("<I", table_size + total_extra)
        if len(raw) > 4:
            offset = table_size + len(extra)
            extra += raw + b"\0" * (len(raw) % 2)
            raw = struct.pack("<I", offset)
        packed.append(struct.pack("<HHI", tag, kind, count) + raw.ljust(4, b"\0"))
    header = b"II*\0" + struct.pack("<IH", 8, len(entries))
    path.write_bytes(header + b"".join(packed) + b"\0" * 4 + extra + sensor.tobytes())


def media(new):
    video = ["-f", "lavfi", "-i", "testsrc=size=321x181:rate=25:duration=2"]
    sound = ["-f", "lavfi", "-i", "sine=frequency=440:duration=2"]
    h264 = ["-c:v", "libx264", "-pix_fmt", "yuv444p", "-preset", "ultrafast"]
    even = ["-vf", "scale=320:180", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast"]
    subs = new("words.srt")
    subs.write_text(SRT, "utf-8")
    ffmpeg(*video, *sound, *even, "-c:a", "aac", new("clip.mp4"))
    # Odd size, 4:4:4 colour and subtitles: everything that trips up a naive conversion.
    ffmpeg(*video, *sound, "-i", subs, *h264, "-c:a", "flac", "-c:s", "srt", new("awkward.mkv"))
    ffmpeg(*video, "-vf", "scale=320:180", "-c:v", "libx265", "-preset", "ultrafast", "-x265-params",
           "log-level=error", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1", "-colorspace", "bt2020nc",
           "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", new("phone-hdr.mov"))  # fmt: skip
    for name in "webm avi wmv flv mpg ts 3gp ogv".split():
        source = made_from(new, "clip.mp4")
        extra = ["-vf", "scale=176:144", "-ar", 8000, "-ac", 1] if name == "3gp" else []
        ffmpeg("-i", source, "-t", 1, *extra, new(f"clip.{name}"))
    ffmpeg(*sound, "-c:a", "pcm_s24le", new("tone.wav"))
    cover = made_from(new, "image.jpg")
    ffmpeg(*sound, "-i", cover, "-map", 0, "-map", 1, "-c:v", "mjpeg", "-disposition:v", "attached_pic",
           "-metadata", "title=Tone", new("tone.mp3"))  # fmt: skip
    for name in "flac ogg opus m4a aac wma aiff ac3 mp2 mka caf au wv tta".split():
        ffmpeg("-i", made_from(new, "tone.wav"), new(f"tone.{name}"))
    ffmpeg("-i", made_from(new, "tone.wav"), "-ar", 8000, "-ac", 1, new("tone.amr"))
    for name in "vtt ass lrc".split():
        ffmpeg("-i", subs, new(f"words.{name}"))


def made_from(new, name: str) -> Path:
    return new(name)


def documents(new, folder: Path):
    picture().save(folder / "picture.png")
    source = new("doc.md")
    source.write_text(MARKDOWN, "utf-8")
    kinds = "docx odt html rtf epub fb2 rst tex org ipynb pptx typ adoc textile wiki opml".split()
    writers = {"wiki": "mediawiki", "adoc": "asciidoc", "typ": "typst", "tex": "latex", "html": "html5"}
    for name in kinds:
        subprocess.run(
            [tool("pandoc"), source, "-s", "-t", writers.get(name, name), "-o", new(f"doc.{name}"),
             "--metadata", "title=Doc"],
            cwd=folder, check=True, stderr=subprocess.DEVNULL,
        )  # fmt: skip
    new("doc.txt").write_bytes("First line\r\nsecond line\r\n\r\nNew paragraph, café & <tags>".encode("cp1252"))
    import pymupdf

    pdf = pymupdf.open()
    for number in (1, 2):
        page = pdf.new_page()
        page.insert_text((72, 72), f"Hello from page {number}", fontsize=20)
        page.insert_image((72, 100, 232, 200), filename=str(folder / "picture.png"))
    pdf.save(new("doc.pdf"))
    with zipfile.ZipFile(new("comic.cbz"), "w") as comic:
        comic.write(folder / "picture.png", "1.png")
        comic.write(folder / "picture.png", "2.png")


def data(new):
    import openpyxl
    import yaml

    new("table.json").write_text(json.dumps(PEOPLE, ensure_ascii=False), "utf-8")
    new("table.jsonl").write_text("\n".join(json.dumps(p) for p in PEOPLE), "utf-8")
    new("table.yaml").write_text(yaml.safe_dump(PEOPLE, allow_unicode=True), "utf-8")
    new("table.toml").write_text('title = "x"\n[[people]]\nname = "Ann"\nage = 31\n', "utf-8")
    new("table.xml").write_text(
        "<people><person id='1'><name>Ann</name></person><person id='2'><name>Zoë</name></person></people>", "utf-8"
    )
    rows = [["name", "age", "code"], *([p["name"], p["age"], p["code"]] for p in PEOPLE)]
    new("table.csv").write_text("\n".join(";".join(map(str, r)) for r in rows), "cp1252")
    new("table.tsv").write_text("\n".join("\t".join(map(str, r)) for r in rows), "utf-8")
    book = openpyxl.Workbook()
    for row in rows[:2]:
        book.active.append(row)
    book.create_sheet("Second").append(["only", "header"])
    book.save(new("table.xlsx"))


def archives(new):
    files = {"readme.txt": b"hi", "folder/naïve.txt": b"nested", ".hidden": b"dot"}
    with zipfile.ZipFile(new("pack.zip"), "w") as pack:
        for name, content in files.items():
            pack.writestr(name, content)
    for name in ("tar", "tar.gz", "tar.bz2", "tar.xz", "tgz"):
        mode = {"tar": "w", "tgz": "w:gz"}.get(name, "w:" + name.rpartition(".")[2])
        with tarfile.open(new(f"pack.{name}"), mode) as pack:
            for inner, content in files.items():
                info = tarfile.TarInfo(inner)
                info.size = len(content)
                pack.addfile(info, io.BytesIO(content))
    new("pack.rar").write_bytes(rar(files))
    new("pack.cbr").write_bytes(rar(files))
    seven = new("pack.7z")
    seven.unlink(missing_ok=True)
    # The names are read from the zip's folder listing, so pack a real folder instead.
    source = seven.parent / "seven"
    for name, content in files.items():
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_bytes(content)
    subprocess.run([tool("7zz"), "a", "-bso0", seven, "."], cwd=source, check=True)


def rar(files: dict[str, bytes]) -> bytes:
    """An uncompressed RAR archive. Nothing free can write these, but storing is simple."""

    def block(kind: int, flags: int, body: bytes) -> bytes:
        head = struct.pack("<BHH", kind, flags, 7 + len(body)) + body
        return struct.pack("<H", zlib.crc32(head) & 0xFFFF) + head

    out = b"Rar!\x1a\x07\x00" + block(0x73, 0, b"\0" * 6)
    for name, content in files.items():
        encoded = name.replace("/", "\\").encode("ascii", "replace").replace(b"?", b"i")
        size = len(content)
        fields = struct.pack("<IIBIIBBHI", size, size, 0, zlib.crc32(content), 0x58000000, 20, 0x30, len(encoded), 32)
        out += block(0x74, 0x8000, fields + encoded) + content
    return out + block(0x7B, 0x4000, b"")


def fonts(new):
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    pen = TTGlyphPen(None)
    for step, point in enumerate([(0, 0), (0, 700), (500, 700)]):
        (pen.moveTo if step == 0 else pen.lineTo)(point)
    pen.closePath()
    builder = FontBuilder(1000)
    builder.setupGlyphOrder([".notdef", "A"])
    builder.setupCharacterMap({65: "A"})
    builder.setupGlyf({".notdef": TTGlyphPen(None).glyph(), "A": pen.glyph()})
    builder.setupHorizontalMetrics({".notdef": (500, 0), "A": (500, 0)})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Test", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    builder.save(new("font.ttf"))
    for flavour in ("woff", "woff2"):
        builder.font.flavor = flavour
        builder.font.save(new(f"font.{flavour}"))


def made_names() -> list[str]:
    """Names of all samples, known before they are made so each gets its own test."""
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        return sorted(make_all(Path(folder)))
