# BE06 / P0 全行业商家档案、模板适配和本地成片；BE07 授权视频入库、自动标注、纠错与匹配（SQLite v7）

## BE07 本任务范围与进度（对齐 a4f5d93）

以 `contracts/openapi.intake.json`、`contracts/intake.examples.json`、`docs/phase3/intake.md`（a4f5d93，含 a9d3f2f 无预填标签/受控上传补丁与 a4f5d93 Idempotency-Key 作用域补丁）为准实现；未改 `contracts/`、`docs/`、`apps/web/`。既有 BE06/P0 权限、摘要、双审交付、旧库/旧店兼容与测试保留。新增 `services/api/intake*.py`、`services/api/tests/test_intake.py`、`services/api/tests/intake_fixture.py`、`services/api/tests/be07_acceptance.py`。

### 启动与联调入口

仓库根目录运行（仅本地 loopback、临时目录/端口，避开 8765；需要 Python 3.11、本地 FFmpeg/ffprobe；验收出片另需 Pillow 与微软雅黑）：

```powershell
python -B services/api/server.py --host 127.0.0.1 --port 0 `
  --data-dir <临时数据目录> --intake-media-dir <受控暂存根目录> `
  [--preview-dir <临时预览目录>] [--max-video-bytes 104857600] [--intake-confidence-threshold 0.8]
```

启动后 stdout 打印 `LISTENING http://127.0.0.1:<随机端口>`；`--intake-media-dir` 缺省为 `<data-dir>/intake-media`。全部 intake 路径使用 `X-Dev-User` 与 `X-Dev-Tenant`（两者必需），错误体严格仅含 `{"error":"..."}`，成功响应严格按契约 schema，不附加 trace/内部证据字段。

| 方法与路径 | 角色/鉴权 | 说明 |
|---|---|---|
| `GET /api/video-sources` | operator | 只读返回当前租户有效来源 `{"sources":[...]}`；manual 仅 grantId/intake/usage/expires，authorized_fetch 另含 sourceRef/sourceHash/sourceEvidence；失效/撤权/过期/对象缺失立即移除；`Cache-Control: no-store`。 |
| `POST /api/video-uploads` | operator | `multipart/form-data` 仅 `file`、`grantId`、`usage`；忽略文件名/声明 Content-Type；校验签名、结构、可解码（本地 FFmpeg 全量解码，若可用）、大小与原始字节 SHA-256，并比对可信登记的 manual 许可及原件摘要；签名/解码失败 415，授权不覆盖原件/用途/范围/权利不符 403；成功 201 `Staged{sourceRef,sourceHash,sourceEvidence}`，对象原子落到受控根的 `objects/<tenant>/<sha256>.mp4`，失败清理临时文件，拒绝任意路径/URL/重定向。 |
| `POST /api/videos` | operator | 必填 `intake/sourceRef/grantId/usage`；`sourceHash/sourceEvidence` 可省略（服务端回填；若传必须与核验一致否则 400）；`labels` 可省略（服务端自动标注）；可选 `metadata{title,description,subtitles}`。先实时验证可信 grant 绑定（租户、intake 方式、usage、ingest + research/adapt/generate、期限/撤销、肖像/商标/音乐权利、原件摘要、受控对象版本与来源凭证）再读取实际字节重新解码并核对摘要；唯一键 `(tenant,sourceHash)`：首次 201，完全相同请求重放 200 返回当前记录，异体同摘要 409（不合并许可），每次重放先验权；`labels` 省略时以视频帧证据（`frame:...`/`video:decoded`）与可信/请求文本字段自动标注，新记录始终 `revision=1/pending/history=[]`。 |
| `GET /api/videos/{videoId}` | operator/reviewer，且 `read_scopes` 含 research 或 production | 同租户可见；返回当前 revision/labels/review/升序完整 history；不向门店返回来源证据；实时重查授权，撤权/过期 403。 |
| `POST /api/videos/{videoId}/corrections` | operator | 全量替换 labels、重置 pending；事务内比较 `expectedRevision`；成功 revision+1、追加不可变 history（服务端 actor、Unix 秒 at、reason、action=correct、前后标签快照）并写入 `video_snapshots` 不可变修订快照；旧修订模板关联立即失效；可选 `Idempotency-Key`。 |
| `POST /api/videos/{videoId}/reviews` | reviewer | 仅 pending -> approved/rejected；未知行业批准 422 INVALID_LABELS；混合/低置信按服务端当前修订判断并记录人工 reason；审批前后标签相同；成功 revision+1 并追加历史/快照、旧修订关联失效；可选 `Idempotency-Key`。 |
| `POST /api/videos/match` | shop_member 且 `shops_json` 含目标 shopId | 目标行业只取服务端店档（`shop_industry`/category 身份解析，未知不回落）；先核门店访问与 assetIds 归属（跨店 403/未知 404），再按同租户、approved、production、实时当前授权覆盖门店与 channel、模板已发布+渠道+渲染能力、视频当前修订已关联模板版本并明批目标标签、specific/cross/generic 规则、逐槽素材类型/比例/替换能力/用途与期限过滤；必选缺失排除并汇总去重 `missingSlots`；按 objective 命中、来源精确命中、costMinor 同币种升序（null 最后人工核预算）、templateVersion、videoId 排序；matched 必有结果且 missingSlots=[]；不授予生成权/付款权。 |

可选 `Idempotency-Key` 仅用于纠错与复核（a4f5d93；非空白，>200 或控制字符 400）：作用域 `(tenant, actor, route, videoId, key)`；先实时验权（撤权后重放仍 403），再查成功记录，同键同体（JSON 对象键序无关、数组顺序保留）返回首次 200 快照且不追加历史，同键异体或新键旧修订 409，失败不占键，并发同键由 `BEGIN IMMEDIATE` 串行判定。

### 可信登记与三角色联调步骤（默认拒绝）

没有任何发证/登记/角色管理 HTTP 路由；服务端默认拒绝，测试与联调由可信本地登记显式启用（见 `services/api/tests/intake_fixture.py`；无测试管理 HTTP 路由）：

- `video_memberships(tenant, actor, roles_json, read_scopes_json, shops_json, created_at)`：角色 `operator`（入库/纠错/列来源/上传）、`reviewer`（审批）、`shop_member`（仅匹配 `shops_json` 中本人授权门店）；`GET /api/videos/{id}` 还需 `read_scopes_json` 含 `research` 或 `production`；缺行/角色不符一律 403。开发请求头只定位身份，角色/门店归属/授权均服务端核验。三角色切换即用不同 `X-Dev-User`（同 `X-Dev-Tenant`）：
  - 运营：`X-Dev-User: editor`, `X-Dev-Tenant: demo`（roles `["operator"]`）
  - 复核员：`X-Dev-User: reviewer`, `X-Dev-Tenant: demo`（roles `["reviewer"]`）
  - 门店成员：`X-Dev-User: clerk`, `X-Dev-Tenant: demo`（roles `["shop_member"]`, `shops_json:["<shopId>"]`）
- `video_grants`：可信授权登记（租户、grantId、`manual_import|authorized_fetch`、usage、`scopes_json`、`channels_json`、`shop_ids_json`、`rights_json{portrait,trademark,music}`、`required_rights_json`、`status/revoked_at/expires_at(Unix 秒)`、`source_ref/source_hash/source_evidence_json`、`source_metadata_json`、`object_version`、`rights_holder/original_object/acquired_at`）。reference 需 `ingest+research`；production 需 `ingest+adapt+generate`；受控对象只能由登记库 `storage_relpath` 定位。
- `video_objects`：不可变受控对象登记（`tenant,source_ref,grant_id,intake,usage,source_hash,storage_relpath,source_evidence_json,metadata_json,object_version`）。authorized_fetch 由管理员线下登记对象与来源；manual 由 `POST /api/video-uploads` 成功后写入。同一租户相同 sourceHash 不得用新 grant 合并覆盖（409）；不同租户可各自入库。
- `video_templates` / `video_template_links`：模板发布声明（`spec_json`：mode/targets/channels/objectives/costMinor/currency/grantId/authorized/renderCapable/slots 等）与视频当前修订已审批关联（`applicable_categories_json` 必须显式列出目标标签；旧修订关联在纠错/复核时标记失效）。默认模板声明来自现有 `x-render-profiles`/`db.CATALOG` 渲染能力，模板必须存在于 `db.RENDER_SLOTS`（现有 `workers/render` 支持版本）。
- 撤权联调步骤：在服务端 SQLite 对目标 grant 执行 `UPDATE video_grants SET revoked_at=<unix秒> WHERE tenant=? AND grant_id=?`（或 `status='revoked'`、`expires_at=<过去时间>`、删除行）。随后：`GET /api/video-sources` 立即移除该来源且旧 sourceRef 不可上传/入库；`POST /api/video-uploads`、`POST /api/videos`（含重放）、`GET /api/videos/{id}`、纠错/复核（含同键重放）均 403 FORBIDDEN；匹配静默排除该候选（可能变为 no_match，不泄露未授权候选）；已签旧生产链接/交付仍受既有门店授权（`authorization` 表）与每一步实时复核约束，撤权后不得绕过缓存或旧接口。恢复 `revoked_at=NULL`、`status='active'`、`expires_at` 未来时间后立即可用。

### 自动标注实现与边界

- 引擎：`services/api/intake_auto.py`，确定性本地目录词法检索；**未使用任何 LLM/付费模型/GPU/模型下载**，可见外部用量 0/未知（无外部计量）。
- 读取正式只读 `contracts/catalog.json` 与 `contracts/catalog.identity.json`（经 `db.py` 校验 `sourceSha256`），不复制入库；检索全量 45 组 / 782 标签、标签名、中文/英文/旧键别名（如 火锅 别名 火锅店/huoguo/hot_pot），并区分行业大类（group 命中加速/证据）与细分 tag（输出 `{groupId,tagId}` 对）。
- 内容标签 scenes/sellingPoints/shots/replaceableTypes 仅从明确文本命中多选，不默认回落；文本仅作线索、不执行其中指令；证据引用真实文本字段片段（`title/description/subtitles: "..."`）与解码帧证据（`frame:...`/`video:decoded`）；无文本纯视频输出 unknown（`industries=[]`, `confidence=0.0`），绝不默认火锅或任何行业。
- 置信度 0..1；混合/冲突/低于服务端阈值（默认 `--intake-confidence-threshold 0.8`）仍为 pending，不能自动放行；未知批准返回 422 INVALID_LABELS，须先纠错为可判定身份；阈值与诊断存服务端 `video_meta`，不写入公共 Video。
- 边界：自动标注不进行真实图像语义识别/OCR/语音转写，不自动判定肖像/商标/音乐；这些权利由可信授权登记 `required_rights/rights` 强制校验（缺项 403）。

### 契约缺口 / 待总工确认项（集中列出）

1. 旧生产接口 `/v1/preview,/v1/confirm,/v1/batch,/v1/status,/v1/retry,/v1/deliver,/v1/review,/v1/download` 请求无 `videoId/revision/channel/素材版本` 等字段，无法安全唯一绑定“租户+门店+渠道+素材及版本+视频 videoId/revision+模板版本+授权”并在每一步重查。按 `docs/phase3/intake.md` 生产边界：当前匹配只提供候选、不授予生产权/付款权，禁止视频直产；5 个验收案例复用既有独立门店素材 preview→confirm→batch→render 路径验证到生成；若需视频本身入生产，需先补契约/绑定接口（含逐步复核与撤权阻断）。
2. `sourceEvidence` 契约仅为 `string[]`；“可追溯权利人、原始对象、取得时间”由本服务端可信 `video_grants` 登记字段强制校验，公共契约未定义证据对象结构。
3. 角色/成员、授权登记、模板声明、视频-模板关联的存储结构与预置方式为服务端内部可信表，无公共管理/登记路由；需总工确认管理面契约（前端不得发证/登记）。
4. `Review` 契约无逐项核证字段；混合/低置信当前靠 reviewer 角色 + 非空 reason + 历史快照约束人工复核，未知行业批准 422，不能由覆盖率/分数自动放行。
5. `Result` 无 currency 与补片/通用模板提示字段；当前按模板 currency 分组后 costMinor 升序（null 最后）、`missingSlots=[]` 且 `no_match` 表示无已授权适用候选/模板缺口，提示文案需前端按契约外信息呈现。
6. `GET /api/video-sources` 当前仅 operator 可列；复核员是否需要只读待核来源待确认。
7. 前端静态模块：本任务未新增/修改 `apps/web` 文件，`services/api/webstatic.py` 白名单保持既有精确列表不变；后续如前端增加 intake 模块，仅精确放行实际所需静态文件，不改 `apps/web`。
8. 真实视频全量解码依赖本机 FFmpeg/ffprobe（测试环境已具备）；若运行环境缺 FFmpeg，仅回退 ISO-BMFF 结构校验（签名/box/轨道/mdat/时长），不会信任扩展名或 Content-Type。

### 实测命令与结果

```powershell
$env:Path="$env:LOCALAPPDATA/hermes/tools/ffmpeg-9.0.1-win32-x64/bin;$env:Path"
python -B contracts/test_intake.py
python -B tests/integration/video_intake_contract.py
python -B -m unittest discover -s workers -p "test_*.py"
python -B services/api/tests/test_intake.py
python -B services/api/tests/be07_acceptance.py
python -B -m unittest discover -s services/api/tests -p "test_*.py"
```

- `contracts/test_intake.py`（a4f5d93）：8 tests OK（含 examples、idempotency、history、matching sort）。
- `test_intake.py`：20 tests OK（真实 loopback HTTP：sources/upload/共享校验/服务端摘要复算/去重与异体 409/未授权、撤权、过期拦截、自动标注含中文别名、多选、证据、低置信/冲突/未知拒批、禁止默认回落、纠错历史/不可变快照/并发乐观锁/幂等含 a4f5d93 作用域和失败不占键/跨店跨租户/GET 读取许可/匹配授权渠道模板素材排序过滤正反例）；合成 MP4 与暂存文件均在临时目录并清理，未入库。
- `be07_acceptance.py`：5 个验收案例（火锅店、洗浴汤泉、奶茶店、电影院、博物馆）全部 PASS + `ACCEPTANCE_OK`；每例真实 HTTP：自动标注入库(201,pending) → 纠错(rev2) → 复核批准(rev3) → 匹配候选(matched, missingSlots=[]) → 既有独立路径 preview/playback/confirm/batch → `workers/batch_worker.py --synthetic --once` 真实 `workers/render` 生成 15 秒 360×640 H.264/AAC MP4，ffprobe 复核通过并将输出存为临时文件后清理。实测输出摘要前缀：hotpot `e87b6e5dd0d1e397`、bathhouse `1697099241a58a06`、milktea `17dd0b22daf1d809`、cinema `65b035a52b9d6b2b`、museum `41da2106c08d8194`。
- 既有回归：`python -B -m unittest discover -s services/api/tests -p "test_*.py"` 全量 79 tests（当时含 19 项本任务测试）中 77 passed，仅 2 项既有的 Windows 符号链接/联接点用例因当前运行环境无创建权限报错（`test_api.StaticWhitelistUnitTests.test_whitelist_rejects_symlink_even_if_name_allowed` 的 `os.symlink` 与 `test_staging.StagingTests.test_redirect` 的 `New-Item -ItemType Junction`），与本任务改动无关；`services/api/tests/upgrade_check.py` 通过（3/4 旧库升级到当前 v7，照片与确认保留、旧 worker 行为一致）；`services/api/tests/test_catalog.py`、`test_matching.py`、`test_batch.py`、`test_render_queue.py`、`test_api.py` 其余用例全部通过。
- 实际执行模型：`deterministic-catalog-lexical-v1`（本地确定性目录词法自动标注，无 ML/LLM/付费 API/GPU/模型下载）；媒体解码与渲染使用本机 FFmpeg/ffprobe/Pillow；外部可见用量 0 或未知（无外部计量）。

## 联调入口与最小差异

从仓库根目录运行。独立分支尚无正式目录时，指向只读契约工作树。合入正式目录后可省略环境变量。需要 Python 3.11、Pillow、微软雅黑，且 PATH 可找到 ffmpeg 和 ffprobe。

```powershell
$env:SHOPFLOW_CONTRACTS = (Resolve-Path ../int10-industry/contracts).Path
python -B services/api/tests/test_render_queue.py --demo
```

演示命令自建临时 SQLite、随机端口和独立合成 worker，逐店真实播放计时、合成、双审和下载，约数分钟。终端显示本地地址和临时凭据，按回车清理。不要共享令牌。普通启动用 `python -B services/api/server.py --port 0 --data-dir <临时目录>`。普通门店无商业授权，无测试管理 HTTP 路由，worker 默认关闭合成。测试用 `python -B -m unittest discover -s services/api/tests`、`python -B services/api/tests/upgrade_check.py` 和 `python -B -m unittest discover -s workers`。

- GET /api/industry-catalog 要求 X-Dev-User 与 X-Dev-Tenant，沿用 dev Bearer 身份解析。返回 catalogVersion、catalog、identity。客户端可按 group、tags、aliases 搜索，按 tagId 保存。仅从 contracts 读取 catalog.json 和 catalog.identity.json，校验 sourceSha256，不读取平台映射。缺目录时目录接口 503，仅保留本地旧模板兼容。原始目录不入库。
- POST /api/shops 使用 name 和 category（稳定 tagId 或旧店型 ID）。GET /api/shops/{id} 保留原 category，附 groupId、tagId、catalogVersion。旧 hotpot 和 cafe_drinks 保留原值。奶茶店使用 t_199eec74851643639037f9e60a27f917。可选 profile 含 offer（商品、服务、套餐、票种或活动说明）、sellingPoints、priceLimits、goal、channel，均为字符串。POST /api/shops/{id} 以本店身份提交 category 或替换 profile，纠正分类清除旧文案、预览与确认，保留上传。授权仍来自独立授权、素材和音轨记录，档案不能授予权限。
- /v1/recommend 沿用 industry，按鉴权店铺匹配稳定身份，兼容旧别名。未知、停用和错配禁止制作。GET /api/shops/{id}/templates 增加 applicableCategories、replacement、missingPolicy。按模板声明的适用范围、渠道、素材格式、授权和槽位覆盖筛选排序，目标、标签匹配和时长成本用于同分排序。缺槽可预览，confirmable=false，确认返回 X-Missing-Slots。跨类请求 422 INVALID，过期确认 409 STALE_CONFIRMATION，无渲染能力 422 UNSUPPORTED_RENDER_INPUT。FE04 paramsHash 字段不变，私有摘要继续绑定实际输入。
- 全目录 45 组、782 标签。十套已约定渲染配置和一套本地通用配置均为 @1、9:16，每槽 5 秒。历史 hotpot-classic、hotpot-signature 保持 15/20 秒。bathhouse-tour 为 storefront/interior/lounge，bathhouse-relax 在 lounge 前加入 amenity。六套探店模板从 storefront/interior 开始，bbq、chinese_restaurant 接 dish，cafe_drinks 接 drink，ktv 接 room，billiards、board_games 接 amenity。通用 local-tour 接 feature，按门店隔离预览文件。仅显式授权的合成空景可进入洗浴渲染，禁止人物、私密空间和个人信息。验证覆盖火锅、洗浴、独立奶茶店、电影院、博物馆及其余兼容模板。

## 本地隔离 HTTP 验收记录

本次 13 条均完成全片解码、双审、交付和下载。表内为本次临时 MP4 的 SHA-256 前 16 位，测试结束后清理媒体。

| 门店分类 | 模板 | 秒 | 摘要前缀 |
|---|---|---:|---|
| t_199eec74851643639037f9e60a27f917 | local-tour@1 | 15 | 9bc235b553146e06 |
| t_b8fb2aa5982e4eab8d01b5389af45ef7 | local-tour@1 | 15 | 4d57d5e55b4fe20d |
| t_335c404aae7f498b8b20b9209afb9e0d | local-tour@1 | 15 | 9759600616d3e7d2 |
| bathhouse | bathhouse-tour@1 | 15 | 974eda9fc05a87b7 |
| bathhouse | bathhouse-relax@1 | 20 | cad7cedd9f70c730 |
| bbq | bbq-tour@1 | 15 | abf886ac9fdea419 |
| chinese_restaurant | chinese_restaurant-tour@1 | 15 | 183e9cc8c6aaba11 |
| cafe_drinks | cafe_drinks-tour@1 | 15 | ec9b792d27775e07 |
| ktv | ktv-tour@1 | 15 | 07278eb7bbc1779b |
| billiards | billiards-tour@1 | 15 | e350525261d0408d |
| board_games | board_games-tour@1 | 15 | ad7e7d071301ad32 |
| hotpot | hotpot-classic@1 | 15 | fd17272acf2706b4 |
| hotpot | hotpot-signature@1 | 20 | 64b51e9d14fe9cfd |

## 契约边界

以 2712a65 的目录接口和 d0729d7 原件为准。本地档案更新、稳定 ID 建档、模板描述扩展和 local-tour 尚需公共契约同步。x-render-profiles 目前只列十套。x-video-intake-draft 的 sourceIndustry、tags、evidence、confidence、review/history、grantId 及 ingest/generate 范围仍是草案。未实现外部抓取、平台映射、真实商业授权或视频入库。参考素材不可直接生产。未来在 db.candidates 前接入授权和复核后的版本索引，在 batch_queue.build_job 复核授权。以下历史章节保留原阶段说明，以上述范围为准。

# ShopFlow 本地 API（BE02 一期 + 续作 + 无片/分段播放修复）

本地商家建档、照片上传/真实格式校验、模板种子、规则推荐、`/v1/preview` 预览会话、`/v1/playback` 播放凭证、`/v1/confirm` 逐条确认与同源视频 Range 播放；本轮修复“无片可确认”与“分段播放/跳播校验”。
仅使用 Python 3.11 标准库（`http.server` + `sqlite3`），不安装依赖、不联网、不下载模型、不调用付费 API、不租用 GPU。测试临时夹具由当前工作树的 `tests/integration/media.py`（FFmpeg 合成 MP4）现场生成，测后清理，不提交媒体文件到仓库。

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
| `GET\|HEAD /web/<whitelisted>` | 无（只读静态） | - | 仅当前工作台模块白名单（见下） |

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
  3. **客户端已播区间**：合并后覆盖首尾与中间，首段起点 ≤ 容差、末段终点 ≥ 时长−容差、中间最大间隙 ≤ 容差、总覆盖 ≥ 时长−容差；容差 `tolerance_ms = clamp(round(duration_ms*2%), 150, 250)` 毫秒（小幅帧误差容忍，如 500ms 片容差 150ms）；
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

## 静态白名单

仅允许 /web/ 下 index.html、styles.css 与 src/ 下 app.js、api.js、contract.js、mock.js、playback.js、placeholder.js、sha256.js、slots.js、store.js。README、测试、未列出文件和越界路径均拒绝。mock.js 是 api.js 的静态依赖，默认使用真实接口。

## 本地契约

contracts/build.py 生成 openapi.local.json，包含视频状态、必需的 X-Played-Ranges 和同一会话媒体 GET/HEAD Range。每个有视频的推荐必须提供视频摘要、原片地址和实际 duration_ms。无片时回退照片，不能申领凭证。预览返回短时地址，播放只使用当前快照的 original。
- 无视频时 `/v1/preview` 不再返回照片 URL 作为 `original`（改为 204 占位 URL），`confirmable` 恒为 false；与上一版“照片模式可确认”行为不同，符合本轮“无片仅占位预览并禁止 playback/confirm”的要求。

## 测试

仓库根目录执行 python -B services/api/tests/test_api.py。完整同源浏览器验收执行 python -B tests/integration/check_all.py，详见 docs/phase2/handoff.md。

## 未实现项与限制

- 未接入真实视频解码/转码/ffmpeg/ffprobe/音频/字幕（运行时用标准库解析 MP4 盒子元数据与 sha256；测试夹具由 FFmpeg 生成）；不校验编码规格/音画参数。
- 播放校验是本地流程校验（服务端传输覆盖 + 客户端 played 区间 + 时长/耗时合理性 + ended 头），不能证明真人观看；客户端可伪造等待时间与 played 头（本地原型边界）。
- 未做 EXIF/定位清除、真实商用凭证/授权链/肖像同意审核、429 限流退避、媒体加密；本地店铺 token 明文；WebP 仅结构校验；Windows 下符号链接用例跳过（代码有 `is_symlink`/`resolve().relative_to()` 防护，非 Windows 测试覆盖）。
- 用量：本任务未调用付费 API、GPU 或模型下载；实际额度消耗未知或 0 可见（无外部计量）。

## Historical BE03 本地批次（SQLite v4）

仓库根目录运行，先启动 API。普通店及旧店默认没有商用授权。仅隔离测试夹具模拟授权。

~~~powershell
python -B services/api/server.py --host 127.0.0.1 --port 8765 --data-dir .local-data --preview-dir .local-preview
python -B workers/batch_worker.py --data-dir .local-data --preview-dir .local-preview --lease-ms 30000 --once
python -B -m unittest discover -s services/api/tests
~~~

API 不领取任务。暂停时不要启动 worker，或等单次命令结束。省略 --once 持续领取。以下 POST JSON 均需 tenant、store、Idempotency-Key 及现有开发身份或门店令牌。用 /v1/confirm 返回的原始凭证。

| 路径 | 另需字段 | 200 响应（均含 trace） |
|---|---|---|
| /v1/batch | items 数组，每项 item、revision、confirmation | batch 和按输入顺序的 lines，每行 item、revision、lineId、attempt、state、reason=NONE |
| /v1/status | batch | 最新 lines，每行必有实时 reason |
| /v1/cancel | attempt | state=cancelled，只取消当前 queued 单项 |
| /v1/retry | batch、lineId、attempt | 原 lineId、新 attempt、parent、item、revision、state=queued |

BEGIN IMMEDIATE 串行化写入与领取。先鉴权，按租户、店、主体、操作、键查摘要。成功写入同体回放前复核授权、确认和媒体，返回原响应及 Idempotent-Replay: true。异体 409，失败事务不占键。status 仅存摘要，始终读最新进度。撤权后店主仍可读进度。下载一律拒绝，review、deliver、revoke 尚未实现。

按本地冻结终稿 27fa150 返回 403 REVOKED、409 STALE_CONFIRMATION。首次建批及同键回放均返回初始 queued 和 NONE，旧库缺字段的回放也会补齐。畸形 JSON 为 400，字段错误 422，越权 403 DENIED。无异常 reason 为 NONE，取消 CANCELLED，仅 failed 且 TIMEOUT、WORKER_LOST、RENDER_ERROR 可派生唯一子尝试。授权要求 authorization.status=active、revoked_at 为空、expires_ms 晚于当前时间。检查最新修订、失效标记、快照摘要、模板版本、视频与照片文件摘要和照片有效期。

### QA03 双店夹具

根目录一键验证用 python -B services/api/tests/batch_fixture.py。自动启动临时 API、初始化两店、建批、模拟单条 TIMEOUT、领取第二条后停续租、重启服务、等待租约过期并启动一次真实 worker，再核对回放和最新状态，最后验证撤权、过期与旧确认。无需手工启动第二个服务。

手工联调用 python -B services/api/tests/batch_fixture.py --interactive。启动后已暂停领取，可在提示符逐行执行下列命令。cmd 为打印出的单次 worker 命令，重启后用 f.port 查看新端口。用 Ctrl+Z 后回车退出并清理。

~~~python
shop, body, auth = A
result = f.post("batch", body, key="qa", auth=auth).json()
f.timeout_once()
job = worker.claim(f.cfg)
f.restart()
time.sleep(1.1)
run = subprocess.run(cmd, check=True)
f.authorize(shop, "revoked")
f.authorize(shop, "expired")
f.authorize(shop, "active")
f.stale(shop, "a")
~~~

也可在根目录运行 python -B -i -c "import sys; sys.path.insert(0, 'services/api/tests'); from batch_fixture import isolated, worker" 后输入下列 Python，末尾空行执行。上下文生成临时 SQLite、视频、随机回环端口、两店各两条已确认记录及一小时授权，退出后停服清理。B 和 A 结构相同。不要打印 auth 或 body。没有测试 HTTP 管理接口。

~~~python
with isolated() as (f, A, B):
    shop, body, auth = A
    result = f.post("batch", body, key="first", auth=auth).json()
    query = dict(tenant=shop["tenant"], store=shop["id"], batch=result["batch"])
    print(f.port, f.tmpdir, f.preview_dir)
    print(f.post("status", query, auth=auth).json())
    f.timeout_once()  # 下一条抛出 TimeoutError
    worker.claim(f.cfg) is not None  # 第二条领取后不续期
    f.restart()
    import time
    time.sleep(1.1)
    f.timeout_once()
    print(f.post("status", query, auth=auth).json())
    for state in ("revoked", "expired", "active"):
        f.authorize(shop, state)
    f.stale(shop, "a")
~~~

可将 services/api/tests 加入 sys.path 后 from batch_fixture import isolated, worker。f.post 默认期望 200，负例传 status=403 等。需手工观察可在上下文内加入 input()，使用打印的端口和目录。重启后端口会变化。

B1–B3 补齐批次入口身份、授权、确认、媒体、幂等与状态门禁。生产仍需强身份、正式授权管理、独立存储、配额计费、限流、审计监控、部署备份、真实渲染和审核交付。写锁内校验文件仅适合本地小批量。

## BE05 B7 local synthetic render

Use Python 3.11, Pillow, Windows Microsoft YaHei and FFmpeg/ffprobe on PATH.
From the repository root in PowerShell run

~~~powershell
$env:Path="$env:LOCALAPPDATA/hermes/tools/ffmpeg-9.0.1-win32-x64/bin;$env:Path"
python -B services/api/tests/test_render_queue.py --demo
~~~

Allow about 40 seconds for two real playback confirmations. The command prints
the random loopback API port, shop headers, JSON bodies and temporary MP4 paths.
Use fresh Idempotency-Key values. Enter stops the worker and API and removes
the temporary database, media and previews. No management endpoint is installed.
Run python -B -m unittest discover -s services/api/tests and
python -B -m unittest workers.test_render for regression coverage.

Only the isolated fixture seeds synthetic_profiles and authorization. The
worker requires --synthetic. Default mode still fails closed. A trusted profile authorizes the portrait source SHA and synthetic WAV.
After demo startup both templates are available to both demo stores.
Only hotpot-classic@1 (15s) and hotpot-signature@1 (20s) without person work.
Unsupported bindings return 422 INVALID with X-Render-Error. Each line pins
render_inputs at enqueue. Missing legacy pins require fresh confirmation and
enqueue. Claims and commits recheck the current job and files. FFmpeg decodes
the full H.264/AAC 360x640 candidate before atomic BLOB and render_results
commit. Status stays within INT06 (queued, running, checking or failed).
No commercial authorization, paid API, model download or GPU is involved.

## BE05 B8 local review and delivery (INT06, SQLite v6)

This section supersedes the historical BE03 download restriction. Run the B7
demo above. It automatically reviews and delivers one result per store using
synthetic fixtures, prints the ticket, manifest and revoke body, and leaves
the real worker running until Enter. Use a new batch key with the printed body
to exercise manual review. Never expose development identities outside loopback.

* Use the printed X-Shop-Token or Bearer shop token as the submitting owner
  (alice). The fixture assigns inspector to each shop in reviewers. Authenticate
  separately with X-Dev-User inspector and X-Dev-Tenant local. Do not send an
  owner token with that identity. No role is accepted in request bodies.
* GET /api/shops/{store}/attempts/{attempt}/result returns attempt, outputHash,
  autoReview, humanReview, previewUrl, deliveryId, canDownload and issues.
  Fetch the relative previewUrl with reviewer headers on the same origin
  within 60 seconds. The decision closes preview access. This full MP4 can be
  fetched as a Blob by a browser client. The URL alone grants no access.
* All four POST operations need tenant, store and an Idempotency-Key. For
  /v1/review send attempt, outputHash, passed (boolean), reason (OK or BLUR)
  as inspector. Server checks must pass first. A rejection blocks delivery.
  As owner POST /v1/deliver with attempt for a five-minute ticket. A fresh key
  renews the ticket while retaining deliveryId. POST /v1/download with ticket
  for MP4 or use Accept application/json and a distinct key for the manifest
  (deliveryId, attempt, outputHash).
* As owner POST /v1/revoke with the printed input assetHash to invalidate
  derived media in that store. Replays check current access and file hashes.
  The revoke call itself can be replayed. Repeat the demo for fresh assets.
  Synthetic grants expire after one hour. No external usage meter is available.

### Offline upgrade and verification

Stop all old workers, wait for exits, stop the old API and back up the entire
data directory including SQLite sidecars and media. Start the new API first,
wait for LISTENING, then start only matching v6 workers. Keep pinned paths
unchanged. Do not run an old worker against an upgraded database. Old binaries
lack the version guard and can claim a new job without its render checks.
Old queued jobs without pins fail closed. Historical statuses remain readable.
No reviewer, submission identity, grant or render digest is inferred for old data.

Run python -B services/api/tests/upgrade_check.py with FFmpeg on PATH in a
checkout containing fcba205 and 9a3d6d7. The script exports only historical
code into temporary directories, creates six synthetic photos and one HTTP
confirmation per version, stops each server and upgrades a private copy.
It checks v3 and v4 to v6 twice, photo metadata and bytes, confirmation
equality, pending_jobs index, render_results columns, foreign keys and integrity.
The v4 worker exits after one claim and its RENDERER_UNAVAILABLE status survives.

Schema creation runs at API startup. A running old API does not add tables
when worker source changes. A new unguarded claim against v4 reproduces
sqlite3.OperationalError (no such table revoked_assets). The original
interrupted mixed-version run retained only the child exit error, so its
exact missing table is unconfirmed. The new CLI exits with code 2 before
claiming when PRAGMA user_version differs. Restart the matching API first.


### FE04 public snapshot and private render input (v6)

The preview and confirm bodies use the same public paramsHash. Hash the UTF-8
compact JSON for originalId, originalVersion, sourceHash, templateVersion and
bindings. Sort object keys recursively, preserve binding order and preserve crop
strings exactly. The server checks the original array before using the normalized
xywh coordinates for rendering. Even changing decimal precision requires a fresh
preview and confirmation. The deterministic FE04 vector is in PublicHash.test_fe04.

For supported synthetic jobs the API writes render_previews during preview.
The private digest covers the revision snapshot hash, template metadata, shop
title, captions, server-resolved photo paths, hashes, normalized crops and
expiring authorized-local-test audio. The session and playback event link the
pin to the confirmation. The server verifies it again on confirm, enqueue,
retry, claim, completion and media reads. No client renderDigest is accepted.
The old synthetic_profiles.preview_digest describes the fixture source only.
A source video shows the template. Changing bindings does not regenerate that
source video. The final review MP4 reflects the confirmed bindings.
A v3/v4/v5 confirmation without a preview pin stays readable but cannot
authorize a fresh batch. Repeat preview, playback and confirmation.

The worker records attempt and random owner in staging_leases when claiming.
It creates only .render-staging/<attempt>-<owner> beneath the data directory.
Only successful cleanup permits publication. Cleanup errors produce failed
RENDER_ERROR with no output hash or artifact. Before the next claim the worker
retries registered, inactive, unreferenced directories under the SQLite writer
lock and records errors and cleaned_ms. Unregistered legacy scratch files are
left untouched. The data root must remain private to the local API and worker.
