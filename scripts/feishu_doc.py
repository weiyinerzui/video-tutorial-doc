#!/usr/bin/env python3
"""飞书交付工具：docx 文件导入成云文档、发文件、发文字。

子命令：
  import <docx> [--title 文档标题] [--open-id ou_xxx]
        上传 → 建导入任务 → 轮询 → 授权 → 回读块数与图片数 → 打印 DOC_URL
  send <文件...> [--text "一段话"] [--open-id ou_xxx]
        逐个按「文件消息」发送，最后可选发一条文字；每条都打印 message_id

凭证复用 ~/.hermes/.env 的 FEISHU_APP_ID / FEISHU_APP_SECRET；
收件人 open_id 取环境变量 FEISHU_OPEN_ID，可用 --open-id 覆盖。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid

import requests

BASE = "https://open.feishu.cn/open-apis"
ENV_FILE = os.path.expanduser("~/.hermes/.env")
DEFAULT_OPEN_ID = os.environ.get("FEISHU_OPEN_ID", "")
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def token() -> str:
    env = {}
    for line in open(ENV_FILE, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    r = requests.post(f"{BASE}/auth/v3/tenant_access_token/internal",
                      json={"app_id": env["FEISHU_APP_ID"], "app_secret": env["FEISHU_APP_SECRET"]},
                      timeout=30).json()
    if r.get("code") != 0:
        raise SystemExit(f"取 token 失败：{r}")
    return r["tenant_access_token"]


def session() -> requests.Session:
    s = requests.Session()
    s.headers["Authorization"] = "Bearer " + token()
    return s


def resolve_open_id(cli_val: str) -> str:
    oid = cli_val or DEFAULT_OPEN_ID
    if not oid:
        raise SystemExit("缺少收件人 open_id：设 FEISHU_OPEN_ID 环境变量或传 --open-id")
    return oid


def cmd_import(args) -> int:
    s = session()
    oid = resolve_open_id(args.open_id)
    path = args.docx
    if not os.path.exists(path):
        print(f"文件不存在：{path}", file=sys.stderr)
        return 1
    name = os.path.basename(path)
    title = args.title or os.path.splitext(name)[0]
    print(f"[1/4] 上传 {name} ({os.path.getsize(path)/1048576:.2f} MB)")
    with open(path, "rb") as f:
        up = s.post(f"{BASE}/drive/v1/medias/upload_all",
                    data={"file_name": name, "parent_type": "ccm_import_open", "parent_node": "",
                          "size": str(os.path.getsize(path)),
                          "extra": json.dumps({"obj_type": "docx", "file_extension": "docx"})},
                    files={"file": (name, f, DOCX_MIME)}, timeout=900).json()
    if up.get("code") != 0:
        raise SystemExit(f"上传失败：{up}")

    print("[2/4] 建导入任务")
    task = s.post(f"{BASE}/drive/v1/import_tasks",
                  json={"file_extension": "docx", "file_token": up["data"]["file_token"],
                        "type": "docx", "file_name": title,
                        "point": {"mount_type": 1, "mount_key": ""}}, timeout=60).json()
    if task.get("code") != 0:
        raise SystemExit(f"建任务失败：{task}")
    ticket = task["data"]["ticket"]

    print("[3/4] 轮询导入结果")
    result = None
    for _ in range(120):
        time.sleep(2)
        q = s.get(f"{BASE}/drive/v1/import_tasks/{ticket}", timeout=60).json()
        st = q["data"]["result"]["job_status"]
        if st == 0:
            result = q["data"]["result"]
            break
        if st not in (1, 2):
            raise SystemExit(f"导入失败：{json.dumps(q, ensure_ascii=False)[:400]}")
    if not result:
        raise SystemExit("导入超时")
    doc_id = result["token"]

    pr = s.post(f"{BASE}/drive/v1/permissions/{doc_id}/members?type=docx",
                json={"member_type": "openid", "member_id": oid,
                      "perm": "full_access", "type": "user"}, timeout=30).json()
    if pr.get("code") != 0:
        print(f"[warn] 授权失败：{pr.get('code')} {pr.get('msg')}", file=sys.stderr)

    metas = s.post(f"{BASE}/drive/v1/metas/batch_query",
                   json={"request_docs": [{"doc_token": doc_id, "doc_type": "docx"}],
                         "with_url": True}, timeout=30).json()
    url = result.get("url") or metas["data"]["metas"][0].get("url")

    print("[4/4] 回读核验")
    items, tok = [], None
    while True:
        q = f"{BASE}/docx/v1/documents/{doc_id}/blocks?page_size=500"
        if tok:
            q += f"&page_token={tok}"
        data = s.get(q, timeout=60).json()["data"]
        items += data["items"]
        tok = data.get("page_token")
        if not data.get("has_more"):
            break
    images = [b for b in items if b["block_type"] == 27]
    broken = [b for b in images if not b.get("image", {}).get("token")]
    print(f"blocks={len(items)} images={len(images)} broken_images={len(broken)}")
    print(f"DOC_ID {doc_id}")
    print(f"DOC_URL {url}")
    return 0


def cmd_send(args) -> int:
    s = session()
    oid = resolve_open_id(args.open_id)
    mids = []
    for path in args.files:
        if not os.path.exists(path):
            print(f"[skip] 不存在：{path}", file=sys.stderr)
            continue
        name = os.path.basename(path)
        with open(path, "rb") as f:
            up = s.post(f"{BASE}/im/v1/files",
                        data={"file_type": "stream", "file_name": name},
                        files={"file": (name, f)}, timeout=1800).json()
        if up.get("code") != 0:
            print(f"[fail] 上传 {name}：{up}", file=sys.stderr)
            continue
        msg = s.post(f"{BASE}/im/v1/messages?receive_id_type=open_id",
                     json={"receive_id": oid, "msg_type": "file",
                           "content": json.dumps({"file_key": up["data"]["file_key"]}),
                           "uuid": uuid.uuid4().hex}, timeout=60).json()
        if msg.get("code") != 0:
            print(f"[fail] 发送 {name}：{msg}", file=sys.stderr)
            continue
        mid = msg["data"]["message_id"]
        mids.append(mid)
        print(f"OK {name} ({os.path.getsize(path)/1048576:.2f} MB) msg={mid}")
    if args.text:
        msg = s.post(f"{BASE}/im/v1/messages?receive_id_type=open_id",
                     json={"receive_id": oid, "msg_type": "text",
                           "content": json.dumps({"text": args.text}, ensure_ascii=False),
                           "uuid": uuid.uuid4().hex}, timeout=60).json()
        if msg.get("code") != 0:
            raise SystemExit(f"文字发送失败：{msg}")
        mids.append(msg["data"]["message_id"])
        print(f"OK 文字 msg={msg['data']['message_id']}")
    print("MESSAGE_IDS", mids)
    return 0 if mids else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="飞书导入与发送")
    sub = ap.add_subparsers(dest="cmd", required=True)

    i = sub.add_parser("import", help="docx 导入成云文档")
    i.add_argument("docx")
    i.add_argument("--title")
    i.add_argument("--open-id", default="")
    i.set_defaults(func=cmd_import)

    s = sub.add_parser("send", help="发文件与文字")
    s.add_argument("files", nargs="*")
    s.add_argument("--text")
    s.add_argument("--open-id", default="")
    s.set_defaults(func=cmd_send)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
