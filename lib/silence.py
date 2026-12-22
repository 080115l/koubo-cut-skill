# -*- coding: utf-8 -*-
"""koubo-cut · 静音检测与「去气口」保留区间计算。"""
from __future__ import annotations

import re

from .common import FFMPEG, KouboError, run

_RE_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_RE_END = re.compile(r"silence_end:\s*(-?[\d.]+)")


def detect_silences(path, noise_db=-35.0, min_silence=0.30):
    """Run ffmpeg silencedetect and return [(start, end), ...] in seconds."""
    if min_silence <= 0:
        raise KouboError("min_silence 必须大于 0")
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-i", str(path), "-vn", "-af",
           "silencedetect=noise=%sdB:d=%s" % (noise_db, min_silence), "-f", "null", "-"]
    rc, out, err = run(cmd)
    silences = []
    cur = None
    for line in err.splitlines():
        m = _RE_START.search(line)
        if m:
            cur = max(0.0, float(m.group(1)))
            continue
        m = _RE_END.search(line)
        if m and cur is not None:
            end = float(m.group(1))
            if end > cur + 1e-3:
                silences.append((round(cur, 3), round(end, 3)))
            cur = None
    # silence that runs to the end of file has no silence_end line
    if cur is not None:
        dur = _media_duration(path)
        if dur and dur > cur + 1e-3:
            silences.append((round(cur, 3), round(dur, 3)))
    return silences


def _media_duration(path):
    from .common import probe
    try:
        return probe(path)["duration"]
    except Exception:
        return 0.0


def build_keep_ranges(silences, duration, keep_gap=0.22, head_keep=0.10,
                      tail_keep=0.25, min_silence=0.30):
    """Turn detected silences into a list of keep ranges [(start, end), ...].

    - leading silence  -> trimmed, keep `head_keep` seconds before speech
    - trailing silence -> trimmed, keep `tail_keep` seconds after speech
    - inner silence (气口) longer than `keep_gap` -> squeezed to `keep_gap` (centered)
    """
    if keep_gap >= min_silence:
        raise KouboError("--keep-gap(%.2f) 必须小于 --min-sil(%.2f)，否则会把语音也切掉" % (keep_gap, min_silence))
    keep_gap = max(0.0, keep_gap)
    head_keep = max(0.0, head_keep)
    tail_keep = max(0.0, tail_keep)
    duration = float(duration)
    if duration <= 0:
        raise KouboError("无法获取媒体时长")

    sils = []
    for s, e in sorted(silences):
        s = max(0.0, min(float(s), duration))
        e = max(0.0, min(float(e), duration))
        if e - s > 1e-3:
            sils.append((s, e))

    cuts = []  # ranges to delete
    for s, e in sils:
        length = e - s
        if s <= 0.05:  # leading
            cut_end = e - head_keep
            if cut_end > 0.02:
                cuts.append((0.0, cut_end))
        elif e >= duration - 0.05:  # trailing
            cut_start = s + tail_keep
            if duration - cut_start > 0.02:
                cuts.append((cut_start, duration))
        elif length > keep_gap + 1e-3:
            # shrink the silence to `keep_gap` total: keep keep_gap/2 next to the speech on each side
            pad = keep_gap / 2.0
            cuts.append((s + pad, e - pad))

    # merge overlapping cuts
    merged = []
    for s, e in sorted(cuts):
        if merged and s <= merged[-1][1] + 0.01:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))

    # complement -> keep
    keep = []
    t = 0.0
    for s, e in merged:
        if s > t + 0.02:
            keep.append((round(t, 3), round(s, 3)))
        t = max(t, e)
    if duration - t > 0.02:
        keep.append((round(t, 3), round(duration, 3)))

    # coalesce ranges separated by < 1 frame-ish gap
    coalesced = []
    for s, e in keep:
        if coalesced and s - coalesced[-1][1] < 0.02:
            coalesced[-1] = (coalesced[-1][0], e)
        else:
            coalesced.append((s, e))
    if not coalesced:
        coalesced = [(0.0, round(duration, 3))]

    cut_total = sum(e - s for s, e in merged)
    stats = {
        "silence_count": len(sils),
        "cut_count": len(merged),
        "keep_count": len(coalesced),
        "cut_seconds": round(cut_total, 3),
        "saved_ratio": round(cut_total / duration, 4) if duration else 0.0,
        "duration": round(duration, 3),
        "new_duration": round(duration - cut_total, 3),
        "keep_ranges": [[round(s, 3), round(e, 3)] for s, e in coalesced],
        "cut_ranges": [[round(s, 3), round(e, 3)] for s, e in merged],
    }
    return coalesced, merged, stats


def build_desilence_filter(keep_ranges, has_audio=True, fade=0.02,
                           loudnorm=False, audio_rate=48000):
    """Build a filter_complex script text. Input is [0:v] / [0:a]; outputs [vout] [aout]."""
    lines = []
    n = len(keep_ranges)
    if n == 0:
        raise KouboError("没有可保留的片段")
    for i, (s, e) in enumerate(keep_ranges):
        d = max(0.01, e - s)
        lines.append("[0:v]trim=start=%.3f:end=%.3f,setpts=PTS-STARTPTS[v%d]" % (s, e, i))
        if has_audio:
            f = min(fade, d / 4.0)
            lines.append(
                "[0:a]atrim=start=%.3f:end=%.3f,asetpts=PTS-STARTPTS,"
                "afade=t=in:st=0:d=%.3f,afade=t=out:st=%.3f:d=%.3f,"
                "aformat=sample_rates=%d:channel_layouts=stereo[a%d]"
                % (s, e, f, max(0.0, d - f), f, audio_rate, i)
            )
    lines.append("".join("[v%d]" % i for i in range(n)) + "concat=n=%d:v=1:a=0[vout]" % n)
    if has_audio:
        lines.append("".join("[a%d]" % i for i in range(n)) + "concat=n=%d:v=0:a=1[acat]" % n)
        if loudnorm:
            lines.append("[acat]loudnorm=I=-16:TP=-1.5:LRA=11[aout]")
        else:
            lines.append("[acat]anull[aout]")
    return ";\n".join(lines) + "\n"
