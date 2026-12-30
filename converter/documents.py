"""Documents and ebooks: Pandoc and Typst, MuPDF for PDFs, LibreOffice if it's installed."""

from __future__ import annotations

import html
import logging
import os
import re
import shutil
import threading
from pathlib import Path

from PIL import Image

from . import images
from .core import IS_WINDOWS, ConvertError, Job, check_office_file, read_text, run, tool

PANDOC_IN = {
    "md": "markdown+lists_without_preceding_blankline+autolink_bare_uris",
    "html": "html", "docx": "docx", "odt": "odt", "rtf": "rtf", "epub": "epub", "fb2": "fb2",
    "rst": "rst", "tex": "latex", "org": "org", "ipynb": "ipynb", "pptx": "pptx",
    "adoc": "asciidoc", "textile": "textile", "wiki": "mediawiki", "opml": "opml", "txt": "html",
}  # fmt: skip
PANDOC_OUT = {
    "docx": "docx", "odt": "odt", "html": "html5", "md": "gfm", "txt": "plain", "rtf": "rtf",
    "epub": "epub3", "rst": "rst", "tex": "latex", "org": "org", "pptx": "pptx", "fb2": "fb2",
    "typ": "typst", "adoc": "asciidoc", "textile": "textile", "wiki": "mediawiki", "opml": "opml",
    "ipynb": "ipynb",
}  # fmt: skip
TEXT_FILES = {"md", "html", "txt", "rst", "tex", "org", "typ", "adoc", "textile", "wiki", "opml", "ipynb", "fb2"}
LINKS_PICTURES = {"md", "rst", "tex", "org", "typ", "adoc", "textile", "wiki"}
FIXED_LAYOUT = {"pdf", "xps", "ai"}  # pages that are already laid out
MUPDF_BOOKS = {"mobi", "cbz"}
OFFICE_PDF = {"doc", "docx", "odt", "rtf", "ppt", "pptx", "odp"}  # LibreOffice keeps the layout

INPUTS = set(PANDOC_IN) | FIXED_LAYOUT | MUPDF_BOOKS | {"doc", "ppt", "odp", "typ"}
POPULAR = ["pdf", "docx", "txt", "html", "md", "epub", "odt"]
MORE = [t for t in PANDOC_OUT if t not in POPULAR]
PAGE_IMAGES = ["png", "jpg", "webp", "tiff", "svg", "avif", "heic", "bmp"]

_mupdf_lock = threading.Lock()  # MuPDF crashes when two threads use it at once


def targets(ext: str, path: Path) -> dict[str, list[str]]:
    if ext in FIXED_LAYOUT:
        popular = ["docx", "png", "jpg", "txt", "html", "md", "epub"]
        if ext != "pdf":
            popular.insert(0, "pdf")
        return {"Popular": popular, "Page pictures": [t for t in PAGE_IMAGES if t not in popular]}
    if ext in {"cbz", "typ"}:
        return {"Popular": ["pdf"]}
    if ext in {"doc", "ppt", "odp"}:
        if not find_libreoffice():
            return {}
        return {"Popular": ["pdf", "docx", "odt", "txt"] if ext == "doc" else ["pdf", "pptx"]}
    popular = [t for t in POPULAR if t != ext]
    if ext == "pptx" and not find_libreoffice():
        popular.remove("pdf")  # without LibreOffice the slides would lose their whole design
    return {"Popular": popular, "Other documents": [t for t in MORE if t != ext]}


def convert(job: Job):
    if job.ext in {"docx", "odt", "pptx", "odp", "epub"}:
        check_office_file(job.src)
    if job.ext in FIXED_LAYOUT or job.ext in MUPDF_BOOKS:
        return convert_with_mupdf(job)
    if job.target == "pdf" and job.ext in OFFICE_PDF and find_libreoffice():
        return with_libreoffice(job)
    if job.ext in {"doc", "ppt", "odp"}:
        return with_libreoffice(job)
    if job.ext == "html" and job.target == "pdf":
        return web_page_to_pdf(job, job.src)
    if job.ext == "typ":
        return typeset(job, job.src, job.src.parent)
    pandoc(job, job.src, job.ext)


# --- pandoc -----------------------------------------------------------------


def pandoc(job: Job, source: Path, ext: str):
    """source may be a converted stand-in for job.src, so ext says what it really is."""
    if ext in TEXT_FILES:
        text = read_text(source)
        if ext == "txt":
            text = plain_text_to_html(text)
        clean = job.scratch / f"source.{ext}"
        clean.write_text(text, "utf-8")
        reader = clean
    else:
        reader = source

    folders = os.pathsep.join(dict.fromkeys([str(source.parent), str(job.src.parent)]))
    title = job.src.stem
    args = [tool("pandoc"), reader, "-f", PANDOC_IN[ext], "--resource-path", folders, "--standalone"]
    if job.target == "pdf":
        typst_file = job.scratch / "document.typ"
        args += ["-t", "typst", "-V", "papersize=a4", "--extract-media", "media", "-o", typst_file]
        run(args, job.cancel, cwd=job.scratch)
        job.progress(0.5)
        return typeset(job, typst_file, job.scratch)
    args += ["-t", PANDOC_OUT[job.target], "-o", job.out]
    if job.target == "html":
        args += ["--embed-resources", "--metadata", f"pagetitle={title}"]
    elif job.target in {"epub", "fb2"}:
        args += ["--metadata", f"title={title}"]
    elif job.target in {"txt", "md"}:
        args += ["--wrap", "none"]
    if job.target in LINKS_PICTURES:
        # These formats can't hold pictures, so they go in a folder next to the file.
        args += ["--extract-media", f"{job.out.stem}_media"]
    run(args, job.cancel, cwd=job.out.parent)


def typeset(job: Job, source: Path, root: Path):
    import typst

    try:
        typst.compile(str(source), output=str(job.out), root=str(root))
    except Exception as error:
        raise ConvertError("Couldn't lay this document out as a PDF.", str(error)) from error


def plain_text_to_html(text: str) -> str:
    paragraphs = re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip("\n"))
    body = "\n".join("<p>" + html.escape(p).replace("\n", "<br>\n") + "</p>" for p in paragraphs)
    return f"<!DOCTYPE html><meta charset='utf-8'><body>{body}</body>"


# --- PDFs and other fixed pages ---------------------------------------------


def convert_with_mupdf(job: Job):
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    with _mupdf_lock:
        try:
            kind = {"ai": "pdf"}.get(job.ext, job.ext)
            doc = pymupdf.open(str(job.src), filetype=kind)
        except Exception as error:
            raise ConvertError("Couldn't open this file. It may be damaged.", str(error)) from error
        with doc:
            if doc.needs_pass:
                raise ConvertError("This file is locked with a password.")
            if job.target == "pdf":
                job.out.write_bytes(doc.tobytes() if doc.is_pdf else doc.convert_to_pdf())
                return
            if job.target in PAGE_IMAGES:
                return render_pages(job, doc)
            text = "\n".join(page.get_text() for page in doc)
            if not text.strip():
                raise ConvertError(
                    "There's no text in this file, it's probably scanned. It can still be turned into pictures."
                )
            if job.target == "txt":
                job.out.write_text(text, "utf-8")
                return
            if job.target == "docx" and doc.is_pdf:
                return pdf_to_word(job)
            page_html = job.scratch / "pages.html"
            body = "\n".join(page.get_text("xhtml") for page in doc)
    page_html.write_text(f"<!DOCTYPE html><meta charset='utf-8'><body>{body}</body>", "utf-8")
    pandoc(job, page_html, "html")


def render_pages(job: Job, doc):
    import pymupdf

    dpi = job.pick(110, 200, 300)
    digits = len(str(len(doc)))
    pictures = []
    for number, page in enumerate(doc, 1):
        if len(doc) == 1 or job.target == "tiff":
            out = job.out
        else:
            folder = job.pages_dir()
            out = folder / f"{folder.name} {number:0{digits}}.{job.target}"
        if job.target == "svg":
            out.write_text(page.get_svg_image(), "utf-8")
        else:
            pixels = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
            picture = Image.frombytes("RGB", (pixels.width, pixels.height), pixels.samples)
            if job.target == "tiff":
                pictures.append(picture)
            else:
                images.save(picture, out, job)
        job.progress(number / len(doc))
    if pictures:
        pictures[0].save(
            job.out, "TIFF", save_all=True, append_images=pictures[1:], compression="tiff_lzw", dpi=(dpi, dpi)
        )


def pdf_to_word(job: Job):
    from pdf2docx import Converter

    logging.getLogger().setLevel(logging.WARNING)  # it turns on chatty logging when imported
    converter = Converter(str(job.src))
    try:
        converter.convert(str(job.out))
    except Exception as error:
        raise ConvertError("Couldn't rebuild this PDF as a Word document.", str(error)) from error
    finally:
        converter.close()


# --- programs that may be on the PC already ---------------------------------


def _first_existing(paths) -> str | None:
    return next((str(p) for p in paths if p and Path(p).exists()), None)


def _program_folders() -> list[Path]:
    names = ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")
    return [Path(os.environ[n]) for n in names if os.environ.get(n)]


def find_libreoffice() -> str | None:
    if IS_WINDOWS:
        return _first_existing(p / "LibreOffice/program/soffice.exe" for p in _program_folders())
    return shutil.which("soffice")


def find_browser() -> str | None:
    """Edge comes with Windows and prints web pages exactly the way they look."""
    if IS_WINDOWS:
        return _first_existing(p / "Microsoft/Edge/Application/msedge.exe" for p in _program_folders())
    return _first_existing(shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser"))


def with_libreoffice(job: Job):
    profile = (job.scratch / "profile").as_uri()  # its own profile, so an open LibreOffice isn't in the way
    kind = {"txt": "txt:Text (encoded):UTF8"}.get(job.target, job.target)
    run(
        [find_libreoffice(), f"-env:UserInstallation={profile}", "--headless", "--convert-to", kind,
         "--outdir", job.scratch, job.src],
        job.cancel,
    )  # fmt: skip
    made = job.scratch / f"{job.src.stem}.{job.target}"
    if not made.exists():
        raise ConvertError("LibreOffice couldn't convert this file.")
    shutil.copyfile(made, job.out)


def web_page_to_pdf(job: Job, page: Path):
    if find_browser():
        try:
            return print_with_browser(job, page)
        except ConvertError:
            pass  # simpler looking, but still a PDF
    pandoc(job, page, "html")


def print_with_browser(job: Job, page: Path):
    out = job.scratch / "printed.pdf"
    log = run(
        [find_browser(), "--headless", "--disable-gpu", "--no-first-run", "--no-pdf-header-footer",
         f"--user-data-dir={job.scratch / 'browser'}", f"--print-to-pdf={out}", page.resolve().as_uri()],
        job.cancel, check=False,
    )  # fmt: skip
    if not out.exists():
        raise ConvertError("The browser couldn't print this page.", log)
    shutil.copyfile(out, job.out)
