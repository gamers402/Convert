"""The window: drop files in, pick what they should become, press Convert."""

from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFontMetrics, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import APP_NAME, engine, media
from .core import Cancelled, CancelToken, ConvertError

NAMES = {
    "folder": "Unpacked folder",
    "heic": "HEIC (iPhone photo)",
    "ico": "ICO (Windows icon)",
    "icns": "ICNS (Mac icon)",
    "svg": "SVG (traced shapes)",
    "psd": "PSD (Photoshop)",
    "docx": "DOCX (Word)",
    "xlsx": "XLSX (Excel)",
    "pptx": "PPTX (PowerPoint)",
    "md": "MD (Markdown)",
    "txt": "TXT (plain text)",
    "tex": "TEX (LaTeX)",
    "typ": "TYP (Typst)",
    "apng": "APNG (animated PNG)",
}
QUALITIES = {"small": "Smaller files", "balanced": "Balanced", "best": "Best quality"}

LIGHT = {
    "bg": "#f5f6f5", "card": "#ffffff", "line": "#d9dedb", "text": "#1d2421", "soft": "#5d6863",
    "accent": "#2f6f5e", "accent2": "#275d4f", "on_accent": "#ffffff", "hover": "#eaf0ed", "bad": "#b3362b",
}  # fmt: skip
DARK = {
    "bg": "#1b1f1d", "card": "#242927", "line": "#3a423e", "text": "#e8ecea", "soft": "#9aa6a0",
    "accent": "#7cc4ae", "accent2": "#93d2be", "on_accent": "#10231d", "hover": "#2e3532", "bad": "#f08a7e",
}  # fmt: skip


def style(c: dict) -> str:
    return f"""
    QMainWindow, QWidget#root {{ background: {c["bg"]}; }}
    QLabel {{ color: {c["text"]}; }}
    QLabel#soft {{ color: {c["soft"]}; }}
    QLabel#big {{ font-size: 19px; font-weight: 600; }}
    QTableWidget {{ background: {c["card"]}; color: {c["text"]}; border: 1px solid {c["line"]};
        border-radius: 8px; outline: 0; }}
    QTableWidget::item {{ border-bottom: 1px solid {c["line"]}; padding: 0 10px; }}
    QTableWidget::item:selected {{ background: {c["hover"]}; color: {c["text"]}; }}
    QHeaderView {{ background: transparent; }}
    QHeaderView::section {{ background: transparent; color: {c["soft"]}; border: 0;
        border-bottom: 1px solid {c["line"]}; padding: 8px 10px; }}
    QPushButton, QToolButton {{ background: {c["card"]}; color: {c["text"]};
        border: 1px solid {c["line"]}; border-radius: 6px; padding: 6px 12px; }}
    QPushButton:hover, QToolButton:hover {{ background: {c["hover"]}; }}
    QPushButton:focus, QToolButton:focus {{ border-color: {c["accent"]}; }}
    QPushButton:disabled, QToolButton:disabled {{ color: {c["soft"]}; }}
    QToolButton::menu-indicator {{ image: none; }}
    QToolButton#target {{ text-align: left; }}
    QToolButton#remove {{ border: 0; background: transparent; color: {c["soft"]}; padding: 4px; font-size: 15px; }}
    QToolButton#remove:hover {{ color: {c["bad"]}; }}
    QPushButton#go {{ background: {c["accent"]}; color: {c["on_accent"]}; border-color: {c["accent"]};
        font-weight: 600; padding: 9px 26px; }}
    QPushButton#go:hover {{ background: {c["accent2"]}; }}
    QPushButton#go:disabled {{ background: {c["line"]}; border-color: {c["line"]}; color: {c["soft"]}; }}
    QMenu {{ background: {c["card"]}; color: {c["text"]}; border: 1px solid {c["line"]}; padding: 4px; }}
    QMenu::item {{ padding: 6px 24px 6px 14px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {c["hover"]}; }}
    QMenu::separator {{ height: 1px; background: {c["line"]}; margin: 4px 8px; }}
    QProgressBar {{ background: {c["line"]}; border: 0; border-radius: 3px; max-height: 6px; min-height: 6px; }}
    QProgressBar::chunk {{ background: {c["accent"]}; border-radius: 3px; }}
    QToolTip {{ background: {c["card"]}; color: {c["text"]}; border: 1px solid {c["line"]}; padding: 4px; }}
    """


def short_name(target: str) -> str:
    return "Folder" if target == "folder" else target.upper()


def long_name(target: str) -> str:
    return NAMES.get(target, target.upper())


def file_size(count: float) -> str:
    for unit in ("B", "KB", "MB"):
        if count < 1024:
            return f"{count:.0f} {unit}"
        count /= 1024
    return f"{count:.1f} GB"


def resource(name: str) -> str:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent.parent))
    return str(base / "assets" / name)


def show_in_folder(path: Path):
    if sys.platform == "win32":
        # Explorer needs the quotes exactly here, which a list of arguments wouldn't give it.
        subprocess.Popen(f'explorer /select,"{path}"')
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


class DropArea(QFrame):
    """What you see before there are any files."""

    browse = Signal()

    def __init__(self):
        super().__init__()
        self.active = False
        self.colours = LIGHT
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        title = QLabel("Drop files here", objectName="big")
        hint = QLabel("Photos, videos, music, documents, spreadsheets, archives, fonts", objectName="soft")
        button = QPushButton("Choose files")
        button.clicked.connect(self.browse)
        layout = QVBoxLayout(self)
        layout.addStretch()
        for widget in (title, hint):
            layout.addWidget(widget, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addSpacing(14)
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addStretch()

    def mouseReleaseEvent(self, event):
        self.browse.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(self.colours["accent" if self.active else "line"]), 2, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(self.colours["hover" if self.active else "card"]))
        painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 12, 12)


class Row(QObject):
    """One file in the list, with its widgets."""

    # Work happens on other threads. Signals bring the news back to the window's own thread.
    progressed = Signal(float)
    finished = Signal(object, object)  # result path, error

    def __init__(self, path: Path, groups: dict[str, list[str]]):
        super().__init__()
        self.path = path
        self.ext = engine.split_name(path)[1]
        self.groups = groups
        self.target = next(iter(groups.values()))[0]
        self.state = "waiting"  # waiting, queued, running, done, failed
        self.result: Path | None = None
        self.cancel = CancelToken()

        self.name_item = QTableWidgetItem(path.name)
        self.name_item.setToolTip(str(path))
        self.size_item = QTableWidgetItem(file_size(path.stat().st_size))
        self.button = QToolButton(objectName="target")
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.button.setFixedWidth(100)
        self.bar = QProgressBar(textVisible=False)
        self.bar.setRange(0, 1000)
        self.bar.hide()
        self.note = QLabel("", objectName="soft")
        self.open_button = QToolButton(text="Show")
        self.open_button.setToolTip("Show the finished file in its folder")
        self.open_button.hide()
        self.remove_button = QToolButton(text="✕", objectName="remove")
        self.remove_button.setToolTip("Take off the list")
        self.set_target(self.target)

    def can_become(self, target: str) -> bool:
        return any(target in names for names in self.groups.values())

    def set_target(self, target: str):
        self.target = target
        self.button.setText(f"{short_name(target)}  ▾")
        self.button.setAccessibleName(f"Convert {self.path.name} to {short_name(target)}")
        if self.state in ("done", "failed"):
            self.reset()

    def reset(self):
        self.state = "waiting"
        self.bar.hide()
        self.open_button.hide()
        self.say("")

    def say(self, text: str, tooltip: str = "", colour: str | None = None):
        self.note.setText(QFontMetrics(self.note.font()).elidedText(text, Qt.TextElideMode.ElideRight, 215))
        self.note.setToolTip(tooltip)
        self.note.setStyleSheet(f"color: {colour};" if colour else "")
        self.note.show()


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(resource("icon.ico")))
        self.setAcceptDrops(True)
        self.resize(860, 560)
        self.setMinimumSize(660, 400)
        self.settings = QSettings(APP_NAME, APP_NAME)
        self.rows: list[Row] = []
        self.running = 0
        # Several pictures at once is faster. FFmpeg already uses every core for one video.
        self.light_pool = ThreadPoolExecutor(max(2, min(4, (os.cpu_count() or 2) - 1)))
        self.heavy_pool = ThreadPoolExecutor(1)
        self.build()
        self.apply_theme()
        QApplication.styleHints().colorSchemeChanged.connect(self.apply_theme)
        self.refresh()

    # --- layout ---

    def build(self):
        root = QWidget(objectName="root")
        self.setCentralWidget(root)
        page = QVBoxLayout(root)
        page.setContentsMargins(18, 16, 18, 16)
        page.setSpacing(12)

        self.drop_area = DropArea()
        self.drop_area.browse.connect(self.browse)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["File", "Size", "Convert to", "Progress", ""])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(46)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 86), (2, 124), (3, 250), (4, 52)):
            self.table.setColumnWidth(column, width)

        add = QPushButton("Add files")
        add.clicked.connect(self.browse)
        self.clear_button = QPushButton("Clear list")
        self.clear_button.clicked.connect(self.clear)
        self.all_button = QToolButton(text="Set all to  ▾")
        self.all_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.all_menu = QMenu(self.all_button)
        self.all_menu.aboutToShow.connect(self.fill_all_menu)
        self.all_button.setMenu(self.all_menu)
        tools = QHBoxLayout()
        tools.addWidget(add)
        tools.addWidget(self.clear_button)
        tools.addStretch()
        tools.addWidget(self.all_button)

        files = QWidget()
        files_layout = QVBoxLayout(files)
        files_layout.setContentsMargins(0, 0, 0, 0)
        files_layout.setSpacing(12)
        files_layout.addLayout(tools)
        files_layout.addWidget(self.table)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.drop_area)
        self.stack.addWidget(files)
        page.addWidget(self.stack, 1)

        self.quality_button = QToolButton()
        self.quality_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.quality_button)
        for value, label in QUALITIES.items():
            menu.addAction(label, lambda value=value: self.set_quality(value))
        self.quality_button.setMenu(menu)
        self.save_to = QToolButton()
        self.save_to.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.save_to)
        menu.addAction("Next to the original", lambda: self.set_folder(None))
        menu.addAction("Pick a folder…", self.pick_folder)
        self.save_to.setMenu(menu)
        self.status = QLabel("", objectName="soft")
        self.go = QPushButton("Convert", objectName="go")
        self.go.clicked.connect(self.start_or_cancel)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        bottom.addWidget(QLabel("Quality", objectName="soft"))
        bottom.addWidget(self.quality_button)
        bottom.addSpacing(10)
        bottom.addWidget(QLabel("Save", objectName="soft"))
        bottom.addWidget(self.save_to)
        bottom.addStretch()
        bottom.addWidget(self.status)
        bottom.addSpacing(8)
        bottom.addWidget(self.go)
        page.addLayout(bottom)

        self.set_quality(self.settings.value("quality", "balanced"))
        saved = self.settings.value("folder", "")
        self.set_folder(Path(saved) if saved and Path(saved).is_dir() else None)

    def apply_theme(self):
        dark = QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        self.colours = DARK if dark else LIGHT
        self.drop_area.colours = self.colours
        QApplication.instance().setStyleSheet(style(self.colours))
        for row in self.rows:
            if row.state == "failed":
                row.note.setStyleSheet(f"color: {self.colours['bad']};")
        self.drop_area.update()

    # --- adding and removing files ---

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.drop_area.active = True
            self.drop_area.update()

    def dragLeaveEvent(self, event):
        self.drop_area.active = False
        self.drop_area.update()

    def dropEvent(self, event):
        self.dragLeaveEvent(event)
        event.acceptProposedAction()
        self.add([Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()])

    def browse(self):
        start = self.settings.value("last_folder", str(Path.home()))
        names, _ = QFileDialog.getOpenFileNames(self, "Choose files", start)
        if names:
            self.settings.setValue("last_folder", str(Path(names[0]).parent))
            self.add([Path(name) for name in names])

    def add(self, paths: list[Path]):
        skipped = []
        known = {row.path for row in self.rows}
        for given in paths:
            if given.is_dir():
                found = [p for p in sorted(given.rglob("*")) if p.is_file() and engine.is_supported(p)]
            else:
                found = [given]
            for path in found:
                if path in known or not path.is_file():
                    continue
                groups = engine.targets_for(path)
                if groups:
                    known.add(path)
                    self.add_row(Row(path, groups))
                else:
                    skipped.append(path.name)
        self.refresh()
        self.go.setFocus()
        if skipped:
            shown = "\n".join(skipped[:10]) + (f"\nand {len(skipped) - 10} more" if len(skipped) > 10 else "")
            office = any(name.lower().endswith((".doc", ".ppt", ".odp")) for name in skipped)
            hint = "\n\nOld Office files need LibreOffice installed (it's free)." if office else ""
            QMessageBox.information(self, APP_NAME, f"These can't be converted:\n\n{shown}{hint}")

    def add_row(self, row: Row):
        last = self.settings.value(f"target/{row.ext}", "")
        if last and row.can_become(last):
            row.set_target(last)
        self.rows.append(row)
        index = self.table.rowCount()
        self.table.insertRow(index)
        self.table.setItem(index, 0, row.name_item)
        self.table.setItem(index, 1, row.size_item)

        menu = QMenu(row.button)
        menu.aboutToShow.connect(lambda: self.fill_menu(menu, row.groups, lambda t: self.choose(row, t)))
        row.button.setMenu(menu)
        self.table.setCellWidget(index, 2, centred(row.button))
        self.table.setCellWidget(index, 3, centred(row.bar, row.note, row.open_button))
        self.table.setCellWidget(index, 4, centred(row.remove_button))
        row.remove_button.clicked.connect(lambda: self.remove(row))
        row.open_button.clicked.connect(lambda: show_in_folder(row.result))
        row.progressed.connect(lambda fraction: self.on_progress(row, fraction))
        row.finished.connect(lambda result, error: self.on_finished(row, result, error))

    def remove(self, row: Row):
        row.cancel.cancel()
        if row in self.rows:
            self.table.removeRow(self.rows.index(row))
            self.rows.remove(row)
        self.refresh()

    def clear(self):
        for row in list(self.rows):
            self.remove(row)

    # --- choosing what to make ---

    def fill_menu(self, menu: QMenu, groups: dict[str, list[str]], choose):
        """The usual choices up front, everything else one level down."""
        menu.clear()
        for number, (title, names) in enumerate(groups.items()):
            if number == 1:
                menu.addSeparator()
            place = menu if number == 0 else menu.addMenu(title)
            for name in names:
                place.addAction(long_name(name), lambda name=name: choose(name))

    def fill_all_menu(self):
        groups: dict[str, list[str]] = {}
        for row in self.rows:
            for title, names in row.groups.items():
                merged = groups.setdefault(title, [])
                merged += [name for name in names if name not in merged]
        self.fill_menu(self.all_menu, groups, self.choose_for_all)

    def choose(self, row: Row, target: str):
        """Changing one of several selected files changes them all."""
        selected = {index.row() for index in self.table.selectionModel().selectedRows()}
        here = self.rows.index(row)
        for index in selected if here in selected else {here}:
            self.set_target(self.rows[index], target)
        self.refresh()

    def choose_for_all(self, target: str):
        for row in self.rows:
            self.set_target(row, target)
        self.refresh()

    def set_target(self, row: Row, target: str):
        if row.can_become(target) and row.state not in ("queued", "running"):
            row.set_target(target)
            self.settings.setValue(f"target/{row.ext}", target)

    # --- quality and where to save ---

    def set_quality(self, value: str):
        self.quality = value if value in QUALITIES else "balanced"
        self.settings.setValue("quality", self.quality)
        self.quality_button.setText(f"{QUALITIES[self.quality]}  ▾")

    def set_folder(self, folder: Path | None):
        self.folder = folder
        self.settings.setValue("folder", str(folder) if folder else "")
        text = f"in {folder.name or folder}" if folder else "next to the original"
        text = QFontMetrics(self.save_to.font()).elidedText(text, Qt.TextElideMode.ElideMiddle, 170)
        self.save_to.setText(f"{text}  ▾")
        self.save_to.setToolTip(str(folder) if folder else "Each new file goes in the same folder as the original")

    def pick_folder(self):
        name = QFileDialog.getExistingDirectory(self, "Save to", str(self.folder or Path.home()))
        if name:
            self.set_folder(Path(name))

    # --- converting ---

    def start_or_cancel(self):
        if self.running:
            for row in self.rows:
                row.cancel.cancel()
            return
        for row in self.rows:
            if row.state == "done":
                continue
            row.reset()
            row.state = "queued"
            row.say("Waiting")
            row.cancel = CancelToken()
            heavy = row.ext in media.VIDEO_IN or row.target in media.VIDEO
            pool = self.heavy_pool if heavy else self.light_pool
            pool.submit(self.work, row, row.path, row.target, self.folder, self.quality, row.cancel)
            self.running += 1
        self.refresh()

    @staticmethod
    def work(row: Row, path: Path, target: str, folder: Path | None, quality: str, cancel: CancelToken):
        result = error = None
        try:
            if not cancel.cancelled:
                row.progressed.emit(0.0)
            result = engine.convert(path, target, folder, quality, cancel, row.progressed.emit)
        except Exception as caught:
            error = caught
        row.finished.emit(result, error)

    def on_progress(self, row: Row, fraction: float):
        if row not in self.rows:
            return
        if row.state == "queued":
            row.state = "running"
            row.note.hide()
            row.bar.show()
        # Some conversions can't tell how far along they are; those get a moving bar.
        row.bar.setRange(0, 1000 if fraction else 0)
        row.bar.setValue(int(fraction * 1000))

    def on_finished(self, row: Row, result: Path | None, error: Exception | None):
        self.running -= 1
        if row not in self.rows:  # taken off the list while it was converting
            return self.refresh()
        row.bar.hide()
        if result:
            row.state = "done"
            row.result = result
            size = "" if result.is_dir() else f", {file_size(result.stat().st_size)}"
            row.say(f"Done{size}", str(result))
            row.open_button.show()
        elif isinstance(error, Cancelled):
            row.state = "waiting"
            row.say("Cancelled")
        else:
            row.state = "failed"
            details = getattr(error, "details", "") or ""
            text = str(error) if isinstance(error, ConvertError) else f"Something went wrong: {error}"
            row.say(text, f"{text}\n\n{details[:1500]}".strip(), self.colours["bad"])
        self.refresh()

    # --- keeping the window honest ---

    def refresh(self):
        self.stack.setCurrentIndex(1 if self.rows else 0)
        busy = self.running > 0
        count = {state: sum(row.state == state for row in self.rows) for state in ("done", "failed")}
        left = len(self.rows) - count["done"]
        self.go.setText("Cancel" if busy else "Convert")
        self.go.setEnabled(busy or left > 0)
        for widget in (self.quality_button, self.save_to, self.all_button, self.clear_button):
            widget.setEnabled(not busy)
        for row in self.rows:
            row.button.setEnabled(row.state not in ("queued", "running"))
        parts = []
        if busy:
            parts.append(f"{self.running} to go")
        if count["done"]:
            parts.append(f"{count['done']} done")
        if count["failed"]:
            parts.append(f"{count['failed']} failed")
        if not parts and self.rows:
            parts.append(f"{len(self.rows)} file{'s' if len(self.rows) > 1 else ''}")
        self.status.setText(", ".join(parts))

    def closeEvent(self, event):
        if self.running:
            answer = QMessageBox.question(self, APP_NAME, "Still converting. Stop and close?")
            if answer != QMessageBox.StandardButton.Yes:
                return event.ignore()
        for row in self.rows:
            row.cancel.cancel()
        for pool in (self.light_pool, self.heavy_pool):
            pool.shutdown(wait=True, cancel_futures=True)
        event.accept()


def centred(*widgets: QWidget) -> QWidget:
    box = QWidget()
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        layout.addWidget(widget, 1 if isinstance(widget, (QLabel, QProgressBar)) else 0)
    return box


def run_gui(files: list[Path]) -> int:
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setApplicationName(APP_NAME)
    window = Window()
    window.show()
    if files:
        window.add([Path(file).resolve() for file in files])
    return app.exec()
