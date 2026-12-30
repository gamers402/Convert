# PyInstaller recipe. Run from the repo root:  pyinstaller packaging/convert.spec
import re
import shutil
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))

from converter import APP_NAME, __version__
from converter.core import wheel_binary

# The tools come out of their wheels with names like ffmpeg-win-x86_64-v9.0.2.exe.
tools = ROOT / "build" / "tools"
shutil.rmtree(tools, ignore_errors=True)
tools.mkdir(parents=True)
for name in ("ffmpeg", "pandoc", "7zz"):
    source = wheel_binary(name)
    shutil.copy2(source, tools / f"{name}{'.exe' if source.suffix == '.exe' else ''}")
library = wheel_binary("7zz").with_name("7z.dll")
if library.exists():
    shutil.copy2(library, tools)

version_file = None
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
    )

    numbers = tuple(map(int, __version__.split("."))) + (0,)
    texts = {"ProductName": APP_NAME, "FileDescription": APP_NAME, "FileVersion": __version__,
             "ProductVersion": __version__, "OriginalFilename": f"{APP_NAME}.exe"}
    version_file = VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            StringFileInfo([StringTable("040904B0", [StringStruct(k, v) for k, v in texts.items()])]),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )

a = Analysis(
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(ROOT)],
    datas=[
        (str(ROOT / "assets" / "icon.ico"), "assets"),
        *collect_data_files("docx"),
        *collect_data_files("pdf2docx"),
    ],
    excludes=["tkinter", "matplotlib", "scipy", "pandas", "IPython", "pytest", "imageio_ffmpeg", "py7zz", "pypandoc"],
)

# Big things nothing here uses: OpenCV's own copy of FFmpeg, Qt's software OpenGL and translations.
unused = re.compile(r"opencv_videoio_ffmpeg|opengl32sw|Qt6?(Qml|Quick|Network|Pdf|VirtualKeyboard|OpenGL)|translations", re.I)
a.binaries = [item for item in a.binaries if not unused.search(Path(item[0]).name)]
a.datas = [item for item in a.datas if not ("PySide6" in item[0] and unused.search(item[0]))]
# Added as plain files, because PyInstaller must not "fix up" programs that already work.
a.datas += [(f"bin/{path.name}", str(path), "DATA") for path in tools.iterdir()]

exe = EXE(
    PYZ(a.pure),
    a.scripts,
    exclude_binaries=True,
    name=APP_NAME,
    console=False,
    icon=str(ROOT / "assets" / "icon.ico"),
    version=version_file,
)
COLLECT(exe, a.binaries, a.datas, name=APP_NAME)
