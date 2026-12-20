# ShopFlow 员工工作台（FE02：首屏建档 → 选择模板确认）

零构建原生前端（HTML + CSS + 原生 ES Module JS），无第三方运行时依赖。所有接口请求均使用相对路径同源发起，本地开发与预览地址为 `http://127.0.0.1:8765/`。

## 目录结构

- `index.html`、`styles.css`：中文工作台页面与响应式样式。
- `src/app.js`：页面状态机、建档回读、上传预检/重试、推荐、原片播放核验、槽位换选/增选、确认拦截。
- `src/api.js`：同源 API 客户端，统一 `Idempotency-Key`、`Authorization: Bearer`、错误码与契约解析。
- `src/contract.js`：契约响应解析、容错归一化、图片预检（JPEG/PNG、20MiB、4000 万像素）、裁剪边界校验。
- `src/slots.js`：槽位中文标签、照片分类匹配、必选/可选缺项原因、确认门禁判定。
- `src/sha256.js`：纯 JS SHA-256 与规范化 JSON `paramsHash`（同步计算，便于离线测试）。
- `src/placeholder.js`：明确加水印的「测试占位」封面与本地合成占位画面，绝不冒充真实原片或生成结果。
- `src/store.js`：`shop_id`、素材元数据、模板快照草稿（`localStorage`）与会话令牌（`sessionStorage`）。
- `tests/serve.py`：Python 标准库静态服务器；加 `--mock-api` 时提供内存合成 `/api/shops` 与 `/v1/*` 契约接口（响应头 `X-ShopFlow-Mock: 1`，页面顶栏显示「本地合成接口（测试数据）」）。
- `tests/unit.test.mjs`：Node 内置 `node:test` 单元测试（直接读取 `contracts/openapi.json` 官方示例校验）。
- `tests/http_test.py`：真实 HTTP 集成测试。
- `tests/fixtures/`、`tests/screenshots/`：本地合成 PNG 素材与浏览器实测截图。

## 启动与访问

在仓库根目录执行：

```bash
# 方式 A：仅静态资源（/api/shops 与 /v1/* 由同源后端或反向代理提供）
python -B apps/web/tests/serve.py

# 方式 B：静态资源 + 本地合成契约接口（用于无后端时的离线自测，数据仅驻留内存）
python -B apps/web/tests/serve.py --mock-api
```

浏览器访问 `http://127.0.0.1:8765/`。也可在 `apps/web/` 下执行 `npm run serve`。

页面右上角「接口与授权设置」可配置：
- `tenant`：默认 `local-dev`；`/v1/*` 的 `store` 默认取建档返回的 `shop.id`。
- `Bearer Token`：仅保存在 `sessionStorage`，用于 `/v1/*` 鉴权。
- `grant` 与授权有效期：上传时作为商用授权凭证与 `expiresMs` 提交；上传前须勾选商用授权/人物出镜同意。

## 测试命令

```bash
# 单元测试（契约解析、SHA-256、裁剪边界、缺项判定、确认拦截、API 请求形状）
node --test apps/web/tests/unit.test.mjs
# 或在 apps/web 下：npm test

# 真实 HTTP 集成测试（需先以 --mock-api 启动 127.0.0.1:8765）
python -B apps/web/tests/http_test.py
```

## 接口三方对照与前端容错

| 环节 | `contracts/openapi.json` (0.2.0) | 任务补充约定 / 实际后端 | 前端实现与容错 |
| --- | --- | --- | --- |
| 门店建档/回读 | 未定义 `/api/shops` | 补充约定 `POST /api/shops` `{name, category:"hotpot"}`、`GET /api/shops/{id}` → `{id, name, category}`；基线 `3a50c3a` 的 `services/api` 仅有 README，无运行后端 | 严格按补充约定调用；接受任意 2xx 并校验 `id`/`name`；`shop_id` 持久化，刷新后回读；404 提示重新建档，网络/5xx 提供重试入口，不伪造门店 |
| 上传 `/v1/upload` | multipart 必填 `tenant, store, grant, expiresMs, sha256, size, file`（`additionalProperties:false`），无 `category` 字段；200 仅返回 `{trace, assetHash}` | 无实测后端 | multipart 严格只发契约 7 个字段；照片分类保存在本地素材元数据中用于槽位匹配；200 显示「通过」，客户端预检失败或 422 显示「不通过+原因」，低清/横图显示「警告」；若后端后续返回 `validation`/`warnings` 则优先展示；401/403/409/429/503/网络错误显示「服务错误」并保留原幂等键重试 |
| 推荐 `/v1/recommend` | JSON `{tenant, store, photos, industry}`，`industry` 示例为 `"火锅"`；`matches` 无封面/展示名字段；`slots` 无中文标签字段 | 无实测后端 | `hotpot` 映射为 `"火锅"`；封面缺失时展示带「测试占位 · 模板封面」水印的 SVG；按已知槽位键推断中文名与所需分类，若后端提供 `label`/`category`/`type`/`cover` 则优先使用；空 `matches` 显示「暂无匹配模板」 |
| 预览 `/v1/preview` | `{tenant, store, item, expectedRevision, originalId, originalVersion, sourceHash, templateVersion, bindings, paramsHash}`；`crop` 正则 `^(0\|1\|0\.[0-9]+)(,(0\|1\|0\.[0-9]+)){3}$` | 无实测后端 | `paramsHash` 为规范化参数的 SHA-256；`crop` 同时校验正则与归一化边界（`w,h>0` 且 `x+w<=1, y+h<=1`）；槽位变更才递增 `expectedRevision` 新建快照，未变更切换模板复用本地缓存快照 |
| 原片播放 `/media/{id}` | `original` 仅为字符串（示例 `/media/ad1`），契约未定义 GET 媒体接口与 Range 行为 | 无实测后端 | 同源 `<video>` 播放 `original`；`original` 为空或返回 404/410 显示「暂无视频（模板未提供原片）」；401/403/5xx/网络错误显示「服务错误（含重试入口）」；用户可手动切换「测试占位（本地合成占位素材）」，占位画面不申领真实播放凭证 |
| 播放凭证与确认 `/v1/playback`、`/v1/confirm` | 完整播放后签发单次 `playbackEvent`；`confirm` 需匹配当前快照且 `confirmable=true` | 无实测后端 | 监听 `<video>` `ended` 后申领 `playbackEvent`；任一必选槽位缺失、裁剪越界、快照待刷新、服务端 `confirmable=false` 或缺少有效播放凭证时，「确认模板」禁用并列出全部原因；确认成功仅展示「模板已确认（尚未生成视频，不会扣费）」，不调用 `/v1/batch` 或伪造生成成功 |

## 已验证与未联调项

已验证（2026-12-19，本机 Chrome/Orca 内置浏览器 + Python 3.11 + Node 24）：
- 单元测试 8/8 通过；真实 HTTP 集成测试全链路通过（静态资源、建档/回读/404/422、multipart 上传、SHA-256 校验、警告反馈、幂等回放与 409、分类候选推荐、缺必选 422、快照递增与过期 409、合成 1s H.264 MP4 原片、播放凭证、旧会话 403、确认 200、单次凭证核销 403）。
- Orca 浏览器实测：建档 → 刷新恢复 → 分类上传与预检警告 → 缺「门店招牌照」推荐卡片 → 缺项确认禁用 → 完整播放取得凭证 → 槽位增选/换选触发新版本并重置凭证 → 重新播放后确认成功 → 「暂无视频」与「测试占位」状态区分 → 401 错误横幅、重试入口与恢复后自动清除；控制台 0 报错。截图见 `tests/screenshots/`。

未联调项与阻塞：
- 本工作区基线 `3a50c3a` 中 `services/api/` 仅有 README，且 `127.0.0.1:8765` 无运行中的真实后端；上述端到端验证均基于 `tests/serve.py --mock-api` 的本地合成契约实现，尚未与 BE02 真实数据库、登录签发、媒体净化/校验原因、真实模板目录及真实 MP4 原片联调。
- `/v1/upload` 尚无分类字段与服务端校验警告结构，模板推荐尚无封面/中文槽位名字段，需后续契约版本或后端扩展后联调确认。

## 用量与成本

- 付费 API 调用：0；模型/权重下载：0；GPU 使用：0；大依赖安装：0。
- 测试数据全部为本地合成 PNG 与纯 Python 生成的 1 秒 H.264 I_PCM MP4。
- 本次 worker 的 AI 额度消耗无可见账单仪表，记为「未知（待核）」。
