# ShopFlow 员工工作台（FE02 门店短视频制作 + FE07 视频入库与标签复核）

零构建原生前端（HTML + CSS + 原生 ES Module JS），无第三方运行时依赖。**默认直连同源真实服务**（对齐 `services/api`、`contracts/openapi.local.json` 与 `contracts/openapi.intake.json`），仅当 URL 显式携带 `?mock=1` 时才进入明确标识的模拟模式。

## FE07 视频入库与标签复核工作台（对齐契约 a4f5d93）

- 入口：顶栏下方「视频入库与标签复核」页签、制作页顶部入口卡片，或 URL `/web/index.html?view=intake`（可与 `?mock=1` 叠加）。
- 三步真实入库流程：
  1. 「拉取已授权来源」（`GET /api/video-sources`）：按当前身份展示有效 `grantId`、`intake`、`usage` 与到期时间；授权拉取项直接读取受控对象键，无来源时禁止提交。
  2. 手工项「上传并暂存视频」（`POST /api/video-uploads`，multipart `file` / `grantId` / `usage`）：本地预检后上传二进制，使用服务端返回的 `sourceRef` / `sourceHash` / `sourceEvidence`。
  3. 「提交入库并自动标注」（`POST /api/videos`）：默认省略 `labels` 由服务端同步自动标注，可选填 `metadata.title` / `description` / `subtitles`；也可取消勾选后按 45 组 782 标签（含 `aliases` / `active` / `legacy`）多选待核建议标签，绝不用门店行业填充。
- 参考与生产分离：`reference` 显著标黄并禁止生成/入批；`production` 也须复核通过且授权有效方可参与匹配。
- 自动标签、证据与置信度：展示 `labels` 的行业大类/细分、场景、卖点、镜头、可替换类型、`evidence` 与 `confidence`；`pending`、未知行业、混合行业或置信度 `<0.80` 均标黄警示。
- 多选纠正、幂等重试与复核：「提交标签纠正」全量替换 `labels` 并重置 `pending`；「复核通过」「复核驳回」仅允许从 `pending` 迁移（未知行业禁批，混合/低置信须勾选人工核证）。纠错与复核自动携带 `Idempotency-Key`：同一动作网络重试复用原键同体，修改内容、切换身份或目标自动生成新键。版本历史展示 actor、Unix 时间、理由与前后差异。
- 三角色权限（对齐 BE07 `27f053d`）：运营（`editor` / `operator`）拉取来源、上传入库与纠错；复核员（`reviewer`）回读与审批；门店成员（`clerk` / `shop_member`）仅在 `shops_json` 授权门店内匹配。遇 403 如实禁用对应操作，不越权伪造。
- 撤权 403 清屏与切换隔离（INT19）：`GET /api/videos/{id}` 返回 403 时立即移除旧视频卡片、清空详情/标签/版本历史 DOM、清空按店匹配结果与复用入口并记录撤权墓碑；纠错/复核 403 时先回读核实，若读取也 403 则立即清屏，仅角色无权但可读时保留可读详情并禁用对应按钮。切换角色或门店清空不兼容详情与匹配；素材加载期间禁用匹配按钮，直接进入 `?view=intake` 恢复门店会话时自动加载一次本店素材。
- 按店匹配与门禁：「按当前门店匹配」仅作适配参考，不授予生成权或付款权限；`no_match` 列出缺必选槽位及参考用途/待复核/已驳回/未授权/已撤权/行业不符原因。
- 浏览器回归：单元测试 `node --test apps/web/tests/unit.test.mjs`；零依赖 Chrome CDP 实测 `node apps/web/tests/intake.browser.mjs`，依次执行：1) `git archive` 只读提取 BE07 `27f053d` 至系统临时目录并挂载当前 `apps/web/` 静态文件，预置三角色与合成视频许可做真实联调（上传 201 引用入库、免填待纠正、授权拉取真实自动标注、纠错 r2/复核 r3 幂等键头、三槽位正向 matched、空店 no_match、撤权 403 清屏）；2) 当前检出未注册后端 404 校验；3) `?mock=1` 三角色与清屏回归。随机端口与临时目录测后清理。所有新逻辑均复用 `services/api/webstatic.py` 已放行的现有 `src/*.js` 模块。

## 目录结构

- `index.html`、`styles.css`：中文工作台页面与响应式样式。
- `src/app.js`：页面状态机、建档回读、分类上传预检/幂等重试、服务端缺项刷新、原片/照片预览、槽位换选/增选、确认门禁。
- `src/api.js`：同源 API 客户端，统一 `X-Dev-User`、`X-Dev-Tenant`、`Idempotency-Key`、可选 `X-Shop-Token` 与错误归一化。
- `src/mock.js`：仅在 `?mock=1` 时启用的浏览器内显式模拟适配器（顶栏显示「显式模拟模式（?mock=1）」）。
- `src/contract.js`：BE02 本地接口与 `/v1/*` 契约解析、令牌剥离、图片预检（JPEG/PNG/WebP、20MiB、4000 万像素）、裁剪边界校验。
- `src/slots.js`：BE02 槽位目录（`pot/dish/storefront/interior/menu/person/signature/general`）、服务端缺项优先判定、确认门禁。
- `src/playback.js`：`HTMLMediaElement.played`（TimeRanges）秒转毫秒与合并、`X-Played-Ranges` 序列化、片头+片尾+中间段覆盖判定（≤250ms 帧误差容忍，跳播大空洞拦截）、视频元数据有效性判定。
- `src/sha256.js`：纯 JS SHA-256 与规范化 JSON `paramsHash`。
- `src/placeholder.js`：带水印的「测试占位」封面与本地合成占位画面，不冒充真实原片或生成结果。
- `src/store.js`：门店会话 `{shopId, tenant, owner}`、开发者设置（`localStorage`）、可选门店令牌（`sessionStorage`）与模板绑定草稿。
- `tests/serve.py`：纯静态预览服务器（同时挂载 `/` 与 `/web/`，不模拟任何接口）。
- `tests/unit.test.mjs`：Node 内置 `node:test` 单元测试。
- `tests/http_test.py`：启动当前工作树真实后端和临时数据库、挂载当前 `apps/web/`、用非 8765 空闲端口执行真实 HTTP 回归。
- `tests/fixtures/`、`tests/screenshots/`：本地合成 720×1280 PNG 素材与真实后端浏览器实测截图（无令牌/敏感信息）。

## 启动与访问

### 1. 连接 BE02 真实后端（推荐）

在包含 当前版本 后端代码的仓库根目录执行：

```bash
python -B services/api/server.py --host 127.0.0.1 --port 8765 --data-dir <临时数据目录>
```

浏览器访问 `http://127.0.0.1:8765/web/index.html`（BE02 将 `apps/web/` 只读挂载在 `/web/` 前缀下，`/` 为服务信息 JSON）。

### 2. 纯静态预览

```bash
python -B apps/web/tests/serve.py --port 8765
```

访问 `http://127.0.0.1:8765/`（同时支持 `/web/index.html`）。纯静态模式不提供接口；如需离线查看界面，可显式访问 `http://127.0.0.1:8765/?mock=1`。

### 开发身份与凭据安全

- 默认请求头：`X-Dev-User: employee`、`X-Dev-Tenant: local`；`/v1/*` 请求体 `tenant` 与 `X-Dev-Tenant` 保持一致，`store` 取 `shop.id`。
- 右上角「接口与授权设置」可修改 `X-Dev-User` / `X-Dev-Tenant`，或填入可选 `X-Shop-Token`（仅保存在 `sessionStorage`）。
- `POST /api/shops` 返回的 `shop_token` 在 `parseShop` 中直接剥离，不写入 `localStorage`、DOM、日志、URL 或截图。
- 每次页面加载后上传前均需重新勾选「商用授权及人物出镜同意」，不跨刷新保留授权同意状态。

## 测试命令

```bash
# 单元测试（令牌剥离、BE02 解析、服务端缺项收敛、has_video=false 拦截、API 请求形状、显式 mock 开关）
node --test apps/web/tests/unit.test.mjs
# 或在 apps/web 下：npm test

# 真实后端 HTTP 回归（当前后端 + 非 8765 空闲端口 + 临时 SQLite，测后自动清理）
python -B apps/web/tests/http_test.py
```

## 集成版

有照片时基于本店真实摘要请求 /v1/recommend。选择多个模板后可分别切换、换选素材、移除与确认。草稿按店与模板持久化，短时媒体地址及确认信息只留在浏览器会话。没有有效原片时仅展示照片，禁止确认。完整播放和版本规则、启动与验收命令见 docs/phase2/handoff.md。

## F4 批量提交与进度中心

从仓库根目录运行 `python -B services/api/server.py --port 55173 --data-dir apps/web/tests/f4-data`，端口需空闲，访问 /web/index.html。单测使用 `node --test apps/web/tests/unit.test.mjs`。

- 按 57990b7 的四个 POST 结构提交，沿用现有身份头。静态白名单限制下，适配器 batchClient 在 src/api.js，界面 mountCenter 在 src/app.js。普通门店不会自动获得授权。显式授权仅供测试导入 mock.js 的 batchFixture。
- 按本店有效确认集合提交，按 item 排序后使用请求体 SHA-256 派生操作键。提交和重试前 GET 本店 confirmations/{item} 校验版本，最终授权和快照由后端复核。只有 TIMEOUT、WORKER_LOST、RENDER_ERROR 开放重试。
- 当前身份和门店仅记录最近批次 ID，刷新或手输 ID 后实时 POST status，活动条目每 5 秒轮询。四接口没有批次列表，清空浏览器存储后需提供 ID。写入后以 status 回读为准。
- 冻结契约没有成片字段，delivered 仍显示成片不可用。预留仅限同源根路径 MP4 的 videoUrl 扩展，需 reason 为 NONE，未联调。9d42bbd 四接口实测均为 HTTP 501 NOT_IMPLEMENTED，retryable 为 false，trace 每次不同。
