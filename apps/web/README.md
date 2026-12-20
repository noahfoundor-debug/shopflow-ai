# ShopFlow 员工工作台（FE02：首屏建档 → 分类上传 → 模板推荐与原片确认）

零构建原生前端（HTML + CSS + 原生 ES Module JS），无第三方运行时依赖。**默认直连同源真实服务**（对齐集成提交 `139ded6` 的 `services/api` 与 `contracts/openapi.local.json`），仅当 URL 显式携带 `?mock=1` 时才进入明确标识的模拟模式。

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
- `tests/http_test.py`：通过 `git archive 139ded6` 提取真实后端到独立临时目录、挂载当前 `apps/web/`、用非 8765 空闲端口执行真实 HTTP 回归。
- `tests/fixtures/`、`tests/screenshots/`：本地合成 720×1280 PNG 素材与真实后端浏览器实测截图（无令牌/敏感信息）。

## 启动与访问

### 1. 连接 BE02 真实后端（推荐）

在包含 `139ded6` 后端代码的仓库根目录执行：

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

# 真实后端 HTTP 回归（自动提取 139ded6 到临时目录 + 非 8765 空闲端口 + 临时 SQLite，测后自动清理）
python -B apps/web/tests/http_test.py
```

## 已适配的接口差异与仍存差异

| 环节 | `contracts/openapi.json` (0.2.0) | `139ded6` 实际后端行为 | 前端适配与仍存差异 |
| --- | --- | --- | --- |
| 静态页面 | 未定义 | 挂载在 `/web/<path>`，`/` 返回服务信息 JSON | 资源全部使用相对路径，接口使用同源绝对路径 `/api/*`、`/v1/*`；`tests/serve.py` 同时兼容 `/` 与 `/web/` |
| 鉴权 | `Authorization: Bearer` session | `X-Dev-User` + `X-Dev-Tenant`（缺省 `local`）或 `X-Shop-Token`；缺凭证 401、越权/跨租户 403 | 默认发送 `X-Dev-User`/`X-Dev-Tenant`；刷新时用建档保存的 `tenant/owner` 恢复；`shop_token` 不落盘、不展示 |
| 建档/回读 | 未定义 `/api/shops` | `POST /api/shops` 返回 **201**（含 `tenant/owner/photo_count/has_video/shop_token`）；`GET /api/shops/{id}` 200（不含 token） | 接受 200/201；仅持久化 `{shopId, tenant, owner}`；404 提示重新建档，403 提示核对开发身份 |
| 分类上传 | `/v1/upload` 无 `slot/category` 字段，固定 `general` | `POST /api/shops/{id}/photos` 接收 `file + slot + size + sha256`；首次 **201**，同 sha 同 slot 去重 **200**，同键异体 **409**，超限 **413**，格式/解码失败 **415**，字段不符 **422**；另接受 WebP | 改用 `/api/shops/{id}/photos`，明确提供 `pot/dish/storefront/interior/menu/person/signature/general`；保留授权勾选门槛、客户端预检与同键重试/409 提示 |
| 刷新恢复 | 无照片列表接口 | `GET /api/shops/{id}/photos` 返回全量槽位照片；`GET .../photos/{sha256}/content` **需要鉴权头** | 刷新后从服务端重新拉取门店、照片列表、推荐与预览，不依赖 `localStorage` 存照片；缩略图与原片照片条通过带鉴权头的 `fetch` 转 `blob:` URL 展示 |
| 推荐与缺项 | `/v1/recommend` 仅契约 7 字段/槽位，`additionalProperties:false` | `/api/shops/{id}/recommend` 返回 `recommendations`（`template_id/name/rank/score/reasons/missing_slots/missing_hints`、槽位 `label/available/missingReason/candidates`）；`/v1/recommend` 额外返回 `has_video/missing_hints/original_preview` 等附加字段（偏离 `additionalProperties:false`） | 默认使用 `/api/shops/{id}/recommend`，以服务端 `available/missingReason/missing_slots/missing_hints` 为准，前端槽位推断仅作预检/兜底；封面契约仍未提供，继续使用带水印「测试占位」封面 |
| 原片与播放 | `original` 示例为 `/media/ad1` | `original` 实为**照片内容地址**，顶层与模板均 `has_video=false`、`video_status="not_available"`、`video=null` | 绝不把照片地址放入 `<video>`；`has_video=false` 时显示「暂无视频（has_video=false）」与服务端 `video_note`，并展示原片引用的真实照片条 |
| 预览与确认 | `POST /v1/preview`、`/v1/playback`、`/v1/confirm` | `GET /api/shops/{id}/preview` 返回 `has_video=false, confirmable=false`；`/v1/preview`、`/v1/playback`、`/v1/confirm` 均返回 **501 NOT_IMPLEMENTED** | `has_video=false`、缺有效 `originalId/sourceHash/duration_ms` 或视频加载失败时，仅允许带标识的占位预览，`confirmable=false`，禁止申请 `/v1/playback` 与确认；`has_video=true` 时保留 `/v1/preview` 快照递增 → 完整播放 `/v1/playback` → `/v1/confirm` 及换选/增选后重新确认逻辑；若 `/v1/*` 返回 501 则明确提示「服务未开放」，绝不伪造成功 |
| 完整播放核验 `X-Played-Ranges` | `/v1/playback` 原有 JSON 请求体 | 总工增量约定（后端 `9ee6ab0` 补正中）：新增请求头 `X-Played-Ranges`（JSON 毫秒区间数组，如 `[[0,5000]]`），由真实 `video.played` 合并生成；须真实播至 `ended` 且覆盖片头、片尾与中间段（≤250ms 帧误差空洞容忍，拖拽跳过的大空洞拦截），单次核销仅在 `playbackEvent`，媒体 GET/Range/跳播不消耗凭证 | 时间轴底部实时展示已播区间绿条与 `X-Played-Ranges` 覆盖状态，明示「仅为本地流程完整性校验，不证明真人观看」；未达覆盖或未到 `ended` 不发起 `/v1/playback`；切换模板/原片、后补视频、`originalVersion/templateVersion/sourceHash` 变化、换选/改裁剪、凭证过期重播均重置已播区间并要求重新确认 |

## 实测结果（2026-12-19）

- **单元测试**：`node --test apps/web/tests/unit.test.mjs` 9/9 通过（含 `shop_token` 剥离断言、BE02 照片/推荐/预览解析、照片地址不误判为视频、服务端缺项收敛、`has_video=false` 拦截确认、TimeRanges 合并、首尾+中间覆盖判定、≤250ms 帧误差容忍、跳播大空洞拦截、缺 `originalId/sourceHash/duration_ms` 禁确认、版本切换与过期凭证失效、`X-Played-Ranges` 请求头与请求体、上传 FormData 字段与鉴权头、显式 mock 开关）。
- **真实后端 HTTP 回归**：`python -B apps/web/tests/http_test.py` 全部通过（在独立临时目录运行 `139ded6`，端口 `56349` / `61021`）：`/health` 与 `/web/` 静态资源、建档 201/回读 200/无凭证 401/跨用户 403、空照片推荐缺项、`/preview` `has_video=false & confirmable=false`、`/v1/preview` 501、伪装 PNG 415、错误 SHA-256 422、上传 201/幂等回放/409/去重 200、`pot → dish → storefront → menu` 逐个上传后服务端 `missing_slots` 依次消失、照片列表与鉴权下载、`/v1/recommend` 与跨租户 403。
- **Orca 内置浏览器对真实后端实测**（独立临时目录 + 端口 `49327`，页面 `http://127.0.0.1:49327/web/index.html`）：
  - 顶栏标识「真实同源服务」；建档「滨江老火锅·真实联调」（`sh_45409d349d87`）成功；
  - 依次上传 `pot.png`、`dish.png`、`storefront.png` 后 `hotpot-classic` 匹配分升至 100、必选缺项清零；通过 `hotpot-promo` 的 `menu` 槽位「增选照片」上传 `menu.png` 后 `menu` 缺项消失、排名升至第 2；
  - 选中 `hotpot-classic`：`<video>` 无 `src`，显示「暂无视频（has_video=false）」，4 张原片真实照片经鉴权 blob 全部加载，确认按钮禁用并明示 `has_video=false` 与 `confirmable=false`；
  - 页面刷新后门店、4 张照片、缩略图、推荐与选中模板全部从真实服务恢复；
  - 换选 `dish_alt.png` 生效且仍因无视频禁止确认；切换 `X-Dev-User` 为 `intruder` 触发 403 横幅（含重试入口），改回 `employee` 后自动恢复；
  - `?mock=1` 页面正确显示「显式模拟模式（?mock=1）」；浏览器控制台 0 报错。截图见 `tests/screenshots/01~03-*.png`（已删除旧版模拟截图，新截图设置面板关闭、无任何令牌）。
  - 并入 `X-Played-Ranges` 增量后再次对 `139ded6` 真实后端（端口见临时分配）回归：建档、3 张照片上传、选中 `hotpot-classic` 后 `has_video=false` 门禁与确认禁用正常，`playedRangesBar` 与「重新播放」在无视频时正确隐藏，控制台 0 报错。
  - 测后已仅终止己方测试进程并删除临时目录，所有临时端口与 `8765` 均已释放。

## 未联调项与阻塞

- 视频原片、`/v1/preview`、`/v1/playback`（含 `X-Played-Ranges` 服务端校验）、`/v1/confirm` 在 `139ded6` 尚未实现（501，后端 `9ee6ab0` 补正中），因此真实视频播放、已播区间浏览器端采集与确认核销仍待后端开放后补验（前端合并/覆盖/门禁/请求头逻辑已由 9 项单元测试覆盖）。
- 真实登录会话、商用授权凭证链审核、EXIF 去定位、人物肖像同意审核、模板封面图字段仍待后续契约/后端版本提供。
- BE02 `/v1/upload` 仍固定写入 `slot=general`，分类上传须使用 `/api/shops/{id}/photos`。

## 用量与成本

- 付费 API 调用：0；模型/权重下载：0；GPU 使用：0；大依赖安装：0。
- 测试数据全部为本地合成 720×1280 PNG，仅使用 Python 3.11 与 Node 24 标准库。
- 本次 worker 的 AI 额度消耗无可见账单仪表，记为「未知（待核）」。
