---
name: video-tutorial-doc
description: 把视频做成图文并茂的教程文档并交付飞书：转录 → 按章节时间戳抽帧配图 → 生成 docx → 导入飞书云文档 → 发文件与链接。支持 B站（登录态取 1080p）、小红书、抖音、快手、微博、YouTube 等平台取原片。Use when 用户要把某个视频/讲座/长教程做成教程、图文教程、手把手教学文档、操作手册、产品使用说明，或要求“文字 + 原片截图 + 步骤”的交付（输入是 B站/小红书/抖音/YouTube 等链接或本地视频），或需要从视频画面取材截图配说明文字。
---

# 视频 → 图文教程文档

把一段视频变成别人能照着做的教程：文稿来自转录，图来自原画面，成品是一份带链接的飞书文档。

```
转录 → 定位章节 → 取原片 → 抽帧配图 → 写内容 → 生成 docx → 导入飞书 → 交付清理
```

脚本在 `scripts/`，全部可用绝对路径直接跑（`--help` 看参数）。拿不准的接口细节读 `references/feishu-docx.md`，抽帧与核验的经验读 `references/frames.md`。

## 1. 转录

用 `audio-transcribe` skill 拿带时间戳的字幕，不要自己写转录：

```bash
python3 /root/.pi/agent/skills/audio-transcribe/transcribe.py <链接|文件> \
  --engine bcut --clean llm --keep-media -o <工作目录>/tutorial.srt
```

`audio-transcribe` 本身支持 B站/小红书/抖音/快手/微博/YouTube 链接，受限平台的 Cookie 配置见它自己的 `references/platforms.md`。

**完成判据**：`.srt` 存在、末段不空、时长与视频一致（`ffprobe` 对得上）。

长视频（>20 分钟）转录加清理约 20–40 分钟，属正常。链接输入记得 `--keep-media`，音频本身是要交付的附件之一。

## 2. 定位章节

打开清洗后的字幕，把要配图的场景找出来，记下**秒数**——图从那里抽。

```bash
python3 scripts/frames.py timeline <工作目录>/tutorial.srt "注册" "模型" "白板" "部署"
```

输出每个关键词首次出现的时间点。关键词选视频里的**动作词**（点哪里、看什么界面），不要选虚词。

**完成判据**：每个打算写进文档的场景都有一行「时间点 + 关键词」，凑齐后再动手抽帧。

## 3. 取原片

```bash
python3 scripts/download_video.py <链接> <工作目录> [--max-height 1080] [--page 1] [--no-login]
```

| 平台 | 通道 | 清晰度 |
|---|---|---|
| B站（含 b23.tv 短链、分P） | bilibili-api，自动复用 bilibili-article 登录态 | 登录 1080p，匿名通常 480p |
| 小红书 / 抖音 / 快手 / 微博 | yt-dlp，需 Cookie 环境变量 | 看平台 |
| YouTube / 其它 | yt-dlp，通常免登录 | 最高 `--max-height` |

Cookie 环境变量：`XHS_COOKIE` / `DOUYIN_COOKIE` / `KUAISHOU_COOKIE` / `WEIBO_COOKIE`，
值取浏览器 F12 → Network → 请求头里 Cookie 的整段（形如 `k=v; k2=v2`），只走环境变量、不落盘。
没设 Cookie 时脚本会明说，受限平台可能只拿到预览流或直接失败——**如实报告，别拿预览帧凑数**。

**完成判据**：`video.mp4` 存在，`ffprobe` 时长与第 1 步一致。

## 4. 抽帧配图

```bash
python3 scripts/frames.py grab <工作目录>/video.mp4 <工作目录>/shots "01_注册=55" "02_模型=167" ...
python3 scripts/frames.py sheet <工作目录>/shots 4     # 生成 2x2 核验拼图
```

`grab` 按横/竖屏自动套裁剪预设（横屏裁底部 13% 字幕条；竖屏裁掉顶部标题与底部字幕区，缩到宽 ≤720），`--crop` 可整体覆盖。`sheet` 生成带标签的拼图，供 `read` 目视核验。

**完成判据**：每张图都看过且符合「这张图确实展示了该步骤的界面」；不符合的换秒数重抽。
竖屏预设只是起点——字幕位置各家 App 差异很大，逐张核验后用 `--crop` 调。配图宁少勿错：一张错图比没有图更糟。

## 5. 写内容

按 `scripts/todocx.py` 的 spec 写一份 JSON：`h1/h2/h3` 小标题、`p` 段落、`b` 无序、`n` 有序步骤、`quote` 引言、`meta` 灰色小字、`img` 配图（`{"kind":"img","img":"<png>","cap":"图注"}`）。

三条内容规矩：

- **写教程，不抄字幕**：每节是「做什么 → 怎么做（有序步骤）→ 为什么」，用自己的话；转录只当事实来源。
- **一节一个动作**：一节超过 5 个步骤就拆节，读者是照着屏幕点的人。
- **图注写“这张图证明了什么”**，不写“如图所示”。

**完成判据**：每个 `img` 都有图注，且图注与该节步骤讲的界面是同一件事。

## 6. 生成 docx 并导入飞书

```bash
python3 scripts/todocx.py spec.json <工作目录>/tutorial.docx
python3 scripts/feishu_doc.py import <工作目录>/tutorial.docx --title "…（图文版）"
```

`todocx.py` 自动重排有序列表（python-docx 的 List Number 全文档连续编号，不处理的话第二节步骤会从 3 开始数）；图片只认 PNG，JPEG 缺 PNG 时会自动转一份。`feishu_doc.py import` 上传 → 建导入任务 → 轮询到拿链接 → 授权给收件人 → 回读块数并**核验图片块数**，最后打印 `DOC_URL`。

**为什么绕 docx**：飞书 docx 的图片块（`block_type:27`）用 OpenAPI 建不出来（`1770001`），导入通道才带图。细节与其它坑见 `references/feishu-docx.md`。

**完成判据**：脚本打印的 `blocks / images` 与 spec 数量一致，`DOC_URL` 可打开且图片可见。

## 7. 交付与清理

```bash
python3 scripts/feishu_doc.py send <文件路径> --text "总结正文…"
```

按 `audio-transcribe` 的「交付规则」发四件套：**原始音视频、字幕、清洗后全文、教程 docx**，再加一条总结消息（含文档链接）。每条都要 `code==0` 且有 `message_id`；失败就保留文件并如实报告。

全部成功后删本次产物：媒体原片、音频、帧图、docx、临时脚本，删前 `ls -la` 打印清单，删后报释放空间。用户给的原始输入文件不删。

## 常见坑

| 现象 | 原因 | 处理 |
|---|---|---|
| 图片块 `1770001` | docx OpenAPI 不支持建图片块 | 走 docx 导入（第 6 步） |
| `UnrecognizedImageError` | python-docx 读不了 ffmpeg 输出的 JPEG | 用 PNG（`grab` 自动留了 `.png`） |
| 有序步骤第二节从 3 开始数 | List Number 全文档连续编号 | `todocx.py` 已自动重排，别绕开它手拼 docx |
| 表格建不出来 | docx 表格 `row_size` 上限 9 | 拆成两张表或改文字 |
| 截图糊 | 匿名下载只有 480p | 走登录态取 1080p |
| 竖屏图太高/字幕裁不掉 | 竖屏预设覆盖不了所有 App 版式 | 逐张核验，`--crop` 手动调 |
| 抽到的帧是转场/人脸 | 关键词时间点落在过渡段 | 前后 ±3 秒重抽 |
| 下载报 `503` | B站 CDN 节点临时不可用 | 脚本会换 `backupUrl` 节点自动重试，不用手改代码 |
| 小红书/抖音拿不到流 | 未设 Cookie 或平台风控 | 设对应 Cookie 环境变量；仍失败就如实报告，别拿预览帧凑数 |
