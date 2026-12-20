# ShopFlow 本地 API（BE02 一期 + 续作）

本地商家建档、照片上传/真实格式校验/回读、模板种子、确定性规则推荐、`/v1/preview` 预览会话、`/v1/playback` 播放凭证与 `/v1/confirm` 逐条确认；照片模式无视频，配置 `--preview-dir` 后可提供白名单模板视频的同源短时授权 URL（Range 206/416）。
实现只使用 Python 3.11 标准库（`http.server` + `sqlite3`），不安装依赖、不联网、不下载模型、不调用付费 API、不租用 GPU；测试只使用本地合成数据，临时 mp4 现场生成并清理，不提交媒体文件到仓库。

## 运行方式与参数

```sh
python -B services/api/server.py --help
python -B services/api/server.py                       # 默认 127.0.0.1:8765
python -B services/api/server.py --port 0 --data-dir <临时目录>
python -B services/api/server.py --port 8765 --data-dir <临时目录> --max-upload-bytes 200000
python -B services/api/server.py --port 8765 --data-dir <临时目录> \
    --preview-dir <临时只读预览目录> --access-log
```

| 参数 | 环境变量 | 默认值 | 说明 |
|---|---|---|---|
| `--host` | `SHOPFLOW_HOST` | `127.0.0.1` | 监听地址 |
| `--port` | `SHOPFLOW_PORT` | `8765` | 监听端口；`0` 由系统分配空闲端口 |
| `--data-dir` | `SHOPFLOW_DATA_DIR` | `%TEMP%/shopflow-ai-api-data` | SQLite 与照片媒体目录；启动自动创建 |
| `--max-upload-bytes` | `SHOPFLOW_MAX_UPLOAD_BYTES` | `20971520`（20 MiB） | 单张照片上限；超限 413 |
| `--preview-dir` | `SHOPFLOW_PREVIEW_DIR` | 未配置 | 可选本地只读目录，按白名单模板 ID 映射 `<template_id>.mp4`；未配置/无文件时明确无视频 |
| `--playback-ttl-ms` | `SHOPFLOW_PLAYBACK_TTL_MS` | `300000`（5 分钟） | `playbackEvent` 播放凭证有效期 |
| `--media-ttl-ms` | `SHOPFLOW_MEDIA_TTL_MS` | `300000`（5 分钟） | 预览视频媒体 URL 有效期 |
| `--session-ttl-ms` | `SHOPFLOW_SESSION_TTL_MS` | `1800000`（30 分钟） | 预览播放会话有效期 |
| `--access-log` | `SHOPFLOW_ACCESS_LOG=1` | 关闭 | 向 stderr 输出访问日志；媒体 token/凭证自动脱敏 |

启动成功后在 stdout 打印 `LISTENING http://<host>:<port>`；DATA_DIR/WEB_ROOT/PREVIEW_DIR 打印到 stderr。`--help` 不创建目录、不初始化数据库。

### 数据目录与 SQLite

- `shopflow.sqlite3`：SQLite（WAL、`foreign_keys=ON`、`busy_timeout=10000`、`synchronous=NORMAL`，写事务 `BEGIN IMMEDIATE`）。
- `media/<shop_id>/<sha256>.{png,jpg,webp}`：照片二进制，临时文件 + `fsync` + `os.replace` 原子落盘，下载重算 sha256。
- 启动时幂等建表/迁移并写入 4 个种子模板（`CREATE TABLE IF NOT EXISTS` + `INSERT OR IGNORE` + `PRAGMA user_version=2`）；旧版 `photos UNIQUE(shop_id, sha256)` 自动迁移为 `UNIQUE(shop_id, sha256, slot)`。
- 表：`shops`、`photos`、`templates`、`idempotency`、`schema_meta`、`revisions`（不可变版本快照与 hash）、`preview_sessions`（session_hash、绑定快照、played_at、expires_ms）、`media_tokens`（token_hash、kind=original/preview、绑定会话/版本/摘要、used_at、expires_ms）、`playback_events`（event_hash、绑定快照、used_at、expires_ms，每 session 唯一）、`confirmations`（token_hash、revision、snapshot_hash、invalidated_at/reason）。
- 新凭证（sessionId、playbackEvent、confirmation、媒体 token）均为随机不可猜值，数据库只存 sha256 哈希；不使用自增 ID 或未签名明文参数。

## 开发鉴权约定（贯穿一期与续作全部接口）

- `X-Dev-User: <user>` + `X-Dev-Tenant: <tenant>`（缺省 `local`）；`Authorization: Bearer dev:<user>` 等价。
- `X-Shop-Token: <shop_token>` 或 `Authorization: Bearer <shop_token>`：每店 dev token，仅 `POST /api/shops` 创建响应返回一次。
- 店铺作用域接口接受：正确店铺 token、创建者 `X-Dev-User`+相同租户、或 `Bearer dev:<user>`+相同租户。
- `/v1/*`（upload/recommend/preview/playback/confirm）要求请求体 `tenant`、`store` 等于 `shop.tenant`、`shop.id`，否则 403；缺少凭证 401 `LOGIN`；跨店/跨租户/错 token 403 `DENIED`；店铺不存在 404 `NOT_FOUND`（媒体 URL 无效/篡改 403）。
- 媒体 URL `/v1/playback/media/{token}` 是短时同源能力 URL：token 本身绑定 tenant/store/session/revision/templateVersion/sourceHash，不需要把店铺令牌放进 URL（URL 只含随机 token）。若请求同时携带鉴权头，则必须能授权该店，否则 403；不带鉴权头也可在浏览器/播放器中直接播放。
- 本地 `/api/*` 错误体：`{trace, code, message, retryable, details?}`；`/v1/*` 错误体严格按契约：`{trace, code, retryable}`（缺项信息通过响应头 `X-Missing-Slots` 给出）。

## 接口清单

| 方法与路径 | 鉴权 | 幂等键 | 说明 |
|---|---|---|---|
| `GET /health` | 无 | - | 健康检查；含 `preview_dir_configured`、`has_video:false`、`video_status:"not_available"` |
| `GET /` | 无 | - | 服务信息与接口列表 |
| `GET /api/templates[?category=hotpot]` | 无 | - | 模板列表（4 个火锅模板） |
| `POST /api/shops` | dev 身份 | 可选 | 建档 `{name, category:"hotpot"}` → 201 `{id,name,category,tenant,owner,created_at,shop_token,...}` |
| `GET /api/shops/{id}` | 店铺读 | - | 回读店铺，含 `photo_count`、`has_video:false`、`video_status:"not_available"` |
| `POST /api/shops/{id}/photos` | 店铺写 | 可选 | 照片上传（multipart `file` 或 JSON `file_base64`），真实魔数/结构解码/大小/像素校验 |
| `GET /api/shops/{id}/photos` | 店铺读 | - | 照片列表 |
| `GET /api/shops/{id}/photos/{sha256}` | 店铺读 | - | 单张元数据 |
| `GET\|HEAD /api/shops/{id}/photos/{sha256}/content` | 店铺读 | - | 下载照片真实字节 |
| `GET\|POST /api/shops/{id}/recommend` | 店铺读 | 可选 | 确定性规则推荐、缺项提示、`original_preview`、`has_video:false`/`video_status:"not_available"` |
| `GET /api/shops/{id}/preview` | 店铺读 | - | 本地照片原片预览（`has_video:false`、`video_status:"not_available"`、`video:null`、`confirmable:false`） |
| `GET /api/shops/{id}/templates` | 店铺读 | - | 该店品类模板 |
| `GET /api/shops/{id}/confirmations` | 店铺读 | - | 确认记录及当前有效性/失效原因/revision 变化 |
| `GET /api/shops/{id}/confirmations/{item}` | 店铺读 | - | 某 item 最新确认状态：`valid`/`needs_reconfirm`、`revision`、`current_revision`、`invalidated_reason` |
| `POST /v1/upload` | 店铺/Bearer | 必需 | 契约上传 → 200 `{trace, assetHash}` |
| `POST /v1/recommend` | 店铺/Bearer | 必需 | 契约推荐（含一期附加说明字段） |
| `POST /v1/preview` | 店铺/Bearer | 必需 | 创建预览版本与播放会话；响应严格 8 个契约字段：`trace,item,revision,preview,sessionId,original,missingSlots,confirmable` |
| `POST /v1/playback` | 店铺/Bearer | 必需 | 基于预览会话签发一次性 5 分钟播放凭证；响应严格 `{trace,playbackEvent,expiresMs}` |
| `GET\|HEAD /v1/playback/media/{token}` | 能力 token（可选鉴权头） | - | 同源视频播放 URL，支持单段 `Range`（206/416）、`HEAD`、摘要/会话/店/版本校验 |
| `POST /v1/confirm` | 店铺/Bearer | 必需 | 逐条确认；响应严格 `{trace,confirmation}`；缺项 422 + `X-Missing-Slots`；快照/凭证问题 403/409 |
| `GET\|HEAD /web/<whitelisted>` | 无（只读静态） | - | 仅白名单静态文件（见下） |

## 预览（`/v1/preview`）语义

- 请求严格按契约字段（`additionalProperties:false`）：`tenant, store, item, expectedRevision, originalId, originalVersion, sourceHash, templateVersion, bindings, paramsHash`；多字段/缺字段/类型错 → 422 `INVALID`；畸形 JSON → 400 `INVALID`；缺 `Idempotency-Key` → 422。
- 版本规则：新 item 必须 `expectedRevision=0`，首次写 `revision=1`；已有 item 必须 `expectedRevision=当前最新 revision`，成功写 `revision+1`；不一致 → 409 `CONFLICT`。同键同体回放已存响应（`Idempotent-Replay:true`）不新增版本/会话；同键异体 409。
- 校验：`templateVersion` 必须为 `模板ID@版本` 且存在于模板表、品类匹配；`bindings` 每个元素仅 `{slot,assetHash,crop}`，slot 必须在模板中且不重复，`assetHash` 必须为本店已上传照片 sha256，crop 匹配契约正则并规范化校验 `0<=x,y<=1, 0<w,h<=1, x+w<=1, y+h<=1`；越界/重复槽/未知素材 → 422。
- 缺项：`bindings` 为空或缺少模板必选槽位时仍允许 preview，返回 `missingSlots`（缺失的必选槽位名列表）与 `confirmable:false`；补齐后必须递增 revision 并重新 preview → playback → confirm。
- 原片来源（`sourceHash` 选择）：
  - 未配置 `--preview-dir` 或模板无可用视频文件：`sourceHash` 必须是本店照片 sha256；`preview`/`original` 均为 `/api/shops/{id}/photos/{sha256}/content`（照片模式，无视频）；响应头 `X-Has-Video:false`、`X-Video-Status:not_available`（同时保留本地 `/api/.../preview` 响应体里的 `has_video:false`/`video_status:"not_available"`，不向 `/v1/preview` JSON 新增契约冲突字段）。
  - 配置 `--preview-dir` 且白名单模板 `<template_id>.mp4` 存在且 `sourceHash == 实际文件 sha256`：进入视频模式；`original` 与 `preview` 分别是两个独立的一次性短时媒体 URL `/v1/playback/media/<随机token>`（同源、短时、单次核销）；响应头 `X-Has-Video:true`、`X-Video-Status:available`。若此时 `sourceHash` 是本店照片 sha256，则仍走照片模式（不伪造视频）。
  - `sourceHash` 既不是当前模板视频摘要也不是本店照片摘要 → 422 `INVALID`。
- 每次成功 preview 创建随机 `sessionId`（存 hash，绑定 actor/店/item/revision/snapshot_hash/expiresMs）；新 revision 会把该 item 的旧确认记录标记失效并令旧 session/媒体 URL/播放凭证在后续校验中返回 409。

## `--preview-dir` 白名单视频

- 白名单模板 ID 固定为种子模板：`hotpot-classic`、`hotpot-signature`、`hotpot-promo`、`hotpot-person`；只映射文件 `<template_id>.mp4`。
- 安全校验：模板版本先按 `模板ID@版本` 解析且必须存在；路径由白名单 ID 构造并 `resolve()` 后必须在 `preview_dir` 根内；拒绝目录、符号链接（直接符号链接或解析后越界）、缺失文件、非 `hotpot-classic` 等未在白名单的 ID；不拼接用户路径，`../` 等模板名在模板解析阶段即被拒绝。
- 未配置 `--preview-dir`、配置路径不存在、或模板无白名单文件/文件非法（目录、越界链接）时，一律按无视频处理（`X-Has-Video:false`、`X-Video-Status:not_available`），不会伪造视频或原片。
- 临时合成 mp4 由测试/总工提供，不提交到仓库；测试在临时目录现场生成并在结束后清理。

## 视频播放 URL、Range 与核销关系

- URL：`/v1/playback/media/{token}`，token 为 `mt_` + 256 位随机值；数据库只存其 sha256，并绑定 kind（`original`/`preview`）、tenant、shop_id、actor、item、revision、snapshot_hash、session_hash、template_id、template_version、source_hash、expires_ms。
- 校验顺序：token 存在且在有效期内（过期 → 410 `EXPIRED`）→ 店铺存在且 tenant/owner 匹配、若带鉴权头则必须授权该店（否则 403）→ 会话存在且与 token 绑定一致（否则 403）→ 当前 revision/snapshot_hash/template_version/source_hash 与 token 一致（版本或摘要变化 → 409 `CONFLICT`）→ token 未被使用（已核销 → 403 `DENIED`）→ 白名单视频文件可读且重新计算 sha256 等于绑定 `sourceHash`（不一致 → 409 `CONFLICT`）。
- `HEAD`：只返回元数据头（`Accept-Ranges: bytes`、`Content-Type: video/mp4`、`Content-Length`；携带有效 `Range` 时返回 206 头与 `Content-Range`），不返回正文、不核销；核销后再访问（含 HEAD）→ 403。
- `GET`：无 Range → 200 全量；有效单段 Range → 206 分段，正确返回 `Accept-Ranges`、`Content-Range`、`Content-Length`、切片正文；支持 `bytes=start-end`、`bytes=start-`、`bytes=-suffix`（end 越界按末尾截断）；多段 Range、格式非法、起点越界、suffix=0 → 416 `RANGE_NOT_SATISFIABLE`（带 `Content-Range: bytes */total`，不核销）。
- 核销：首次成功的 GET（200 或 206，在响应发送前以 `BEGIN IMMEDIATE` 原子更新 `used_at IS NULL`）核销该 token，并再使用 → 403 `DENIED`；并发 GET 同一 token 只有一个成功，其余 403。非法 Range/过期/篡改/摘要不符均不核销。
- 播放会话：`original` token 成功 GET 后记录 `preview_sessions.played_at`；`preview` token 是独立的一次性预览能力，其 GET 不标记 played。视频模式下 `/v1/playback` 要求 `played_at` 非空（仅 HEAD 或只播 preview token 均不算完整播放 → 409）；照片模式没有视频流，预览会话可直接签发 playbackEvent。
- 响应/URL/错误体不包含 `shop_token`、dev token 或鉴权头；访问日志中的 `/v1/playback/media/<token>` 以及 `mt_/evt_/cf_/sess_` 前缀 token 均脱敏为 `[redacted]`。

## 播放凭证（`/v1/playback`）与逐条确认（`/v1/confirm`）

- `/v1/playback` 请求严格按契约 9 字段；`sessionId` 必须存在且属于当前店铺/actor、未过期、item/revision/snapshot 与当前最新 revision 一致、请求的 `originalId/originalVersion/sourceHash/templateVersion` 与快照一致（不一致/过期/旧版本 → 409；会话不存在/他店/他用户 → 403）。缺项快照禁止签发 → 409 + 响应头 `X-Missing-Slots`。每个预览会话只签发一个 `playbackEvent`（重复新键 → 409）；同幂等键同体回放相同 `{trace, playbackEvent, expiresMs}` 不重复签发；同键异体 409。
- `playbackEvent`：`evt_` + 256 位随机值，数据库只存 sha256，绑定 actor/tenant/shop/item/revision/originalId/originalVersion/sourceHash/templateVersion/snapshot_hash/session_hash，默认 5 分钟过期。
- `/v1/confirm` 请求严格按契约 11 字段；先校验 bindings 完整覆盖必选槽位且非空（缺项/空 bindings → 422 `INVALID`，响应头 `X-Missing-Slots` 列出缺失槽位，此时不签发确认、不消费凭证），再校验：
  - 幂等：同键同体且确认仍有效 → 200 回放原 `{trace, confirmation}`（`Idempotent-Replay:true`，不再核销）；同键异体 → 409；若确认已被新 revision 失效，旧键回放 → 409 需重确认。
  - 凭证：不存在/篡改/他店/他用户 → 403 `DENIED`；已核销（新键重放）→ 403；过期 → 409 `CONFLICT`。
  - 快照双向核对：请求的 item/revision/originalId/originalVersion/sourceHash/templateVersion/bindings（规范化排序+crop 规范化）/paramsHash 必须与服务端当前完整快照、凭证留存快照完全一致，同版篡改任一字段（含换素材、改裁剪、改 paramsHash/版本）→ 409 `CONFLICT`；旧 revision 或新 revision 已生成 → 409。
  - 视频模式额外复核白名单视频文件当前 sha256 与 `sourceHash` 一致，不一致 → 409。
  - 成功时 `BEGIN IMMEDIATE` 原子核销 `playbackEvent`（`used_at IS NULL`，并发只有一个成功）并写入随机 `confirmation`（`cf_` + 256 位随机值，存哈希），响应严格 `{trace, confirmation}`。并发同键同体全部得到同一 confirmation 且只落一条确认记录；并发异键只有一个成功。
- 失效与状态查询：生成新 revision 时事务内把该 item 旧确认标记 `invalidated_at/invalidated_reason=superseded_by_revision_<N>`；`GET /api/shops/{id}/confirmations[/{item}]` 返回 `status`（`valid`/`needs_reconfirm`）、`valid`、`needs_reconfirm`、`revision`、`current_revision`、`template_version`、`current_template_version`、`snapshot_changed`、`invalidated_at`、`invalidated_reason` 等。旧确认不可继续使用，重新确认必须基于最新 revision 重新 preview → playback → confirm。

## 静态服务白名单（`/web/*`）

`apps/web/` 当前实际只有 `README.md`。服务不再暴露整个目录，改为白名单：
- 根级精确白名单：`README.md`、`index.html`、`app.js`、`styles.css`、`style.css`、`favicon.ico`、`manifest.json`、`robots.txt`（不存在的文件返回 404）。
- `assets/` 子目录仅允许扩展名 `.css/.svg/.png/.jpg/.jpeg/.webp/.gif/.ico/.woff/.woff2/.ttf` 的文件。
- 一律排除：任何含 `test` 的文件/目录名（如 `*test*.py`、`*test*.js`）、`scripts/`、`node_modules/`、`.git/`、隐藏文件/目录（`.` 开头）、`tests/`、`dist/`、`src/`、`__pycache__/`、其他子目录、目录列表与结尾 `/` 路径。
- 方法限制：仅 `GET`/`HEAD`，其他方法 405。路径穿越（`..`、`%2e%2e`、`..%5c`、双重编码、绝对路径、盘符、符号链接外指）返回 403；非白名单路径 404。

## 与 `contracts/openapi.json` 的差异与依据

基线检查：`main` 仍为 `3a50c3a`（与一期基线一致，无新的契约提交），本续作按现有 `contracts/openapi.json` 及 `docs/data.md`、`docs/product.md` 落地，未修改 `contracts/` 或 `docs/`。

1. 本续作实现 `/v1/preview`、`/v1/playback`、`/v1/confirm` 与同源媒体 URL `/v1/playback/media/{token}`；契约其余接口（`/v1/batch`、`/v1/status`、`/v1/retry`、`/v1/cancel`、`/v1/review`、`/v1/deliver`、`/v1/download`、`/v1/revoke`）不在范围，返回 501 `NOT_IMPLEMENTED`。
2. `/v1/preview`、`/v1/playback`、`/v1/confirm` 成功响应严格保持契约字段（分别为 8、3、2 个字段，`additionalProperties:false`），错误体严格 `{trace,code,retryable}`；**未向 JSON 增加 has_video/video_status 等新字段**（总工将在契约中显式列出扩展字段）。无视频/有视频标记通过响应头 `X-Has-Video`、`X-Video-Status` 及既有本地 `/api/.../preview`、`/api/.../recommend` 字段给出。缺项信息通过响应头 `X-Missing-Slots` 给出（错误体 schema 不允许附加字段）。
3. 契约未定义的状态码：`400`（畸形 JSON）、`410 EXPIRED`（媒体 URL/会话过期）、`416 RANGE_NOT_SATISFIABLE`（非法 Range）、`404 NOT_FOUND`（店铺/路由不存在）；`/v1/confirm` 缺项返回 422 `INVALID`（与契约 mock 语义一致），旧版本/过期/同版篡改返回 409 `CONFLICT`，篡改/冒用/已核销凭证返回 403 `DENIED`。
4. `/v1/playback/media/{token}` 为契约外新增媒体读取接口（只接受 GET/HEAD），由 `POST /v1/preview` 返回的 `preview`/`original` URL 指向；非契约 `/v1/*` POST 操作。
5. `/v1/preview` 的 `preview`/`original`：照片模式指向本店照片下载 URL（需要店铺鉴权头）；视频模式指向同源短时一次性媒体 URL（能力 token，不泄露店铺令牌）。契约示例的 `/preview/i`、`/media/ad1` 仅为讲解用短代号。
6. `/v1/upload`（一期）继续保留 413/415/404 等契约外状态码；`/v1/recommend`（一期）继续保留已说明的模板/缺项/视频标记扩展字段（既有 19 个单测除“/v1/preview 未实现应 501”一条随本期实现更新为 `/v1/batch` 外均保持）。
7. 本地 `/api/*` 与静态 `/web/*` 为契约外新增；本地鉴权为开发约定而非真实 session bearer。

## 模板种子（4 个）

| template_id@version | 名称 | 类别 | 时长 | 画幅 | 建议照片数 | 必选槽位 | 可选槽位 |
|---|---|---|---|---|---|---|---|
| `hotpot-classic@1` | 沸腾锅底招牌 | hotpot | 15000ms | 9:16 | 3 | pot, dish, storefront | - |
| `hotpot-signature@1` | 烟火气探店 | hotpot | 20000ms | 9:16 | 4 | storefront, interior, pot, dish | person |
| `hotpot-promo@1` | 超值套餐种草 | hotpot | 12000ms | 16:9 | 3 | pot, dish, menu | signature |
| `hotpot-person@1` | 食客出镜推荐 | hotpot | 18000ms | 9:16 | 3 | person, pot, dish | - |

## 测试与实测

```sh
# 自动化单元 + 集成测试（35 个用例；临时数据目录、随机端口、临时 preview-dir 与临时合成 mp4，测后清理）
python -B services/api/tests/test_api.py -v

# 真实启动服务并发送真实 HTTP 请求，打印实际状态码与关键响应片段（86 个请求，含视频预览服务）
python -B services/api/tests/manual_http_check.py

# 参数帮助
python -B services/api/server.py --help

# 仓库既有基线检查（未改动 contracts/ 与 ops/）
python -B tests/check.py
```

覆盖要点（均已实测）：
- 无 preview-dir：`/v1/preview` 照片模式返回 8 字段、`X-Has-Video:false`/`X-Video-Status:not_available`、`confirmable`/`missingSlots`；缺项 preview 允许，playback → 409 + `X-Missing-Slots`，confirm → 422 + `X-Missing-Slots`；完整流程 preview→playback→confirm 成功并产生确认凭证；revision 递增后旧确认 `needs_reconfirm`、旧键回放 409、旧 event 拒绝、新 revision 重新播放确认成功。
- 有 preview-dir 临时合成 mp4：preview 返回两个一次性同源媒体 URL；HEAD 200/206 不核销；GET Range 100-199 → 206 且切片一致；full GET 200；非法 Range（格式/越界/多段）→ 416 且不核销；重复使用 → 403；篡改 token → 403；错误店铺 token/用户头 → 403；过期 → 410；修改 mp4 字节 → 409（媒体读取、播放签发、确认均校验摘要），恢复后可继续；revision 变化后旧 URL/旧会话 409；并发 GET 同一 token 仅 1 个 200；会话 token 与播放事件与确认均按幂等/一次性语义工作；日志与响应/URL 不含 shop_token 且媒体 token 已脱敏。
- 静态白名单：`/web/README.md` 200；`/web/test_api.py`、`/web/app.test.js`、`/web/scripts/run.js`、`/web/node_modules/...`、`/web/.git/config`、`/web/.env`、`/web/assets/app.js`、`/web/assets/test.svg` 均 404/403；路径穿越 403；`POST /web/README.md` 405；单元测试另用临时目录验证符号链接（非 Windows）与白名单规则。
- 回归：既有上传/建档/推荐/静态隔离测试全部通过；`tests/check.py` 通过；`git status` 仅 `services/api/` 变更。

## 未实现项与限制

- 未实现契约其余 8 个接口（batch/status/retry/cancel/review/deliver/download/revoke）；旧确认不可用于这些未实现接口，状态由本地确认状态接口体现。
- 未接入真实视频解码/转码/ffmpeg/ffprobe/音频/字幕；`--preview-dir` 只按白名单原样提供本地 mp4 的字节流、摘要校验与 Range，不验证编码格式或音画参数。
- 未做 EXIF/定位清除、真实商用凭证/授权链/肖像同意审核、429 限流退避；`grant` 仍仅记录并校验 `expiresMs`；未做媒体加密。
- 本地店铺 token 明文存库（仅开发用）；`sessionId`/`playbackEvent`/`confirmation`/媒体 token 只存哈希且为随机值。
- WebP 仅结构校验；端到端夹具覆盖 PNG/JPEG；符号链接越界测试在 Windows 上因创建符号链接权限/耗时跳过（代码路径按 `is_symlink()`/`resolve().relative_to()` 防护，非 Windows 测试覆盖）。
- 用量：本任务未调用付费 API、GPU 或下载模型；实际额度消耗未知或 0 可见（无外部计量）。
