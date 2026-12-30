"""Converts every kind of file into everything it can become, then checks the tricky cases."""

import csv
import io
import json
import tarfile
import threading
import zipfile
from pathlib import Path

import numpy as np
import openpyxl
import pymupdf
import pytest
from PIL import Image, ImageCms
from samples import made_names, picture

from converter import documents, engine, images, media
from converter.core import Cancelled, CancelToken, ConvertError, Job, run, tool


def convert(src, target, tmp_path, **options) -> Path:
    return engine.convert(src, target, tmp_path / "out", **options)


def reopen(path: Path, tmp_path: Path) -> Image.Image:
    return images.load(Job(path, engine.split_name(path)[1], "png", path, tmp_path))


def codecs(path: Path) -> list[str]:
    return [s.codec for s in media.probe(path, CancelToken()).streams]


# --- everything into everything ---------------------------------------------


@pytest.mark.parametrize("name", made_names())
def test_every_target(samples, name, tmp_path):
    src = samples[name]
    targets = {t for group in engine.targets_for(src).values() for t in group}
    assert targets, "nothing on offer"
    problems = []
    for target in sorted(targets):
        if name == "phone-hdr.mov" and target in media.AUDIO:
            continue  # this clip is silent on purpose
        try:
            result = convert(src, target, tmp_path / target.replace(".", "-"))
            size = sum(f.stat().st_size for f in result.rglob("*")) if result.is_dir() else result.stat().st_size
            if not size:
                problems.append(f"{target}: empty")
            elif target in media.VIDEO | media.AUDIO:
                media.probe(result, CancelToken())
        except ConvertError as error:
            problems.append(f"{target}: {error} {error.details}")
    assert not problems, "\n".join(problems)
    assert not list(tmp_path.rglob(".convert-*")), "left temporary files behind"


COLOURLESS = {"pgm", "pbm", "xbm", "wbmp"}


@pytest.mark.parametrize("target", [t for t in images.POPULAR + images.MORE if t in images.INPUTS])
def test_picture_colours_survive(tmp_path, target):
    src = tmp_path / "in.png"
    picture((160, 160)).save(src) if target != "png" else picture((160, 160)).save(src := tmp_path / "in.webp", lossless=True)
    im = reopen(convert(src, target, tmp_path), tmp_path).convert("RGBA")
    spots = [im.getpixel((int(im.width * x), int(im.height * y))) for x, y in ((0.2, 0.2), (0.8, 0.2), (0.2, 0.8))]
    if target not in COLOURLESS:
        for got, wanted in zip(spots, ((255, 0, 0), (0, 255, 0), (0, 0, 255))):
            assert max(abs(a - b) for a, b in zip(got, wanted)) < 12, spots
    corner = im.getpixel((int(im.width * 0.8), int(im.height * 0.8)))
    if target in images.KEEPS_ALPHA:
        assert corner[3] == 0
    else:
        assert min(corner) > 245, "see-through parts should turn white"


# --- pictures ---------------------------------------------------------------


def test_photo_is_turned_upright_and_keeps_its_date(tmp_path):
    exif = Image.Exif()
    exif[274] = 6  # held sideways
    exif[306] = "2024:05:06 07:08:09"
    exif.get_ifd(0x8769)[36867] = "2024:05:06 07:08:09"
    Image.new("RGB", (80, 40), "red").save(tmp_path / "photo.jpg", exif=exif)
    for target in ("webp", "heic", "png"):
        with Image.open(convert(tmp_path / "photo.jpg", target, tmp_path)) as im:
            assert im.size == (40, 80)
            assert im.getexif().get(274, 1) == 1
            assert im.getexif()[306] == "2024:05:06 07:08:09"
            assert im.getexif().get_ifd(0x8769)[36867] == "2024:05:06 07:08:09"


def test_colour_profile_is_kept_or_baked_in(tmp_path):
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (20, 20), (200, 100, 50)).save(tmp_path / "a.png", icc_profile=profile)
    with Image.open(convert(tmp_path / "a.png", "jpg", tmp_path)) as im:
        assert im.info["icc_profile"] == profile
    with Image.open(convert(tmp_path / "a.png", "bmp", tmp_path)) as im:
        assert max(abs(a - b) for a, b in zip(im.getpixel((5, 5)), (200, 100, 50))) <= 2


def test_16_bit_grey_is_not_blown_out(tmp_path):
    Image.fromarray(np.full((20, 20), 32768, "u2")).save(tmp_path / "scan.png")
    with Image.open(convert(tmp_path / "scan.png", "jpg", tmp_path)) as im:
        assert abs(im.convert("L").getpixel((5, 5)) - 127) <= 2


def test_cmyk_jpg(tmp_path):
    Image.new("CMYK", (20, 20), (0, 255, 255, 0)).save(tmp_path / "print.jpg")
    with Image.open(convert(tmp_path / "print.jpg", "png", tmp_path)) as im:
        r, g, b = im.convert("RGB").getpixel((5, 5))
        assert r > 200 and g < 60 and b < 60


def test_animation_keeps_frames_and_speed(samples, tmp_path):
    for target in ("webp", "apng"):
        with Image.open(convert(samples["moving.gif"], target, tmp_path)) as im:
            assert im.n_frames == 6
            im.seek(1)
            im.load()
            assert im.info["duration"] == 100
    video = convert(samples["moving.gif"], "mp4", tmp_path)
    assert media.probe(video, CancelToken()).duration == pytest.approx(0.6, abs=0.15)


def test_every_scanned_page_is_kept(samples, tmp_path):
    with pymupdf.open(convert(samples["scan.tiff"], "pdf", tmp_path)) as pdf:
        assert len(pdf) == 3
        assert max(pdf[0].rect) < 900, "pages should be about A4 sized"
    assert len(list(convert(samples["scan.tiff"], "jpg", tmp_path).iterdir())) == 3


def test_icon_has_all_sizes(samples, tmp_path):
    with Image.open(convert(samples["image.svg"], "ico", tmp_path)) as im:
        assert {(16, 16), (32, 32), (48, 48), (256, 256)} <= im.info["sizes"]


# --- video and audio --------------------------------------------------------


def test_compatible_video_is_moved_without_reencoding(samples, tmp_path):
    before = video_packets(samples["clip.mp4"])
    assert video_packets(convert(samples["clip.mp4"], "mkv", tmp_path)) == before
    assert video_packets(convert(samples["clip.mp4"], "mkv", tmp_path, quality="small")) != before


def video_packets(path: Path) -> str:
    """A fingerprint of the picture data, without the container around it."""
    return run(
        [*media.FFMPEG(), "-i", path, "-map", "0:v", "-c", "copy", "-bsf:v", "h264_mp4toannexb", "-f", "md5", "-"],
        CancelToken(),
    )


def test_mp4_plays_on_plain_windows(samples, tmp_path):
    for name in ("phone-hdr.mov", "awkward.mkv", "clip.webm"):
        video = media.probe(convert(samples[name], "mp4", tmp_path), CancelToken()).of("Video")[0]
        assert video.codec == "h264" and video.is_plain_8bit and not video.is_hdr


def test_subtitles_come_along(samples, tmp_path):
    assert "mov_text" in codecs(convert(samples["awkward.mkv"], "mp4", tmp_path))


def test_sound_from_video_is_untouched_when_possible(samples, tmp_path):
    assert codecs(convert(samples["clip.mp4"], "m4a", tmp_path)) == ["aac"]
    mp3 = convert(samples["clip.mp4"], "mp3", tmp_path)
    assert codecs(mp3) == ["mp3"]
    assert media.probe(mp3, CancelToken()).duration == pytest.approx(2, abs=0.1)


def test_cover_art_and_bit_depth(samples, tmp_path):
    assert media.probe(convert(samples["tone.mp3"], "m4a", tmp_path), CancelToken()).cover
    assert media.probe(convert(samples["tone.mp3"], "flac", tmp_path), CancelToken()).cover
    assert codecs(convert(samples["tone.flac"], "wav", tmp_path)) == ["pcm_s24le"]


def test_surround_sound(tmp_path):
    src = tmp_path / "film.wav"
    layout = "pan=5.1(side)|c0=c0|c1=c0|c2=c0|c3=c0|c4=c0|c5=c0"
    run([*media.FFMPEG(), "-f", "lavfi", "-i", "sine=d=1", "-af", layout, src], CancelToken())
    for target in media.AUDIO_POPULAR + media.AUDIO_MORE:
        if target != "wav":
            convert(src, target, tmp_path)


def test_silent_video_says_so(samples, tmp_path):
    with pytest.raises(ConvertError, match="no sound"):
        convert(samples["phone-hdr.mov"], "mp3", tmp_path)


def test_progress_reaches_the_end(samples, tmp_path):
    seen = []
    convert(samples["clip.webm"], "mp4", tmp_path, on_progress=seen.append)
    assert seen == sorted(seen) and seen[-1] > 0.8


# --- documents, data, archives, fonts ---------------------------------------


def test_document_text_and_pictures_survive(samples, tmp_path):
    word = convert(samples["doc.md"], "docx", tmp_path)
    with zipfile.ZipFile(word) as z:
        assert any(n.startswith("word/media/") for n in z.namelist())
    page = convert(word, "html", tmp_path).read_text("utf-8")
    assert "café" in page and "data:image/png" in page
    markdown = convert(word, "md", tmp_path)
    assert (markdown.parent / f"{markdown.stem}_media").is_dir()
    with pymupdf.open(convert(samples["doc.md"], "pdf", tmp_path)) as pdf:
        assert "café" in pdf[0].get_text() and pdf[0].get_images()


@pytest.mark.skipif(not documents.find_browser(), reason="no browser here")
def test_web_pages_keep_their_design(tmp_path):
    (tmp_path / "page.html").write_text("<body style='background:#fff'><p style='color:#ff0000'>Red text</p>")
    job = Job(tmp_path / "page.html", "html", "pdf", tmp_path / "page.pdf", tmp_path)
    documents.print_with_browser(job, job.src)
    with pymupdf.open(job.out) as pdf:
        assert pdf[0].get_text("dict")["blocks"][0]["lines"][0]["spans"][0]["color"] == 0xFF0000


def test_old_windows_text_file(samples, tmp_path):
    page = convert(samples["doc.txt"], "html", tmp_path).read_text("utf-8")
    assert "café &amp; &lt;tags&gt;" in page


def test_pdf_pages(samples, tmp_path):
    pages = sorted(p.name for p in convert(samples["doc.pdf"], "png", tmp_path).iterdir())
    assert pages == ["doc 1.png", "doc 2.png"]
    assert "Hello from page 2" in convert(samples["doc.pdf"], "txt", tmp_path).read_text("utf-8")


def test_spreadsheet_values_are_not_mangled(samples, tmp_path):
    sheet = openpyxl.load_workbook(convert(samples["table.csv"], "xlsx", tmp_path)).active
    assert [[c.value for c in row] for row in sheet.iter_rows()] == [
        ["name", "age", "code"], ["Ann", 31, "007"], ["Zoë", 4.5, "=1+1"],
    ]  # fmt: skip
    assert sheet["C3"].data_type == "s", "text from a file must not turn into a formula"
    assert json.loads(convert(samples["table.csv"], "json", tmp_path).read_text("utf-8")) == [
        {"name": "Ann", "age": 31, "code": "007"},
        {"name": "Zoë", "age": 4.5, "code": "=1+1"},
    ]
    assert {p.name for p in convert(samples["table.xlsx"], "csv", tmp_path).iterdir()} == {"Sheet.csv", "Second.csv"}


def test_nested_data_becomes_a_table(tmp_path):
    (tmp_path / "a.json").write_text('{"ok": true, "users": [{"n": 1, "at": {"city": "Oslo"}}, {"n": 2}]}')
    text = convert(tmp_path / "a.json", "csv", tmp_path).read_text("utf-8-sig")
    assert list(csv.reader(io.StringIO(text))) == [["n", "at.city"], ["1", "Oslo"], ["2", ""]]


@pytest.mark.parametrize("name", ["pack.zip", "pack.7z", "pack.rar", "pack.tar.gz", "pack.tgz", "pack.tar"])
def test_archive_contents_survive(samples, tmp_path, name):
    for target in ("zip", "tar.xz"):
        if name.endswith(target):
            continue
        result = convert(samples[name], target, tmp_path)
        if target == "zip":
            with zipfile.ZipFile(result) as z:
                files = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
        else:
            with tarfile.open(result) as t:
                files = {m.name: t.extractfile(m).read() for m in t if m.isfile()}
        nested = "folder/naive.txt" if name.endswith("rar") else "folder/naïve.txt"
        assert files == {"readme.txt": b"hi", nested: b"nested", ".hidden": b"dot"}


def test_locked_archive_says_so(tmp_path):
    (tmp_path / "secret.txt").write_text("x")
    run([tool("7zz"), "a", "-phunter2", "locked.7z", "secret.txt"], CancelToken(), cwd=tmp_path)
    with pytest.raises(ConvertError, match="password"):
        convert(tmp_path / "locked.7z", "zip", tmp_path)


# --- being careful with people's files --------------------------------------


def test_never_overwrites(tmp_path):
    picture().save(tmp_path / "a.png")
    (tmp_path / "a.jpg").write_text("precious")
    assert engine.convert(tmp_path / "a.png", "jpg").name == "a (1).jpg"
    assert engine.convert(tmp_path / "a.png", "jpg").name == "a (2).jpg"
    assert (tmp_path / "a.jpg").read_text() == "precious"


def test_same_name_at_the_same_time(tmp_path):
    for ext in ("png", "bmp", "tga", "webp"):
        picture().save(tmp_path / f"a.{ext}")
    results = []
    threads = [
        threading.Thread(target=lambda e=ext: results.append(convert(tmp_path / f"a.{e}", "jpg", tmp_path)))
        for ext in ("png", "bmp", "tga", "webp")
    ]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert {r.name for r in results} == {"a.jpg", "a (1).jpg", "a (2).jpg", "a (3).jpg"}


@pytest.mark.parametrize("stem", ["100%d done", "-y", "naïve 日本語 [x] & 'q' (1)", "a.b.c", "50% off; ls"])
def test_awkward_names(samples, tmp_path, stem):
    for source, target in (("image.png", "jpg"), ("image.png", "dpx"), ("clip.mp4", "gif"), ("doc.md", "docx"),
                           ("pack.zip", "7z"), ("doc.docx", "md"), ("doc.html", "pdf")):  # fmt: skip
        src = tmp_path / f"{stem}{samples[source].suffix}"
        src.write_bytes(samples[source].read_bytes())
        assert convert(src, target, tmp_path).name == f"{stem}.{target}"


def test_damaged_files_leave_nothing_behind(tmp_path):
    for name, target in (("a.png", "jpg"), ("a.mp4", "mkv"), ("a.pdf", "docx"), ("a.zip", "7z"), ("a.xlsx", "csv"),
                         ("a.docx", "pdf"), ("a.ttf", "woff"), ("a.json", "yaml"), ("a.nef", "png")):  # fmt: skip
        (tmp_path / name).write_bytes(b"this is not that kind of file {")
        with pytest.raises(ConvertError):
            convert(tmp_path / name, target, tmp_path)
    assert not list((tmp_path / "out").iterdir())


def test_cancel_stops_ffmpeg_and_cleans_up(tmp_path):
    src = tmp_path / "long.mkv"
    source = "testsrc2=size=1280x720:rate=30:duration=60"
    run([*media.FFMPEG(), "-f", "lavfi", "-i", source, "-c:v", "libx264", "-preset", "ultrafast", src], CancelToken())
    token = CancelToken()
    with pytest.raises(Cancelled):
        convert(src, "webm", tmp_path, cancel=token, on_progress=lambda fraction: token.cancel())
    assert not list((tmp_path / "out").iterdir())
