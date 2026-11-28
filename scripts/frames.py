#!/usr/bin/env python3
"""按关键词在 SRT 里找时间点，抽帧、裁字幕条、拼核验图。

子命令：
  timeline <srt> <关键词...>            每个关键词首次出现的时间点
  grab <video> <outdir> "名称=秒" ...    抽帧（默认裁掉底部 13% 字幕条）
  sheet <outdir> [每组张数]              生成带秒数标签的核验拼图

例：
  python3 frames.py timeline t.srt 注册 模型 白板
  python3 frames.py grab video.mp4 shots "01_注册=55" "02_模型=167"
  python3 frames.py sheet shots 4
"""
from __future__ import annotations

import argparse
import glob
import os
import re
import subprocess
import sys

WIDTH_DEFAULT = 1440
CROP_BOTTOM_DEFAULT = 0.13

# 字幕/文案常见位置：底部（横屏）或中下部（竖屏带大字标题）
# 表达式为 ffmpeg crop 的 out_w:out_h:x:y（用 ih 表达式）
CROP_PRESETS = {
    "landscape": "iw:ih*0.87:0:0",        # 裁掉底部 13%
    "portrait": "iw:ih*0.70:0:ih*0.18",   # 上去 18%，下去 12%（避开标题与字幕）
}


def parse_srt(path: str):
    raw = open(path, encoding="utf-8", errors="replace").read().strip()
    out = []
    for block in re.split(r"\n\s*\n", raw):
        lines = block.split("\n")
        if len(lines) < 3:
            continue
        m = re.search(r"(\d+):(\d+):(\d+)[,.](\d+)", lines[1])
        if not m:
            continue
        h, mi, s, ms = (int(x) for x in m.groups())
        t = h * 3600 + mi * 60 + s + ms / 1000
        text = " ".join(lines[2:]).strip()
        if text:
            out.append((t, text))
    return out


def fmt(t: float) -> str:
    return f"{int(t) // 60:02d}:{int(t) % 60:02d}"


def cmd_timeline(args) -> int:
    segs = parse_srt(args.srt)
    if not segs:
        print("SRT 解析为空，检查文件格式", file=sys.stderr)
        return 1
    print(f"# {len(segs)} 段，总时长 {fmt(segs[-1][0])}")
    missing = []
    for kw in args.keywords:
        hit = next(((t, s) for t, s in segs if kw.lower() in s.lower()), None)
        if hit:
            print(f"{fmt(hit[0])}\t{int(hit[0])}\t{kw}\t{hit[1][:40]}")
        else:
            missing.append(kw)
    if missing:
        print("未命中：" + "、".join(missing), file=sys.stderr)
    return 0 if len(missing) < len(args.keywords) else 1


def cmd_grab(args) -> int:
    if not os.path.exists(args.video):
        print(f"视频不存在：{args.video}", file=sys.stderr)
        return 1
    os.makedirs(args.outdir, exist_ok=True)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height", "-of", "csv=p=0", args.video],
        capture_output=True, text=True, check=True).stdout.strip()
    w, h = (int(x) for x in probe.split(",")[:2])
    portrait = h > w
    if args.crop:
        vf_crop = args.crop
    elif portrait:
        vf_crop = CROP_PRESETS["portrait"]
    else:
        vf_crop = CROP_PRESETS["landscape"]
    # 宽度上限：横屏 1440，竖屏 720（保证插入 A4 不超宽）
    max_w = 720 if portrait else args.width
    vf = f"crop={vf_crop},scale={max_w}:-2"
    print(f"[帧] crop={vf_crop} → 宽≤{max_w}"
          + ("（竖屏预设只是起点，字幕位置逐张核验后手动调 --crop）" if portrait and not args.crop else ""),
          file=sys.stderr)
    for item in args.pairs:
        if "=" not in item:
            print(f"跳过无法解析的项：{item}", file=sys.stderr)
            continue
        name, sec = item.rsplit("=", 1)
        out = os.path.join(args.outdir, f"{name}.jpg")
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-ss", sec, "-i", args.video,
             "-frames:v", "1", "-vf", vf, "-q:v", str(args.quality), out], check=True)
        print(f"{name}\t{sec}s\t{os.path.getsize(out) // 1024} KB")
    # 同时产出 PNG：python-docx 读不了 ffmpeg 的 JPEG
    for jpg in sorted(glob.glob(os.path.join(args.outdir, "*.jpg"))):
        png = jpg[:-4] + ".png"
        if not os.path.exists(png):
            from PIL import Image
            Image.open(jpg).convert("RGB").save(png, optimize=True)
    print(f"完成：{len(args.pairs)} 张（.jpg 供核验，.png 供 docx）")
    return 0


def cmd_sheet(args) -> int:
    from PIL import Image, ImageDraw
    files = sorted(glob.glob(os.path.join(args.dir, "*.jpg")))
    if not files:
        print("目录里没有 .jpg", file=sys.stderr)
        return 1
    per = max(1, args.per)
    cols = 2 if per <= 4 else 3
    rows = (per + cols - 1) // cols
    for gi in range(0, len(files), per):
        group = files[gi:gi + per]
        cell_w, cell_h = 960, 540
        sheet = Image.new("RGB", (cell_w * cols, cell_h * rows), "white")
        draw = ImageDraw.Draw(sheet)
        for i, path in enumerate(group):
            im = Image.open(path).convert("RGB").resize((cell_w, cell_h))
            x, y = (i % cols) * cell_w, (i // cols) * cell_h
            sheet.paste(im, (x, y))
            draw.rectangle([x + 2, y + 2, x + 210, y + 28], fill="black")
            draw.text((x + 8, y + 9), f"#{i + 1} {os.path.basename(path)[:-4]}", fill="yellow")
        out = os.path.join(args.dir, f"sheet_{gi // per}.jpg")
        sheet.save(out, quality=90)
        print(out)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="视频抽帧与配图核验")
    sub = ap.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("timeline", help="按关键词找时间点")
    t.add_argument("srt")
    t.add_argument("keywords", nargs="+")
    t.set_defaults(func=cmd_timeline)

    g = sub.add_parser("grab", help="抽帧")
    g.add_argument("video")
    g.add_argument("outdir")
    g.add_argument("pairs", nargs="+", help='名称=秒数，如 "01_开屏=12"')
    g.add_argument("--crop", default=None,
                   help="自定义 ffmpeg crop 表达式（如 'ih:ih*0.85:0:0'）；默认按横/竖屏自动预设")
    g.add_argument("--width", type=int, default=WIDTH_DEFAULT, help="横屏宽度上限，默认 1440")
    g.add_argument("--quality", type=int, default=4, help="ffmpeg -q:v，默认 4")
    g.set_defaults(func=cmd_grab)

    s = sub.add_parser("sheet", help="生成核验拼图")
    s.add_argument("dir")
    s.add_argument("per", nargs="?", type=int, default=4)
    s.set_defaults(func=cmd_sheet)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
