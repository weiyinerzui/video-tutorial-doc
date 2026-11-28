#!/usr/bin/env python3
"""spec.json → 带配图的 docx（供 feishu_doc.py import 导入飞书云文档）。

自带有序列表重排：python-docx 的 List Number 样式全文档共用一个编号序列，
多个小节的步骤会连着数（1,2 → 3,4,5）。build 后自动调用 restart_numbering()
后处理 docx，为每段连续的有序列表分配独立编号（每段都从 1 开始）。

spec 是一段 JSON 数组，每项一个块：
  {"kind":"h1"|"h2"|"h3",      "text":"标题"}
  {"kind":"p",                 "text":"段落"}
  {"kind":"b",                 "text":"无序要点"}        # List Bullet
  {"kind":"n",                 "text":"有序步骤"}        # List Number
  {"kind":"quote",             "text":"引言"}
  {"kind":"meta",              "text":"灰色小字"}
  {"kind":"img", "img":"/abs/x.png", "cap":"图注"}

用法：
  python3 todocx.py spec.json out.docx [--title 只影响文件名] [--img-width 6.2]

图片请用 PNG：python-docx 读 ffmpeg 输出的 JPEG 会抛 UnrecognizedImageError。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

KINDS = {"h1", "h2", "h3", "p", "b", "n", "quote", "meta", "img", "divider"}


def load_spec(path: str) -> list[dict]:
    raw = json.load(open(path, encoding="utf-8"))
    if isinstance(raw, dict) and "blocks" in raw:
        raw = raw["blocks"]
    if not isinstance(raw, list):
        raise SystemExit("spec 必须是数组，或 {\"blocks\": [...]}")
    bad = [b for b in raw if b.get("kind") not in KINDS]
    if bad:
        raise SystemExit(f"未知 kind：{bad[:3]}")
    return raw


def to_png(path: str) -> str:
    """确保图片是可读的 PNG；JPEG 一律转一份 .png 再插入。"""
    if path.lower().endswith(".png") and os.path.exists(path):
        return path
    from PIL import Image
    out = os.path.splitext(path)[0] + ".png"
    if not os.path.exists(out):
        Image.open(path).convert("RGB").save(out, optimize=True)
    return out


def build(blocks: list[dict], out: str, img_width: float) -> dict:
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(4)

    stats = {"images": 0, "blocks": 0}
    missing_imgs = []
    for b in blocks:
        kind, text = b["kind"], b.get("text", "")
        if kind == "h1":
            doc.add_heading(text, level=1)
        elif kind == "h2":
            doc.add_heading(text, level=2)
        elif kind == "h3":
            doc.add_heading(text, level=3)
        elif kind == "p":
            doc.add_paragraph(text)
        elif kind == "b":
            doc.add_paragraph(text, style="List Bullet")
        elif kind == "n":
            doc.add_paragraph(text, style="List Number")
        elif kind == "quote":
            p = doc.add_paragraph(text)
            p.paragraph_format.left_indent = Inches(0.3)
            for r in p.runs:
                r.italic = True
                r.font.color.rgb = RGBColor(0x44, 0x44, 0x44)
        elif kind == "meta":
            p = doc.add_paragraph(text)
            for r in p.runs:
                r.font.size = Pt(9)
                r.font.color.rgb = RGBColor(0x88, 0x88, 0x88)
        elif kind == "divider":
            doc.add_paragraph("—" * 30)
        elif kind == "img":
            src = b.get("img")
            if not src or not os.path.exists(src):
                missing_imgs.append(str(src))
                continue
            doc.add_picture(to_png(src), width=Inches(img_width))
            doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
            stats["images"] += 1
            cap = b.get("cap")
            if cap:
                p = doc.add_paragraph("▲ " + cap)
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                for r in p.runs:
                    r.font.size = Pt(9)
                    r.font.color.rgb = RGBColor(0x77, 0x77, 0x77)
        stats["blocks"] += 1

    doc.save(out)
    if missing_imgs:
        print(f"[warn] {len(missing_imgs)} 张图片缺失：{missing_imgs[:3]}", file=sys.stderr)
    restarts = restart_numbering(out)
    if restarts:
        print(f"有序列表重排：{restarts} 段各自从 1 开始")
    return stats


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def restart_numbering(path: str) -> int:
    """让每段连续的 List Number 各自从 1 开始编号。

    做法：给第 k 段列表新建 <w:num numId=100+k>（复用原 abstractNum，
    ilvl 0 加 startOverride=1），并在段内每个 <w:p> 的 pPr 里写入
    段落级 numPr 覆盖样式级编号。返回重排的段数。
    """
    import zipfile
    from lxml import etree

    q = lambda tag: f"{{{W_NS}}}{tag}"
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        blobs = {n: z.read(n) for n in names}

    # 1) 样式里 ListNumber 用的 numId → numbering.xml 里对应的 abstractNumId
    sty = etree.fromstring(blobs["word/styles.xml"])
    num_id = None
    for style in sty.iter(q("style")):
        if style.get(q("styleId")) == "ListNumber":
            n = style.find(f".//{q('numId')}")
            num_id = n.get(q("val")) if n is not None else None
            break
    if num_id is None:
        return 0
    numbering = etree.fromstring(blobs["word/numbering.xml"])
    abstract_id = None
    for num in numbering.iter(q("num")):
        if num.get(q("numId")) == num_id:
            a = num.find(q("abstractNumId"))
            abstract_id = a.get(q("val")) if a is not None else None
            break
    if abstract_id is None:
        return 0

    # 2) 找出 document body 里连续的 List Number 段
    doc = etree.fromstring(blobs["word/document.xml"])
    body = doc.find(q("body"))
    runs, current = [], []
    for child in body:
        if child.tag != q("p"):
            continue
        ppr = child.find(q("pPr"))
        pstyle = ppr.find(q("pStyle")) if ppr is not None else None
        if pstyle is not None and pstyle.get(q("val")) == "ListNumber":
            current.append(child)
        else:
            if current:
                runs.append(current)
            current = []
    if current:
        runs.append(current)
    if not runs:
        return 0

    # 3) 每段一个新 numId + 段落级 numPr
    for k, run in enumerate(runs, 1):
        new_id = str(100 + k)
        num_el = etree.SubElement(numbering, q("num"))
        num_el.set(q("numId"), new_id)
        etree.SubElement(num_el, q("abstractNumId")).set(q("val"), abstract_id)
        override = etree.SubElement(num_el, q("lvlOverride"))
        override.set(q("ilvl"), "0")
        etree.SubElement(override, q("startOverride")).set(q("val"), "1")
        for p in run:
            ppr = p.find(q("pPr"))
            if ppr is None:
                ppr = etree.Element(q("pPr"))
                p.insert(0, ppr)
            for old in ppr.findall(q("numPr")):
                ppr.remove(old)
            numpr = etree.Element(q("numPr"))
            etree.SubElement(numpr, q("ilvl")).set(q("val"), "0")
            etree.SubElement(numpr, q("numId")).set(q("val"), new_id)
            pstyle = ppr.find(q("pStyle"))
            if pstyle is not None:
                pstyle.addnext(numpr)
            else:
                ppr.insert(0, numpr)

    # 4) 回写 zip
    blobs["word/numbering.xml"] = etree.tostring(
        numbering, xml_declaration=True, encoding="UTF-8", standalone=True)
    blobs["word/document.xml"] = etree.tostring(
        doc, xml_declaration=True, encoding="UTF-8", standalone=True)
    tmp = path + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for n in names:
            z.writestr(n, blobs[n])
    os.replace(tmp, path)
    return len(runs)


def main() -> int:
    ap = argparse.ArgumentParser(description="spec.json → 图文 docx")
    ap.add_argument("spec")
    ap.add_argument("out")
    ap.add_argument("--img-width", type=float, default=6.2, help="图片宽度（英寸），默认 6.2")
    args = ap.parse_args()

    blocks = load_spec(args.spec)
    if not blocks:
        print("spec 为空", file=sys.stderr)
        return 1
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    stats = build(blocks, args.out, args.img_width)
    size = os.path.getsize(args.out) / 1048576
    print(f"OK {args.out}  {stats['blocks']} 块 / {stats['images']} 图 / {size:.2f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
