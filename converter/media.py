"""Video, audio and subtitles, all through FFmpeg."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .core import CancelToken, ConvertError, Job, read_text, run, tool

VIDEO_IN = set(
    "mp4 m4v mov mkv webm avi wmv flv f4v mpg vob ts m2ts 3gp 3g2 ogv asf rm rmvb divx mxf dv wtv "
    "amv nut y4m".split()
)
AUDIO_IN = set(
    "mp3 wav flac ogg opus m4a m4b aac wma aiff ac3 eac3 dts amr ape wv tta mka caf au mp2 mpc ra "
    "voc w64 spx tak mod xm s3m it".split()
)
SUBTITLE_IN = {"srt", "vtt", "ass", "ssa", "smi", "lrc"}
INPUTS = VIDEO_IN | AUDIO_IN | SUBTITLE_IN

VIDEO_POPULAR = ["mp4", "mkv", "mov", "webm", "avi"]
VIDEO_MORE = ["wmv", "flv", "m4v", "mpg", "ts", "m2ts", "3gp", "ogv", "vob", "mxf", "asf"]
AUDIO_POPULAR = ["mp3", "wav", "flac", "m4a", "ogg", "opus"]
AUDIO_MORE = ["aac", "wma", "aiff", "ac3", "mp2", "mka", "amr", "caf", "au", "wv", "tta"]
MOVING_IMAGES = ["gif", "webp", "apng"]
SUBTITLE_OUT = ["srt", "vtt", "ass", "lrc", "ttml", "txt"]
VIDEO = set(VIDEO_POPULAR + VIDEO_MORE)
AUDIO = set(AUDIO_POPULAR + AUDIO_MORE)

ANY = None  # the container takes whatever codec it is given
TEXT_SUBS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
HDR_CURVES = ("smpte2084", "arib-std-b67")


@dataclass
class Container:
    video: str
    audio: str
    # Codecs that can be moved over untouched: instant, and no quality loss.
    copy_video: set[str] | None = field(default_factory=set)
    copy_audio: set[str] | None = field(default_factory=set)
    subs: str | None = None
    all_audio: bool = False
    extra: tuple = ()


# mp4 deliberately leaves HEVC out: stock Windows can't play it, and "it won't play"
# is the usual reason for wanting an mp4.
_MP4 = Container("libx264", "aac", {"h264"}, {"aac", "mp3"}, "mov_text", True, ("-movflags", "+faststart"))
_TS = Container("libx264", "aac", {"h264", "hevc", "mpeg2video"}, {"aac", "ac3", "mp2", "mp3"}, None, True)
_WMV = Container("wmv2", "wmav2", {"wmv1", "wmv2", "wmv3", "vc1"}, {"wmav1", "wmav2", "wmapro"})
CONTAINERS = {
    "mp4": _MP4,
    "m4v": _MP4,
    "mov": Container(
        "libx264", "aac", {"h264", "hevc", "prores"}, {"aac", "mp3", "alac", "pcm_s16le", "pcm_s24le"},
        "mov_text", True, ("-movflags", "+faststart"),
    ),
    "mkv": Container("libx264", "aac", ANY, ANY, "copy", True),
    "webm": Container("libvpx-vp9", "libopus", {"vp8", "vp9", "av1"}, {"opus", "vorbis"}, "webvtt"),
    "avi": Container("mpeg4", "libmp3lame", {"mpeg4", "mjpeg"}, {"mp3", "ac3"}),
    "wmv": _WMV,
    "asf": _WMV,
    "flv": Container("libx264", "aac", {"h264"}, {"aac", "mp3"}),
    "mpg": Container("mpeg2video", "mp2", {"mpeg1video", "mpeg2video"}, {"mp2"}, extra=("-f", "mpeg")),
    "vob": Container("mpeg2video", "ac3", {"mpeg2video"}, {"ac3", "mp2"}, extra=("-f", "vob")),
    "ts": _TS,
    "m2ts": _TS,
    "3gp": Container("libx264", "aac", {"h264", "h263"}, {"aac", "amr_nb"}),
    "ogv": Container("libtheora", "libvorbis", {"theora"}, {"vorbis"}, extra=("-f", "ogg")),
    "mxf": Container("mpeg2video", "pcm_s16le", {"mpeg2video"}, extra=("-ar", 48000)),
}  # fmt: skip

AUDIO_COPY = {
    "mp3": {"mp3"}, "m4a": {"aac", "alac"}, "aac": {"aac"}, "ogg": {"vorbis"}, "opus": {"opus"},
    "flac": {"flac"}, "ac3": {"ac3"}, "mp2": {"mp2"}, "wma": {"wmav1", "wmav2", "wmapro"}, "mka": ANY,
    "tta": {"tta"}, "wv": {"wavpack"}, "amr": {"amr_nb"},
}  # fmt: skip
AUDIO_CODEC = {
    "mp3": "libmp3lame", "wav": "pcm", "flac": "flac", "m4a": "aac", "aac": "aac", "ogg": "libvorbis",
    "opus": "libopus", "wma": "wmav2", "aiff": "pcm_be", "ac3": "ac3", "mp2": "mp2", "mka": "flac",
    "amr": "libopencore_amrnb", "caf": "pcm", "au": "pcm_be", "wv": "wavpack", "tta": "tta",
}  # fmt: skip
# Encoders that fail on perfectly normal files unless the sound is tidied up first.
AUDIO_FILTERS = {
    "libopus": "aformat=channel_layouts=7.1|5.1|stereo|mono",
    "aac": "aformat=channel_layouts=7.1|5.1|stereo|mono",
    "wmav2": "aformat=channel_layouts=stereo|mono",
    "wavpack": "asetnsamples=4096:p=0",
}
HOLDS_COVER = {"mp3", "m4a", "flac"}
MPEG2_RATES = (23.976, 24, 25, 29.97, 30, 50, 59.94, 60)


def FFMPEG() -> list[str]:
    return [tool("ffmpeg"), "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]


def targets(ext: str, path: Path) -> dict[str, list[str]]:
    def without(names):
        return [n for n in names if n != ext]

    if ext in SUBTITLE_IN:
        return {"Subtitles": without(SUBTITLE_OUT)}
    if ext in AUDIO_IN:
        return {"Popular": without(AUDIO_POPULAR), "Other audio": without(AUDIO_MORE)}
    return {
        "Popular": without(["mp4", "mp3", "gif", "mkv", "mov", "webm", "avi", "wav"]),
        "Other video": without(VIDEO_MORE),
        "Sound only": AUDIO_POPULAR + AUDIO_MORE,
        "Animated picture": MOVING_IMAGES,
    }


# --- looking inside files ---------------------------------------------------


@dataclass
class Stream:
    index: int
    kind: str
    codec: str
    info: str

    @property
    def is_cover(self) -> bool:
        return "(attached pic)" in self.info

    @property
    def fps(self) -> float | None:
        match = re.search(r"([\d.]+)(k?) fps", self.info) or re.search(r"([\d.]+)(k?) tbr", self.info)
        return float(match[1]) * (1000 if match[2] else 1) if match else None

    @property
    def sample_rate(self) -> int:
        match = re.search(r"(\d+) Hz", self.info)
        return int(match[1]) if match else 44100

    @property
    def is_plain_8bit(self) -> bool:
        return bool(re.search(r"\byuvj?420p\b", self.info))

    @property
    def is_hdr(self) -> bool:
        return any(curve in self.info for curve in HDR_CURVES)


@dataclass
class Probe:
    duration: float | None
    streams: list[Stream]

    def of(self, kind: str) -> list[Stream]:
        return [s for s in self.streams if s.kind == kind and not s.is_cover]

    @property
    def cover(self) -> Stream | None:
        return next((s for s in self.streams if s.is_cover and s.codec in ("mjpeg", "png")), None)


def probe(path: Path, cancel: CancelToken) -> Probe:
    text = run([tool("ffmpeg"), "-hide_banner", "-nostdin", "-i", path], cancel, check=False)
    streams = [
        Stream(int(m[1]), m[2], m[3], m[4])
        for m in re.finditer(
            r"^\s*Stream #0:(\d+)\S*: (Video|Audio|Subtitle|Attachment|Data): (\w+)(.*)$", text, re.M
        )
    ]
    if not streams:
        raise ConvertError("Couldn't read this file. It may be damaged or not really media.", text)
    match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    duration = int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3]) if match else None
    return Probe(duration or None, streams)


# --- converting -------------------------------------------------------------


def convert(job: Job):
    if job.ext in SUBTITLE_IN:
        return convert_subtitles(job)
    info = probe(job.src, job.cancel)
    if job.target in AUDIO:
        convert_audio(job, info)
    elif job.target in MOVING_IMAGES:
        convert_to_moving_image(job, info)
    else:
        convert_video(job, info)


def ffmpeg(job: Job, args: list, duration: float | None, start: float = 0.0, share: float = 1.0):
    """Run FFmpeg and report progress as a slice of the whole job."""

    def on_line(line: str) -> bool:
        key, eq, value = line.partition("=")
        if key == "out_time_us" and duration and value.lstrip("-").isdigit():
            job.progress(start + share * min(1.0, int(value) / 1e6 / duration))
        return bool(eq) and key in PROGRESS_KEYS or key.startswith("stream_")

    try:
        run([*FFMPEG(), "-progress", "pipe:1", "-nostats", *args], job.cancel, on_line)
    except ConvertError as error:
        # The first line is the actual reason, the rest is FFmpeg shutting down.
        reason = re.sub(r"^(\[[^\]]*\]\s*)+", "", error.details.partition("\n")[0])
        raise ConvertError(f"FFmpeg couldn't do this one: {reason}", error.details) from None


PROGRESS_KEYS = set(
    "frame fps bitrate total_size out_time_us out_time_ms out_time dup_frames drop_frames speed progress".split()
)


def convert_video(job: Job, info: Probe):
    box = CONTAINERS[job.target]
    videos, sounds = info.of("Video"), info.of("Audio")
    if not videos:
        raise ConvertError("There's no video in this file, only sound. Pick an audio format instead.")
    video = videos[0]
    sounds = sounds if box.all_audio else sounds[:1]

    def build(allow_copy: bool) -> list:
        args = ["-i", job.src, "-map", f"0:{video.index}"]
        if allow_copy and can_copy_video(job, box, video):
            args += ["-c:v", "copy"]
            if video.codec == "hevc" and job.target == "mov":
                args += ["-tag:v", "hvc1"]
            filters = []
        else:
            filters = video_filters(box, video)
            args += video_codec(job, box)
        if filters:
            args += ["-vf", ",".join(filters)]
        for number, sound in enumerate(sounds):
            copies = box.copy_audio is ANY or sound.codec in box.copy_audio
            codec = ["copy"] if allow_copy and copies and job.quality != "small" else None
            args += ["-map", f"0:{sound.index}"]
            args += [f"-c:a:{number}", *codec] if codec else audio_codec(job, box.audio, sound, f":{number}")
        args += subtitle_args(box, info)
        return [*args, *box.extra, "-map_metadata", 0, "-max_muxing_queue_size", 4096, job.out]

    first_try = build(allow_copy=True)
    try:
        ffmpeg(job, first_try, info.duration)
    except ConvertError:
        # Odd timestamps or stream layouts can't always be moved over as they are.
        second_try = build(allow_copy=False)
        if second_try == first_try:
            raise
        ffmpeg(job, second_try, info.duration)


def can_copy_video(job: Job, box: Container, video: Stream) -> bool:
    if job.quality == "small":
        return False
    if box.copy_video is ANY:
        return True
    if video.codec == "h264" and not video.is_plain_8bit:
        return False
    return video.codec in box.copy_video


def video_codec(job: Job, box: Container) -> list:
    codec = box.video
    args = ["-c:v", codec, "-pix_fmt", "yuv420p"]
    if codec == "libx264":
        args += ["-crf", job.pick(28, 21, 17), "-preset", job.pick("medium", "fast", "slow")]
    elif codec == "libvpx-vp9":
        args += ["-crf", job.pick(38, 31, 24), "-b:v", 0, "-row-mt", 1, "-cpu-used", job.pick(4, 4, 2)]
    elif codec == "libtheora":
        args += ["-q:v", job.pick(5, 7, 9)]
    else:  # mpeg2video, mpeg4, wmv2 use a scale where lower is better
        args += ["-q:v", job.pick(8, 4, 2)]
        if codec == "mpeg4":
            args += ["-tag:v", "xvid"]  # the name old players look for
    return args


def video_filters(box: Container, video: Stream) -> list[str]:
    filters = []
    if video.is_hdr:
        # Squeeze HDR down to normal brightness, or it comes out grey and washed out.
        filters += [
            "zscale=t=linear:npl=100", "format=gbrpf32le", "zscale=p=bt709",
            "tonemap=tonemap=hable:desat=0", "zscale=t=bt709:m=bt709:r=tv",
        ]  # fmt: skip
    if box.video == "mpeg2video" and video.fps:
        filters.append(f"fps={min(MPEG2_RATES, key=lambda rate: abs(rate - video.fps))}")
    filters.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")  # these codecs need even sizes
    return filters


def subtitle_args(box: Container, info: Probe) -> list:
    if not box.subs:
        return []
    args = []
    number = 0
    for sub in info.of("Subtitle"):
        if box.subs == "copy":
            codec = "srt" if sub.codec == "mov_text" else "copy"
        elif sub.codec in TEXT_SUBS:
            codec = box.subs
        else:
            continue  # picture-based subtitles don't fit in this container
        args += ["-map", f"0:{sub.index}", f"-c:s:{number}", codec]
        number += 1
    return args


def audio_codec(job: Job, codec: str, sound: Stream, which: str = "") -> list:
    deep = "24 bit" in sound.info or "pcm_s24" in sound.codec or "pcm_s32" in sound.codec
    if codec in ("pcm", "pcm_be"):
        codec = f"pcm_s{24 if deep else 16}{'be' if codec == 'pcm_be' else 'le'}"
    args = [f"-c:a{which}", codec]
    bitrate = {
        "libmp3lame": job.pick("128k", "192k", "320k"),
        "aac": job.pick("128k", "192k", "256k"),
        "libopus": job.pick("64k", "128k", "192k"),
        "wmav2": job.pick("96k", "160k", "256k"),
        "ac3": job.pick("192k", "384k", "640k"),
        "mp2": job.pick("128k", "192k", "192k") if "mono" in sound.info else job.pick("192k", "256k", "384k"),
    }.get(codec)
    if bitrate:
        args += [f"-b:a{which}", bitrate]
    elif codec == "libvorbis":
        args += [f"-q:a{which}", job.pick(3, 6, 9)]
    elif codec == "libopencore_amrnb":
        args += ["-ar", 8000, "-ac", 1, "-b:a", "12.2k"]
    if codec == "mp2" and sound.sample_rate < 32000:
        args += [f"-ar{which and ':a' + which}", 44100]
    if codec in AUDIO_FILTERS:
        args += [f"-filter:a{which}", AUDIO_FILTERS[codec]]
    return args


def convert_audio(job: Job, info: Probe):
    sounds = info.of("Audio")
    if not sounds:
        raise ConvertError("There's no sound in this video.")
    sound = sounds[0]
    args = ["-i", job.src, "-map", f"0:{sound.index}"]
    copyable = AUDIO_COPY.get(job.target, set())
    if job.quality != "small" and (copyable is ANY or sound.codec in copyable):
        args += ["-c:a", "copy"]
    else:
        args += audio_codec(job, AUDIO_CODEC[job.target], sound)
    if info.cover and job.target in HOLDS_COVER:
        args += ["-map", f"0:{info.cover.index}", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
    if job.target == "mp3":
        args += ["-id3v2_version", 3]  # the newest version Windows Explorer understands
    if job.target == "m4a":
        args += ["-f", "ipod", "-movflags", "+faststart"]
    if job.target == "wav":
        args += ["-rf64", "auto"]
    ffmpeg(job, [*args, "-map_metadata", 0, job.out], info.duration)


def convert_to_moving_image(job: Job, info: Probe):
    videos = info.of("Video")
    if not videos:
        raise ConvertError("There's no video in this file, only sound.")
    video = videos[0]
    filters = video_filters(Container("", ""), video)[:-1] if video.is_hdr else []
    fps = job.pick(10, 15, 24)
    if (video.fps or fps) > fps:
        filters.append(f"fps={fps}")
    filters.append(f"scale='min({job.pick(320, 480, 720)},iw)':-2:flags=lanczos")
    chain = ",".join(filters)
    source = ["-i", job.src]
    if job.target != "gif":
        args = [*source, "-map", f"0:{video.index}", "-vf", chain, "-an"]
        if job.target == "webp":
            args += ["-c:v", "libwebp_anim", "-loop", 0, "-q:v", job.pick(45, 70, 88)]
        else:
            args += ["-c:v", "apng", "-plays", 0]
        return ffmpeg(job, [*args, job.out], info.duration)
    # Two passes, so a long video doesn't have to sit in memory while colours are picked.
    palette = job.scratch / "palette.png"
    graph = f"[0:{video.index}]{chain},palettegen=stats_mode=diff"
    ffmpeg(job, [*source, "-filter_complex", graph, "-update", 1, palette], info.duration, 0, 0.5)
    graph = f"[0:{video.index}]{chain}[v];[v][1:v]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle"
    ffmpeg(job, [*source, "-i", palette, "-filter_complex", graph, "-loop", 0, job.out], info.duration, 0.5, 0.5)


def encode_animation(job: Job, apng: Path):
    """Turn an animated picture into a video, on white where it was see-through."""
    box = CONTAINERS[job.target]
    graph = (
        "[0:v]fps=30,format=rgba,split[a][b];[a]drawbox=c=white:t=fill:replace=1[bg];"
        "[bg][b]overlay,scale=trunc(iw/2)*2:trunc(ih/2)*2[out]"
    )
    args = ["-i", apng, "-filter_complex", graph, "-map", "[out]", *video_codec(job, box), *box.extra]
    ffmpeg(job, [*args, job.out], None)


def convert_subtitles(job: Job):
    # FFmpeg wants UTF-8, and older subtitle files often aren't.
    source = job.scratch / f"subtitles.{job.ext}"
    source.write_text(read_text(job.src), "utf-8")
    if job.target == "txt":
        srt = job.scratch / "plain.srt"
        run([*FFMPEG(), "-i", source, srt], job.cancel)
        blocks = re.split(r"\n\s*\n", srt.read_text("utf-8").strip())
        lines = ["\n".join(block.splitlines()[2:]) for block in blocks]
        job.out.write_text(re.sub(r"<[^>]+>|\{\\[^}]*\}", "", "\n".join(lines)) + "\n", "utf-8")
        return
    run([*FFMPEG(), "-i", source, job.out], job.cancel)
