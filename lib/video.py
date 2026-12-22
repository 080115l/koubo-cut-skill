# -*- coding: utf-8 -*-
"""koubo-cut · 视频渲染：去气口重排、横转竖/改比例、字幕烧录、切片。"""
from __future__ import annotations

import os
import re

from .common import FFMPEG, KouboError, eprint, ffmpeg, run, write_text
from .silence import build_desilence_filter

RATIOS = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
    "3:4": (1080, 1440),
    "3:2": (1620, 1080),
    "2:3": (1080, 1620),
}

_FILTER_SCRIPT_STYLE = None


def ratio_to_size(ratio, short_edge=1080):
    """'9:16' -> (1080, 1920); also accepts '1080x1920'."""
    r = str(ratio).lower().replace(" ", "")
    if "x" in r:
        w, h = r.split("x", 1)
        return int(w), int(h)
    if r not in RATIOS:
        raise KouboError("不支持的比例 %r，可选：%s，或直接写 WxH（如 1080x1920）" % (ratio, ", ".join(RATIOS)))
    w, h = RATIOS[r]
    scale = float(short_edge) / min(w, h)
    return int(round(w * scale / 2) * 2), int(round(h * scale / 2) * 2)


def _filter_script_args(path):
    """Return ffmpeg args for loading a filter_complex script from a file.

    ffmpeg >= 8 removed `-filter_complex_script`; it wants `-/filter_complex <file>` instead
    (and the graph must use ';' separators, not bare newlines).
    """
    global _FILTER_SCRIPT_STYLE
    if _FILTER_SCRIPT_STYLE is None:
        env = os.environ.get("KOUBO_FFMPEG_SCRIPT_STYLE", "").lower()
        if env in ("new", "old"):
            _FILTER_SCRIPT_STYLE = env
        else:
            rc, out, err = run([FFMPEG, "-hide_banner", "-version"], check=False)
            first = (out or "").splitlines()[0] if out else ""
            m = re.search(r"ffmpeg version\s+([A-Za-z]+)?-?(\d+)", first)
            major = int(m.group(2)) if m else 0
            _FILTER_SCRIPT_STYLE = "new" if major >= 8 else "old"
    if _FILTER_SCRIPT_STYLE == "new":
        return ["-/filter_complex", path]
    return ["-filter_complex_script", path]


def _enc_args(crf=20, preset="fast"):
    return ["-c:v", "libx264", "-preset", str(preset), "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart"]


def _aud_args(has_audio, bitrate="160k"):
    if not has_audio:
        return ["-an"]
    return ["-c:a", "aac", "-b:a", str(bitrate), "-ar", "48000", "-ac", "2"]


# --------------------------------------------------------------------------- desilence

def render_desilence(src, dst, keep_ranges, has_audio=True, crf=20, preset="fast",
                     fade=0.02, work_dir=None):
    """Cut out silences according to keep_ranges and re-encode."""
    wd = work_dir or os.path.dirname(os.path.abspath(dst))
    os.makedirs(wd, exist_ok=True)
    script = build_desilence_filter(keep_ranges, has_audio=has_audio, fade=fade, loudnorm=False)
    sp = os.path.join(wd, "desilence_filter.txt")
    write_text(sp, script)
    args = ["-i", os.path.abspath(src)] + _filter_script_args(sp) + ["-map", "[vout]"]
    if has_audio:
        args += ["-map", "[aout]"]
    args += _enc_args(crf, preset) + _aud_args(has_audio) + [os.path.abspath(dst)]
    ffmpeg(*args)
    return dst


# --------------------------------------------------------------------------- vertical / ratio

def build_vertical_filter(width, height, out_w, out_h, mode="blur", focus=0.5, fg_pos=0.44):
    """Return filter_complex text for single input [0:v] -> [vout]."""
    W, H = int(out_w), int(out_h)
    focus = min(0.95, max(0.05, float(focus)))
    if mode == "crop":
        fy = focus
        return (
            "[0:v]scale=%d:%d:force_original_aspect_ratio=increase:flags=lanczos,"
            "crop=%d:%d:(iw-%d)*%.3f:(ih-%d)*%.3f,setsar=1[vout]"
            % (W, H, W, H, W, focus, H, fy)
        )
    if mode != "blur":
        raise KouboError("未知竖屏模式：%s（可选 blur / crop）" % mode)
    radius = max(4, round(min(W, H) / 36))
    # blur a small copy of the backdrop (1/4 scale) then upscale: ~10x faster, same look
    sw, sh = max(2, W // 4), max(2, H // 4)
    return (
        "[0:v]split=2[bgs][fgs];"
        "[bgs]scale=%d:%d:force_original_aspect_ratio=increase:flags=bilinear,"
        "crop=%d:%d,boxblur=luma_radius=%d:luma_power=2,eq=brightness=-0.10:saturation=0.92,"
        "scale=%d:%d:flags=bicubic[bg];"
        "[fgs]scale=%d:%d:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos[fg];"
        "[bg][fg]overlay=x=(W-w)/2:y=(H-h)*%.3f,setsar=1[vout]"
        % (sw, sh, sw, sh, radius, W, H, W, H, fg_pos)
    )


def render_vertical(src, dst, out_w, out_h, mode="blur", focus=0.5, fg_pos=0.44,
                    crf=20, preset="fast", has_audio=True, work_dir=None):
    wd = work_dir or os.path.dirname(os.path.abspath(dst))
    os.makedirs(wd, exist_ok=True)
    sp = os.path.join(wd, "vertical_filter.txt")
    write_text(sp, build_vertical_filter(0, 0, out_w, out_h, mode, focus, fg_pos))
    args = ["-i", os.path.abspath(src)] + _filter_script_args(sp) + ["-map", "[vout]"]
    if has_audio:
        args += ["-map", "0:a:0?"]
    args += _enc_args(crf, preset) + _aud_args(has_audio) + [os.path.abspath(dst)]
    ffmpeg(*args)
    return dst


# --------------------------------------------------------------------------- burn / slice

def _ass_vf(ass_path):
    """ass= filter arg + cwd, using a relative filename to dodge Windows path escaping."""
    wd = os.path.dirname(os.path.abspath(ass_path))
    return wd, "ass=%s" % os.path.basename(ass_path)


def burn_subtitles(src, dst, ass_path, crf=20, preset="fast", has_audio=True,
                   loudnorm=False, bitrate="160k"):
    """Re-encode `src` burning ASS subtitles into `dst`."""
    wd, vf = _ass_vf(ass_path)
    args = ["-i", os.path.abspath(src), "-vf", vf]
    if loudnorm and has_audio:
        args += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    args += _enc_args(crf, preset) + _aud_args(has_audio, bitrate) + [os.path.abspath(dst)]
    ffmpeg(*args, cwd=wd)
    return dst


def render_slice(src, dst, start, end, ass_path=None, crf=20, preset="fast",
                 has_audio=True, loudnorm=False, bitrate="160k"):
    """Cut [start, end] out of `src`, optionally burning an ASS subtitle, re-encoding."""
    dur = max(0.05, float(end) - float(start))
    args = ["-ss", "%.3f" % max(0.0, float(start)), "-i", os.path.abspath(src), "-t", "%.3f" % dur]
    cwd = None
    if ass_path:
        cwd, vf = _ass_vf(ass_path)
        args += ["-vf", vf]
    if loudnorm and has_audio:
        args += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    args += _enc_args(crf, preset) + _aud_args(has_audio, bitrate) + ["-avoid_negative_ts", "make_zero", os.path.abspath(dst)]
    ffmpeg(*args, cwd=cwd)
    return dst


def render_audio_only(src, dst, crf=20, preset="fast", has_audio=True, loudnorm=False, bitrate="160k"):
    """Just re-encode (with optional loudnorm). Used when no video filter is needed."""
    args = ["-i", os.path.abspath(src)]
    if loudnorm and has_audio:
        args += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    args += _enc_args(crf, preset) + _aud_args(has_audio, bitrate) + [os.path.abspath(dst)]
    ffmpeg(*args)
    return dst
