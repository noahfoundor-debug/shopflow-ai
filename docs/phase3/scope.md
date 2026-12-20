# 共享项目记忆与首期验收
以 contracts/catalog.json 的 group、tags、hook、guide、style 为运营原文。catalog.identity.json 按原名查 groups 和 tags，持久 ID 随机一次分配，保存 groupId、tagId 和 catalogVersion（取 version）。改名保留 ID、原名加入 aliases，停用 active=false 后只读，禁止复用，变更升版。legacy 把旧 category 映射到 tagId，保留原始值供回读，宽泛旧类目需人工校准。平台映射独立保存在 catalog.platform.json，未核实留空。禁止用排序、名称前缀或官方编号猜测身份。旧 industry-catalog.json 是模板兼容资料，不限制分类。

验收分别记录分类覆盖、可用模板和实测出片行业。逐一加载、定位、保存回读 45 组 782 标签。火锅店、洗浴汤泉、奶茶店、电影院、博物馆仅作样例，各自建档、上传、选片、替换、预览、确认、生成、审核，记录真实输出或失败原因。非餐饮无锅底要求、餐饮文案或默认火锅素材。另验空模板、行业切换、旧项目、未授权拦截。保留租户隔离、授权、快照版本、播放确认、批量重试、质检及复核。

## 同源目录与通用契约
GET /api/industry-catalog 使用 X-Dev-User 和 X-Dev-Tenant。200 仅返回 catalogVersion、catalog 原数组和 identity 完整内部身份映射，版本必须与 identity.version 一致。不得静态开放 contracts 或暴露平台映射。旧门店请求 name、category 仍有效，category 可传标签 ID 或兼容键。新增 groupId、tagId、catalogVersion 可由服务端解析，若同时提供必须一致。搜索组名、标签及别名，多解由用户选择。纠正保存旧值、新值、操作人、时间、理由、版本并使不兼容推荐与确认失效，保留上传。

openapi.local.json 中 x-production-draft 和 x-video-intake-draft 是数据草案，尚未实现生产接口。建档后按需补 offer.kind、title、sellingPoints、priceLimits 与 assets 的摘要、类型和授权引用。获取或导入时先核授权，再标注来源行业、场景、卖点、镜头与可替换类型。新 sourceIndustry.group 和 category 分别写组 ID 和标签 ID。保留 evidence、confidence、review 和 history，人工纠正重新审批。参考用途只可研究，禁止生产。

模板按版本声明 channels、objectives、costMinor（同币种最小单位）、授权及动态 slots。每槽声明媒体类型、替换方式、起止毫秒、必选性和不足策略。必选缺失只能 block，提示补传或换模板，不能确认。可选允许 omit 或在原片改编许可有效时 keep_authorized_original。逐项校验真实租户、渠道、有效用途、素材、版本和授权，撤权即时阻断。specific 要求来源与目标标签相同，cross 明列目标，generic 可明确声明空适用列表表示通用。三者均须原片关联该模板版本并批准目标标签，不能从同组推断。按目标命中、标签精确命中优先，再按成本从低到高、版本标识排序。成本未知须人工核预算，不自动付费。

## 审查基点 ec50cc7 与增量估算

| 范围 | 文件位置与影响 | 人时 |
| --- | --- | --- |
| 前端 | apps/web/index.html 6–139 单选与话术，src/api.js 156、381 默认值和固定时长，app.js 264、361、967、1142、1422 固定行业和槽位，contract.js 6、59、358 默认回落，slots.js 217 特判，placeholder.js 10 标题，mock.js 58–60 拒绝其他店型 | 12–18 |
| 后端 | services/api/db.py 13–14 行业白名单，server.py 705、709、1307 推荐和报错，batch_queue.py 103、146、219 版本限制。保留 db.py 291–390 样例模板和原授权、重试、质检链路 | 18–28 |
| 渲染 | workers/render.py 14–15 固定模板和槽序，改为读取已审版本。test_render.py 29–84 是回归样例 | 10–16 |
| 契约与文档 | contracts/build.py 94–128、shop_content 与派生产物曾把旧批次当建档枚举，本轮解除。docs/product.md、phase3/industry.md 修订。docs/phase2 下既往记录保留 | 6–9 |
| 验收 | tests/integration/industry_contract.py 原固定八店断言已改，video_intake_contract.py 旧模板回归保留。apps/web/tests、services/api/tests、tests/integration 的 full.mjs、gates.py、media.py 与 qa02–04 旧夹具不能证明全量覆盖 | 12–20 |

合计 58–91 人时，按角色增量估算，非实耗。关键字含 hotpot、hot_pot、火锅、锅底，另查固定版本及八店枚举。单个模板内专用名称和文案可以保留。

## 离线验收记录

- 分类覆盖 45 组、782 唯一标签。运行 python tests/integration/catalog_contract.py 核验同源响应结构、全量查找及独立内存 SQLite 回读、合成筛选与排序。未连接实际业务库。
- 可用模板数待核。旧目录 10 条版本声明不等于授权有效且可渲染的模板。
- 本轮实测出片行业数 0。火锅店、洗浴汤泉、奶茶店、电影院、博物馆均未执行出片，本任务仅获授权做离线契约验证。需评审另附服务端与媒体证据。
