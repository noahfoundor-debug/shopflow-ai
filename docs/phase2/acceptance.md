# 本地启动与浏览器验收

当前结论见 [集成交接](handoff.md)。以下为历史记录，保留当时的阻断与复现步骤。

仓库根目录执行以下命令。当前集成版有阻断项，不能作为业务通过版本。此前 local.md 中 931842c 的静态服务和播放说明仅作历史对照。

| 命令 | 作用 |
|---|---|
| python -B tests/integration/start.py | 启动当前仓库 services/api/server.py，临时库、127.0.0.1 随机端口，按终端 URL 访问，Ctrl+C 结束自己的子进程 |
| python -B tests/integration/start.py --port 8765 --data-dir "$env:LOCALAPPDATA/ShopFlowDemo" | PowerShell 演示，重复使用同一路径和端口保留测试库与浏览器来源。仅放开发数据，目录内有开发凭据 |
| python -B tests/integration/start.py --accept | 强制临时数据和随机端口，Pillow 13、Node 24、Chrome 159，临时浏览器配置。截图留在输出的系统临时目录，未入库。已知阻断退出 2，断言失败非零 |
| python -B tests/integration/smoke.py | 真实 HTTP 分类上传、逐字节下载、推荐、隔店和错误码 |
| python -B tests/integration/smoke.py --workflow photo | 不配置视频目录，测试照片模式确认漏洞 |
| python -B tests/integration/smoke.py --workflow video | FFmpeg 生成 15 秒 hotpot-classic.mp4，测试摘要、媒体授权及单段传输，检测到异常确认退出 2 |

启动器读取自启进程的 LISTENING 输出、检查进程存活、/health 服务标识和首页字节，拒绝模拟响应头，不接管已有端口。Chrome 只连接本轮隔离配置的调试端口。浏览器脚本按此版行为验证首次无身份 401，再用页面设置填写开发身份。后续默认鉴权变化时须更新此预期。

## 固定版本和实测

FE02 36a422207f2c66e6a785a8983ff516ed267c079c 和 QA02 bd5ae37d1b8a47f5cc3ed0f301c48d9bc0d06656 均直接基于 3a50c3a9b5afb90f94230cc759df107ffdb02866，范围分别为 apps/web、tests/qa02。前端既有五张截图来自模拟服务，仅见合成内容与测试编号。独立黑盒套件固定访问 8765，本次未连接该端口。

- 1283eb1 含后端 931842ca907881346d3405dc62518b0fc28d02dd。PID 21452、端口 55268，/health 200。Chrome 默认建档 401，设置 tenant 为 local、Bearer 输入开发别名 dev:tester 后建档 201、刷新回读 200。勾选合成素材授权，按 signboard、dish、storefront 上传，三次推荐各 200，四张模板卡显示缺项。前端类别只存在浏览器，/v1/upload 固定 general。门店照片接口才支持 slot，独立 HTTP 使用 signature、dish、storefront。页面选模板后 /v1/preview 501，原片区显示服务错误，未正确提示无片。菜品槽增选上传及推荐均 200，绑定显示已失效，没有换选候选。未绕过槽位限制。截图目录为 %TEMP%/shopflow-evidence-w4wrxp92。
- eada4a3 合入 9ee6ab0c0822d9d3badefec847629dbdf56e4847，直接继承上述后端，仅 services/api。PID 46668、端口 53474，/health 200，/web/index.html 字节一致，但 /web/src/app.js 404。白名单禁用 src，页面无法初始化，截图在 %TEMP%/shopflow-evidence-w221ng9p。不能沿用旧版浏览器结果判定当前版本通过。
- 新后端独立 HTTP 分类链路通过。无视频目录时，用三张合成照片构造齐全绑定（仅测试字段，招牌摘要复用为锅底），confirmable=true，未播放即可取得 playbackEvent 并确认，均 200。视频目录存在时推荐仍返回照片摘要、照片地址和 has_video=false。测试直接传入本地 MP4 摘要才取得视频 URL。HEAD Range 206，GET bytes=0-99 返回 206 和 100 字节，复用 GET 403，随后 playback 与 confirm 均 200。仅属漏洞复现，未验证业务视频播放。已核对测试服务退出，后端 RestartPersistenceTests 和一期回归通过。

## 下版约定，待实测

推荐每条 match 由真实模板视频提供 has_video、sourceHash、originalId、originalVersion、templateVersion、duration_ms。无片或无效片仅占位，confirmable=false，不签发播放凭证或确认。短时会话内允许重复 Range、HEAD 与跳播，单次核销作用于 playbackEvent。原片 ended 且 HTMLMediaElement.played 覆盖首尾和中间才申请凭证，/v1/playback 保留原请求体，头 X-Played-Ranges 传毫秒区间 JSON 数组，例如 [[0,5000]]。服务端校验当前快照、实际传输覆盖和时间合理性，容忍小幅帧误差。该流程不能证明真人观看。

## 持续验收入口与失败基线

运行 python -B tests/integration/check_all.py。三个独立子套件依次启动真实服务，随机回环端口、临时数据库、无继承 SHOPFLOW 配置。任一失败或被阻断，汇总返回 1。单项 smoke.py 普通模式、--self-test 和独立生成片均不能代替总验收。新断言取代上文仅复现后固定退出 2 的工作流脚本。后续页面若默认建档成功则直接继续，401 才尝试开发设置。

一次核对分支时 FE、BE、QA 仍为上文 36a422207f2c66e6a785a8983ff516ed267c079c、9ee6ab0c0822d9d3badefec847629dbdf56e4847、bd5ae37d1b8a47f5cc3ed0f301c48d9bc0d06656。无新合入。实测总退出 1。

| 测试 | 结果 |
|---|---|
| HTTP 同源开发身份建档、回读、分类上传、摘要及下载、隔店和负例 | 通过。新增真实尺寸锅底图后 classic 必选槽有候选，缺项与提示清空 |
| 纯照片 | 失败。confirmable=true，未播放申请播放凭证返回 200 |
| 视频推荐 | 失败。已挂载 15 秒可解码合成片，推荐仍是照片。后续独立探测直接使用夹具摘要，不抵消推荐失败 |
| 单段 | 失败。仅传输 0–99 字节后，虚报完整区间仍获 200 |
| 独立续播会话 | 失败。未申请凭证，第一段 206，第二段从字节 100 开始即 403。后续跳播、HEAD 待测 |
| Chrome 原生播放及确认 | 通过。临时页面直接加载真实服务签发的原片 URL，两个版本都收到 ended 和实际 played 区间 [[0,15000]]。变更 paramsHash 后旧凭证 409，新凭证确认 200，重复核销 403。该项不经过业务工作台 |
| Chrome 工作台 | 失败。PID 25344、端口 50639，styles.css 200 text/css，src/app.js 404 application/json。其余模块、页面建档刷新、分类落库、增选换选和无片禁用待测。截图在 %TEMP%/shopflow-evidence-qfg1juc9 |

浏览器核对当前入口及六个依赖模块、样式响应的状态与 MIME。页面上传成功后还会只读检查临时 SQLite 内同店四张照片的分类与摘要。约定招牌为 signature，菜品为 dish，门店为 storefront。UI 依赖变动时同步维护模块清单。测试不记录媒体 URL、会话或凭证。

## FE02 新版集成复测（6657d4f）

合入 f3b728bf2ae14c580c4db1f8f9b7c3f18b9db189（父 36a4222，仅 apps/web，三张截图均为合成测试，未见凭据）。自有测试提交 ce83aa4 后统一复核，QA02 后继 e1fa98c59fb79d7172606dc70f635299f3310c13（父 bd5ae37，仅 tests/qa02）经审查合入。后端仍为 9ee6ab0c0822d9d3badefec847629dbdf56e4847。

- apps/web/tests/http_test.py 固定 git archive 139ded6 并从导出目录启动服务，不计入集成验收。node --test apps/web/tests/unit.test.mjs 通过 7 项，一期 tests/check.py 通过。QA02 使用 --base-url 显式指向自启临时服务，5/6 通过，退出 1。第 4 项使用 src 和 food@1 作为摘要及版本，未绑定当前真实推荐，不能单凭此失败认定是缺项导致的拒绝。
- python -B tests/integration/check_all.py 返回 1。前两套真实 HTTP 保留上一节结果，包括完整播放后换版 409、确认 200 和重复 403。照片误发证、视频推荐缺失、100 字节误发证、第二段 403 均重现。
- 两套工作台测试分别可用 python -B tests/integration/start.py --accept 和追加 --video 运行。后者配置真实生成的 hotpot-classic.mp4。Chrome 连接照片服务 PID 45356 端口 61226、视频服务 PID 47224 端口 59033，健康检查通过，主模块都 404。截图位于 %TEMP%/shopflow-evidence-c_qgqb6z 和 %TEMP%/shopflow-evidence-3hznjvyw。
- 独立临时实例 PID 44704 端口 50543 逐项 GET，/web/index.html 200 text/html，/web/styles.css 200 text/css。/web/src/ 下 app.js、api.js、contract.js、mock.js、placeholder.js、sha256.js、slots.js、store.js 全部 404 application/json。services/api/webstatic.py 阻止 src 路径。api.js 静态导入 mock.js，真实模式也依赖该文件。不启动替代静态服务。
- 以下页面操作均待测。默认 X-Dev-User employee、X-Dev-Tenant local，令牌留空。门店 photos 接口上传 signature、dish、storefront，按 hotpot-classic@1 补 pot、增选和换回菜品，刷新检查回读及门店 photos、recommend 请求和槽位绑定。检查 SQLite 同店五张摘要、类别及店主。无片禁确认，视频模式跳至末尾不得申请凭证，完整播放后核对 X-Played-Ranges 与浏览器 played 并确认。追加 hotpot-promo@1 后要求两张卡同时已选。当前源码只维护一个 selectedKey，多模板能力未证实，若后续采用独立清单需对照其实际 DOM 更新断言。
