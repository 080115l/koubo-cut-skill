# -*- coding: utf-8 -*-
"""koubo-cut · 字幕 2.0：faster-whisper 转写、行业词表、标点与断句重排、ASS/SRT 生成。"""
from __future__ import annotations

import math
import os
import re

from .common import KouboError, eprint, fmt_ts, fmt_ass_ts

_END_PUNCT = "。！？!?…"
_TRAIL_STRIP = "，,。.、；;：: "
_LEAD_STRIP = "，,。.、；;：: "
_PUNCT_BREAK = "，,、；;：:。！？!?…"

ASS_FONT_DEFAULT = os.environ.get("KOUBO_FONT", "Microsoft YaHei")

THEMES = {
    "bold": {"primary": "#FFFFFF", "highlight": "#FFD166", "outline": "#000000", "back": "#000000",
             "box": False, "bold": -1},
    "yellow": {"primary": "#FFD166", "highlight": "#FFFFFF", "outline": "#1A1A1A", "back": "#000000",
               "box": False, "bold": -1},
    "box": {"primary": "#FFFFFF", "highlight": "#FFD166", "outline": "#1B1F27", "back": "#1B1F27",
            "box": True, "bold": -1},
}


# --------------------------------------------------------------------------- glossary

def load_glossary(path):
    """Read a glossary file.

    Lines:  `正确词`  -> added to the prompt so whisper spells it right.
            `错词=>正确词` -> literal replacement applied after transcription.
    Returns (prompt_string, replacements:list[(old,new)]).
    """
    if not path:
        return "", []
    if not os.path.exists(path):
        raise KouboError("词表文件不存在：%s" % path)
    terms, reps = [], []
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if "=>" in line:
                a, b = line.split("=>", 1)
                a, b = a.strip(), b.strip()
                if a:
                    reps.append((a, b))
                    if b:
                        terms.append(b)
            else:
                terms.append(line)
    # de-dup, keep order
    seen = set()
    uniq = []
    for t in terms:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return "、".join(uniq), reps


def _apply_replacements(text, replacements):
    for a, b in replacements:
        if a in text:
            text = text.replace(a, b)
    return text


# --------------------------------------------------------------------------- transcribe

def _load_audio_16k(path):
    """Decode any media to a mono 16k float32 numpy array via ffmpeg (avoids PyAV version quirks)."""
    import subprocess
    import numpy as np
    from .common import FFMPEG

    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000",
           "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0 or len(p.stdout) < 3200:
        err = p.stderr.decode("utf-8", errors="replace").strip().splitlines()[-3:]
        raise KouboError("音频解码失败（无音轨或文件损坏）：%s" % " ".join(err)[:300])
    audio = np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    return audio


def transcribe(path, model_size="small", language="zh", prompt="", hotwords=None,
               device="cpu", compute_type="int8", beam_size=5, model_dir=None):
    """Run faster-whisper and return (segments, info_dict).

    segments: [{"start","end","text","words":[{"w","s","e"}]}]
    """
    # Most mainland users cannot reach huggingface.co directly; hf-mirror is a drop-in mirror.
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    try:
        from faster_whisper import WhisperModel
    except Exception:
        raise KouboError(
            "未安装 faster-whisper。请运行：python -m pip install faster-whisper\n"
            "（如果暂时不想要字幕，给命令加上 --no-subtitle，其他步骤不依赖它）"
        )
    threads = max(2, min(8, os.cpu_count() or 4))
    kwargs = {"device": device, "compute_type": compute_type}
    if device == "cpu":
        kwargs["cpu_threads"] = threads
    if model_dir:
        kwargs["download_root"] = model_dir
    try:
        model = WhisperModel(model_size, **kwargs)
    except Exception as first_err:
        # mirror/network hiccup or offline: try the local cache directly before giving up
        try:
            model = WhisperModel(model_size, local_files_only=True, **kwargs)
        except Exception:
            raise KouboError(
                "加载 whisper 模型 '%s' 失败：%s\n"
                "排查：1) 首次使用需要联网下载模型（small 约 460MB）；2) 已自动使用 hf-mirror.com 镜像，"
                "可在命令行手动设 HF_ENDPOINT=https://hf-mirror.com；3) 换更小的 --model base/tiny，"
                "或先用 --no-subtitle 跳过字幕。" % (model_size, str(first_err)[:300])
            )

    guide = "以下是普通话的句子。" if language == "zh" else ""
    init_prompt = (guide + (" " + prompt if prompt else "")).strip() or None

    audio = _load_audio_16k(path)

    try:
        segments_iter, info = model.transcribe(
            audio,
            language=language,
            beam_size=beam_size,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 250, "speech_pad_ms": 80},
            word_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt=init_prompt,
            hotwords=hotwords or prompt or None,
        )
        raw_segments = []
        for seg in segments_iter:
            words = []
            for w in (seg.words or []):
                words.append({"w": w.word, "s": round(float(w.start), 3), "e": round(float(w.end), 3)})
            raw_segments.append({
                "start": round(float(seg.start), 3),
                "end": round(float(seg.end), 3),
                "text": (seg.text or "").strip(),
                "words": words,
            })
    except Exception as e:  # noqa
        raise KouboError("语音转写失败：%s" % str(e)[:300])

    info_dict = {
        "language": getattr(info, "language", language),
        "language_probability": round(float(getattr(info, "language_probability", 0.0) or 0.0), 3),
        "duration": round(float(getattr(info, "duration", 0.0) or 0.0), 3),
        "model": model_size,
    }
    return raw_segments, info_dict


# --------------------------------------------------------------------------- text layout

def _clean_piece(s):
    s = s.strip()
    while s and s[0] in _LEAD_STRIP:
        s = s[1:]
    while s and s[-1] in _TRAIL_STRIP:
        s = s[:-1]
    return s


def _chunk_ranges(text, cap):
    """Split [0,len) into chunks of at most `cap` chars, preferring punctuation breaks."""
    n = len(text)
    ranges = []
    i = 0
    while i < n:
        if n - i <= cap:
            ranges.append((i, n))
            break
        j = i + cap
        best = None
        # search backwards from j for punctuation
        for p in range(j, max(i, j - 12) - 1, -1):
            if p > i and text[p - 1] in _PUNCT_BREAK:
                best = p
                break
        if best is None:
            best = j
        ranges.append((i, best))
        i = best
    return ranges


def _line_ranges(text, a, b, n_lines, max_chars):
    """Split text[a:b] into n_lines spans, balanced, preferring punctuation, each <= max_chars."""
    length = b - a
    if n_lines <= 1:
        return [(a, b)]
    bounds = []
    prev = a
    for k in range(1, n_lines):
        ideal = a + round(length * k / n_lines)
        cand = None
        for off in range(0, 5):
            for pos in (ideal + off, ideal - off):
                if prev + 1 <= pos < b and text[pos - 1] in _PUNCT_BREAK:
                    cand = pos
                    break
            if cand is not None:
                break
        if cand is None:
            cand = ideal
        cand = max(prev + 1, min(cand, prev + max_chars, b - 1))
        bounds.append(cand)
        prev = cand
    bounds.append(b)
    out = []
    start = a
    for e in bounds:
        out.append((start, e))
        start = e
    # safety: hard-split any span longer than max_chars
    final = []
    for s, e in out:
        while e - s > max_chars:
            final.append((s, s + max_chars))
            s = s + max_chars
        if e > s:
            final.append((s, e))
    return final


def split_screens(text, max_chars=14, max_lines=2):
    """Return screens: list of list of (display_text, i0, i1). Indices refer to `text`."""
    text = text.strip()
    if not text:
        return []
    cap = max_chars * max_lines
    screens = []
    for a, b in _chunk_ranges(text, cap):
        chunk = text[a:b]
        non_ws = len(chunk.strip())
        if non_ws <= max_chars:
            lines = [(a, b)]
        else:
            n = min(max_lines, max(2, math.ceil(len(chunk) / max_chars)))
            lines = _line_ranges(text, a, b, n, max_chars)
        scr = []
        for la, lb in lines:
            disp = _clean_piece(text[la:lb])
            if disp:
                scr.append((disp, la, lb))
        if scr:
            screens.append(scr)
    return screens


def _chars_of_words(words):
    """[(char, start, end), ...] with per-character interpolated timing."""
    chars = []
    for w in words:
        txt = w["w"]
        n = len(txt)
        if n == 0:
            continue
        s0, e0 = float(w["s"]), float(w["e"])
        for i, ch in enumerate(txt):
            s = s0 + (e0 - s0) * i / n
            e = s0 + (e0 - s0) * (i + 1) / n
            chars.append((ch, s, e))
    return chars


_CJK_PUNCT = {",": "，", "!": "！", "?": "？", ":": "：", ";": "；"}


def _normalize_cjk_punct(text):
    for a, b in _CJK_PUNCT.items():
        if a in text:
            text = text.replace(a, b)
    return text


def _sentences_from_segments(raw_segments, break_pause=1.0, max_sentence_chars=72):
    """Merge whisper segments (word timestamps) into sentences.

    Break on sentence-ending punctuation, on a pause longer than `break_pause`, or when
    the pending sentence gets absurdly long. Whisper often splits one sentence across
    two segments at commas; this joins them back.
    """
    sents = []
    cur = []

    def flush():
        if cur:
            txt = "".join(w["w"] for w in cur).strip()
            if txt:
                sents.append((float(cur[0]["s"]), float(cur[-1]["e"]), txt, list(cur)))
            del cur[:]

    for seg in raw_segments:
        words = seg.get("words") or []
        if not words:
            flush()
            txt = (seg.get("text") or "").strip()
            if txt:
                sents.append((float(seg.get("start", 0.0)), float(seg.get("end", 0.0)), txt, []))
            continue
        for w in words:
            ws, we = float(w["s"]), float(w["e"])
            if cur and (ws - float(cur[-1]["e"])) > break_pause:
                flush()
            cur.append({"w": w["w"], "s": ws, "e": we})
            t = (w.get("w") or "").strip()
            if t and t[-1] in _END_PUNCT:
                flush()
            elif cur and len("".join(x["w"] for x in cur)) >= max_sentence_chars:
                flush()
    flush()
    return sents


def build_captions(raw_segments, max_chars=14, max_lines=2, replacements=None,
                   merge_short=0.45, lang="zh", break_pause=1.0, bridge_gap=0.8):
    """Turn whisper segments into caption screens with lines and timings.

    Returns list of {"start","end","lines":[str],"text":str}
    """
    replacements = replacements or []
    sents = []
    for (s, e, txt, ws) in _sentences_from_segments(raw_segments, break_pause=break_pause):
        txt = _apply_replacements(txt, replacements).strip()
        if replacements and ws:
            ws = [{"w": _apply_replacements(w["w"], replacements), "s": w["s"], "e": w["e"]} for w in ws]
        if lang and str(lang).lower().startswith("zh"):
            txt = _normalize_cjk_punct(txt)
            if ws:
                ws = [{"w": _normalize_cjk_punct(w["w"]), "s": w["s"], "e": w["e"]} for w in ws]
        if not txt:
            continue
        if sents and s < sents[-1][1] - 0.05:
            s = sents[-1][1]
        if e < s:
            e = s + 0.3
        sents.append((s, e, txt, ws))

    captions = []
    for (s, e, txt, ws) in sents:
        chars = _chars_of_words(ws) if ws else []
        aligned = len(chars) == len(txt)
        # text may have been .strip()'ed relative to concatenated words; realign by offset
        offset = 0
        if ws:
            joined = "".join(w["w"] for w in ws)
            idx = joined.find(txt[: max(1, min(len(txt), 8))])
            if idx >= 0:
                offset = idx
        screens = split_screens(txt, max_chars=max_chars, max_lines=max_lines)
        if not screens:
            continue
        n = len(screens)
        # time each screen
        if aligned and n and offset + len(txt) <= len(chars):
            times = []
            for scr in screens:
                a = offset + scr[0][1]
                b = offset + scr[-1][2] - 1
                a = max(0, min(a, len(chars) - 1))
                b = max(a, min(b, len(chars) - 1))
                times.append((chars[a][1], chars[b][2]))
        else:
            # fallback: proportional by chars
            total = sum(len("".join(l[0] for l in scr)) for scr in screens) or 1
            acc = 0
            times = []
            for scr in screens:
                k = len("".join(l[0] for l in scr))
                t0 = s + (e - s) * acc / total
                acc += k
                t1 = s + (e - s) * acc / total
                times.append((t0, t1))
        # make monotonic
        for i in range(n):
            t0, t1 = times[i]
            if i > 0:
                t0 = max(t0, times[i - 1][1] - 0.02)
            t1 = max(t1, t0 + 0.20)
            times[i] = (t0, t1)
        for i, scr in enumerate(screens):
            t0, t1 = times[i]
            if i + 1 < n and times[i + 1][0] < t1:
                t1 = times[i + 1][0]
            captions.append({"start": round(max(0.0, t0), 3), "end": round(t1, 3),
                             "lines": [l[0] for l in scr], "text": "".join(l[0] for l in scr)})

    # sort & clamp overlaps (later caption starts right after previous ends at most)
    captions.sort(key=lambda c: c["start"])
    for i in range(len(captions)):
        if i + 1 < len(captions) and captions[i]["end"] > captions[i + 1]["start"]:
            captions[i]["end"] = round(captions[i + 1]["start"], 3)
        if captions[i]["end"] <= captions[i]["start"]:
            captions[i]["end"] = round(captions[i]["start"] + 0.3, 3)
        # keep the previous caption on screen across short pauses (avoids flicker)
        if i > 0:
            gap = captions[i]["start"] - captions[i - 1]["end"]
            if 0 < gap <= bridge_gap:
                captions[i - 1]["end"] = captions[i]["start"]
    return captions


def script_to_segments(captions):
    """Flat sentence-like list from captions (for slicer)."""
    return [{"start": c["start"], "end": c["end"], "text": c["text"]} for c in captions]


def make_sentences(raw_segments, replacements=None, lang="zh", break_pause=1.0):
    """Sentence-level timing straight from the transcript (pauses preserved, not bridged)."""
    replacements = replacements or []
    out = []
    for (s, e, txt, ws) in _sentences_from_segments(raw_segments, break_pause=break_pause):
        txt = _apply_replacements(txt, replacements).strip()
        if lang and str(lang).lower().startswith("zh"):
            txt = _normalize_cjk_punct(txt)
        if txt:
            out.append({"start": round(float(s), 3), "end": round(float(e), 3), "text": txt})
    out.sort(key=lambda x: x["start"])
    for i in range(len(out) - 1):
        if out[i]["end"] > out[i + 1]["start"]:
            out[i]["end"] = out[i + 1]["start"]
        if out[i]["end"] <= out[i]["start"]:
            out[i]["end"] = round(out[i]["start"] + 0.2, 3)
    return [x for x in out if x["end"] > x["start"]]


# --------------------------------------------------------------------------- ASS / SRT

def _hex_to_ass(hex_rgb, alpha="00"):
    h = (hex_rgb or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    r, g, b = h[0:2].upper(), h[2:4].upper(), h[4:6].upper()
    return "&H%s%s%s%s" % (alpha.upper(), b, g, r)


def _bgr(hex_rgb):
    h = (hex_rgb or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return "%s%s%s" % (h[4:6].upper(), h[2:4].upper(), h[0:2].upper())


_HL_RE = re.compile(r"(\d+(?:\.\d+)?\s?[%％]?|[A-Za-z][A-Za-z0-9.+#_-]{1,})")


def _ass_escape(text):
    return text.replace("\\", "＼").replace("{", "｛").replace("}", "｝")


def _highlight_line(line, hi_ass_inline, pri_ass_inline):
    if not hi_ass_inline:
        return _ass_escape(line)
    out = []
    last = 0
    for m in _HL_RE.finditer(line):
        out.append(_ass_escape(line[last:m.start()]))
        out.append("{\\c&H%s&}%s{\\c&H%s&}" % (hi_ass_inline, _ass_escape(m.group(0)), pri_ass_inline))
        last = m.end()
    out.append(_ass_escape(line[last:]))
    return "".join(out)


def _style_numbers(width, height):
    """Return layout metrics (fontsize, margin_v, margin_lr, outline, shadow) for a canvas."""
    w, h = int(width), int(height)
    if h > w:  # vertical 9:16
        size = round(w * 0.061)
        margin_v = round(h * 0.170)
        margin_lr = round(w * 0.055)
    elif abs(h - w) <= 2:  # square
        size = round(w * 0.058)
        margin_v = round(h * 0.150)
        margin_lr = round(w * 0.06)
    else:  # horizontal 16:9
        size = round(h * 0.054)
        margin_v = round(h * 0.070)
        margin_lr = round(w * 0.065)
    return size, margin_v, margin_lr


def build_ass(captions, width, height, theme="bold", font=None, highlight=True, title="koubo-cut"):
    """Render captions to an ASS document string for a canvas of width x height."""
    if theme not in THEMES:
        raise KouboError("未知字幕主题：%s（可选：%s）" % (theme, ", ".join(THEMES)))
    th = THEMES[theme]
    font = font or ASS_FONT_DEFAULT
    size, margin_v, margin_lr = _style_numbers(width, height)

    pri = _hex_to_ass(th["primary"])
    outl = _hex_to_ass(th["outline"])
    back = _hex_to_ass(th["back"], "80")
    box = th["box"]
    border_style = 3 if box else 1
    outline_w = max(2, round(size * 0.17)) if box else max(2, round(size * 0.062))
    shadow = 0 if box else max(1, round(size * 0.032))
    bold_flag = th.get("bold", -1)

    header = (
        "[Script Info]\n"
        "; Generated by koubo-cut (口播精剪台)\n"
        "Title: %s\n"
        "ScriptType: v4.00+\n"
        "PlayResX: %d\n"
        "PlayResY: %d\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n"
        "YCbCr Matrix: TV.709\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,%s,%d,%s,&H000000FF,%s,%s,%d,0,0,0,100,100,1,0,%d,%d,%d,2,%d,%d,%d,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        % (title, int(width), int(height), font, size, pri, outl, back, bold_flag,
           border_style, outline_w, shadow, margin_lr, margin_lr, margin_v)
    )

    hi_inline = _bgr(th["highlight"]) if highlight else ""
    pri_inline = _bgr(th["primary"])
    lines_out = []
    for c in captions:
        start, end = float(c["start"]), float(c["end"])
        if end <= start:
            continue
        s_ts, e_ts = fmt_ass_ts(start), fmt_ass_ts(end)
        if s_ts == e_ts:  # shorter than 1 centisecond after rounding: give it the minimum slot
            e_ts = fmt_ass_ts(start + 0.01)
        txt = "\\N".join(_highlight_line(ln, hi_inline, pri_inline) for ln in c["lines"])
        lines_out.append("Dialogue: 0,%s,%s,Default,,0,0,0,,%s" % (s_ts, e_ts, txt))
    return header + "\n".join(lines_out) + "\n"


def build_srt(captions):
    out = []
    for i, c in enumerate(captions, 1):
        out.append("%d\n%s --> %s\n%s\n" % (i, fmt_ts(c["start"], ","), fmt_ts(c["end"], ","), "\n".join(c["lines"])))
    return "\n".join(out)


def clip_captions(captions, start, end):
    """Return captions clipped & shifted into [start, end] (relative time)."""
    out = []
    for c in captions:
        s, e = float(c["start"]), float(c["end"])
        if e <= start + 0.02 or s >= end - 0.02:
            continue
        ns = max(s, start) - start
        ne = min(e, end) - start
        # skip crumbs left over at a cut (a 0.1s flash of the previous line at the start of a slice)
        if ne - ns < 0.35:
            continue
        out.append({"start": round(ns, 3), "end": round(ne, 3), "lines": list(c["lines"]), "text": c["text"]})
    return out
