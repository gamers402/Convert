"""Checks the finished app instead of the source: set CONVERT_EXE to its path.

One conversion for every bundled piece, since a forgotten file only shows up here.
"""

import os
import subprocess
import sys
import time

import pytest

EXE = os.environ.get("CONVERT_EXE")
pytestmark = pytest.mark.skipif(not EXE, reason="CONVERT_EXE isn't set")

CASES = [
    ("image.png", "jpg"), ("image.heic", "png"), ("image.png", "heic"), ("image.png", "avif"),
    ("image.png", "jxl"), ("image.jpg", "webp"), ("image.svg", "ico"), ("image.png", "svg"), ("image.png", "psd"),
    ("image.png", "exr"), ("photo.dng", "jpg"), ("scan.tiff", "pdf"), ("moving.gif", "mp4"), ("moving.webp", "gif"),
    ("clip.mp4", "webm"), ("awkward.mkv", "mp4"), ("phone-hdr.mov", "mp4"), ("clip.mp4", "gif"), ("clip.mp4", "avi"),
    ("clip.mp4", "wmv"), ("clip.mp4", "ogv"), ("clip.mp4", "mp3"), ("tone.wav", "flac"), ("tone.wav", "opus"),
    ("tone.wav", "ogg"), ("tone.wav", "amr"), ("words.srt", "vtt"), ("doc.md", "docx"), ("doc.md", "pdf"),
    ("doc.docx", "html"), ("doc.html", "pdf"), ("doc.pdf", "docx"), ("doc.pdf", "png"), ("doc.epub", "pdf"),
    ("table.csv", "xlsx"), ("table.xlsx", "json"), ("table.yaml", "toml"), ("table.csv", "pdf"), ("pack.rar", "zip"),
    ("pack.zip", "7z"), ("pack.zip", "tar.gz"), ("font.ttf", "woff2"),
]  # fmt: skip


@pytest.mark.parametrize(("name", "target"), CASES)
def test_finished_app(samples, tmp_path, name, target):
    log = tmp_path / "log.txt"
    done = subprocess.run(
        [EXE, samples[name], "--to", target, "--folder", tmp_path / "out", "--log", log], timeout=120, check=False
    )
    assert log.exists(), f"the app crashed ({done.returncode})"
    assert done.returncode == 0, log.read_text("utf-8")
    assert len(list((tmp_path / "out").iterdir())) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="looks for a real Windows window")
def test_window_opens(samples, tmp_path):
    import ctypes

    from PIL import ImageGrab

    app = subprocess.Popen([EXE, samples["image.heic"], samples["clip.mp4"], samples["doc.pdf"], samples["pack.rar"]])
    try:
        end = time.time() + 60
        while not ctypes.windll.user32.FindWindowW(None, "Convert"):
            assert app.poll() is None, "the app closed by itself"
            assert time.time() < end, "no window showed up"
            time.sleep(0.2)
        time.sleep(3)
        assert app.poll() is None, "the app closed by itself"
        if os.environ.get("SCREENSHOT"):
            ImageGrab.grab().save(os.environ["SCREENSHOT"])
    finally:
        app.kill()
