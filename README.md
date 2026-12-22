# 口播精剪台 · Koubo Cut

一条命令把长口播 / 直播回放 / 课程录像变成可直接发平台的竖屏短视频。
全本地运行，ffmpeg + faster-whisper，**不需要 API Key、不上传素材、免费**。

## 功能
- 去气口：自动检静音、压缩句间停顿到 0.22s、切头尾空白、音画同步重排
- 字幕 2.0：本地 faster-whisper 转写（免 API Key），行业词表纠错、自动断句、三套样式、数字/英文高亮
- 横转竖：9:16 模糊铺底（保留全画面）或裁切填满，支持 1:1、4:5、3:4 等比例
- 句级切片：在句子停顿处下刀，按目标时长分条，每条独立烧字幕
- 批量：整目录处理、失败不中断、断点续跑、输出 JSON/Markdown 报告

## 依赖
- Python ≥ 3.9
- ffmpeg / ffprobe（在 PATH 里，带 libx264 与 libass）
- faster-whisper（仅字幕需要）：`python -m pip install faster-whisper`

## 安装

**方式一：SkillHub（WorkBuddy / 支持 SKILL.md 的 Agent）**
把下面这句发给你的 AI：
> 请根据 https://skillhub.cn/install/skillhub.md，安装 @user_d65eb753/koubo-cut

**方式二：本仓库**
> 请把这个仓库安装为本地 skill：https://github.com/080115l/koubo-cut-skill

或手动：下载仓库，把整个文件夹放到 `~/.workbuddy/skills/koubo-cut/`。

## 快速上手
```bash
python scripts/koubo.py probe 视频.mp4
python scripts/koubo.py run 视频.mp4 -o out --vertical blur
python scripts/koubo.py run 视频.mp4 -o out --vertical blur --cut 60 --glossary 词表.txt
python scripts/koubo.py batch 素材目录 -o out --vertical blur --cut 60 --resume
```

首次用 `small` 模型会下载约 460MB 到 `~/.cache/huggingface`（已配 hf-mirror.com 镜像），之后离线可用。

## License
MIT
