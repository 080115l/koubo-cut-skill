# -*- coding: utf-8 -*-
"""koubo-cut · 句级切片规划。"""
from __future__ import annotations

from .common import KouboError


def _boundary_after(sents, j, duration, max_tail=0.6):
    """End time of a slice that ends after sentence j: middle of the following gap, clamped."""
    e = float(sents[j]["end"])
    nxt = float(sents[j + 1]["start"]) if j + 1 < len(sents) else float(duration)
    gap = nxt - e
    if gap <= 0:
        return e
    return min(nxt, e + min(gap * 0.5, max_tail))


def plan_slices(sentences, duration, target=60.0, min_len=None, max_len=None, break_gap=0.9):
    """Plan slice ranges along sentence boundaries.

    sentences: [{"start","end", ...}] sorted by time.
    Returns list of {"index","start","end","duration"}.
    """
    duration = float(duration)
    target = float(target)
    if max_len is None:
        max_len = max(target * 1.5, target + 20)
    if min_len is None:
        min_len = min(target * 0.4, target)
    max_len = max(max_len, target)
    if target <= 0:
        raise KouboError("--cut 目标时长必须大于 0")

    sents = sorted([s for s in sentences if float(s["end"]) > float(s["start"]) + 0.05],
                   key=lambda x: x["start"])
    sents = [s for s in sents if float(s["start"]) < duration - 0.2]

    if not sents:
        return _fixed(duration, target, max_len)

    slices = []
    cur_start = 0.0
    i = 0
    n = len(sents)
    guard = 0
    while i < n and guard < 10000:
        guard += 1
        while i < n and sents[i]["end"] <= cur_start + 0.08:
            i += 1
        if i >= n:
            break
        cands = []
        j = i
        while j < n:
            d = _boundary_after(sents, j, duration) - cur_start
            if d > max_len and cands:
                break
            gap_after = (float(sents[j + 1]["start"]) - float(sents[j]["end"])) if j + 1 < n else 0.0
            cands.append((j, d, gap_after))
            if d > max_len:  # a single huge sentence; stop growing
                break
            j += 1
        if not cands:
            i += 1
            continue
        reached = [c for c in cands if c[1] >= target]
        if reached:
            long_gap = [c for c in reached if c[2] >= break_gap]
            pick = long_gap[0] if long_gap else reached[0]
        else:
            pick = cands[-1]
        j, d, _ = pick
        end = _boundary_after(sents, j, duration)
        if j == n - 1:
            end = duration  # last slice absorbs the tail
        if end <= cur_start + 0.1:
            i = j + 1
            continue
        slices.append({"start": round(cur_start, 3), "end": round(end, 3)})
        cur_start = end
        i = j + 1

    if cur_start < duration - 0.15:
        slices.append({"start": round(cur_start, 3), "end": round(duration, 3)})

    # merge a too-short last slice into its predecessor when it stays reasonable
    if len(slices) >= 2:
        last = slices[-1]
        prev = slices[-2]
        last_d = last["end"] - last["start"]
        merged_d = last["end"] - prev["start"]
        if last_d < min_len and merged_d <= max_len + 15:
            slices.pop()
            slices[-1] = {"start": prev["start"], "end": last["end"]}
    # drop slices that are still too short at the very start (rare)
    out = []
    for k, sl in enumerate(slices, 1):
        out.append({"index": k, "start": round(sl["start"], 3), "end": round(sl["end"], 3),
                    "duration": round(sl["end"] - sl["start"], 3)})
    return out


def _fixed(duration, target, max_len):
    slices = []
    cur = 0.0
    while duration - cur > max_len:
        slices.append({"start": round(cur, 3), "end": round(cur + target, 3)})
        cur += target
    if duration - cur > 0.2:
        slices.append({"start": round(cur, 3), "end": round(duration, 3)})
    return [{"index": k, "start": s["start"], "end": s["end"],
             "duration": round(s["end"] - s["start"], 3)} for k, s in enumerate(slices, 1)]


def plan_slices_by_silences(silences, duration, target=60.0, min_len=None, max_len=None):
    """Fallback when no transcript is available: cut at silence midpoints near the target."""
    duration = float(duration)
    target = float(target)
    if max_len is None:
        max_len = max(target * 1.5, target + 20)
    if min_len is None:
        min_len = min(target * 0.4, target)
    pts = [round((s + e) / 2.0, 3) for s, e in silences if s > 0.3 and e < duration - 0.3]
    slices = []
    cur = 0.0
    guard = 0
    while duration - cur > target * 1.3 and guard < 10000:
        guard += 1
        lo, hi = cur + min_len, min(cur + max_len, duration - 0.2)
        cands = [p for p in pts if lo <= p <= hi]
        if cands:
            b = min(cands, key=lambda p: abs(p - (cur + target)))
        elif duration - (cur + target) >= min_len:
            b = cur + target  # no pause nearby, fall back to a time cut
        else:
            break
        slices.append((cur, b))
        cur = b
    if duration - cur > 0.2:
        slices.append((cur, duration))
    # merge a too-short last slice into its predecessor when the total stays reasonable
    if len(slices) >= 2:
        last_d = slices[-1][1] - slices[-1][0]
        merged_d = slices[-1][1] - slices[-2][0]
        if last_d < min_len and merged_d <= max_len + 15:
            slices.pop()
            slices[-1] = (slices[-1][0], duration)
    return [{"index": k, "start": round(s, 3), "end": round(e, 3), "duration": round(e - s, 3)}
            for k, (s, e) in enumerate(slices, 1)]
