"""Pictures: photos, icons, camera RAW, vector and animated images."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pillow_heif
import pillow_jxl  # noqa: F401  (registers JPEG XL with Pillow)
from PIL import Image, ImageCms, ImageOps, ImageSequence

from . import media
from .core import ConvertError, Job, run

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = None  # these are the user's own files; 200 MP phone photos are normal

RAW = set(
    "3fr arw cr2 cr3 crw dcr dng erf iiq kdc mos mrw nef nrw orf pef raf rw2 rwl sr2 srf srw x3f".split()
)
VECTOR = {"svg", "svgz"}
FLOAT = {"exr", "hdr", "pfm"}  # linear light, more than 8 bits per colour
VIA_FFMPEG = {"dpx", "ras", "jls", "wbmp", "xwd"}  # formats Pillow cannot do
PILLOW_IN = set(
    "jpg png apng webp avif heic gif ico cur icns tiff bmp tga pcx ppm pgm pbm sgi jp2 dds blp psd "
    "psb qoi jxl xbm xpm msp fits".split()
)
INPUTS = PILLOW_IN | RAW | VECTOR | FLOAT | VIA_FFMPEG

POPULAR = ["jpg", "png", "webp", "pdf", "heic", "avif", "gif", "ico", "svg"]
MORE = (
    "apng bmp dds dpx eps exr hdr icns jls jp2 jxl pbm pcx pfm pgm ppm psd qoi ras sgi tga "
    "tiff wbmp xbm xwd"
).split()
ANIMATED = {"gif", "webp", "apng", "avif"}
CAN_MOVE = {"gif", "webp", "apng", "png", "avif"}

SAVE_AS = {
    "jpg": "JPEG", "png": "PNG", "webp": "WEBP", "avif": "AVIF", "heic": "HEIF", "gif": "GIF",
    "ico": "ICO", "icns": "ICNS", "tiff": "TIFF", "bmp": "BMP", "tga": "TGA", "pcx": "PCX",
    "ppm": "PPM", "pgm": "PPM", "pbm": "PPM", "sgi": "SGI", "jp2": "JPEG2000", "dds": "DDS",
    "qoi": "QOI", "jxl": "JXL", "xbm": "XBM", "eps": "EPS", "pdf": "PDF",
    "apng": "PNG",
}  # fmt: skip
KEEPS_ALPHA = set("png apng webp avif heic gif ico icns tiff tga sgi jp2 dds qoi jxl psd svg".split())
KEEPS_PROFILE = {"jpg", "png", "webp", "avif", "heic", "tiff", "jxl"}
KEEPS_EXIF = {"jpg", "png", "webp", "avif", "heic", "tiff", "jxl"}

# Only these top-level tags describe the photo. The rest describe the file layout of
# the source and would be wrong in the new file.
EXIF_TAGS = {270, 271, 272, 282, 283, 296, 305, 306, 315, 33432}
EXIF_IFDS = (0x8769, 0x8825)  # camera settings, GPS
MAKER_NOTE = 37500


def targets(ext: str, path: Path) -> dict[str, list[str]]:
    popular = POPULAR
    moving = is_animated(path, ext)
    if moving:
        popular = ["mp4", "gif", "webp", "apng", "png", "jpg"]
    elif ext in VECTOR:
        popular = ["png", *(t for t in POPULAR if t not in ("png", "svg"))]
    others = [t for t in POPULAR + MORE if t not in popular and t != ext and (ext, t) != ("svgz", "svg")]
    groups = {"Popular": [t for t in popular if t != ext], "Other images": others}
    if moving:
        groups["Video"] = media.VIDEO_POPULAR + media.VIDEO_MORE
    return groups


def is_animated(path: Path, ext: str) -> bool:
    if ext not in CAN_MOVE:
        return False
    try:
        with Image.open(path) as im:
            return getattr(im, "is_animated", False)
    except Exception:
        return False


def convert(job: Job):
    moving = is_animated(job.src, job.ext)
    if job.target in media.VIDEO:
        if not moving:
            raise ConvertError("This picture isn't animated, so there's nothing to turn into a video.")
        return animation_to_video(job)
    if moving and job.target in ANIMATED:
        return save_animation(job)
    if job.ext == "tiff":
        with Image.open(job.src) as im:
            if getattr(im, "n_frames", 1) > 1:
                return convert_pages(job, im)
    save(load(job), job.out, job)


def convert_pages(job: Job, im: Image.Image):
    """Multi-page TIFFs are usually scans, so keep every page."""
    count = im.n_frames
    if job.target == "pdf":
        pages = [flatten(eight_bit(p.copy())).convert("RGB") for p in ImageSequence.Iterator(im)]
        pages[0].save(
            job.out, "PDF", save_all=True, append_images=pages[1:],
            resolution=pdf_resolution(pages[0]), quality=job.pick(60, 85, 95),
        )  # fmt: skip
        return
    folder = job.pages_dir()
    for number, page in enumerate(ImageSequence.Iterator(im), 1):
        page = ImageOps.exif_transpose(page.copy())
        save(page, folder / f"{folder.name} {number:0{len(str(count))}}.{job.target}", job)
        job.progress(number / count)


# --- loading ----------------------------------------------------------------


def load(job: Job) -> Image.Image:
    if job.ext in RAW:
        return load_raw(job.src)
    if job.ext in VECTOR:
        return load_svg(job.src)
    if job.ext in FLOAT:
        return load_float(job)
    if job.ext in VIA_FFMPEG:
        png = job.scratch / "decoded.png"
        run([*media.FFMPEG(), "-i", job.src, "-frames:v", 1, "-update", 1, png], job.cancel)
        return Image.open(png)
    try:
        im = Image.open(job.src)
        im.load()
    except Exception as error:
        raise ConvertError("Couldn't read this picture. It may be damaged.", str(error)) from error
    return ImageOps.exif_transpose(im)


def load_raw(path: Path) -> Image.Image:
    import rawpy

    try:
        with rawpy.imread(str(path)) as raw:
            return Image.fromarray(raw.postprocess(use_camera_wb=True))
    except rawpy.LibRawError as error:
        raise ConvertError("Couldn't read this camera RAW file.", str(error)) from error


def load_svg(path: Path) -> Image.Image:
    import resvg_py

    def render(**size):
        png = resvg_py.svg_to_bytes(svg_path=str(path), resources_dir=str(path.parent), **size)
        return Image.open(io.BytesIO(png))

    try:
        im = render()
        # SVGs have no real pixel size, and icons are often declared as 24x24.
        if max(im.size) < 1024:
            im = render(zoom=1024 / max(im.size))
        im.load()
        return im
    except ValueError as error:
        raise ConvertError("Couldn't read this SVG.", str(error)) from error


def load_float(job: Job) -> Image.Image:
    pfm = job.scratch / "decoded.pfm"
    run(
        [*media.FFMPEG(), "-i", job.src, "-frames:v", 1, "-update", 1, "-pix_fmt", "gbrpf32le", pfm],
        job.cancel,
    )
    with open(pfm, "rb") as file:
        file.readline()
        width, height = map(int, file.readline().split())
        little = float(file.readline()) < 0
        pixels = np.frombuffer(file.read(), "<f4" if little else ">f4").reshape(height, width, 3)
    linear = np.clip(np.nan_to_num(pixels[::-1]), 0, 1)
    srgb = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)
    return Image.fromarray((srgb * 255 + 0.5).astype("u1"))


# --- saving -----------------------------------------------------------------


def save(im: Image.Image, out: Path, job: Job):
    target = job.target
    exif = photo_exif(im) if target in KEEPS_EXIF else None
    if im.mode.startswith(("I", "F")) and target not in {"png", "tiff"}:
        im = eight_bit(im)
    im, profile = settle_profile(im, target)
    if target not in KEEPS_ALPHA:
        im = flatten(im)

    if target == "svg":
        return save_svg(im, out)
    if target == "psd":
        from psd_tools import PSDImage

        return PSDImage.frompil(im if im.mode in ("L", "RGB", "RGBA") else im.convert("RGBA")).save(out)
    if target in FLOAT:
        return save_float(im, out, job)
    if target in VIA_FFMPEG:
        png = job.scratch / "encode.png"
        im.convert("1" if target == "wbmp" else "RGB").save(png)
        fmt = ["-c:v", "sunrast"] if target == "ras" else []
        encoded = job.scratch / f"encoded.{target}"  # a "%" in the real name would confuse FFmpeg
        run([*media.FFMPEG(), "-i", png, "-frames:v", 1, "-update", 1, *fmt, encoded], job.cancel)
        return copy(encoded, out)

    options = {}
    if target in {"jpg", "bmp", "pdf", "eps", "ppm", "pcx"}:
        im = im.convert("L" if im.mode in ("1", "L") else "RGB")
    elif target == "pgm":
        im = im.convert("L")
    elif target in {"pbm", "xbm"}:
        im = im.convert("1")
    elif target in {"ico", "icns"}:
        im = square(im, 256 if target == "ico" else 1024)
    elif target not in {"png", "tiff", "gif", "apng"} or im.mode in ("CMYK", "YCbCr", "LAB", "HSV"):
        im = im.convert("RGBA" if has_alpha(im) else "RGB")

    if target == "jpg":
        options = {"quality": job.pick(65, 88, 95), "optimize": True, "progressive": True}
        if job.quality == "best":
            options["subsampling"] = 0
    elif target == "webp":
        options = {"quality": job.pick(60, 85, 95), "method": 5}
    elif target == "avif":
        options = {"quality": job.pick(45, 70, 88), "speed": 6}
    elif target == "heic":
        options = {"quality": job.pick(45, 70, 90)}
    elif target == "jxl":
        options = {"quality": job.pick(65, 88, 95)}
    elif target in {"png", "apng"}:
        options = {"optimize": job.quality == "small"}
    elif target == "tiff":
        options = {"compression": "tiff_lzw"}
    elif target == "ico":
        side = im.width
        sizes = [s for s in (16, 24, 32, 48, 64, 128, 256) if s < side] + [side]
        options = {"sizes": [(s, s) for s in sizes]}
    elif target == "pdf":
        options = {"resolution": pdf_resolution(im), "quality": job.pick(60, 85, 95)}

    if exif:
        options["exif"] = exif
    # Set even when empty, or Pillow quietly reuses a profile that no longer fits.
    if target in KEEPS_PROFILE:
        options["icc_profile"] = profile
    im.info = {k: v for k, v in im.info.items() if k in {"transparency", "dpi"}}
    im.save(out, SAVE_AS[target], **options)


def copy(src: Path, dst: Path):
    dst.write_bytes(src.read_bytes())


def has_alpha(im: Image.Image) -> bool:
    return im.mode in ("RGBA", "LA", "PA", "La", "RGBa") or "transparency" in im.info


def flatten(im: Image.Image) -> Image.Image:
    """Put see-through pictures on white, for formats that can't be see-through."""
    if not has_alpha(im):
        return im
    rgba = im.convert("RGBA")
    white = Image.new("RGBA", im.size, "white")
    flat = Image.alpha_composite(white, rgba).convert("RGB")
    flat.info = {k: v for k, v in im.info.items() if k != "transparency"}
    return flat


def eight_bit(im: Image.Image) -> Image.Image:
    """Pillow clips 16-bit greys to white when it converts them, so scale them here."""
    if not im.mode.startswith(("I", "F")):
        return im
    pixels = np.asarray(im).astype("f8")
    top = pixels.max(initial=0)
    if im.mode == "F":
        low = pixels.min(initial=0)
        pixels = (pixels - low) / ((top - low) or 1) * 255
    elif top > 255 or im.mode.startswith("I;16"):
        pixels = pixels / 257
    return Image.fromarray(np.clip(pixels + 0.5, 0, 255).astype("u1"))


def settle_profile(im: Image.Image, target: str) -> tuple[Image.Image, bytes | None]:
    """Keep the colour profile if the new format can hold it, otherwise bake it in.

    Without this, photos from phones with wide-colour screens come out dull.
    """
    data = im.info.get("icc_profile")
    if not data:
        return im, None
    try:
        profile = ImageCms.ImageCmsProfile(io.BytesIO(data))
        space = profile.profile.xcolor_space.strip()
    except Exception:
        return im, None
    if space == "RGB" and target in KEEPS_PROFILE and im.mode in ("RGB", "RGBA"):
        return im, data
    if space == "GRAY" and target in KEEPS_PROFILE and im.mode == "L":
        return im, data
    if (space, im.mode) not in {("RGB", "RGB"), ("RGB", "RGBA"), ("CMYK", "CMYK"), ("GRAY", "L")}:
        return im, None
    alpha = im.getchannel("A") if im.mode == "RGBA" else None
    base = im.convert("RGB") if alpha else im
    try:
        baked = ImageCms.profileToProfile(base, profile, ImageCms.createProfile("sRGB"), outputMode="RGB")
    except ImageCms.PyCMSError:
        return im, None
    if alpha:
        baked.putalpha(alpha)
    baked.info = {k: v for k, v in im.info.items() if k != "icc_profile"}
    return baked, None


def photo_exif(im: Image.Image) -> bytes | None:
    """Date, camera, location and so on. Rotation is left out because it's already applied."""
    try:
        old = im.getexif()
        new = Image.Exif()
        for tag, value in old.items():
            if tag in EXIF_TAGS:
                new[tag] = value
        for ifd in EXIF_IFDS:
            values = dict(old.get_ifd(ifd))
            if ifd == 0x8769:
                values.pop(MAKER_NOTE, None)  # full of offsets that break when moved
            if values:
                new.get_ifd(ifd).update(values)
        data = new.tobytes()
    except Exception:
        return None
    return data if 14 < len(data) < 65000 else None


def square(im: Image.Image, limit: int) -> Image.Image:
    im = im.convert("RGBA")
    im.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    side = max(im.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    return canvas


def pdf_resolution(im: Image.Image) -> float:
    """Fit the picture on roughly an A4 page instead of a page metres wide."""
    return max(72.0, max(im.size) / 11.69)


def save_svg(im: Image.Image, out: Path):
    """Trace the picture into shapes. Great for logos, stylised for photos."""
    import vtracer

    rgba = im.convert("RGBA")
    rgba.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
    out.write_text(vtracer.convert_pixels(rgba.tobytes(), rgba.width, rgba.height), "utf-8")


def save_float(im: Image.Image, out: Path, job: Job):
    srgb = np.asarray(im.convert("RGB")).astype("f4") / 255
    linear = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4).astype("<f4")
    pfm = job.scratch / "encode.pfm"
    pfm.write_bytes(f"PF\n{im.width} {im.height}\n-1.0\n".encode() + linear[::-1].tobytes())
    if job.target == "pfm":
        return copy(pfm, out)
    encoded = job.scratch / f"encoded.{job.target}"
    run([*media.FFMPEG(), "-i", pfm, "-frames:v", 1, "-update", 1, encoded], job.cancel)
    copy(encoded, out)


# --- animation --------------------------------------------------------------


def frame_durations(im: Image.Image) -> list[int]:
    """Milliseconds per frame. Like browsers do, treat "as fast as possible" as 100 ms."""
    times = [frame.info.get("duration", 100) for frame in ImageSequence.Iterator(im)]
    im.seek(0)
    return [int(t) if t > 10 else 100 for t in times]


def save_animation(job: Job):
    with Image.open(job.src) as im:
        options = {"save_all": True, "duration": frame_durations(im), "loop": im.info.get("loop", 0)}
        if job.target == "gif":
            options["disposal"] = 2
        elif job.target == "webp":
            options |= {"quality": job.pick(50, 75, 92), "method": 4}
        elif job.target == "avif":
            options |= {"quality": job.pick(40, 60, 85), "speed": 8}
            del options["loop"]
        im.save(job.out, SAVE_AS[job.target], **options)


def animation_to_video(job: Job):
    # FFmpeg can't read every animated format, but Pillow can turn them all into APNG.
    apng = job.scratch / "frames.apng"
    with Image.open(job.src) as im:
        im.save(apng, "PNG", save_all=True, duration=frame_durations(im), compress_level=1)
    media.encode_animation(job, apng)
