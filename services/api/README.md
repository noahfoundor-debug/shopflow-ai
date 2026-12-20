# ShopFlow 本地 API（BE02）

本地商家建档、照片上传/真实格式校验/回读、模板种子、确定性规则推荐与原片预览（仅真实照片，无视频）。
实现只使用 Python 3.11 标准库（`http.server` + `sqlite3`），不安装依赖、不联网、不下载模型、不调用付费 API、不租用 GPU，仅使用本地合成测试数据。

## 运行方式与参数

```sh
python -B services/api/server.py --help
python -B services/api/server.py                       # 默认 127.0.0.1:8765
python -B services/api/server.py --port 0 --data-dir <临时目录>
python -B services/api/server.py --port 8765 --data-dir <临时目录> --max-upload-bytes 200000
```

| 参数 | 环境变量 | 默认值 | 说明 |
|---|---|---|---|
| `--host` | `SHOPFLOW_HOST` | `127.0.0.1` | 监听地址 |
| `--port` | `SHOPFLOW_PORT` | `8765` | 监听端口；`0` 由系统分配空闲端口 |
| `--data-dir` | `SHOPFLOW_DATA_DIR` | `%TEMP%/shopflow-ai-api-data`（`tempfile.gettempdir()/shopflow-ai-api-data`） | SQLite 与媒体文件目录；启动时自动创建 |
| `--max-upload-bytes` | `SHOPFLOW_MAX_UPLOAD_BYTES` | `20971520`（20 MiB） | 单张照片大小上限；超限返回 413 |
| `--access-log` | `SHOPFLOW_ACCESS_LOG=1` | 关闭 | 向 stderr 输出访问日志 |

启动成功后在 stdout 打印一行 `LISTENING http://<host>:<port>`（测试据此获取随机端口），DATA_DIR/WEB_ROOT 打印到 stderr。
`--help` 不创建目录、不初始化数据库。

### 数据目录结构

- `shopflow.sqlite3`：SQLite（WAL、`foreign_keys=ON`、`busy_timeout=10000`、`synchronous=NORMAL`，写事务用 `BEGIN IMMEDIATE`）。
- `media/<shop_id>/<sha256>.{png,jpg,webp}`：照片二进制；写入使用同目录临时文件 + `fsync` + `os.replace` 原子落盘，下载时重算 sha256 校验完整性。
- 启动时幂等建表/迁移并写入种子模板（`CREATE TABLE IF NOT EXISTS` + `INSERT OR IGNORE` + `PRAGMA user_version=1`），重复启动不重复写数据。
- 表：`shops`、`photos`（shop_id、sha256、size、format、width、height、slot、filename、content_type、storage_path、grant_id、expires_ms、actor、source、created_at，`UNIQUE(shop_id, sha256, slot)`）、`templates`（template_id/version/name/category/slots_json/material_requirements_json/duration_ms/aspect_ratio/min_photos）、`idempotency`（tenant、shop_id、actor、op、key、request_hash、status_code、response_body、created_at）、`schema_meta`。启动时检测旧版 `UNIQUE(shop_id, sha256)` 表结构并自动迁移到含 `slot` 的唯一约束。
- 静态服务根目录固定为仓库 `apps/web/`（只读，不暴露数据目录或其他目录）。

## 开发鉴权约定

本服务是本地开发原型，不使用真实登录会话，替代约定如下：

- `X-Dev-User: <user>`：开发者身份；创建店铺和“店主身份”访问时必需。
- `X-Dev-Tenant: <tenant>`：租户，缺省 `local`（仅 `[A-Za-z0-9_-]{1,32}`）；`Authorization: Bearer dev:<user>` 也可提供身份。
- `X-Shop-Token: <shop_token>` 或 `Authorization: Bearer <shop_token>`：每店 dev token，只在 `POST /api/shops` 创建响应中返回一次（字段 `shop_token`，形如 `sht_...`）。
- 店铺作用域接口允许以下任一方式：① 正确店铺 token；② 创建者 `X-Dev-User` 且 `X-Dev-Tenant` 等于店铺租户；③ `Bearer dev:<user>`（配合相同租户）。
- 缺少凭证 → `401`（code `LOGIN`）；凭证不匹配、跨店/跨租户访问 → `403`（code `DENIED`）；店铺不存在 → `404`（code `NOT_FOUND`，缺少凭证时仍先返回 401）。
- `/v1/*` 契约接口使用 `Authorization: Bearer <shop_token>`（或带匹配 `X-Dev-Tenant` 的 dev 身份），并且请求体 `tenant`、`store` 必须等于 `shop.tenant`、`shop.id`，否则 403。
- 店铺 token 在本地 SQLite 以明文保存，仅用于本地开发；不适用于生产。
- 本地 `/api/*` 错误体：`{trace, code, message, retryable, details?}`；`/v1/*` 错误体严格按契约：`{trace, code, retryable}`。

## 接口清单

| 方法与路径 | 鉴权 | 幂等键 | 说明 |
|---|---|---|---|
| `GET /health` | 无 | - | 健康检查；含 `has_video:false`、`video_status:"not_available"` |
| `GET /` | 无 | - | 服务信息与接口列表 |
| `GET /api/templates[?category=hotpot]` | 无 | - | 模板列表（内置 4 个火锅模板） |
| `POST /api/shops` | dev 身份 | 可选 `Idempotency-Key` | 建档 `{name, category:"hotpot"}` → 201 `{id, name, category, tenant, owner, created_at, shop_token, ...}`；缺 name/非法 category → 422；畸形 JSON → 400 |
| `GET /api/shops/{id}` | 店铺读 | - | 回读店铺（不含 token），含 `photo_count`、`has_video:false`、`video_status:"not_available"`；不存在 404 |
| `POST /api/shops/{id}/photos` | 店铺写 | 可选 `Idempotency-Key` | 上传照片，支持 `multipart/form-data`（`file` 文件字段；可选 `slot`、`filename`、`sha256`、`size`）或 `application/json`（`file_base64`/`file`，可选 `filename`、`slot`、`sha256`、`size`）。首次 201；同店同 sha256 且同 slot 去重返回 200（`X-Photo-Deduplicated:true`）；同字节不同 slot 复用同一物理文件并新增该槽位元数据记录（201） |
| `GET /api/shops/{id}/photos` | 店铺读 | - | 照片元数据列表（`count`、`photos`、`has_video:false`、`video_status:"not_available"`） |
| `GET /api/shops/{id}/photos/{sha256}` | 店铺读 | - | 单张元数据；非本店/不存在 404 |
| `GET\|HEAD /api/shops/{id}/photos/{sha256}/content` | 店铺读 | - | 下载照片真实字节（Content-Type 为真实格式、ETag=sha256、`X-Content-Type-Options:nosniff`） |
| `GET\|POST /api/shops/{id}/recommend` | 店铺读 | 可选 `Idempotency-Key` | 确定性规则推荐：排序后的 `recommendations`、理由、`missing_hints`、`original_preview`、`has_video:false`、`video_status:"not_available"`。POST 可传 `{"photos":[...]}` 或 `{"photo_hashes":[...]}` 子集；GET 可用 `?photos=sha1,sha2` |
| `GET /api/shops/{id}/preview` | 店铺读 | - | 原片预览：`has_video:false`、`video_status:"not_available"`、`video:null`、`confirmable:false`、`original_preview` |
| `GET /api/shops/{id}/templates` | 店铺读 | - | 该店品类的模板列表 |
| `POST /v1/upload` | Bearer/shop auth | **必需** `Idempotency-Key` | 对齐 `contracts/openapi.json`：`multipart/form-data` 字段 `tenant, store, grant, expiresMs, sha256, size, file` → 200 `{trace, assetHash}` |
| `POST /v1/recommend` | Bearer/shop auth | **必需** `Idempotency-Key` | 对齐契约：JSON `{tenant, store, photos, industry}` → 200 `{trace, matches, ...附加字段}` |
| `GET\|HEAD /web/<path>` | 无（只读静态） | - | 仅服务 `apps/web/` 内普通文件；禁止目录列表、写方法和路径穿越 |

照片 `slot` 取值建议：`pot`（锅底）、`dish`（菜品）、`storefront`（门面）、`interior`（店内）、`menu`（菜单/价格）、`person`（人物）、`signature`（招牌）；缺省 `general`。格式 `^[a-z][a-z0-9_-]{0,31}$`。

## 照片校验与错误码

- 不信任扩展名与客户端 `Content-Type`：读取魔数并做结构/解码校验。
  - PNG：签名 + 逐块 CRC + IHDR 校验 + IDAT zlib 流解压 + 非隔行扫描线长度核对。
  - JPEG：SOI + 段长/SOF 尺寸 + SOS 熵数据扫描 + EOI 结尾校验。
  - WebP：RIFF/WEBP + VP8/VP8L/VP8X 头与尺寸校验。
  - 像素上限 40,000,000（1600 万级以内正常）；文件大小上限可配置（默认 20 MiB）。
- 状态码：超大小 `413`（`PAYLOAD_TOO_LARGE`）；格式/解码不符 `415`（`UNSUPPORTED_MEDIA`）；字段缺失/类型错/slot 非法/声明 sha256 或 size 与实际不符/空文件 `422`（`INVALID`）；畸形 JSON `400`；缺少凭证 `401`；越权 `403`；不存在 `404`；幂等键异体 `409`；静态写方法 `405`。
- 文件按内容寻址存储：每店每个 sha256 只落一个物理文件。同店同 sha256 且同 slot 只保留一条元数据记录：同幂等键同体回放已存响应（`Idempotent-Replay:true`）；不同幂等键再次上传同字节同 slot 返回已存在记录（200，`X-Photo-Deduplicated:true`）；同字节但不同 slot 复用同一文件并新增一条该 slot 的元数据记录（201，新 photo id）；同键异体 409。按 sha256 查询单张元数据/内容时返回该 sha 最早的一条记录（内容字节相同），照片列表与推荐使用全部槽位记录。
- `/v1/upload` 还校验：`tenant/store/grant` 非空、`expiresMs` 为未来毫秒时间戳、`sha256`/`size` 与实际字节一致、请求体 multipart。

## 幂等约定

- 键：`Idempotency-Key` 请求头（1–200 字符、无控制字符）。`/v1/upload`、`/v1/recommend` 按契约必需；本地 `/api/*` 创建、上传、推荐可选，提供了就强制生效。
- 作用域（存储于 `idempotency` 表主键）：
  - 建档：`(tenant, actor/owner, create_shop, key)`；
  - 店铺内操作（上传、推荐）：`(tenant, shop_id, owner, op, key)`，不同租户/店铺/用户互不影响，跨重启持久化。
- 规范化请求摘要相同 → 回放首次状态码与响应体（含原 trace），响应头 `Idempotent-Replay:true`；摘要不同 → `409 CONFLICT`。
- 并发写使用 `BEGIN IMMEDIATE` 串行化；并发同键同体只落一条记录/一个文件（测试覆盖 5 线程并发）。

## 模板种子（启动时幂等写入，共 4 个）

| template_id@version | 名称 | 类别 | 时长 | 画幅 | 建议照片数 | 必选槽位 | 可选槽位 |
|---|---|---|---|---|---|---|---|
| `hotpot-classic@1` | 沸腾锅底招牌 | hotpot | 15000ms | 9:16 | 3 | pot, dish, storefront | - |
| `hotpot-signature@1` | 烟火气探店 | hotpot | 20000ms | 9:16 | 4 | storefront, interior, pot, dish | person |
| `hotpot-promo@1` | 超值套餐种草 | hotpot | 12000ms | 16:9 | 3 | pot, dish, menu | signature |
| `hotpot-person@1` | 食客出镜推荐 | hotpot | 18000ms | 9:16 | 3 | person, pot, dish | - |

每个模板包含 `slots`（slot、label、required、startMs/endMs 左闭右开、description）与 `material_requirements`（min_photos、preferred_aspect、accepted_formats、required_slots、optional_slots、requires_person_consent、notes）。

## 规则推荐（确定性、无模型）

- 仅按店铺 `category`（`hotpot`）、已上传照片的槽位覆盖、照片数量、画幅匹配计算：
  `score = 100 * (0.60 * 必选槽位覆盖率 + 0.25 * min(1, 照片数/模板建议数) + 0.15 * 画幅匹配比例)`
  排序键：`score` 降序 → 必选覆盖数降序 → 版本号降序 → `template_id` 升序；输出 `rank` 1..N。
- 每条推荐包含 `reasons`（中文理由）、`missing_hints`（`kind` 为 `slot`/`photo_count`/`slot_tags`，明确提示如“缺少菜单/价格槽位素材：请上传一张菜单/价格照片并标记 slot=menu”“缺少原片/照片不足：当前 0 张，模板建议至少 3 张”）、逐槽 `slots`（`candidates` 为本店真实照片 sha256）。
- `original_preview` 只引用本店真实上传照片（`url=/api/shops/{id}/photos/{sha256}/content`）：`has_video:false`、`video_status:"not_available"`、`video:null`、`video_note` 明确说明无视频素材且未接入视频能力，不伪造视频或原片。
- 顶层与每条推荐/预览均含 `has_video:false`、`video_status:"not_available"`。

## 与 `contracts/openapi.json` 的差异

仓库基线契约为 0.2.0，仅定义了 13 个 `/v1/*` 接口，没有店铺/照片/模板/本地预览接口。

1. **本任务实现范围**：实现 `/v1/upload`、`/v1/recommend`，以及新增的本地 `/api/*` 接口、健康检查与静态 `/web/*`。其余契约接口（`/v1/preview`、`/v1/playback`、`/v1/confirm`、`/v1/batch`、`/v1/status`、`/v1/retry`、`/v1/cancel`、`/v1/review`、`/v1/deliver`、`/v1/download`、`/v1/revoke`）不在 BE02 范围，访问返回 `501 NOT_IMPLEMENTED`。
2. **`/v1/upload`**：请求字段与 200 响应 `{trace, assetHash}` 完全按契约。差异：
   - 增加契约未列出的状态码：`404 NOT_FOUND`（store 不存在）、`413 TOO_LARGE`（超限；`docs/data.md` 写的是 422）、`415 UNSUPPORTED_MEDIA`（非 JPEG/PNG/解码失败；契约写 422）、`400 INVALID`（畸形 multipart）。除 JPEG/PNG 外还接受真实 WebP。
   - `Idempotency-Key` 按契约必需；同键异体返回 409；同体回放返回首次响应体。
   - 校验 `expiresMs` 不得早于当前时间；`grant` 仅记录，未接入真实商用凭证/权利/肖像同意审核与 EXIF 去定位。
   - 鉴权采用本文件“开发鉴权约定”，不是真实 session bearer。
3. **`/v1/recommend`**：请求字段按契约；响应保留契约必需字段（顶层 `trace`、`matches`；match 的 `originalId`、`originalVersion`、`sourceHash`、`templateVersion`、`reason`、`original`、`slots`，且 slot 仅 7 个契约字段 `slot/startMs/endMs/required/available/missingReason/candidates`）。差异：
   - 为满足无视频标记与缺项说明，**新增了字段**，这与契约的 `additionalProperties:false` 不一致（已明确记录为偏离）：顶层 `has_video:false`、`video_status:"not_available"`、`video_note`、`original_preview`、`missing_hints`、`photo_count`；match 额外 `template_id`、`template_name`、`rank`、`score`、`reasons`、`covered_slots`、`missing_slots`、`missing_hints`、`duration_ms`、`aspect_ratio`、`has_video:false`、`video_status:"not_available"`。
   - `industry` 仅接受 `火锅`/`hotpot`/`huoguo`（忽略大小写），其他 422；`photos` 中 hash 必须属于该店，否则 422；畸形 JSON 返回 400（契约未列 400）。
   - `slots[].startMs/endMs` 取模板时间轴（左闭右开），`candidates` 为该槽位已上传照片的 sha256 列表（可为空）。
4. **本地 `/api/*`**：契约中不存在，属于本任务新增的本地开发接口；错误体比 `/v1/*` 多 `message`/`details`。
5. **静态 `/web/*`**：契约未定义；只读 `apps/web/`，不暴露数据目录，路径穿越返回 403/404。

## 测试与实测

```sh
# 自动化单元 + 集成测试（19 个用例，临时数据目录 + 随机端口 127.0.0.1）
python -B services/api/tests/test_api.py -v

# 启动真实服务并发送真实 HTTP 请求，打印实际状态码与响应片段（55 个请求）
python -B services/api/tests/manual_http_check.py

# 参数帮助
python -B services/api/server.py --help

# 仓库既有基线检查（不受本任务改动影响）
python -B tests/check.py
```

实测摘要（详见 `manual_http_check.py` 输出）：
- 正常：`GET /health` 200；`GET /api/templates` 200（4 个模板）；`POST /api/shops` 201；重复同键 201 同 id；`GET /api/shops/{id}` 200；PNG/JPEG/base64 上传 201；下载 200 且字节/sha256 一致；`GET /web/README.md` 200；推荐 200（3 张槽位照片时 `hotpot-classic` 排第 1、score 100.0；`hotpot-promo` 缺 `menu` 并给出 slot=menu 提示）；`original_preview` 下载 200；`/v1/upload` 200 `{trace, assetHash}`；`/v1/recommend` 200。
- 异常：无凭证 401；缺 name/非法 category/缺 file/假图片/缺幂等键/sha256 不符 422；畸形 JSON 400；伪装 JPEG（.jpg + `image/jpeg` 但字节非图片）415；PNG 魔数 + 垃圾 415；超过 200000 字节上限 413；不存在店铺 404；跨店读写/错误 token 403；跨店 photo sha 404；静态 `../`、`%2e%2e`、`..%5c`、双重编码、绝对路径均 403 且不泄漏任何文件；`POST /web/README.md` 405；非 `/web` 路径访问仓库文件 404。

## 未实现项与已知限制

- 未实现契约中的预览/播放/确认/批次/状态/重试/取消/审核/交付/下载/撤销接口（BE02 范围外）。
- 未接入视频生成、视频播放、视频原片或任何真实媒体处理；所有推荐/预览明确 `has_video:false`、`video_status:"not_available"`、`video:null`。
- 未做 EXIF/定位信息清除、真实商用凭证/授权链校验、人物肖像同意审核、429 限流与 503 重试退避；`/v1/preview` 等所需的快照/版本事务未实现。
- 本地鉴权 token 明文存库；SQLite 单写者架构仅面向本地开发/测试。
- WebP 校验为结构校验（未用真实 WebP 夹具做端到端测试，端到端覆盖 PNG/JPEG）。
- 用量：本任务未调用付费 API、GPU 或下载模型；实际额度消耗未知或 0 可见（无外部计量）。
