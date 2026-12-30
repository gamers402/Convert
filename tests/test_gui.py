"""Drives the real window, without a screen."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from converter import gui


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    ini = str(tmp_path / "settings.ini")
    monkeypatch.setattr(gui, "QSettings", lambda *_: QSettings(ini, QSettings.Format.IniFormat))
    window = gui.Window()
    window.app = app
    window.set_folder(tmp_path / "out")
    window.show()
    yield window
    window.running = 0
    window.close()


def wait(window, until, seconds=60):
    end = time.time() + seconds
    while not until():
        assert time.time() < end, "took too long"
        window.app.processEvents()
        time.sleep(0.005)


def test_convert_a_mixed_list(window, samples):
    window.add([samples[n] for n in ("image.png", "clip.mp4", "doc.md", "phone-hdr.mov", "pack.rar")])
    window.choose(window.rows[1], "mp3")
    window.choose(window.rows[3], "mp3")
    window.go.click()
    assert window.go.text() == "Cancel"
    wait(window, lambda: window.running == 0)
    assert [row.state for row in window.rows] == ["done", "done", "done", "failed", "done"]
    assert window.status.text() == "4 done, 1 failed"
    assert all(row.result.exists() for row in window.rows if row.state == "done")

    # Pressing it again only retries what failed.
    window.choose(window.rows[3], "mp4")
    window.go.click()
    assert window.running == 1
    wait(window, lambda: window.running == 0)
    assert window.status.text() == "5 done"


def test_choices(window, samples):
    window.add([samples["image.png"], samples["image.bmp"], samples["clip.mp4"], samples["image.png"]])
    assert len(window.rows) == 3, "the same file shouldn't be listed twice"
    window.choose_for_all("webp")
    assert [row.target for row in window.rows] == ["webp", "webp", "webp"]
    window.table.selectRow(0)
    window.choose(window.rows[1], "gif")
    assert [row.target for row in window.rows] == ["webp", "gif", "webp"], "only selected files change together"
    window.clear()
    window.add([samples["image.bmp"]])
    assert window.rows[0].target == "gif", "remembers the last choice"


def test_cancel_and_remove_while_running(window, samples):
    window.add([samples["clip.webm"], samples["clip.mp4"], samples["awkward.mkv"]])
    window.choose_for_all("webm")
    window.choose_for_all("mp4")
    window.go.click()
    window.remove(window.rows[0])
    window.go.click()
    wait(window, lambda: window.running == 0)
    assert len(window.rows) == 2
    assert window.go.text() == "Convert" and window.go.isEnabled()
    window.go.click()
    wait(window, lambda: window.running == 0)
    assert [row.state for row in window.rows] == ["done", "done"]


def test_unknown_files_are_explained(window, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(gui.QMessageBox, "information", lambda *args: shown.append(args[-1]))
    (tmp_path / "game.exe").write_bytes(b"MZ")
    window.add([tmp_path / "game.exe"])
    assert not window.rows and "game.exe" in shown[0]
