# -*- coding: utf-8 -*-
"""koubo-cut · 公共工具：ffmpeg/ffprobe 调用、探测、时间格式化。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

FFMPEG = os.environ.get("KOUBO_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("KOUBO_FFPROBE", "ffprobe")


class KouboError(RuntimeError):
    pass


def eprint(*args, **kwargs):
    print(*args, file=sys.stderr, flush=True, **kwargs)


def ensure_tools():
    missing = [t for t in ("ffmpeg", "ffprobe") if shutil.which(t) is None]
    if missing:
        raise KouboError(
            "未找到 %s。请先安装 ffmpeg（Windows: winget install Gyan.FFmpeg / 官网下载；"
            "macOS: brew install ffmpeg；Ubuntu: sudo apt install ffmpeg），并确保它在 PATH 里。" % ", ".join(missing)
        )


def run(cmd, check=True, timeout=None, cwd=None):
    """Run a command, return (returncode, stdout, stderr) as text."""
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=timeout, cwd=cwd)
    out = p.stdout.decode("utf-8", errors="replace")
    err = p.stderr.decode("utf-8", errors="replace")
    if check and p.returncode != 0:
        tail = "\n".join(err.strip().splitlines()[-25:])
        raise KouboError("命令失败（exit %d）：%s\n%s" % (p.returncode, " ".join(str(c) for c in cmd[:8]), tail))
    return p.returncode, out, err


def ffmpeg(*args, capture=True, timeout=None, cwd=None):
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y"] + [str(a) for a in args]
    if capture:
        rc, out, err = run(cmd, timeout=timeout, cwd=cwd)
        return out, err
    p = subprocess.run(cmd, cwd=cwd)
    if p.returncode != 0:
        raise KouboError("ffmpeg 失败（exit %d）" % p.returncode)
    return "", ""


def ffprobe_json(path):
    cmd = [FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    rc, out, err = run(cmd)
    try:
        return json.loads(out)
    except Exception as e:  # noqa
        raise KouboError("ffprobe 解析失败：%s\n%s" % (e, err[:500]))


def probe(path):
    """Return a normalized metadata dict for a media file."""
    if not os.path.exists(path):
        raise KouboError("输入文件不存在：%s" % path)
    try:
        data = ffprobe_json(path)
    except KouboError as e:
        tail = str(e).strip().splitlines()
        raise KouboError("无法读取视频（文件可能损坏或不是视频格式）：%s\n  %s"
                         % (path, tail[-1][:200] if tail else ""))
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration = 0.0
    for cand in (fmt.get("duration"), v.get("duration") if v else None, a.get("duration") if a else None):
        try:
            if cand not in (None, "", "N/A"):
                duration = max(duration, float(cand))
        except Exception:
            pass

    width = height = 0
    rotation = 0
    fps = 0.0
    vcodec = ""
    if v:
        width = int(v.get("width") or 0)
        height = int(v.get("height") or 0)
        vcodec = v.get("codec_name", "")
        # rotation from side data or tags
        try:
            rotation = int(float(v.get("tags", {}).get("rotate", 0) or 0))
        except Exception:
            rotation = 0
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                try:
                    rotation = int(float(sd["rotation"]))
                except Exception:
                    pass
        if abs(rotation) % 180 == 90:
            width, height = height, width
        r = v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1"
        try:
            num, den = r.split("/")
            fps = float(num) / float(den) if float(den) else 0.0
        except Exception:
            fps = 0.0

    return {
        "path": os.path.abspath(path),
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": round(fps, 2),
        "vcodec": vcodec,
        "acodec": a.get("codec_name", "") if a else "",
        "has_audio": a is not None,
        "has_video": v is not None,
        "size_bytes": os.path.getsize(path),
        "bitrate_kbps": round(float(fmt.get("bit_rate", 0) or 0) / 1000.0, 1) if fmt.get("bit_rate") else 0,
        "rotation": rotation,
    }


def fmt_ts(seconds, sep=","):
    """Seconds -> HH:MM:SS,mmm (SRT) or HH:MM:SS.mmm (SRT-style)."""
    if seconds < 0:
        seconds = 0.0
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return "%02d:%02d:%02d%s%03d" % (h, m, s, sep, ms)


def fmt_ass_ts(seconds):
    """Seconds -> H:MM:SS.cc for ASS Dialogue lines.

    ASS timestamps use CENTIseconds. Writing milliseconds here ('00:00:01.120') makes
    libass read '.120' as 120 cs = 1.2s, so every caption drifts late. Keep 2 digits.
    """
    if seconds < 0:
        seconds = 0.0
    cs = int(round(seconds * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return "%d:%02d:%02d.%02d" % (h, m, s, cs)


def fmt_dur(seconds):
    seconds = float(seconds)
    if seconds < 60:
        return "%.1fs" % seconds
    m, s = divmod(int(round(seconds)), 60)
    return "%d:%02d" % (m, s)


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f%s" % (n, unit)
        n /= 1024.0


def workdir_for(out_dir, stem=None):
    base = os.path.join(out_dir, ".koubo_work")
    os.makedirs(base, exist_ok=True)
    if stem is None:
        return base
    d = os.path.join(base, stem)
    os.makedirs(d, exist_ok=True)
    return d


def write_text(path, text, encoding="utf-8"):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding=encoding, newline="\n") as f:
        f.write(text)


def read_text(path, encoding="utf-8"):
    with open(path, "r", encoding=encoding, errors="replace") as f:
        return f.read()
