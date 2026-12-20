# ShopFlow 员工工作台（FE02 门店短视频制作 + FE07 视频入库与标签复核）

零构建原生前端（HTML + CSS + 原生 ES Module JS），无第三方运行时依赖。**默认直连同源真实服务**（对齐 `services/api`、`contracts/openapi.local.json` 与 `contracts/openapi.intake.json`），仅当 URL 显式携带 `?mock=1` 时才进入明确标识的模拟模式。

## FE07 视频入库与标签复核工作台

- 入口：顶栏下方「视频入库与标签复核」页签、制作页顶部入口卡片，或 URL `?view=intake`（可与 `?mock=1` 叠加）。
- 手工导入与授权：选择本地视频后仅在浏览器计算原始字节 SHA-256（`sourceHash`）并本地预览；填写 `intake`（`manual_import` / `authorized_fetch`）、已暂存句柄 `sourceRef`、`grantId`、`sourceEvidence`，明确区分 `reference`（参考用途，显著标黄并禁止生成/入批）与 `production`（可用于生产）。
- 免预填行业：默认不选行业（`industries=[]`、`confidence=0`），绝不用当前门店行业代替视频分类；也可按 45 组 782 标签（含 `aliases` / `active` / `legacy`）搜索并多选已知真值。
- 自动标签、证据与置信度：展示 `labels` 的行业大类/细分、场景、卖点、镜头、可替换类型、`evidence` 与 `confidence`；`pending`、未知行业、混合行业或置信度 `<0.80` 均标黄警示。
- 多选纠正与复核：`POST /api/videos/{videoId}/corrections` 全量替换 `labels` 并附 `expectedRevision` 与 `reason`，重置为 `pending`；`POST /api/videos/{videoId}/reviews` 支持 `approved` / `rejected`（未知行业禁批，混合/低置信须勾选人工核证）。版本历史展示每次事件的 actor、Unix 时间、理由与前后标签差异。
- 按店匹配与门禁：`POST /api/videos/match` 使用当前门店有效已授权素材；`no_match` 逐项列出缺必选槽位及本地可判定的参考用途/待复核/已驳回/未授权/已撤权/行业不符原因。
- 隔离与真实边界：上传、回读、纠正、复核、匹配均按租户/身份/门店/请求序号隔离，迟到响应不跨店回写。真实后端未注册 `/api/videos*` 时如实提示 404/501，不伪造成功。
- 已知契约/后端缺口（详见 FE07 交付报告）：`/api/videos*` 未在 `services/api/server.py` 注册；契约无二进制暂存上传接口、无独立自动标注触发字段/接口、无视频列表接口、无视频撤权接口，且 `Labels.evidence` 要求至少 1 条。所有新逻辑均复用 `services/api/webstatic.py` 已放行的现有 `src/*.js` 模块。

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
