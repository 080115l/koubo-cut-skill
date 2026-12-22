#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""koubo-cut CLI · 口播精剪台：去气口 / 字幕2.0 / 竖屏重构 / 句级切片 / 批量。

用法示例：
  python scripts/koubo.py probe in.mp4
  python scripts/koubo.py desilence in.mp4 -o out.mp4
  python scripts/koubo.py vertical in.mp4 -o out.mp4 --mode blur --ratio 9:16
  python scripts/koubo.py subtitle in.mp4 --out-dir out/
  python scripts/koubo.py run in.mp4 -o out/ --vertical blur --cut 60
  python scripts/koubo.py batch indir/ -o out/ --vertical blur --cut 60 --resume
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from lib import __version__
from lib import pipeline as pl
from lib import segment as seg_mod
from lib import silence as sil_mod
from lib import subtitle as sub_mod
from lib import video as vid_mod
from lib.common import (KouboError, ensure_tools, eprint, fmt_dur, human_size, probe,
                        workdir_for, write_text)


# --------------------------------------------------------------------------- arg helpers

def add_encode_args(p):
    g = p.add_argument_group("编码")
    g.add_argument("--crf", type=int, default=None, help="x264 质量（越小越好，默认 20）")
    g.add_argument("--preset", default=None, help="x264 预设（ultrafast…slow，默认 fast）")
    g.add_argument("--no-loudnorm", action="store_true", help="不做响度统一（默认统一到 -16 LUFS）")


def add_desilence_args(p):
    g = p.add_argument_group("去气口")
    g.add_argument("--silence-db", "--db", dest="silence_db", type=float, default=None,
                   help="静音阈值 dB（默认 -35；环境吵就调到 -30，安静录音可 -40）")
    g.add_argument("--min-sil", dest="min_sil", type=float, default=None,
                   help="最短静音时长（秒，默认 0.30），短于它的停顿不处理")
    g.add_argument("--keep-gap", dest="keep_gap", type=float, default=None,
                   help="句中气口最多保留多少秒（默认 0.22）")
    g.add_argument("--head-keep", dest="head_keep", type=float, default=None,
                   help="片头静音保留（秒，默认 0.10）")
    g.add_argument("--tail-keep", dest="tail_keep", type=float, default=None,
                   help="片尾静音保留（秒，默认 0.25）")
    g.add_argument("--fade", type=float, default=None, help="每段切点淡入淡出毫秒数/1000（默认 0.02）")


def add_vertical_args(p, need_mode=False):
    g = p.add_argument_group("竖屏/比例")
    if need_mode:
        g.add_argument("--mode", choices=["blur", "crop"], default="blur",
                       help="blur=模糊铺底（保留全画面），crop=裁切填满（默认 blur）")
    g.add_argument("--ratio", default=None, help="目标比例：9:16 / 16:9 / 1:1 / 4:5 / 3:4 / 2:3 / 3:2，或 WxH（默认 9:16）")
    g.add_argument("--focus", type=float, default=None, help="crop 模式水平焦点 0.0~1.0（默认 0.5 居中）")
    g.add_argument("--fg-pos", dest="fg_pos", type=float, default=None,
                   help="blur 模式前景竖向位置 0.0(顶)~1.0(底)（默认 0.44 略偏上）")


def add_subtitle_args(p):
    g = p.add_argument_group("字幕")
    g.add_argument("--model", default=None, help="whisper 模型：tiny/base/small/medium/large-v3（默认 small）")
    g.add_argument("--lang", default=None, help="语言代码（默认 zh）")
    g.add_argument("--theme", default=None, help="字幕样式：bold（白字黑边）/ yellow（黄字）/ box（底条）")
    g.add_argument("--max-chars", dest="max_chars", type=int, default=None, help="每行最多字数（默认 14）")
    g.add_argument("--max-lines", dest="max_lines", type=int, default=None, help="每屏最多行数（默认 2）")
    g.add_argument("--no-highlight", action="store_true", help="关闭数字/英文自动高亮")
    g.add_argument("--glossary", default=None, help="行业词表文件（每行一个专有名词；或 错词=>正确词）")
    g.add_argument("--font", default=None, help="字幕字体名（默认 Microsoft YaHei）")
    g.add_argument("--device", default=None, help="cpu / cuda（默认 cpu）")
    g.add_argument("--compute-type", dest="compute_type", default=None, help="int8 / float16 / float32")
    g.add_argument("--beam-size", dest="beam_size", type=int, default=None, help="beam size（默认 5）")


def add_slice_args(p):
    g = p.add_argument_group("切片")
    g.add_argument("--cut", type=float, default=None, help="开启句级切片，给目标单条时长（秒），如 60")
    g.add_argument("--slice-min", dest="slice_min", type=float, default=None, help="单条最短秒数（默认 目标×0.4）")
    g.add_argument("--slice-max", dest="slice_max", type=float, default=None, help="单条最长秒数（默认 目标×1.5）")
    g.add_argument("--break-gap", dest="break_gap", type=float, default=None,
                   help="句间停顿达到该值（秒）时优先在此断开（默认 0.9）")


def cfg_from_args(a):
    cfg = pl.make_cfg()
    if getattr(a, "no_desilence", False):
        cfg["desilence"] = False
    if getattr(a, "no_subtitle", False):
        cfg["subtitle"] = False
    if getattr(a, "no_highlight", False):
        cfg["highlight"] = False
    if getattr(a, "no_loudnorm", False):
        cfg["loudnorm"] = False
    if getattr(a, "keep_work", False):
        cfg["keep_work"] = True
    vert = getattr(a, "vertical", None)
    if vert:
        cfg["vertical"] = vert
    pairs = [("silence_db", "silence_db"), ("min_sil", "min_silence"), ("keep_gap", "keep_gap"),
             ("head_keep", "head_keep"), ("tail_keep", "tail_keep"), ("fade", "fade"),
             ("ratio", "ratio"), ("focus", "focus"), ("fg_pos", "fg_pos"),
             ("model", "model"), ("lang", "lang"), ("theme", "theme"),
             ("max_chars", "max_chars"), ("max_lines", "max_lines"), ("glossary", "glossary"),
             ("font", "font"), ("device", "device"), ("compute_type", "compute_type"),
             ("beam_size", "beam_size"), ("crf", "crf"), ("preset", "preset"),
             ("cut", "cut"), ("slice_min", "slice_min"), ("slice_max", "slice_max"),
             ("break_gap", "break_gap")]
    for attr, key in pairs:
        v = getattr(a, attr, None)
        if v is not None:
            cfg[key] = v
    return cfg


# --------------------------------------------------------------------------- output helpers

def print_result(res):
    print()
    print("完成：%s" % res["name"])
    print("  时长  %s → %s（剪掉 %.1fs，%.0f%%）" % (
        fmt_dur(res["dur_in"]), fmt_dur(res["dur_out"]), res.get("saved_seconds", 0), res.get("saved_pct", 0)))
    d = res.get("desilence")
    if d:
        print("  去气口  静音 %d 段，剪掉 %d 段 %.2fs" % (d["silence_count"], d["cut_count"], d["cut_seconds"]))
    s = res.get("subtitle")
    if s:
        print("  字幕  %d 屏 / %d 字（%s，%s）" % (s["captions"], s["chars"], s["model"], s["lang"]))
    for w in res.get("warnings", []):
        print("  提醒  %s" % w)
    print("  输出  %d 个：" % len(res["outputs"]))
    for o in res["outputs"]:
        print("    - %s  (%s, %s, %sx%s)" % (o["file"], fmt_dur(o.get("duration", 0)),
                                           human_size(o.get("size", 0)), o.get("width", "?"), o.get("height", "?")))
    print("  耗时  %.1fs" % res.get("elapsed", 0))


# --------------------------------------------------------------------------- commands

def cmd_probe(a):
    print(json.dumps(probe(a.input), ensure_ascii=False, indent=1))
    return 0


def cmd_desilence(a):
    ensure_tools()
    cfg = cfg_from_args(a)
    info = probe(a.input)
    sils = sil_mod.detect_silences(a.input, cfg["silence_db"], cfg["min_silence"])
    keep, cuts, st = sil_mod.build_keep_ranges(sils, info["duration"], cfg["keep_gap"],
                                               cfg["head_keep"], cfg["tail_keep"], cfg["min_silence"])
    print("静音 %d 段 → 剪掉 %d 段共 %.2fs（%.0f%%）：%s → %s" % (
        st["silence_count"], st["cut_count"], st["cut_seconds"], st["saved_ratio"] * 100,
        fmt_dur(info["duration"]), fmt_dur(st["new_duration"])))
    if st["cut_seconds"] < 0.05:
        print("没有需要剪的静音。")
        return 0
    out = a.out
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    wd = workdir_for(os.path.dirname(os.path.abspath(out)), "desilence")
    vid_mod.render_desilence(a.input, out, keep, has_audio=info["has_audio"], crf=cfg["crf"] or 20,
                             preset=cfg["preset"] or "fast", fade=cfg["fade"], work_dir=wd)
    p = probe(out)
    print("输出：%s  %s  %sx%s" % (out, fmt_dur(p["duration"]), p["width"], p["height"]))
    return 0


def cmd_vertical(a):
    ensure_tools()
    cfg = cfg_from_args(a)
    info = probe(a.input)
    ow, oh = vid_mod.ratio_to_size(cfg["ratio"], 1080)
    wd = workdir_for(os.path.dirname(os.path.abspath(a.out)), "vertical")
    vid_mod.render_vertical(a.input, a.out, ow, oh, a.mode, cfg["focus"], cfg["fg_pos"],
                            crf=cfg["crf"] or 20, preset=cfg["preset"] or "fast",
                            has_audio=info["has_audio"], work_dir=wd)
    p = probe(a.out)
    print("输出：%s  %s  %sx%s" % (a.out, fmt_dur(p["duration"]), p["width"], p["height"]))
    return 0


def cmd_subtitle(a):
    ensure_tools()
    cfg = cfg_from_args(a)
    info = probe(a.input)
    out_dir = os.path.abspath(a.out_dir or os.path.dirname(os.path.abspath(a.input)))
    os.makedirs(out_dir, exist_ok=True)
    stem = pl.sanitize(os.path.splitext(os.path.basename(a.input))[0])
    wd = workdir_for(out_dir, stem)
    prompt, reps = sub_mod.load_glossary(cfg["glossary"])
    cache = os.path.join(wd, "transcript.json")
    raw = None
    try:
        with open(cache, "r", encoding="utf-8") as f:
            c = json.load(f)
        if c.get("key") == "cli|" + "|".join([os.path.basename(a.input), str(info["size_bytes"]), cfg["model"], cfg["lang"], prompt]):
            raw = c.get("segments")
    except Exception:
        raw = None
    if raw is None:
        eprint("  faster-whisper「%s」转写中 ..." % cfg["model"])
        raw, tinfo = sub_mod.transcribe(a.input, model_size=cfg["model"], language=cfg["lang"],
                                        prompt=prompt, hotwords=prompt or None, device=cfg["device"],
                                        compute_type=cfg["compute_type"], beam_size=cfg["beam_size"])
        with open(cache, "w", encoding="utf-8") as f:
            json.dump({"key": "cli|" + "|".join([os.path.basename(a.input), str(info["size_bytes"]), cfg["model"], cfg["lang"], prompt]),
                       "segments": raw, "info": tinfo}, f, ensure_ascii=False)
    caps = sub_mod.build_captions(raw, max_chars=cfg["max_chars"], max_lines=cfg["max_lines"],
                                  replacements=reps, lang=cfg["lang"])
    if not caps:
        print("没有识别到语音内容。")
        return 1
    ass_path = os.path.join(out_dir, stem + ".ass")
    srt_path = os.path.join(out_dir, stem + ".srt")
    write_text(ass_path, sub_mod.build_ass(caps, info["width"], info["height"], theme=cfg["theme"],
                                           font=cfg["font"], highlight=cfg["highlight"], title=stem))
    write_text(srt_path, sub_mod.build_srt(caps))
    print("字幕 %d 屏 → %s / %s" % (len(caps), ass_path, srt_path))
    for c in caps[:6]:
        print("  %6.2f-%6.2f  %s" % (c["start"], c["end"], " / ".join(c["lines"])))
    if len(caps) > 6:
        print("  ... 共 %d 屏" % len(caps))
    if a.burn:
        vid_mod.burn_subtitles(a.input, a.burn, ass_path, crf=cfg["crf"] or 20, preset=cfg["preset"] or "fast",
                               has_audio=info["has_audio"], loudnorm=cfg["loudnorm"])
        print("已烧录：%s" % a.burn)
    return 0


def cmd_slice(a):
    ensure_tools()
    cfg = cfg_from_args(a)
    info = probe(a.input)
    out_dir = os.path.abspath(a.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    stem = pl.sanitize(os.path.splitext(os.path.basename(a.input))[0])
    sils = sil_mod.detect_silences(a.input, cfg["silence_db"], cfg["min_silence"])
    slices = seg_mod.plan_slices_by_silences(sils, info["duration"], a.cut, cfg["slice_min"], cfg["slice_max"])
    print("按静音断点切成 %d 条：" % len(slices))
    for sl in slices:
        dst = os.path.join(out_dir, "%s_%02d.mp4" % (stem, sl["index"]))
        vid_mod.render_slice(a.input, dst, sl["start"], sl["end"], None, crf=cfg["crf"] or 20,
                             preset=cfg["preset"] or "fast", has_audio=info["has_audio"], loudnorm=cfg["loudnorm"])
        print("  → %s  %.1fs（%.1f-%.1fs）" % (dst, sl["duration"], sl["start"], sl["end"]))
    return 0


def cmd_run(a):
    ensure_tools()
    cfg = cfg_from_args(a)
    src = os.path.abspath(a.input)
    if not os.path.exists(src):
        raise KouboError("输入文件不存在：%s" % src)
    out_dir = os.path.abspath(a.out or os.path.dirname(src))
    os.makedirs(out_dir, exist_ok=True)
    print("口播精剪台 v%s · 处理 %s" % (__version__, os.path.basename(src)))
    cfg["log"] = lambda *x: print(*x, flush=True)
    res = pl.process_file(src, out_dir, cfg)
    print_result(res)
    pl.write_report(out_dir, [res], cfg)
    print("  报告  %s" % os.path.join(out_dir, "koubo-report.md"))
    return 0


def cmd_batch(a):
    ensure_tools()
    cfg = cfg_from_args(a)
    indir = os.path.abspath(a.indir)
    out_dir = os.path.abspath(a.out or os.path.join(indir, "koubo_out"))
    print("口播精剪台 v%s · 批量 %s → %s" % (__version__, indir, out_dir))
    cfg["log"] = lambda *x: print(*x, flush=True)
    s = pl.run_batch(indir, out_dir, cfg, resume=bool(a.resume), pattern=a.pattern)
    print()
    print("批量结束：共 %d，成功 %d，失败 %d，跳过 %d" % (s["total"], s["ok"], s["failed"], s["skipped"]))
    for r in s["results"]:
        if r.get("status") == "done":
            print("  ✔ %-24s %s → %s  (%d 个输出)" % (r.get("name", ""), fmt_dur(r.get("dur_in", 0)),
                                                     fmt_dur(r.get("dur_out", 0)), len(r.get("outputs", []))))
        else:
            print("  ✗ %-24s %s" % (r.get("name", ""), (r.get("error") or "").splitlines()[0][:110]))
    print("报告：%s" % os.path.join(out_dir, "koubo-report.md"))
    return 0 if s["failed"] == 0 else 2


# --------------------------------------------------------------------------- parser

def build_parser():
    p = argparse.ArgumentParser(
        prog="koubo", description="口播精剪台 koubo-cut：去气口 · 字幕2.0 · 竖屏重构 · 句级切片 · 批量",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version="koubo-cut " + __version__)
    sub = p.add_subparsers(dest="cmd")

    # probe
    sp = sub.add_parser("probe", help="查看视频信息")
    sp.add_argument("input")
    sp.set_defaults(func=cmd_probe)

    # desilence
    sp = sub.add_parser("desilence", help="只做去气口/去静音")
    sp.add_argument("input")
    sp.add_argument("-o", "--out", required=True)
    add_desilence_args(sp)
    add_encode_args(sp)
    sp.set_defaults(func=cmd_desilence)

    # vertical
    sp = sub.add_parser("vertical", help="只做横转竖/改比例")
    sp.add_argument("input")
    sp.add_argument("-o", "--out", required=True)
    add_vertical_args(sp, need_mode=True)
    add_encode_args(sp)
    sp.set_defaults(func=cmd_vertical)

    # subtitle
    sp = sub.add_parser("subtitle", help="只生成字幕（ASS+SRT），可 --burn 烧录")
    sp.add_argument("input")
    sp.add_argument("--out-dir", dest="out_dir", default=None)
    sp.add_argument("--burn", default=None, help="把字幕烧录到该输出文件（mp4）")
    add_subtitle_args(sp)
    add_encode_args(sp)
    sp.set_defaults(func=cmd_subtitle)

    # slice
    sp = sub.add_parser("slice", help="只按静音断点切片（不带字幕）")
    sp.add_argument("input")
    sp.add_argument("-o", "--out", dest="out_dir", required=True)
    sp.add_argument("--cut", type=float, default=60.0, help="目标单条秒数（默认 60）")
    sp.add_argument("--slice-min", dest="slice_min", type=float, default=None)
    sp.add_argument("--slice-max", dest="slice_max", type=float, default=None)
    add_desilence_args(sp)
    add_encode_args(sp)
    sp.set_defaults(func=cmd_slice)

    # run / batch shared options
    def add_pipeline_opts(sp, batch=False):
        sp.add_argument("--no-desilence", action="store_true", help="不去气口")
        sp.add_argument("--no-subtitle", action="store_true", help="不生成/不烧字幕（不依赖 faster-whisper）")
        sp.add_argument("--vertical", choices=["blur", "crop"], default=None,
                        help="横转竖/改比例：blur=模糊铺底，crop=裁切填满（不写则保持原画幅）")
        add_desilence_args(sp)
        add_vertical_args(sp)
        add_subtitle_args(sp)
        add_slice_args(sp)
        add_encode_args(sp)
        sp.add_argument("--keep-work", action="store_true", help="保留中间文件（调试用）")

    sp = sub.add_parser("run", help="处理单个视频（去气口→竖屏→字幕→切片）")
    sp.add_argument("input")
    sp.add_argument("-o", "--out", default=None, help="输出目录（默认=input 所在目录）")
    add_pipeline_opts(sp)
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("batch", help="批量处理整个目录（断点续跑）")
    sp.add_argument("indir")
    sp.add_argument("-o", "--out", default=None, help="输出目录（默认=<indir>/koubo_out）")
    sp.add_argument("--resume", action="store_true", help="跳过上次已成功且源文件未变的条目")
    sp.add_argument("--pattern", default=None, help="文件名通配，如 \"*.mp4\"")
    add_pipeline_opts(sp, batch=True)
    sp.set_defaults(func=cmd_batch)
    return p


def main(argv=None):
    parser = build_parser()
    a = parser.parse_args(argv)
    if not getattr(a, "cmd", None):
        parser.print_help()
        return 0
    try:
        return a.func(a) or 0
    except KouboError as e:
        eprint("\n[错误] %s" % e)
        return 1
    except KeyboardInterrupt:
        eprint("\n已中断。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
