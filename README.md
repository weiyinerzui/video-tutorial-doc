# video-tutorial-doc

把一段视频变成图文并茂、可照着做的教程文档，并交付到飞书。

```
转录 → 定位章节 → 取原片 → 抽帧配图 → 写内容 → 生成 docx → 导入飞书 → 交付清理
```

以 [pi](https://github.com/anthropics/pi) / Claude Code 等 Agent Skills 形式使用，也可直接当脚本跑。

## 它解决什么问题

视频教程看完就忘、没法照着做。这个 skill 把视频拆成三份可复用的资产：

- **文稿**：交给 [audio-transcribe](https://github.com/weiyinerzui/audio-transcribe) 转录成带时间戳的字幕
- **配图**：按章节关键词的时间点从原片抽帧，自动裁掉字幕条
- **成品**：带配图与有序步骤的 docx，导入飞书云文档成为可分享的在线教程

## 平台支持

| 平台 | 通道 | 清晰度 |
|---|---|---|
| B站（含 b23.tv 短链、分P） | bilibili-api，自动复用本机登录态 | 登录 1080p，匿名 480p |
| 小红书 / 抖音 / 快手 / 微博 | yt-dlp + Cookie 环境变量 | 看平台 |
| YouTube / 其它 | yt-dlp | 最高 `--max-height` |

## 快速开始

依赖：Python 3.10+、ffmpeg/ffprobe、`python-docx`、`pillow`、`requests`；B站取流另需 `bilibili-api-python`。

```bash
# 1. 转录（audio-transcribe skill）
python3 <audio-transcribe>/transcribe.py "https://www.bilibili.com/video/BVxxxx/" \
  --engine bcut --clean llm --keep-media -o work/tutorial.srt

# 2. 按关键词找章节时间点
python3 scripts/frames.py timeline work/tutorial.srt "注册" "模型" "部署"

# 3. 取原片（B站自动用本机登录态）
python3 scripts/download_video.py "https://www.bilibili.com/video/BVxxxx/" work

# 4. 抽帧（横/竖屏自动裁字幕）+ 拼图核验
python3 scripts/frames.py grab work/video.mp4 work/shots "01_注册=55" "02_模型=167"
python3 scripts/frames.py sheet work/shots 4

# 5. 写 spec.json（见下）→ 生成 docx
python3 scripts/todocx.py spec.json work/tutorial.docx

# 6. 导入飞书云文档（回读校验图片数）→ 发文件与总结
python3 scripts/feishu_doc.py import work/tutorial.docx --title "教程（图文版）"
python3 scripts/feishu_doc.py send work/tutorial.docx --text "总结…"
```

`spec.json` 块类型：`h1/h2/h3` 标题、`p` 段落、`b` 无序、`n` 有序步骤、`quote` 引言、`meta` 灰色小字、`img` 配图：

```json
[
  {"kind": "h2", "text": "1. 注册账号"},
  {"kind": "n", "text": "打开首页，用 Google 账号登录。"},
  {"kind": "img", "img": "work/shots/01_注册.png", "cap": "订阅页：Free / Pro / Max 三档"}
]
```

## 文档结构

- `SKILL.md` — 7 步主流程，每步带完成判据（Agent 入口）
- `scripts/frames.py` — 章节定位 / 抽帧 / 核验拼图
- `scripts/download_video.py` — 多平台取原片（B站登录态、短链、分P、CDN 故障转移）
- `scripts/todocx.py` — spec → docx（有序列表自动重排、JPEG 自动转 PNG）
- `scripts/feishu_doc.py` — docx 导入飞书云文档、文件与文字发送
- `references/feishu-docx.md` — 飞书 docx OpenAPI 的坑（图片块、表格行数上限等）
- `references/frames.md` — 抽帧与配图核验经验（横/竖屏、字幕位置、密度）

## 踩过的坑（已内置规避）

- 飞书 docx 的图片块（`block_type:27`）无法通过 OpenAPI 创建（`1770001`）——必须走本地 docx → `import_tasks` 导入通道
- python-docx 读不了 ffmpeg 输出的 JPEG（`UnrecognizedImageError`）——统一转 PNG
- python-docx 的 `List Number` 全文档连续编号，第二节步骤会从 3 开始数——生成后自动重排
- docx 表格 `row_size` 上限 9 行
- B站 CDN 偶发 503——自动换 `backupUrl` 节点重试
- 竖屏视频（9:16）的字幕/字卡位置与横屏完全不同——分开设裁剪预设并强制逐张核验

## License

MIT
