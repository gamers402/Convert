# Convert

A personal file converter for Windows. Drop files in, pick what they should become, press Convert.

Everything happens on your PC. Nothing is uploaded, and it works offline.

## Get it

Download `Convert-Setup.exe` from the [Releases page](https://github.com/gamers402/Convert/releases) and run it.
It installs just for you, so it doesn't need an administrator. Windows 10 (1809 or newer) or Windows 11, 64-bit.

Windows will probably say it "protected your PC", because the app isn't signed with a paid certificate.
Click **More info**, then **Run anyway**.

## What it converts

| | From | To |
|---|---|---|
| **Pictures** | JPG, PNG, WEBP, HEIC, AVIF, GIF, SVG, PSD, TIFF, BMP, ICO, ICNS, JXL, JP2, TGA, DDS, EXR, HDR, camera RAW (CR2, CR3, NEF, ARW, DNG, RAF, ORF, RW2 and more), and others | JPG, PNG, WEBP, HEIC, AVIF, GIF, SVG, PDF, ICO, ICNS, PSD, TIFF, BMP, JXL, JP2, TGA, DDS, EXR, HDR, EPS, QOI and more |
| **Animations** | GIF, WEBP, APNG, AVIF | Each other, and any video format |
| **Video** | MP4, MKV, MOV, WEBM, AVI, WMV, FLV, MPG, TS, M2TS, 3GP, OGV, VOB, MXF, RMVB and more | MP4, MKV, MOV, WEBM, AVI, WMV, FLV, MPG, TS, 3GP, OGV, VOB, MXF, GIF, WEBP, APNG, or just the sound |
| **Audio** | MP3, WAV, FLAC, OGG, OPUS, M4A, AAC, WMA, AIFF, AC3, DTS, AMR, APE and more | MP3, WAV, FLAC, OGG, OPUS, M4A, AAC, WMA, AIFF, AC3, AMR and more |
| **Subtitles** | SRT, VTT, ASS, SSA, LRC, SMI | SRT, VTT, ASS, LRC, TTML, plain text |
| **Documents** | PDF, DOCX, ODT, RTF, PPTX, Markdown, HTML, TXT, EPUB, MOBI, FB2, XPS, LaTeX and more | PDF, DOCX, ODT, RTF, PPTX, Markdown, HTML, TXT, EPUB, FB2, LaTeX and more. PDFs also become pictures |
| **Spreadsheets and data** | XLSX, XLS, CSV, TSV, JSON, JSONL, YAML, TOML, XML | Each other (except XLS), plus HTML, Markdown and PDF |
| **Archives** | ZIP, 7Z, RAR, TAR, TAR.GZ, TAR.XZ, ISO, CAB, CBR and more | ZIP, 7Z, TAR, TAR.GZ, TAR.BZ2, TAR.XZ, or an unpacked folder |
| **Fonts** | TTF, OTF, WOFF, WOFF2 | WOFF, WOFF2, and back to TTF or OTF |

## Good to know

- Your originals are never touched, and existing files are never overwritten. You get `photo (1).jpg` instead.
- Videos are moved over without re-encoding when the new format allows it, which takes seconds and loses nothing.
  **Smaller files** always re-encodes.
- MP4s always come out as H.264, because Windows can't play HEVC (what iPhones record) without an extra download.
- Files with several pages or sheets turn into a folder with one file each.
- Dropping a folder adds everything inside it that can be converted.
- Select several rows and change one to change them all.
- Turning a photo into an SVG traces it into shapes. Great for logos, an art filter for photos.
- Word to PDF keeps the text, tables and pictures but simplifies the layout. If
  [LibreOffice](https://www.libreoffice.org) is installed, it's used automatically and the layout stays.
  Old DOC and PPT files, and PPTX to PDF, only work with LibreOffice.
- Scanned PDFs hold pictures, not text, so they can become pictures but not Word files.

It also works from a terminal or script:

```
Convert.exe photo.heic video.mkv --to webp --folder D:\out --quality best
```

## Working on it

Needs Python 3.13. FFmpeg, Pandoc and 7-Zip come along with the Python packages.

```
pip install -r requirements-dev.txt
python -m converter
python -m pytest -n auto
```

Each kind of file has a small module in `converter/` that says what it can read (`INPUTS`), what it offers
(`targets`) and does the work (`convert`). `engine.py` picks the module and takes care of names and clean-up.

GitHub builds the installer for every pull request. When a new version number in `converter/__init__.py` reaches
`main`, the installer goes on the Releases page.

## Licences of the bundled parts

The app ships FFmpeg (GPL), Pandoc (GPL), PyMuPDF (AGPL), pillow-jxl-plugin (GPL), Qt (LGPL), 7-Zip (LGPL, with the
unRAR restriction) and others under permissive licences. Using it yourself is fine. If you pass the installer on,
the source has to stay available with it, which this repository takes care of.
