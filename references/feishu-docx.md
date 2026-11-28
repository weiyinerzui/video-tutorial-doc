# 飞书 docx 与消息交付的坑

按踩坑顺序记录，改代码前先读这里。

## 图片：只能走导入通道

- 直接建图片块（`block_type: 27`）**建不出来**：`POST /docx/v1/documents/{doc}/blocks/{doc}/children`
  和 `POST .../descendant` 都返回 `1770001 invalid param`，即使图片先经
  `drive/v1/medias/upload_all`（`parent_type=docx_image`、`parent_node=<doc_id>`）上传成功、
  拿到 `file_token` 也一样。带不带 `width/height/align` 都报同一个错。
- 可用路径：本地生成 `.docx` → `drive/v1/medias/upload_all`（`parent_type=ccm_import_open`，
  `extra={"obj_type":"docx","file_extension":"docx"}`）→ `POST /drive/v1/import_tasks`
  → 轮询 `GET /drive/v1/import_tasks/{ticket}` 到 `job_status==0` → `result.token` / `result.url`。
  导入后的文档图片是**原生图片块**，能正常显示。
- 导入任务是异步的：`job_status` 1/2 表示进行中，0 成功，其它值失败（错误在 `job_error_msg`）。

## 图片格式：JPEG 会炸

`python-docx` 的 `add_picture` 读 ffmpeg 直接产出的 JPEG 会抛 `UnrecognizedImageError`（文件本身没问题，
PIL 能正常打开）。先 `Image.open(p).convert("RGB").save(png)` 转 PNG 再插入。
`frames.py grab` 会同时留 `.jpg`（核验用）与 `.png`（docx 用）。

## 表格：行数有上限

`block_type:31` 表格 `row_size` **最大 9 行**，10 行返回 `1770001`。列数不是瓶颈。
超了就拆成两张表，或把最后几行改成正文。表头 `header_row: true`，单元格文字要逐格写子文本块
（建表返回的 `children[i].table.cells` 是 cell block id 列表）。

## 其它块类型

文本 `2`、H1/H2/H3 `3/4/5`、无序 `12`、有序 `13`、引用 `15`、分隔线 `22`、代码 `14`、表格 `31`。
附件块 `23` 无法通过 OpenAPI 插入正文（`1770001` / 挂子块 `1770028`）；文件走云空间
`drive/v1/medias/upload_all`（`parent_type=docx_file`）后以链接形式给出。

## 权限与链接

- 机器人建的文档 owner 是机器人，用户默认打不开：先
  `POST /drive/v1/permissions/{doc_id}/members?type=docx`
  body `{"member_type":"openid","member_id":"ou_xxx","perm":"full_access","type":"user"}`。
- 正式链接取 `POST /drive/v1/metas/batch_query`（`with_url:true`），本机域名是
  `https://my.feishu.cn/docx/<id>`，不是 `feishu.cn/docx/`。
- 导入结果里的 `result.url` 通常同域可用，但仍以 metas 查询为准。
- `PATCH /drive/v2/permissions/{token}/public` 的 `share_entity` 只接受 `anyone` / `same_tenant`。

## 消息发送

- 附件用 `POST /im/v1/files`（`file_type=stream`）拿 `file_key`，再
  `POST /im/v1/messages?receive_id_type=open_id`，`content={"file_key":...}`，带 32 位 `uuid`。
- `im/v1/files` 与云空间 `drive/v1/medias` 是**两套独立通道**，`file_key` 不通用。
- `stream` 单文件约 30 MB 实测可发；分片上传（`upload_prepare`）返回 `99991672`，应用缺
  `im:resource.sharding` 权限，别先写分片逻辑——超限就先让用户去开权限。
- 失败要按条记录：某条失败时保留该文件、如实报告，不要当作整体成功。

## 频率

逐块写入会在二十来块后触发 429。分批（每批 ≤15 块）+ 退避重试；直接导入 docx 一次成型，
不存在这个问题的。批内混入图片块会更慢，必要时降到 8。
