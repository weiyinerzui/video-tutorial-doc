#!/usr/bin/env python3
"""取原片，优先最高清。

平台路由：
  B站（bilibili.com / b23.tv）      bilibili-api，有登录态取 1080p，匿名通常 480p
  小红书 / 抖音 / 快手 / 微博 / YT   yt-dlp；受限平台需 Cookie 环境变量（见 --help）

用法：
  python3 download_video.py <链接> <输出目录> [--max-height 1080] [--page 1]
                                        [--cookies XHS_COOKIE] [--no-login]

B站登录态复用 bilibili-article 的 profile.json（~/.config/bilibili-article/profile.json）；
需要重新扫码登录时用该 skill 的 `bili-article login`。
Cookie 环境变量只经内存转成临时 Netscape 文件传给 yt-dlp，不落盘、不打印。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
REFERER = "https://www.bilibili.com"
PROFILE = os.path.expanduser("~/.config/bilibili-article/profile.json")

# host → (平台名, 建议 Cookie 环境变量；None = 通常免登录)
PLATFORMS = {
    "bilibili.com": ("bilibili", None),
    "b23.tv": ("bilibili", None),
    "xiaohongshu.com": ("xiaohongshu", "XHS_COOKIE"),
    "xhslink.com": ("xiaohongshu", "XHS_COOKIE"),
    "douyin.com": ("douyin", "DOUYIN_COOKIE"),
    "iesdouyin.com": ("douyin", "DOUYIN_COOKIE"),
    "kuaishou.com": ("kuaishou", "KUAISHOU_COOKIE"),
    "chenzhongtech.com": ("kuaishou", "KUAISHOU_COOKIE"),
    "weibo.com": ("weibo", "WEIBO_COOKIE"),
    "weibo.cn": ("weibo", "WEIBO_COOKIE"),
    "youtube.com": ("youtube", None),
    "youtu.be": ("youtube", None),
}


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def detect_platform(url: str) -> tuple[str, str | None]:
    low = url.lower()
    for host, (name, env) in PLATFORMS.items():
        if host in low:
            return name, env
    return "generic", None


def resolve_short(url: str) -> str:
    """跟随短链（b23.tv / xhslink / v.douyin.com 等）拿真实 URL。"""
    import requests
    try:
        r = requests.get(url, headers={"User-Agent": MOBILE_UA},
                         allow_redirects=True, timeout=20)
        return r.url or url
    except Exception as e:  # noqa: BLE001
        log(f"[warn] 短链解析失败（{type(e).__name__}），按原样处理")
        return url


def extract_bvid(text: str) -> str | None:
    m = re.search(r"(BV[0-9A-Za-z]{10})", text)
    return m.group(1) if m else None


def load_credential():
    """返回 (Credential|None, 说明)。"""
    try:
        from bilibili_api import Credential
    except ImportError:
        log("[warn] 未安装 bilibili-api-python，只能匿名取流")
        return None, "no-dep"
    if not os.path.exists(PROFILE):
        log("[warn] 无 B站登录态，按匿名最高清下载（通常 480p）")
        return None, "no-profile"
    try:
        ck = {c["name"]: c["value"]
              for c in json.load(open(PROFILE, encoding="utf-8"))["cookies"]}
        cred = Credential(sessdata=ck["SESSDATA"], bili_jct=ck["bili_jct"],
                          dedeuserid=ck["DedeUserID"], ac_time_value=ck.get("ac_time_value"))
    except Exception as e:  # noqa: BLE001
        log(f"[warn] 登录态读取失败（{type(e).__name__}），按匿名下载")
        return None, "bad-profile"
    log("[登录态] 复用 bilibili-article 的 Cookie")
    return cred, "logged-in"


def stream_urls(stream: dict) -> list[str]:
    """主地址 + backupUrl 备份节点。"""
    urls = [stream.get("baseUrl")]
    urls += list(stream.get("backupUrl") or [])
    return [u for u in urls if u]


def fetch_streams(bvid: str, cred, page: int, max_height: int):
    from bilibili_api import video as bili_video

    async def inner():
        v = bili_video.Video(bvid=bvid, credential=cred)
        info = await v.get_info()
        pages = info.get("pages") or []
        if pages and page > len(pages):
            raise RuntimeError(f"该视频只有 {len(pages)} 个分P，--page 超界")
        data = await v.get_download_url(page - 1)
        dash = data.get("dash") or {}
        vids = dash.get("video") or []
        auds = dash.get("audio") or []
        if not vids:
            durl = data.get("durl") or []
            if durl:
                return None, None, [durl[0]["url"]], []
            raise RuntimeError("未取到可用的视频流")
        cand = [x for x in vids if (x.get("height") or 0) <= max_height] or vids
        best = max(cand, key=lambda x: ((x.get("height") or 0), x.get("bandwidth") or 0))
        aud = max(auds, key=lambda x: x.get("bandwidth") or 0) if auds else None
        return best, aud, stream_urls(best), stream_urls(aud) if aud else []

    return asyncio.run(inner())


def dl(urls, path: str) -> None:
    """按候选 URL 依次尝试；B站 CDN 会偶发 503，用 backupUrl 换节点。"""
    import requests
    if isinstance(urls, str):
        urls = [urls]
    last = None
    for i, url in enumerate(urls, 1):
        for attempt in range(2):
            try:
                with requests.get(url, headers={"User-Agent": UA, "Referer": REFERER},
                                  stream=True, timeout=600) as r:
                    r.raise_for_status()
                    with open(path, "wb") as f:
                        for chunk in r.iter_content(1024 * 1024):
                            if chunk:
                                f.write(chunk)
                log(f"  {os.path.basename(path)} {os.path.getsize(path) / 1048576:.1f} MB")
                return
            except Exception as e:  # noqa: BLE001
                last = e
                log(f"  [warn] 候选 {i} 第 {attempt + 1} 次失败：{type(e).__name__}: {str(e)[:80]}")
    raise RuntimeError(f"所有候选地址均失败：{type(last).__name__}: {last}")


def download_bilibili(url: str, outdir: str, page: int, max_height: int,
                      use_login: bool) -> str:
    if "b23.tv" in url:
        url = resolve_short(url)
    bvid = extract_bvid(url)
    if not bvid:
        raise RuntimeError(f"无法识别 BV 号：{url}")
    cred, mode = load_credential() if use_login else (None, "anonymous")
    best, aud, vurls, aurls = fetch_streams(bvid, cred, page, max_height)
    if best is None:  # durl 单文件
        out = os.path.join(outdir, "video.mp4")
        log(f"[下载] 单文件流 → {out}")
        dl(vurls, out)
        return out
    log(f"[下载] {best.get('width')}x{best.get('height')} "
        f"({best.get('id')}，{mode}) → 合并 mp4")
    vp, ap = os.path.join(outdir, ".v.m4s"), os.path.join(outdir, ".a.m4s")
    dl(vurls, vp)
    if aurls:
        dl(aurls, ap)
    out = os.path.join(outdir, "video.mp4")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", vp]
    if aurls:
        cmd += ["-i", ap]
    cmd += ["-c", "copy", out]
    subprocess.run(cmd, check=True)
    for p in (vp, ap):
        if os.path.exists(p):
            os.remove(p)
    log(f"[完成] {out} {os.path.getsize(out) / 1048576:.1f} MB")
    return out


def cookies_to_netscape(cookie_str: str, domain: str) -> str:
    """'k=v; k2=v2' → Netscape cookie 文件内容。"""
    lines = ["# Netscape HTTP Cookie File"]
    domain = domain if domain.startswith(".") else "." + domain
    for pair in cookie_str.split(";"):
        if "=" in pair:
            k, v = pair.strip().split("=", 1)
            lines.append(f"{domain}\tTRUE\t/\tTRUE\t2145916800\t{k}\t{v}")
    return "\n".join(lines) + "\n"


PLATFORM_DOMAIN = {
    "xiaohongshu": "xiaohongshu.com",
    "douyin": "douyin.com",
    "kuaishou": "kuaishou.com",
    "weibo": "weibo.com",
}


def download_ytdlp(url: str, outdir: str, max_height: int,
                   cookie_env: str | None) -> str:
    if shutil.which("yt-dlp") is None:
        raise RuntimeError("该平台需要 yt-dlp（pip install yt-dlp）")
    out = os.path.join(outdir, "video.mp4")
    cmd = ["yt-dlp", "-f", f"bv*[height<={max_height}]+ba/b[height<={max_height}]",
           "--merge-output-format", "mp4", "-o", out, url]
    platform, _ = detect_platform(url)
    cookie_val = os.environ.get(cookie_env, "").strip() if cookie_env else ""
    tmp = None
    if cookie_env and cookie_val:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
        tmp.write(cookies_to_netscape(cookie_val, PLATFORM_DOMAIN.get(platform, ".com")))
        tmp.close()
        cmd += ["--cookies", tmp.name]
        log(f"[Cookie] 使用环境变量 {cookie_env}（{platform}）")
    elif cookie_env:
        log(f"[warn] {platform} 通常需要登录 Cookie；未设置 {cookie_env}，"
            "可能只拿到预览或直接失败")
    try:
        subprocess.run(cmd, check=True)
    finally:
        if tmp:
            os.unlink(tmp.name)
    log(f"[完成] {out}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        description="取原片（B站优先登录态最高清；其它平台走 yt-dlp）",
        epilog="Cookie 环境变量：XHS_COOKIE / DOUYIN_COOKIE / KUAISHOU_COOKIE / WEIBO_COOKIE，"
               "取值形如 'k=v; k2=v2'（浏览器 F12 → Network → 请求头里的 Cookie 整段复制）。")
    ap.add_argument("url")
    ap.add_argument("outdir")
    ap.add_argument("--max-height", type=int, default=1080)
    ap.add_argument("--page", type=int, default=1, help="B站分P页码，从 1 开始")
    ap.add_argument("--no-login", action="store_true", help="B站不用登录态（匿名下载）")
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    platform, cookie_env = detect_platform(args.url)
    log(f"[平台] {platform}")
    try:
        if platform == "bilibili":
            path = download_bilibili(args.url, args.outdir, args.page,
                                     args.max_height, not args.no_login)
        else:
            path = download_ytdlp(args.url, args.outdir, args.max_height, cookie_env)
    except Exception as e:  # noqa: BLE001
        log(f"[失败] {type(e).__name__}: {e}")
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
