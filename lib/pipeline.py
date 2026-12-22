# -*- coding: utf-8 -*-
"""koubo-cut · 流水线与批量调度。"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import time

from .common import (KouboError, ensure_tools, eprint, fmt_dur, human_size, probe,
                     workdir_for, write_text)
from . import segment as seg_mod
from . import silence as sil_mod
from . import subtitle as sub_mod
from . import video as vid_mod

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".m4v", ".avi", ".webm", ".flv", ".ts", ".wmv", ".mpg", ".mpeg")

DEFAULT_CFG = {
    # desilence
    "desilence": True, "silence_db": -35.0, "min_silence": 0.30, "keep_gap": 0.22,
    "head_keep": 0.10, "tail_keep": 0.25, "fade": 0.02,
    # vertical
    "vertical": None, "ratio": "9:16", "focus": 0.5, "fg_pos": 0.44,
    # subtitle
    "subtitle": True, "model": "small", "lang": "zh", "theme": "bold",
    "max_chars": 14, "max_lines": 2, "highlight": True, "glossary": None, "font": None,
    "device": "cpu", "compute_type": "int8", "beam_size": 5,
    # slice
    "cut": None, "slice_min": None, "slice_max": None, "break_gap": 0.9,
    # encode
    "crf": 20, "preset": "fast", "loudnorm": True, "keep_work": False,
}


def make_cfg(overrides=None):
    cfg = dict(DEFAULT_CFG)
    if overrides:
        for k, v in overrides.items():
            if k in cfg or k == "log":
                cfg[k] = v
    return cfg


def _log(cfg):
    return cfg.get("log") or eprint


def sanitize(name):
    name = re.sub(r'[\\/:*?"<>|\s]+', "_", str(name)).strip("._")
    return name or "video"


# --------------------------------------------------------------------------- json helpers

def _load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _save_json(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _transcript_key(cur_path, cfg, prompt, reps):
    st = os.stat(cur_path)
    h = hashlib.sha1()
    h.update(("|".join(map(str, [os.path.abspath(cur_path), st.st_size,
                                 cfg["model"], cfg["lang"], cfg["max_chars"], cfg["max_lines"],
                                 prompt, json.dumps(reps, ensure_ascii=False)]))).encode("utf-8"))
    return h.hexdigest()


# --------------------------------------------------------------------------- single file

def process_file(src, out_dir, cfg):
    """Run the whole configured pipeline on one video. Returns a result dict."""
    t_start = time.time()
    log = _log(cfg)
    ensure_tools()
    src = os.path.abspath(src)
    os.makedirs(out_dir, exist_ok=True)
    stem = sanitize(os.path.splitext(os.path.basename(src))[0])
    wd = workdir_for(out_dir, stem)

    info = probe(src)
    if not info["has_video"]:
        raise KouboError("输入没有视频流：%s" % src)
    if info["duration"] <= 0.2:
        raise KouboError("输入时长异常（%.2fs）：%s" % (info["duration"], src))

    res = {
        "input": src, "name": os.path.basename(src),
        "dur_in": info["duration"], "width_in": info["width"], "height_in": info["height"],
        "outputs": [], "warnings": [],
    }
    cur = src
    cur_info = info
    tmps = []
    log("  [探测] %s  %s  %dx%d  %.2ffps  %s" % (res["name"], fmt_dur(info["duration"]),
                                              info["width"], info["height"], info["fps"],
                                              human_size(info["size_bytes"])))

    # ---------------- 1. 去气口 ----------------
    res["dur_after_desilence"] = cur_info["duration"]
    if cfg["desilence"] and not cur_info["has_audio"]:
        log("  [去气口] 输入没有音轨，跳过")
        res["warnings"].append("输入没有音轨，已跳过去气口")
    if cfg["desilence"] and cur_info["has_audio"]:
        silences = sil_mod.detect_silences(cur, cfg["silence_db"], cfg["min_silence"])
        keep, cuts, st = sil_mod.build_keep_ranges(
            silences, cur_info["duration"], cfg["keep_gap"], cfg["head_keep"],
            cfg["tail_keep"], cfg["min_silence"])
        res["desilence"] = {k: st[k] for k in ("silence_count", "cut_count", "keep_count",
                                               "cut_seconds", "saved_ratio", "duration", "new_duration")}
        if st["cut_seconds"] >= 0.15:
            log("  [去气口] 检出静音 %d 段 → 剪掉 %d 段共 %.2fs（省 %.0f%%）→ %.2fs，重排中 ..."
                % (st["silence_count"], st["cut_count"], st["cut_seconds"], st["saved_ratio"] * 100, st["new_duration"]))
            out = os.path.join(wd, "01_desilence.mp4")
            vid_mod.render_desilence(cur, out, keep, has_audio=cur_info["has_audio"],
                                     crf=cfg["crf"], preset=cfg["preset"], fade=cfg["fade"], work_dir=wd)
            tmps.append(out)
            cur = out
            cur_info = probe(cur)
            # sanity: output duration should be close to expected
            expect = st["new_duration"]
            if abs(cur_info["duration"] - expect) > max(1.0, expect * 0.05):
                res["warnings"].append("去气口后时长 %.2fs 与预期 %.2fs 偏差较大" % (cur_info["duration"], expect))
            res["dur_after_desilence"] = cur_info["duration"]
        else:
            log("  [去气口] 没有超过阈值的静音，跳过")

    # ---------------- 2. 竖屏 / 改比例 ----------------
    out_w, out_h = cur_info["width"], cur_info["height"]
    if cfg["vertical"]:
        out_w, out_h = vid_mod.ratio_to_size(cfg["ratio"])
        out = os.path.join(wd, "02_vertical.mp4")
        log("  [竖屏] %s → %dx%d（%s）..." % (cfg["ratio"], out_w, out_h,
                                           "模糊铺底" if cfg["vertical"] == "blur" else "裁切重构"))
        vid_mod.render_vertical(cur, out, out_w, out_h, cfg["vertical"], cfg["focus"], cfg["fg_pos"],
                                crf=cfg["crf"], preset=cfg["preset"],
                                has_audio=cur_info["has_audio"], work_dir=wd)
        tmps.append(out)
        cur = out
        cur_info = probe(cur)
        out_w, out_h = cur_info["width"], cur_info["height"]
    res["out_width"], res["out_height"] = out_w, out_h

    # ---------------- 3. 字幕 ----------------
    captions = None
    sentences = None
    if cfg["subtitle"] and not cur_info["has_audio"]:
        log("  [字幕] 输入没有音轨，跳过字幕")
        res["warnings"].append("输入没有音轨，已跳过字幕")
    if cfg["subtitle"] and cur_info["has_audio"]:
        prompt, reps = sub_mod.load_glossary(cfg.get("glossary"))
        cache_file = os.path.join(wd, "transcript.json")
        key = _transcript_key(cur, cfg, prompt, reps)
        cached = _load_json(cache_file)
        raw = None
        if cached and cached.get("key") == key:
            raw = cached.get("segments")
            log("  [字幕] 复用转写缓存（%d 段）" % len(raw or []))
        if raw is None:
            log("  [字幕] faster-whisper「%s」转写中（CPU 上约为音频时长的 0.3~1 倍，请稍候）..." % cfg["model"])
            t0 = time.time()
            raw, tinfo = sub_mod.transcribe(
                cur, model_size=cfg["model"], language=cfg["lang"], prompt=prompt,
                hotwords=prompt or None, device=cfg["device"], compute_type=cfg["compute_type"],
                beam_size=cfg["beam_size"])
            log("  [字幕] 转写完成：%d 段，耗时 %.1fs" % (len(raw), time.time() - t0))
            _save_json(cache_file, {"key": key, "segments": raw, "info": tinfo})
        captions = sub_mod.build_captions(raw, max_chars=cfg["max_chars"], max_lines=cfg["max_lines"],
                                          replacements=reps, lang=cfg["lang"])
        sentences = sub_mod.make_sentences(raw, replacements=reps, lang=cfg["lang"])
        if not captions:
            log("  [字幕] 警告：没有识别到语音，跳过字幕")
            res["warnings"].append("没有识别到语音内容")
            captions = None
        else:
            res["subtitle"] = {"captions": len(captions), "model": cfg["model"], "lang": cfg["lang"],
                               "chars": sum(len(c["text"]) for c in captions),
                               "screens": len(captions)}
            log("  [字幕] %d 条字幕屏（%s 主题，每行≤%d字×%d行）"
                % (len(captions), cfg["theme"], cfg["max_chars"], cfg["max_lines"]))

    ass_path = None
    if captions:
        ass_path = os.path.join(out_dir, stem + ".ass")
        write_text(ass_path, sub_mod.build_ass(captions, out_w, out_h, theme=cfg["theme"],
                                               font=cfg["font"], highlight=cfg["highlight"], title=stem))
        write_text(os.path.join(out_dir, stem + ".srt"), sub_mod.build_srt(captions))

    # ---------------- 4. 切片 / 输出 ----------------
    outputs = []
    if cfg["cut"]:
        if sentences:
            sents = sentences
            slices = seg_mod.plan_slices(sents, cur_info["duration"], cfg["cut"],
                                         cfg["slice_min"], cfg["slice_max"], cfg["break_gap"])
            basis = "句边界"
        else:
            sils = sil_mod.detect_silences(cur, cfg["silence_db"], cfg["min_silence"]) if cur_info["has_audio"] else []
            slices = seg_mod.plan_slices_by_silences(sils, cur_info["duration"], cfg["cut"],
                                                     cfg["slice_min"], cfg["slice_max"])
            basis = "静音中点"
        if len(slices) <= 1:
            log("  [切片] 视频只有 %.1fs，不足一条目标时长，按整条输出" % cur_info["duration"])
        else:
            log("  [切片] 按%s切成 %d 条：%s" % (basis, len(slices),
                                              " / ".join("%.1fs" % s["duration"] for s in slices)))
            res["slice_basis"] = basis
            res["slices"] = [{"index": s["index"], "start": s["start"], "end": s["end"],
                              "duration": s["duration"]} for s in slices]
            for sl in slices:
                name = "%s_%02d.mp4" % (stem, sl["index"])
                dst = os.path.join(out_dir, name)
                ass_slice = None
                ncap = 0
                if captions:
                    cc = sub_mod.clip_captions(captions, sl["start"], sl["end"])
                    ncap = len(cc)
                    if cc:
                        ass_slice = os.path.join(wd, "slice_%02d.ass" % sl["index"])
                        write_text(ass_slice, sub_mod.build_ass(cc, out_w, out_h, theme=cfg["theme"],
                                                                font=cfg["font"], highlight=cfg["highlight"],
                                                                title=name))
                        # also drop a standalone SRT next to the clip (for platforms / manual tweaks)
                        write_text(os.path.join(out_dir, "%s_%02d.srt" % (stem, sl["index"])),
                                   sub_mod.build_srt(cc))
                vid_mod.render_slice(cur, dst, sl["start"], sl["end"], ass_slice,
                                     crf=cfg["crf"], preset=cfg["preset"],
                                     has_audio=cur_info["has_audio"], loudnorm=cfg["loudnorm"])
                outputs.append({"file": dst, "start": sl["start"], "end": sl["end"],
                                "duration": sl["duration"], "captions": ncap,
                                "srt": os.path.join(out_dir, "%s_%02d.srt" % (stem, sl["index"])) if ncap else None})
                log("      → %s  %s（%.1fs）" % (name, fmt_dur(sl["duration"]), sl["duration"]))

    if not outputs:
        dst = os.path.join(out_dir, stem + "_精剪.mp4")
        if captions and ass_path:
            vid_mod.burn_subtitles(cur, dst, ass_path, crf=cfg["crf"], preset=cfg["preset"],
                                   has_audio=cur_info["has_audio"], loudnorm=cfg["loudnorm"])
        else:
            vid_mod.render_audio_only(cur, dst, crf=cfg["crf"], preset=cfg["preset"],
                                      has_audio=cur_info["has_audio"], loudnorm=cfg["loudnorm"])
        outputs.append({"file": dst, "start": 0.0, "end": cur_info["duration"],
                        "duration": cur_info["duration"], "captions": len(captions) if captions else 0})

    for o in outputs:
        try:
            p = probe(o["file"])
            o["size"] = p["size_bytes"]
            o["width"], o["height"] = p["width"], p["height"]
            o["duration_actual"] = p["duration"]
        except Exception as e:  # noqa
            res["warnings"].append("输出校验失败 %s: %s" % (os.path.basename(o["file"]), e))
        o["file"] = os.path.abspath(o["file"])

    res["outputs"] = outputs
    res["dur_out"] = cur_info["duration"]
    res["saved_seconds"] = round(res["dur_in"] - cur_info["duration"], 2)
    res["saved_pct"] = round((res["dur_in"] - cur_info["duration"]) / res["dur_in"] * 100.0, 1) if res["dur_in"] else 0.0
    res["elapsed"] = round(time.time() - t_start, 1)
    res["status"] = "done"
    res["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")

    # cleanup heavy intermediates, keep transcript cache + scripts
    if not cfg.get("keep_work"):
        for t in tmps:
            try:
                os.remove(t)
            except OSError:
                pass
    return res


# --------------------------------------------------------------------------- batch

def list_inputs(indir, pattern=None):
    exts = tuple(e.lower() for e in VIDEO_EXTS)
    files = []
    for name in sorted(os.listdir(indir)):
        p = os.path.join(indir, name)
        if not os.path.isfile(p) or name.startswith("."):
            continue
        low = name.lower()
        if not low.endswith(exts):
            continue
        if pattern and not fnmatch.fnmatch(low, pattern.lower()):
            continue
        files.append(p)
    return files


def run_batch(indir, out_dir, cfg, resume=True, pattern=None):
    log = _log(cfg)
    ensure_tools()
    indir = os.path.abspath(indir)
    if not os.path.isdir(indir):
        raise KouboError("输入目录不存在：%s" % indir)
    files = list_inputs(indir, pattern)
    if not files:
        raise KouboError("目录里没有可处理的视频（支持 %s）：%s" % (" ".join(VIDEO_EXTS), indir))
    os.makedirs(out_dir, exist_ok=True)
    state_path = os.path.join(out_dir, ".koubo_state.json")
    state = _load_json(state_path) or {"files": {}}
    if not isinstance(state.get("files"), dict):
        state = {"files": {}}
    # never re-process our own outputs when the output dir is the input dir
    prev_outputs = set()
    for rec in state["files"].values():
        for o in (rec.get("outputs") or []):
            try:
                prev_outputs.add(os.path.abspath(o.get("file", "")))
            except Exception:
                pass
    if prev_outputs:
        before = len(files)
        files = [f for f in files if os.path.abspath(f) not in prev_outputs]
        if len(files) != before:
            log("（已忽略 %d 个上次生成的输出文件）" % (before - len(files)))

    results = []
    ok = fail = skip = 0
    used_stems = set()
    for k, src in enumerate(files, 1):
        stt = os.stat(src)
        key = os.path.abspath(src)
        rec = state["files"].get(key)
        if (resume and rec and rec.get("status") == "done"
                and rec.get("mtime") == stt.st_mtime and rec.get("size") == stt.st_size
                and rec.get("outputs") and all(os.path.exists(o["file"]) for o in rec["outputs"])):
            log("[%d/%d] 跳过（已完成）：%s" % (k, len(files), os.path.basename(src)))
            results.append(rec)
            skip += 1
            if rec.get("stem"):
                used_stems.add(rec["stem"])
            continue
        base_stem = sanitize(os.path.splitext(os.path.basename(src))[0])
        stem = base_stem
        n = 2
        while stem in used_stems:
            stem = "%s_%d" % (base_stem, n)
            n += 1
        used_stems.add(stem)
        sub_out = os.path.join(out_dir, stem)
        log("[%d/%d] %s" % (k, len(files), os.path.basename(src)))
        try:
            r = process_file(src, sub_out, cfg)
            r["mtime"] = stt.st_mtime
            r["size"] = stt.st_size
            r["stem"] = stem
            state["files"][key] = r
            results.append(r)
            ok += 1
        except Exception as e:  # keep going with the next file
            msg = str(e).strip().splitlines()
            short = " | ".join(msg[:3])[:400]
            log("  ✗ 失败：%s" % short)
            r = {"status": "failed", "input": key, "name": os.path.basename(src),
                 "mtime": stt.st_mtime, "size": stt.st_size, "error": str(e)[:800],
                 "outputs": [], "elapsed": 0}
            state["files"][key] = r
            results.append(r)
            fail += 1
        _save_json(state_path, state)

    summary = {"total": len(files), "ok": ok, "failed": fail, "skipped": skip, "results": results}
    write_report(out_dir, results, cfg, summary)
    return summary


# --------------------------------------------------------------------------- report

def _fmt_saved(res):
    if res.get("status") != "done":
        return "-"
    return "%.1fs（%.0f%%）" % (res.get("saved_seconds", 0.0), res.get("saved_pct", 0.0))


def write_report(out_dir, results, cfg, summary=None):
    os.makedirs(out_dir, exist_ok=True)
    done = [r for r in results if r.get("status") == "done"]
    failed = [r for r in results if r.get("status") != "done"]
    opts = {k: v for k, v in (cfg or {}).items() if k != "log"}
    report = {
        "tool": "koubo-cut (口播精剪台)",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "options": opts,
        "summary": summary and {k: summary[k] for k in ("total", "ok", "failed", "skipped")},
        "files": results,
    }
    _save_json(os.path.join(out_dir, "koubo-report.json"), report)

    lines = ["# 口播精剪台 · 处理报告", "",
             "- 生成时间：%s" % report["generated_at"],
             "- 输入 %d 个，成功 %d，失败 %d%s" % (
                 len(results), len(done), len(failed),
                 ("，跳过 %d" % summary["skipped"]) if summary else ""), ""]
    if done:
        lines += ["| 文件 | 原时长 | 剪后时长 | 剪掉 | 输出条数 | 字幕屏 | 输出分辨率 | 耗时 |",
                  "|---|---|---|---|---|---|---|---|"]
        for r in done:
            out0 = r["outputs"][0] if r["outputs"] else {}
            lines.append("| %s | %s | %s | %s | %d | %d | %sx%s | %ss |" % (
                r.get("name", ""), fmt_dur(r.get("dur_in", 0)), fmt_dur(r.get("dur_out", 0)),
                _fmt_saved(r), len(r.get("outputs", [])), (r.get("subtitle") or {}).get("captions", 0),
                out0.get("width", "-"), out0.get("height", "-"), r.get("elapsed", "-")))
        lines.append("")
        for r in done:
            for o in r.get("outputs", []):
                lines.append("- `%s`  %s · 字幕 %s 屏 · %s" % (
                    o["file"], fmt_dur(o.get("duration", 0)), o.get("captions", 0),
                    human_size(o.get("size", 0))))
        lines.append("")
    if failed:
        lines += ["## 失败", ""]
        for r in failed:
            lines.append("- `%s`：%s" % (r.get("name", r.get("input", "?")),
                                        (r.get("error") or "").splitlines()[0][:200] if r.get("error") else "未知错误"))
        lines.append("")
    write_text(os.path.join(out_dir, "koubo-report.md"), "\n".join(lines))
    return report
