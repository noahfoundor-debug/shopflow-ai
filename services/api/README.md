# ShopFlow 本地 API（BE02 一期 + 续作 + 无片/分段播放修复）

本地商家建档、照片上传/真实格式校验、模板种子、规则推荐、`/v1/preview` 预览会话、`/v1/playback` 播放凭证、`/v1/confirm` 逐条确认与同源视频 Range 播放；本轮修复“无片可确认”与“分段播放/跳播校验”。
仅使用 Python 3.11 标准库（`http.server` + `sqlite3`），不安装依赖、不联网、不下载模型、不调用付费 API、不租用 GPU。测试临时夹具由集成提交 `139ded6` 的 `tests/integration/media.py`（FFmpeg 合成 MP4）现场生成，测后清理，不提交媒体文件到仓库。

## 运行方式与参数

```sh
python -B services/api/server.py --help
python -B services/api/server.py                       # 默认 127.0.0.1:8765
python -B services/api/server.py --port 0 --data-dir <临时目录>
python -B services/api/server.py --port 8765 --data-dir <临时目录> \
    --preview-dir <临时只读预览目录> --access-log
```

| 参数 | 环境变量 | 默认值 | 说明 |
|---|---|---|---|
| `--host` | `SHOPFLOW_HOST` | `127.0.0.1` | 监听地址 |
| `--port` | `SHOPFLOW_PORT` | `8765` | 监听端口；`0` 自动分配 |
| `--data-dir` | `SHOPFLOW_DATA_DIR` | `%TEMP%/shopflow-ai-api-data` | SQLite 与照片媒体目录 |
| `--max-upload-bytes` | `SHOPFLOW_MAX_UPLOAD_BYTES` | `20971520`（20MiB） | 单张照片上限，超限 413 |
| `--preview-dir` | `SHOPFLOW_PREVIEW_DIR` | 未配置 | 只读目录，按白名单模板 ID 映射 `<template_id>.mp4`；未配置/文件无效时无视频占位 |
| `--playback-ttl-ms` | `SHOPFLOW_PLAYBACK_TTL_MS` | `300000`（5 分钟） | `playbackEvent` 有效期 |
| `--media-ttl-ms` | `SHOPFLOW_MEDIA_TTL_MS` | `300000`（5 分钟） | 媒体 URL 有效期（会话内可重复 Range/HEAD） |
| `--session-ttl-ms` | `SHOPFLOW_SESSION_TTL_MS` | `1800000`（30 分钟） | 预览会话有效期 |
| `--access-log` | `SHOPFLOW_ACCESS_LOG=1` | 关闭 | 访问日志；媒体/凭证 token 自动脱敏 |

`--help` 不创建目录；启动成功在 stdout 打印 `LISTENING http://<host>:<port>`，DATA_DIR/WEB_ROOT/PREVIEW_DIR 打印到 stderr。

### 数据目录与 SQLite

- `shopflow.sqlite3`：WAL、`foreign_keys=ON`、`busy_timeout=10000`、`synchronous=NORMAL`，写事务用 `BEGIN IMMEDIATE`；启动幂等建表/迁移（`PRAGMA user_version=3`），并幂等写入 4 个火锅模板种子。
- `media/<shop_id>/<sha256>.{png,jpg,webp}`：照片内容寻址存储，原子落盘，下载重算 sha256。
- 表：`shops`、`photos`、`templates`、`idempotency`、`schema_meta`、`revisions`、`preview_sessions`（新增 `first_original_get_ms`/`last_original_get_ms`/`original_get_count`，兼容旧库自动 ADD COLUMN 迁移）、`media_tokens`（`used_at` 保留但不用于核销）、`media_ranges`（服务端记录的该会话对 original 的实际 GET 字节区间）、`playback_events`、`confirmations`、`template_media_tokens`（推荐阶段 `match.original` 模板视频能力 token）。
- 新凭证（sessionId、playbackEvent、confirmation、媒体 token）均为随机不可猜值，DB 只存 sha256 哈希，不使用自增 ID 或未签名明文参数。

## 开发鉴权约定（全接口贯穿）

- `X-Dev-User` + `X-Dev-Tenant`（缺省 `local`）；`Authorization: Bearer dev:<user>` 等价；`POST /api/shops` 返回一次性 `shop_token`（`sht_...`）。
- 店铺作用域接口接受正确 `X-Shop-Token`、`Authorization: Bearer <shop_token>`、创建者 `X-Dev-User`+相同租户，或 `Bearer dev:<user>`+相同租户。
- `/v1/*` 请求体 `tenant`、`store` 必须匹配 `shop.tenant`、`shop.id`，否则 403；缺少凭证 401 `LOGIN`；越权/错 token 403 `DENIED`；不存在 404。
- 媒体 URL `/v1/playback/media/{token}` 是短时同源能力 URL（只含随机 token，不含 shop_token/dev token）；不带鉴权头可播放；若带鉴权头则必须能授权该店，否则 403。`/api/shops/{id}/preview/placeholder` 是公开占位 URL，仅返回 204 无正文。
- 本地 `/api/*` 错误体 `{trace, code, message, retryable, details?}`；`/v1/*` 错误体严格 `{trace, code, retryable}`，缺项信息通过响应头 `X-Missing-Slots`，视频不可用通过 `X-Video-Status`。

## 接口清单

| 方法与路径 | 鉴权 | 幂等键 | 说明 |
|---|---|---|---|
| `GET /health` | 无 | - | 健康检查（`preview_dir_configured`、`has_video:false`、`video_status:"not_available"`） |
| `GET /` | 无 | - | 服务信息与接口列表 |
| `GET /api/templates[?category=hotpot]` | 无 | - | 模板列表 |
| `POST /api/shops` | dev 身份 | 可选 | 建档 `{name, category:"hotpot"}` → 201 |
| `GET /api/shops/{id}` | 店铺读 | - | 回读店铺 |
| `POST /api/shops/{id}/photos` | 店铺写 | 可选 | multipart `file` 或 JSON `file_base64`，真实格式/大小/像素校验 |
| `GET /api/shops/{id}/photos` / `/{sha256}` / `/{sha256}/content` | 店铺读 | - | 照片列表/元数据/下载 |
| `GET\|POST /api/shops/{id}/recommend` | 店铺读 | 可选 | 本地规则推荐；视频可用时 entries 含真实 `has_video:true`/`video_status:"available"`/实际 `duration_ms`，无视频时 `false`/`not_available`/`duration_ms:0` |
| `GET /api/shops/{id}/preview` | 店铺读 | - | 本地照片原片预览（`has_video:false`、`video_status:"not_available"`、`video:null`） |
| `GET\|HEAD /api/shops/{id}/preview/placeholder` | 无（占位） | - | 无片/无效片占位预览：204、无媒体字节、`X-Has-Video:false`、`X-Video-Status:not_available` |
| `GET /api/shops/{id}/confirmations[/{item}]` | 店铺读 | - | 确认状态：`valid`/`needs_reconfirm`、revision/current_revision、失效原因 |
| `POST /v1/upload` | 店铺/Bearer | 必需 | 契约上传 → 200 `{trace, assetHash}` |
| `POST /v1/recommend` | 店铺/Bearer | 必需 | 契约推荐 + 已说明扩展；视频模式返回真实模板视频信息（见下） |
| `POST /v1/preview` | 店铺/Bearer | 必需 | 预览版本/会话；严格 8 字段 `trace,item,revision,preview,sessionId,original,missingSlots,confirmable` |
| `POST /v1/playback` | 店铺/Bearer | 必需 | 请求体同契约 + 请求头 `X-Played-Ranges`（可选 `X-Played-Ended`）；签发一次性 `playbackEvent` |
| `GET\|HEAD /v1/playback/media/{token}` | 能力 token（可选鉴权头） | - | 原片/预览/推荐模板视频播放；支持重复 HEAD 与单段 Range（206/416） |
| `POST /v1/confirm` | 店铺/Bearer | 必需 | 逐条确认；严格 `{trace,confirmation}` |
| `GET\|HEAD /web/<whitelisted>` | 无（只读静态） | - | 仅 36a4222 工作台模块白名单（见下） |

## 推荐真实视频信息（`/v1/recommend` 与本地推荐）

后端按 `--preview-dir` 白名单模板文件 `<template_id>.mp4` 实际检查：
- 校验文件安全（非符号链接、resolve 后位于 preview-dir 内、普通文件），并用标准库 `mp4.py` 解析真实 ISO-BMFF 盒子（`ftyp`/`moov`/`mvhd`/`trak`/`mdia`/`hdlr vide`/`mdhd`/`mdat`），`duration_ms` 取实际视频元数据时长（非模板固定值/估计值），`sourceHash` 为整文件实际 sha256。
- 视频有效时 `/v1/recommend` 每条 match：`has_video:true`、`video_status:"available"`、`sourceHash:<实际 mp4 sha256>`、`originalId:"video:<template_id>"`、`originalVersion:1`、`templateVersion:"<template_id>@1"`、`duration_ms:<实际元数据毫秒>`；`original` 是同源可 Range/HEAD 的推荐阶段短时能力 URL `/v1/playback/media/<mt_token>`（只绑定店/模板/版本/摘要，不用于累计会话播放覆盖，不可绕过 preview→playback）。
- 无视频或文件缺失/非白名单/目录/符号链接/非有效 MP4 时：该 match `has_video:false`、`video_status:"not_available"`，**不输出 `duration_ms`**（不伪造固定时长）；`sourceHash`/`originalId`/`original` 回退为本店照片原片（保持一期照片模式）。
- 顶层 `has_video`/`video_status` 表示是否存在任意真实可用模板视频；`video_note` 相应说明；`original_preview` 仍只描述本店上传照片。本地 `/api/shops/{id}/recommend` 的每条推荐 `has_video`/`video_status`/`duration_ms`（无视频为 0）与真实视频一致。

## 无片/无效片与降级安全

- `--preview-dir` 未配置、模板文件缺失、非白名单、目录/符号链接、非有效 MP4：`/v1/preview` 允许**占位预览** → 200，`confirmable:false`，`original=preview=/api/shops/{id}/preview/placeholder`，响应头 `X-Has-Video:false`、`X-Video-Status:not_available`；占位 URL 返回 204 无媒体字节。`missingSlots` 仍按绑定缺项计算。
- 占位/无视频会话禁止签发播放凭证：`POST /v1/playback` 返回 409 `CONFLICT`（`X-Video-Status:not_available`；缺头仍先 422）；`POST /v1/confirm` 返回 409（完整绑定）或 422+`X-Missing-Slots`（缺必选槽位）；不会产生确认记录。
- 有真实视频的模板：`sourceHash` 必须等于模板视频实际 sha256；用照片摘要或其他摘要“降级”`/v1/preview` 返回 409 `CONFLICT`，`/v1/confirm` 用降级/不一致快照返回 409；不能绕过视频播放校验确认。
- 视频文件在 preview 后被修改/删除：媒体 GET/HEAD、`/v1/playback`、`/v1/confirm` 重新校验实际 sha256/元数据，不一致返回 409；恢复后可继续使用未过期会话。
- 缺必选槽位/`bindings` 为空：`/v1/preview` 允许，`confirmable:false` + `missingSlots`；`/v1/playback` 409+`X-Missing-Slots`；`/v1/confirm` 422+`X-Missing-Slots`。

## 播放 URL、重复 Range/HEAD 与 `X-Played-Ranges`

- 媒体 URL `/v1/playback/media/{token}`（`mt_` + 256 位随机，DB 只存哈希）绑定 kind（`original`/`preview`/推荐 `template`）、tenant、shop、item、revision、snapshot_hash、session（模板 token 无 session）、template_version、source_hash、expires_ms。
- **媒体 token 不再核销**：同一短时会话内可重复 `HEAD`、多次 `GET`/`Range` 和跳播；每次请求校验 token 有效期（过期 410 `EXPIRED`）、店铺/可选鉴权、会话与当前 revision/template_version/source_hash（变化 409）、实际文件 sha256（不一致 409）、token 篡改/不存在 403；非法/越界/多段 Range → 416 `RANGE_NOT_SATISFIABLE` + `Content-Range: bytes */total`。`HEAD` 返回 `Accept-Ranges`/`Content-Type: video/mp4`/`Content-Length`（带有效 Range 时 206 头）且不计入传输覆盖。
- 服务端按会话记录**实际传输覆盖**：仅当 `GET`（200/206）服务于 `kind=original` 的预览媒体 token 时，事务更新 `preview_sessions` 的首次/最近 GET 时间与次数，并向 `media_ranges` 记录实际发送的字节区间；`HEAD`、`preview` token、推荐阶段 `template` token 均不计入。
- `POST /v1/playback` 沿用契约请求体，并新增请求头：
  - `X-Played-Ranges`（必需）：JSON 毫秒区间数组，例如 `[[0,5000]]`，由 `HTMLMediaElement.played` 生成；允许乱序/重叠/相邻区间（服务端排序合并），允许数值为整数/浮点毫秒；空数组、缺头、超长（>8192 字符或 >256 段）、非法 JSON、非数组、非 `[startMs,endMs]` 二元组、非数字/布尔/非有限值、负值、`end<start`、区间超过视频时长+容差 → 422 `INVALID`。
  - `X-Played-Ended`（可选）：若提供必须为真值（`true/1/yes/ended`）或假值（`false/0/no`，则 409 拒绝）；未提供时以区间覆盖到结尾推断 ended。
- 签发凭证必须同时满足（全部在 `BEGIN IMMEDIATE` 内校验）：
  1. 会话存在且属于当前店铺/actor、未过期、item/revision/snapshot 与当前最新 revision 一致，originalId/originalVersion/sourceHash/templateVersion 匹配；
  2. 快照 `hasVideo:true`、`confirmable:true`（无视频占位或缺必选槽位拒绝），当前视频文件 sha256 与快照/请求 `sourceHash` 一致、`duration_ms` 与快照元数据一致；
  3. **客户端已播区间**：合并后覆盖首尾与中间，首段起点 ≤ 容差、末段终点 ≥ 时长−容差、中间最大间隙 ≤ 容差、总覆盖 ≥ 时长−容差；容差 `tolerance_ms = clamp(round(duration_ms*2%), 150, 500)` 毫秒（小幅帧误差容忍，如 500ms 片容差 150ms）；
  4. **服务端实际传输覆盖**：`media_ranges` 中该会话 original GET 的字节区间并集覆盖文件起点到终点且覆盖率 ≥ 99%；
  5. **时间合理性**：从首次 original GET 到本次请求的经过时间 ≥ 时长−容差，且客户端声称覆盖时长 ≤ 经过时间+容差（不能一次全量 GET 立即冒充看完；HEAD-only、只播 preview token、只播推荐阶段 template token、跳播跳过中间、只传部分字节均拒绝 409）；
  6. 每预览会话只签发一个 `playbackEvent`；同幂等键同体（含规范化 played ranges 与 ended）回放原响应，异体 409；已签发后新键 409。
- 说明：以上是**本地流程完整性校验**（接受已覆盖首尾中间 + 服务端真实传输 + 合理耗时 + ended 信号），不能证明屏幕前是真人完整观看；不可作为生产级防代播/反作弊证据。

## 播放凭证与逐条确认

- `playbackEvent`（`evt_` + 256 位随机，DB 只存哈希）绑定 actor/tenant/shop/item/revision/originalId/originalVersion/sourceHash/templateVersion/snapshot_hash/session，默认 5 分钟过期；**单次核销转移到 confirmation**：`/v1/confirm` 成功时以 `BEGIN IMMEDIATE` 原子更新 `used_at IS NULL`，并发/重复使用（新键）403；过期 409；篡改/他店/他用户 403。
- `/v1/confirm`：先校验请求 bindings 完整覆盖必选槽位（缺项 422+`X-Missing-Slots`，不消费凭证），再校验当前最新 revision 存在且 `hasVideo:true`/`confirmable:true`（占位/无视频 409；缺项 422+`X-Missing-Slots`；旧 revision 409），用当前快照的 `hasVideo/videoTemplateId/videoDurationMs/videoStatus` 重建请求快照并与服务端完整快照双向比对（同版篡改素材/裁剪/paramsHash/版本/原片字段/照片降级均 409）；复核视频文件当前 sha256 与时长元数据（变化 409）；然后处理幂等与播放凭证并写入随机 `confirmation`（`cf_`，只存哈希）。
- 幂等：同键同体且确认仍有效 → 200 回放原响应（`Idempotent-Replay:true`，不再核销）；同键异体 409；同一 event 并发异键只有一个 200；同键并发全部返回同一 confirmation 且只落一条确认记录。
- 失效：新 `/v1/preview` revision 在事务内使旧确认 `invalidated_at`/`invalidated_reason=superseded_by_revision_<N>`；旧确认回放 409、旧 event 复用 403/409；`GET /api/shops/{id}/confirmations[/{item}]` 返回 `status:valid|needs_reconfirm`、`valid`、`needs_reconfirm`、`revision`、`current_revision`、`template_version`、`current_template_version`、`snapshot_changed`、`invalidated_reason`。重新确认必须基于最新 revision 重新 preview → 重复 Range/HEAD + 完整播放 → playback → confirm。
- 幂等键作用域同前：建档 `(tenant, actor, create_shop, key)`；店铺操作 `(tenant, shop_id, owner, op, key)`，跨重启持久化。

## 静态白名单（依据前端提交 36a4222）

前端 `36a4222` 实际工作台页面加载链：`index.html` → `./styles.css` 与 `<script type="module" src="./src/app.js">`；`src/app.js` 静态导入 `./api.js`、`./contract.js`、`./placeholder.js`、`./sha256.js`、`./slots.js`、`./store.js`；`slots.js`/`store.js` 再导入 `./contract.js`；无图片/字体 assets 引用。
因此 `/web/*` **精确白名单**（只有这些相对路径可 200）：
`index.html`、`styles.css`、`src/app.js`、`src/api.js`、`src/contract.js`、`src/placeholder.js`、`src/sha256.js`、`src/slots.js`、`src/store.js`。
- 不再放行：`README.md`（`/web/README.md` 404）、`package.json`、`tests/**`（`http_test.py`、`unit.test.mjs`、fixtures、screenshots）、`serve.py`、未列出的 `src/*`（不放开 `src/` 整树）、`assets/`、`scripts/`、`node_modules/`、隐藏文件/目录、`.git/`、其他任何路径。
- 仅 `GET`/`HEAD`（其他方法 405），非普通文件/符号链接/越界 404，路径穿越（`..`、`%2e%2e`、`..%5c`、双重编码、绝对路径、盘符、结尾斜杠）403。当前 `be02-api` 工作区 `apps/web/` 仅有 `README.md`，因此未合入前端时本地 `/web/*` 均 404；合入 36a4222 或测试用临时 web root 时上述 9 个文件 200、README/tests/未列出文件 404（自动化测试已用 36a4222 真实文件验证）。

## 契约依据与差异

- 已核对 `main` 仍为 `3a50c3a`（无新契约提交）；同时只读检查了集成提交 `139ded6`（`contracts/openapi.local.json`、`docs/phase2/local.md`、`tests/integration/media.py`）与前端 `36a4222` 文件清单，未修改它们。
- `openapi.local.json` 已列出本地扩展字段（match 的 `has_video/video_status/template_id/template_name/rank/score/reasons/covered_slots/missing_slots/missing_hints/duration_ms/aspect_ratio` 与顶层扩展）；但其 `has_video`/`video_status` 枚举仍固定 `false`/`not_available`。按本轮要求，有真实视频时改为 `has_video:true`/`video_status:"available"` 且 `duration_ms` 为实际元数据值；无视频时不输出 `duration_ms`、回退照片 `sourceHash`；需契约后续同步枚举/可选性。
- `/v1/preview`、`/v1/playback`、`/v1/confirm` 成功/错误响应体仍保持契约字段封闭；新增请求头 `X-Played-Ranges`（必需）/`X-Played-Ended`（可选）为本轮协议扩展（契约尚未列出）。
- 新增本地接口 `/api/shops/{id}/preview/placeholder` 与媒体 `/v1/playback/media/{token}`；`/v1/playback/media` 作为契约外媒体读取接口（含推荐阶段模板能力 token）。
- 其余 8 个契约接口（`/v1/batch`、`status`、`retry`、`cancel`、`review`、`deliver`、`download`、`revoke`）仍返回 501；`/v1/upload` 保留一期 413/415/404 等扩展状态码。
- 无视频时 `/v1/preview` 不再返回照片 URL 作为 `original`（改为 204 占位 URL），`confirmable` 恒为 false；与上一版“照片模式可确认”行为不同，符合本轮“无片仅占位预览并禁止 playback/confirm”的要求。

## 测试与实测

```sh
python -B services/api/tests/test_api.py -v          # 44 用例（1 个 Windows 符号链接用例跳过）
python -B services/api/tests/manual_http_check.py    # 真实 HTTP 76 请求，临时 mp4 现场生成并清理
python -B services/api/server.py --help
python -B tests/check.py                             # 仓库基线
```

覆盖与实测要点：
- 无片/无效片（未配置 preview-dir、文件缺失、非 MP4、目录、白名单外/穿越）：推荐 has_video=false 且无 duration_ms；preview 200 占位 confirmable=false + 204 placeholder；playback 409/缺头 422；confirm 409/缺项 422+`X-Missing-Slots`；无确认记录。
- 推荐真实视频：4 个模板临时真实 MP4 时长 500/1000/1500/2000ms（由 139ded6 `media.py` 用 FFmpeg 生成，非模板固定 15/20/12/18s），`/v1/recommend` 与本地 recommend 均返回真实 duration_ms/sourceHash/originalId=video:<id>/templateVersion/has_video=true；`match.original` HEAD/Range/重复 GET 可用。
- 媒体重复播放：同一 preview URL 多次 HEAD、Range 0-999 重复、全量 GET 重复均 200/206 不核销；非法 Range 416 不破坏 token；过期 410；篡改 403；错店 token/用户 403；媒体字节变更 409，恢复后可用。
- 分段播放：单次全量 GET 立即申领 → 409（时间过短），等待足够时长后单段完整播放 → 200；跳播到结尾跳过中间 → 409；客户端区间中段缺口/缺头/缺尾 → 409；服务端字节覆盖不足 → 409；HEAD-only/仅 preview token/仅推荐模板 URL → 409；分段 4 块 + 重叠 + 乱序 played ranges 合并覆盖首尾中间并等待 → 200；容差内（500ms 片播到 450ms）→ 200；`X-Played-Ranges` 缺头/非法/负值/倒序/非数字/NaN/超时长/空/过多区间 → 422；`X-Played-Ended:false` → 409。
- 确认/凭证：playbackEvent 签发幂等/一次性；confirm 同键回放、异体 409、event 复用/篡改 403；同版篡改（素材/裁剪/paramsHash/版本/照片降级）409 且不消费 event；并发异键仅一个 200、并发同键同一结果；新 revision 后旧确认 `needs_reconfirm`、旧键 409、旧 event/媒体 URL 409，重新走完整流程确认成功；重启后确认/媒体 token/幂等持久化。
- 静态：用 36a4222 真实文件在临时 web root 实测 9 个模块 200；README/package/tests/未列出 src/assets 404；穿越 403；POST/PUT 405。

## 未实现项与限制

- 未实现契约其余 8 个接口（batch/status/retry/cancel/review/deliver/download/revoke）。
- 未接入真实视频解码/转码/ffmpeg/ffprobe/音频/字幕（运行时用标准库解析 MP4 盒子元数据与 sha256；测试夹具由 FFmpeg 生成）；不校验编码规格/音画参数。
- 播放校验是本地流程校验（服务端传输覆盖 + 客户端 played 区间 + 时长/耗时合理性 + ended 头），不能证明真人观看；客户端可伪造等待时间与 played 头（本地原型边界）。
- 未做 EXIF/定位清除、真实商用凭证/授权链/肖像同意审核、429 限流退避、媒体加密；本地店铺 token 明文；WebP 仅结构校验；Windows 下符号链接用例跳过（代码有 `is_symlink`/`resolve().relative_to()` 防护，非 Windows 测试覆盖）。
- 用量：本任务未调用付费 API、GPU 或模型下载；实际额度消耗未知或 0 可见（无外部计量）。
