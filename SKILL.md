---
name: koubo-cut
version: 1.0.0
author: koubo
display_name: 口播精剪台
display_name_en: Koubo Cut
license: MIT
description: "口播精剪台 Koubo Cut：本地批量精剪口播/直播回放短视频。自动去掉静音与气口、faster-whisper 字幕 2.0（行业词表、自动断句、三套竖屏样式、数字/英文高亮）、横屏转竖屏（模糊铺底或裁切重构）、按句边界自动切片成多条短片，支持批量与断点续跑。当用户说「剪视频」「去静音」「去气口」「加字幕」「烧字幕」「横转竖」「切条」「直播回放切片」「批量剪辑」「口播精剪」「短视频剪辑」时使用。"
description_zh: "口播精剪台：一条命令把长口播/直播回放/课程录像变成可直接发平台的竖屏短视频。1) 去气口——自动检出静音段，把句间停顿压到 0.22s、切掉片头片尾空白，音画同步重排并加淡入淡出防爆音；2) 字幕 2.0——本地 faster-whisper 转写（免 API Key），支持专有名词词表与错字替换，自动按标点/字数重排断句，一屏最多两行，数字与英文自动高亮，三套样式（bold/yellow/box），竖屏安全区排版；3) 竖屏重构——横屏转 9:16，模糊铺底保留全画面或裁切填满，支持 1:1、4:5、3:4 等比例；4) 句级切片——在句子停顿处下刀而不是硬切，按目标时长自动分成多条，每条独立烧字幕；5) 批量——整目录处理、失败不中断、断点续跑、输出 JSON/Markdown 报告。全程本地运行、免费、无云端依赖；流式字幕与剪辑参数可在命令行配置。不适用于：AI 生成视频、特效/贴纸/数字人、人脸跟踪重构、联网素材下载。"
description_en: "Koubo Cut turns long talking-head videos, livestream replays and course recordings into platform-ready vertical short clips on your own machine. 1) Silence & gap removal: detects silences, squeezes pauses to 0.22s, trims head/tail dead air, re-times video+audio with micro fades. 2) Subtitle 2.0: local faster-whisper (no API key), glossary & typo replacement, punctuation/char-count aware line breaking (<=2 lines per screen), automatic highlight for numbers and English, three styles (bold/yellow/box), tuned for vertical safe areas. 3) Vertical reframe: 16:9 to 9:16 with blurred backdrop or center crop, plus 1:1, 4:5, 3:4, 2:3. 4) Sentence-level slicing: cuts at pauses between sentences, target-length grouping, each clip gets its own burned captions. 5) Batch: whole folder, continues after failures, resumable, JSON+Markdown report. Fully local, free, no cloud dependency. NOT for: generative video, effects/stickers/avatars, face tracking, stock assets."
---

# 口播精剪台 Koubo Cut

**一条命令：长口播 → 去气口 → 竖屏 → 字幕 2.0 → 切成 N 条可直接发布的短视频。**

全部在本机完成：ffmpeg 负责切与渲染，faster-whisper 负责字幕，**不需要任何 API Key、不上传任何素材、免费**。

## 什么时候用它

| 用户说的话 | 对应做法 |
|---|---|
| 「把这条口播剪一下 / 节奏太拖沓 / 气口太多」 | `run in.mp4 --vertical blur` |
| 「帮我加字幕 / 烧录字幕 / 字幕别一长串」 | `run in.mp4 --no-desilence`（原片直接配字幕）或单独 `subtitle` |
| 「横屏转竖屏 / 做成 9:16 发抖音」 | `run in.mp4 --vertical blur`（保留全画面）或 `--vertical crop`（裁切填满） |
| 「把这段长录像切成几条 / 直播回放切片 / 课程切条」 | `run in.mp4 --cut 60 --vertical blur` |
| 「一批视频批量处理，别中途废掉」 | `batch 目录 -o 输出目录 --resume ...` |
| 「专有名词总识别错（人名/品牌/术语）」 | 加 `--glossary 词表.txt`（每行一个词，或 `错词=>正确词`） |

## 安装与依赖

| 依赖 | 说明 |
|---|---|
| Python ≥ 3.9 | 已装 |
| ffmpeg / ffprobe | 需要在 PATH 里（`winget install Gyan.FFmpeg` / `brew install ffmpeg` / `apt install ffmpeg`），带 libx264 与 libass（常规完整版都有） |
| faster-whisper（仅字幕需要） | `python -m pip install faster-whisper`。没装也能用：加 `--no-subtitle` 跳过字幕 |
| 中文字体 | 默认 `Microsoft YaHei`（Windows 自带）。别的机器用 `--font 字体名` 换 |

> 首次使用 `small` 模型会联网下载约 460 MB 到 `~/.cache/huggingface`，代码已默认走 `hf-mirror.com` 镜像；之后离线可用。机器差/想快：`--model base` 或 `tiny`；想更准：`--model medium`。

**在技能目录下执行**（下文都写 `python scripts/koubo.py`，即 `<技能目录>/scripts/koubo.py`）：

```bash
python scripts/koubo.py --version     # koubo-cut 1.0.0
```

## 5 分钟上手

```bash
# 1) 看一眼素材信息
python scripts/koubo.py probe 视频.mp4

# 2) 最常用：去气口 + 竖屏模糊铺底 + 烧字幕 → 输出到 out/
python scripts/koubo.py run 视频.mp4 -o out --vertical blur

# 3) 再进一步：按目标 60 秒切成多条，出成片 + 字幕文件 + 报告
python scripts/koubo.py run 视频.mp4 -o out --vertical blur --cut 60 --glossary 词表.txt

# 4) 批量：整个目录，失败不中断，可断点续跑
python scripts/koubo.py batch 素材目录 -o out --vertical blur --cut 60 --resume
```

`run` 输出（都在 `-o` 目录里）：

```
out/
├── <名字>_精剪.mp4        # 无 --cut 时：单条成片（有字幕则已烧录）
├── <名字>_01.mp4 _02.mp4  # 有 --cut 时：按句边界切好的多条成片，每条独立烧字幕
├── <名字>_01.srt _02.srt  # 每条切片对应一份 SRT（时间轴已重排为从 0 开始，可直接上传）
├── <名字>.ass / .srt      # 整条视频的字幕源文件（可自行修改/上传）
├── koubo-report.md / .json # 处理报告：剪掉多少、字幕几屏、输出清单
└── .koubo_work/<名字>/    # 转写缓存（transcript.json），重跑免重复转写
```

`batch` 输出：`out/<每个文件的名字>/` 下同上结构，加聚合报告与 `.koubo_state.json`。

## 命令一览

| 命令 | 作用 |
|---|---|
| `probe in.mp4` | 打印时长/分辨率/帧率/音轨 等 JSON |
| `desilence in.mp4 -o out.mp4` | 只去气口 |
| `vertical in.mp4 -o out.mp4 --mode blur\|crop --ratio 9:16` | 只改画幅/竖屏 |
| `subtitle in.mp4 --out-dir out [--burn out.mp4]` | 只生成字幕（ASS+SRT），`--burn` 同时烧录 |
| `slice in.mp4 -o 目录 --cut 60` | 只按静音断点切片（不配字幕） |
| `run in.mp4 -o 目录 [选项]` | 单文件全流程 |
| `batch 目录 -o 目录 [选项] [--resume] [--pattern "*.mp4"]` | 整目录批量 |

`run` / `batch` 默认：**去气口 开、字幕 开、竖屏 关、切片 关、响度统一 开**。用 `--no-desilence`、`--no-subtitle`、`--vertical blur|crop`、`--cut 60` 调整。

## 参数手册

### 去气口（`desilence` / `run` / `batch`）
| 参数 | 默认 | 说明 |
|---|---|---|
| `--silence-db` | `-35` | 静音阈值。环境吵/底噪大 → 调到 `-30`；安静录音 → `-40` 更激进 |
| `--min-sil` | `0.30` | 短于此的停顿不处理（必须大于 `--keep-gap`，否则报错保护） |
| `--keep-gap` | `0.22` | 句中气口最多保留多少秒；想更紧凑用 `0.12~0.18`，想更自然用 `0.30` |
| `--head-keep` / `--tail-keep` | `0.10` / `0.25` | 片头/片尾保留秒数 |
| `--fade` | `0.02` | 每个切点音频淡入淡出秒数（防爆音咔哒声） |

原理：`silencedetect` 找静音 → 片头片尾裁到保留值 → 句中静音缩到 `--keep-gap`（两侧各留一半）→ 视频 `trim`+`concat` 与音频 `atrim`+`concat` 同步重排。

### 竖屏 / 比例
| 参数 | 默认 | 说明 |
|---|---|---|
| `--vertical` | 不开启 | `blur`=原画面完整保留+模糊背景铺满；`crop`=放大居中裁切填满 |
| `--ratio` | `9:16` | `9:16` `16:9` `1:1` `4:5` `3:4` `3:2` `2:3`，或 `1080x1920` |
| `--focus` | `0.5` | `crop` 模式水平焦点：0=取左边，1=取右边，0.5=居中 |
| `--fg-pos` | `0.44` | `blur` 模式前景竖向位置：0=靠顶，1=靠底 |

### 字幕
| 参数 | 默认 | 说明 |
|---|---|---|
| `--model` | `small` | `tiny`/`base`/`small`/`medium`/`large-v3`；越大越准越慢 |
| `--lang` | `zh` | 语言代码；中文还做了全角标点归一化 |
| `--theme` | `bold` | `bold` 白字黑边 / `yellow` 黄字黑边 / `box` 深色底条 |
| `--max-chars` / `--max-lines` | `14` / `2` | 每行最多字数、每屏最多行数；竖屏 1080 宽建议 12~15 字 |
| `--no-highlight` | 开 | 默认把数字、百分比、英文自动标成主题色；关掉用此项 |
| `--glossary` | 无 | 词表文件：每行一个名词（进提示词帮识别）；或 `错词=>正确词`（识别后强制替换） |
| `--font` | `Microsoft YaHei` | 字幕字体名 |
| `--device` / `--compute-type` | `cpu` / `int8` | 有 NVIDIA 显卡可 `--device cuda --compute-type float16` |

字幕 2.0 做了什么：以词级时间戳断句 → 句末标点 / 超过 1 秒停顿 / 72 字上限处断句 → 按「标点优先 + 字数均衡」拆行（每行 ≤ `--max-chars`，每屏 ≤ `--max-lines` 行）→ 0.8s 以内的句间空隙自动桥接上一条字幕防闪烁 → 按画幅算安全区（竖屏底部留约 17% 高度避开平台 UI）→ 数字/英文自动标主题色。

### 切片
| 参数 | 默认 | 说明 |
|---|---|---|
| `--cut` | 不开 | 目标单条秒数，如 `60` |
| `--slice-min` / `--slice-max` | 目标×0.4 / 目标×1.5(且≥目标+20) | 单条时长上下限；末条太短会并回上一条 |
| `--break-gap` | `0.9` | 句间停顿 ≥ 该值时优先在这里断开（内容天然分段处） |

切点永远落在**两句之间**（上一句语音结束 + 下一句开始前的停顿中点，最多顺延 0.6s），不会切在词中间。没有字幕时退化为按静音中点切。

### 编码
| 参数 | 默认 | 说明 |
|---|---|---|
| `--crf` | `20` | x264 质量，越小越清晰；18 高质量 / 23 小体积 |
| `--preset` | `fast` | `ultrafast`…`slow`，slow 更小更慢 |
| `--no-loudnorm` | 开 | 默认把成片响度统一到 -16 LUFS（各平台都较友好）；关掉用此项 |
| `--keep-work` | 关 | 保留中间文件（`.koubo_work` 下的 01_desilence/02_vertical.mp4）便于排查 |

## 典型场景配方

```bash
# A. 口播号日更：一条 5 分钟素材 → 竖屏带字幕单条
python scripts/koubo.py run 口播.mp4 -o out --vertical blur --glossary 品牌词表.txt

# B. 直播回放 1 小时 → 每条约 60s 的竖屏切片（先不转写可加 --no-subtitle 用静音断点粗切）
python scripts/koubo.py run 回放.mp4 -o out --vertical blur --cut 60 --theme box

# C. 素材原本就是竖屏：只去气口+字幕，不重构画幅
python scripts/koubo.py run 竖屏素材.mp4 -o out --theme yellow

# D. 只要字幕文件（自己拿去剪映/PR 对轨）
python scripts/koubo.py subtitle in.mp4 --out-dir out --theme bold

# E. 整季课程批量：中断后继续只处理未完成的
python scripts/koubo.py batch 课程录像/ -o out --vertical blur --cut 90 --resume --model small

# F. 想快、机器一般：跳过字幕 + 粗切
python scripts/koubo.py run in.mp4 -o out --no-subtitle --vertical blur --cut 60

# G. 改 1:1 方图发小红书/视频号
python scripts/koubo.py run in.mp4 -o out --vertical blur --ratio 1:1 --cut 45
```

词表文件示例（`--glossary`）：

```
# 每行一个专有名词，帮你识别正确
口播精剪台
Koubo Cut
# 或者直接纠正识别错误：错误写法=>正确写法
拖塌=>拖沓
化走=>划走
```

## 出错怎么办

| 现象 | 原因与处理 |
|---|---|
| 未找到 ffmpeg | 装 ffmpeg 并确保 PATH 可见；或设环境变量 `KOUBO_FFMPEG` / `KOUBO_FFPROBE` 指向绝对路径 |
| `无法读取视频（文件可能损坏或不是视频格式）` | 这条文件坏了或不是视频。batch 里只把这一条记为失败并继续处理后面的文件，不会中断整批 |
| `未安装 faster-whisper` | `python -m pip install faster-whisper`；或本条加 `--no-subtitle`（其他步骤不受影响） |
| 模型下载失败 / 502 | 代码会自动回落本地缓存重试；仍失败：换 `--model base`，或自己设 `HF_ENDPOINT=https://hf-mirror.com` |
| 剪完感觉还是拖 | 把 `--keep-gap` 降到 `0.12`，`--silence-db` 调到 `-30`，`--min-sil 0.25` |
| 剪完感觉太赶/吞字 | 把 `--keep-gap` 升到 `0.28~0.35`，`--silence-db -40` 让阈值更严格（只认更轻的才是静音） |
| 字幕有错字 | 用 `--glossary` 的 `错=>对` 行纠正；或换 `--model medium`（更准更慢） |
| 字幕太长/太小 | `--max-chars 12` 或 `13`；样式换 `--theme box` |
| 字幕位置挡住平台按钮 | 调 ASS 里的 `MarginV`（竖屏默认约 17% 高度）不在命令行暴露，改 `lib/subtitle.py::_style_numbers` 一处即可 |
| 想重跑某条但被 batch 跳过 | 去掉 `--resume`；或删掉 `out/.koubo_state.json` 对应项；改了参数不会自动失效 resume，需删状态或换输出目录 |
| 运行报 `--keep-gap 必须小于 --min-sil` | 这是保护：把 `--keep-gap` 调小，或 `--min-sil` 调大 |

## 边界（诚实说明）

- 纯本地处理，**不是**生成式 AI：不生成视频、不加特效贴纸/数字人/BGM 素材库。
- 竖屏 `crop` 是居中裁切（可用 `--focus` 调横向焦点），**不做人脸跟踪/主体重构**；人物偏一侧的素材请用 `--vertical blur` 保证人物完整。
- 去气口只处理**静音与停顿**，不删「嗯、啊、那个」等口头禅；也不做语气词识别。
- 字幕准确度取决于 whisper 模型与录音质量；`small` 在嘈杂/口音场景会有错字，靠词表和更大模型解决。
- 速度参考（8 核 CPU、无显卡，实测）：去气口/竖屏/切片/烧录合计约为素材时长的 0.5~0.8 倍（主要是重编码）；字幕转写约为剪后时长的 0.4~1 倍（`small` 模型）。批量时转写是大头。
- 切片按「句边界」规划，不做语义/话题聚类，也不自动挑高潮片段。
