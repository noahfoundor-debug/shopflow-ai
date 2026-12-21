# 视频入库浏览器联调

在合并业务实现的本地独立树运行 python -B tests/integration/start.py --intake。需要 Node 24、Chrome（可设 CHROME）、本机带 libx264 的 FFmpeg。复用 start.py 临时数据库、随机回环端口、空 Chrome 配置、页面字节核对和 accept.mjs 的 CDP。禁止指定共享 data-dir，禁止连真实商户、调用外部模型、注入模拟响应或重复用 HTTP 脚本代替页面操作。

当前版本已接入实际页面和夹具。退出 2 表示验收未完成，健康检查通过仅说明服务可用。以文末实测记录为准。

## 操作与判据

在隔离库由真实登记工具预置运营、复核员、两店各自成员与可撤销许可。为每个独立场景生成不同原件并登记实算摘要，避免租户内去重污染。每次切换身份刷新会话。以下为完整验收目标。

|报告项|页面动作及必须核对的结果|
|---|---|
|authorized-fetch|运营选择已登记来源并入库，页面可回读凭证引用及 pending，不能粘贴任意网址。|
|manual-file|选择手工许可，经真实文件控件和 DOM.setFileInputFiles 传本机合成 MP4，观察上传 201 后才提交暂存引用，错片拒绝。|
|omit-labels|两入口均不预选行业，在内存检查页面请求未传 labels 和店行业，页面能显示建议、依据与可信度。|
|text-only|无语义色卡加明确标题或字幕，记录文本证据类别。命中只计文本推断。|
|visual-only|仅用自制可判别场景，去除文件名、声音、文字及元数据线索，核对时间帧依据及预先封存的标签。无视觉实现则记录未支持，解码成功不计画面识别。|
|no-evidence|纯色卡且无文本，显示未知、待复核，不能批准，切换店档不产生默认标签。|
|correct-review-history|运营纠正并填理由，复核员刷新后按新修订审核混合或低置信结果。双窗口旧版本冲突，重试同键仅一条历史，刷新核对前后值、角色、时间和修订。|
|revocation|通过受控登记工具撤权，保留旧窗口重试并刷新，旧结果不能再读、审批、匹配或生产。|
|shop-match|切换有权店档，核对目标、渠道和素材过滤及排名、显式跨行业、无匹配提示。参考或未安全绑定原片禁止直接生产。|

报告只允许固定场景名、状态、路由别名及 HTTP 数字状态。当前 observed 仅为页面加载期响应，不计作业务通过。后续断言在内存比对，禁止落盘完整请求、响应、凭证、路径、文件名、摘要、正文或标识符。默认不截图，不归档控制台或 HAR。需要图证时仅截已遮挡的合成界面局部，复查后另存。失败记录使用固定步骤名与错误类别。

## Chrome 自动取证与通过门槛

accept.mjs 在导航前注册 intake_evidence.mjs。按 CDP requestId 配对同源 Fetch/XHR，只接收契约中的方法和路由、回环服务返回的 JSON。重定向不计入，缓存、Service Worker、模拟标记、非本机响应和无法读取的正文不得作为证据。临时内存中的原始数据随进程结束释放。intake.json 中 observed 只含路由别名和数字状态，facts 只含固定的网络前置条件名称。两者均不能直接产生通过结果。

合树后在 intake_browser.mjs 中用实测控件绑定以下步骤。不得从命令行、页面脚本或夹具接收通过标志。

- 用 intake.selectFile(实际文件控件选择器, 临时合成片路径) 选择文件。核对本机文件与 Chrome File 字节摘要，关联 multipart 上传 201、服务端摘要、暂存引用和同主体登记项。随后在页面确认来源及待审状态。两种入口均须捕获无 labels、无店档或行业字段的真实入库请求和新建记录。仅 metadata 文本命中不能计画面识别。
- 用 intake.report() 获取已完成交换的前置条件。纠正和审批逐次校验修订递增、旧历史前缀、前后值、操作人、时间和理由。按相同主体、目标、路由、键和请求体核对重放快照。两次重放后必须另做同一视频的最新 GET 并核对界面历史。跨对象的 facts 并集不能代替同一流程。
- read-denied 仅表示先前入库对象被拒读，须在同身份受控撤权前后观察可读变为 403 FORBIDDEN，并核对页面旧结果消失、生产控件不可用。no-match 要求店档请求和 no_match、空 matches、missingSlots 同时成立，还须核对当前店、缺项提示和旧候选清除。用 intake.visibleResult(实测选择器, 预期界面文本) 检查同源、唯一、可见且文本相符的节点。禁用、隐藏及列表长度另用实际 DOM 断言。仅有网络事实仍退出 2。
- node --test tests/integration/intake_evidence.test.mjs 只验证离线判据，绝不写入 Chrome 报告。负例包括自报 PASS、预填行业、错误文件、跨主体、重复历史、错误拒绝体、伪空结果及模拟和缓存响应。实机结果另记。

## 指定版本 Chrome 实测

集成点 9c8bbaefef00cb4e6b9e1060c3b8b1ff3e1886f2，BE 27f053de288e9b668f5b9e3e4a120804182f96d5，FE c7cc3435969d9385a0a62d9e384f72f56d927bdf，QA 4b69d3dadca52195dc906b420fc09ef9f9be7d59。实测命令 python -B tests/integration/start.py --intake，随机回环端口，临时受控媒体根，三角色分离，仅合成片。退出 2，未通过全量验收。报告见同目录 intake-chrome-result.json。

- 手工选片已核对浏览器文件字节。页面未调用上传接口，直接用未暂存引用提交入库返回 404。受控获取未列来源，必须另选相同文件并手填来源、凭证和帧依据才得到 201。
- 空标签依据在页面被拦截。自动模式仍发送 labels，服务端按提供值保存，登记标题无法触发文本推断。无证据自动未知与纯画面识别均未验证，无可报告的模型命中或误判。
- 运营纠正至 r2，复核员回读后审批至 r3，再读历史两条与快照一致。未重放。撤权后同身份 GET 403，旧卡片仍可见，无法判为完整清除。
- 门店成员仅获所建门店授权。等素材加载结束再匹配，200 no_match 与可见空结果提示一致。未验证正向命中、跨店切换或原素材独立生产。参考片不具备生成权。

## 正向匹配与响应丢失复验

基于 0b2d442b0f40edaaa115ea856a4655c64fcc74bc，业务版本同上。FE 仍为 c7cc343，无后继。当前 python -B tests/integration/start.py --intake 聚焦以下增量，未重复手工上传与无证据路径。上节保留首轮结果。增量报告见 intake-match-retry.json，退出 2 表示全量目标未完成。

- 受控合成片使用生产用途许可，运营经页面纠错至 r2。复核员在页面提交后，Chrome Fetch 仅对首个真实复核 200 在响应阶段读取并断开连接，未填充或替换响应。报告 dropped 表示页面没收到该响应。再次点击同一按钮时主体、目标和请求体一致，幂等键已改变，后台 409，页面显示冲突。人工点击回读得到 r3，历史只有一次纠错和一次批准，与丢失响应快照一致。单次写入已验证，同键自动恢复未通过。
- 在临时库登记页面创建的有权门店、三个真实合成 PNG 槽位和已批准的通用模板关联，绑定当前原片修订与目标标签。门店成员点击匹配，服务端唯一命中且页面显示候选。仅撤销原片授权后再次点击，主体、店、渠道、目标和素材列表完全一致，返回 no_match，页面显示空结果提示且旧命中数为零。验证的是重新查询后的清空，未测主动推送失效或独立生产。
- 六组离线判据测试通过。JSON 只保留固定代号、数值状态、丢失标志和场景结论。原片、图片、授权编号、身份、摘要、幂等键与正文均未归档。

## INT21 新组合 Chrome 复测

集成点 c2521949579a42cfc2aa7e85317d5777b7b51128。前端 c7cc343 → 55d13a3 → 98d54e4 → 7b2a363，仅 apps/web。QA 4b69d3d → 1970642 → 01ef25e → b0d60cc，仅 tests/qa07。services 与 27f053d、contracts 与 a4f5d93 无差异。原版记录与 JSON 见上节，旧版 409 仅属于旧组合。

运行 python -B tests/integration/start.py --intake，真实 Chrome 打开 /web/index.html?view=intake，临时库与合成媒体，无 mock。脱敏网络及页面断言见 intake-int21.json。八项通过，一项未测。浏览器脚本保留退出 2 表示全量未完成，Windows 外层进程实测返回 1，结束后健康与页面字节核验通过。

|项目|新版结果及复现|
|---|---|
|受控获取|通过。editor 选 grant-fetch，文件框为空直接提交，登记来源和哈希一致，201。|
|手工上传|通过。选择真实 neutral.mp4，浏览器文件摘要和 multipart 上传 201 返回一致，暂存引用关联入库 201。|
|自动模式|通过。两次入库请求均省略 labels。|
|文本混合|通过。登记标题“电影院 博物馆”产生两个行业，pending 且显示核验控件。仅计目录词法推断。|
|纯画面|未测。当前引擎为 deterministic-catalog-lexical-v1，无独立画面识别证据。|
|无证据|通过。中性色卡无元数据，行业为空、置信度零、页面未知且复核禁用。|
|纠错复核|通过。纠正为电影院 r2，切 reviewer，CDP 在服务端复核 200 后断开响应，页面原键原体同身份重试 200，返回相同 r3。重读历史共两条，纠错、批准各一次。|
|撤权|通过。manual 原先可选，撤权重读 403，详情隐藏、旧卡片消失，刷新同身份来源列表后 API 和选择框均无 manual。|
|门店匹配|通过。夹具绑定 r3、门店、模板和素材，clerk 命中 local-tour@1，撤销 grant-fetch 后同身份同请求 no_match，旧命中消失。独立生产渲染未测。|

独立检查 node --test tests/integration/intake_evidence.test.mjs 6/6 通过。python -B services/api/tests/test_api.py StaticFrontendHttpTests StaticWhitelistUnitTests 3/3 通过。此前提示的两项 Windows 权限和旧标题问题未逐项定位或复验，不计入上述九项，也不据此宣称全套通过。

## INT21 后续隔离复验

基线 75bd12333c28315de86788ddbd6116fc10f017b2。保留原 Chrome 八项通过、一项未测及原始 JSON。以下是补充 HTTP 对照，未提升原指标。

- python -B tests/integration/intake_visual_control.py -v 通过 2/2。临时库、回环 HTTP，预定场景为电影院，自绘银幕和四排座椅，24 帧、无声、无文字、无语义元数据，仅容器编码技术字段。中性文件名及来源、无门店、无预填标签。相同字节分别在清空业务记录后登记。纯画面解码成功，行业为空、置信度零，复核批准返回 422 INVALID_LABELS，重读仍 pending r1、历史空。唯一增加登记标题“电影院”后命中，仍待审。services/api/intake_auto.py 的 deterministic-catalog-lexical-v1 按文本匹配，帧证据不作行业推断。纯画面语义识别未支持，阴性对照通过不计视觉命中。
- python -B services/api/tests/be07_acceptance.py 返回 ACCEPTANCE_OK 5。火锅、洗浴、奶茶、影院、博物馆各自经过匹配及独立素材生产，核验 H.264/AAC、360×640、15 秒。入库片是单独生成的测试源。生产使用门店照片绑定和独立预览摘要，另经门店令牌、播放、确认、批次及渲染。匹配结果没有替代生产授权，未验证导入视频直产。
- python -B -m unittest discover -s services/api/tests -p test_intake.py -k IntakeMatchTests -v 通过 5/5，含授权、参考用途、模板状态、素材槽位过滤。
- Windows 原权限、临时目录下，python -B services/api/tests/test_api.py StaticWhitelistUnitTests.test_whitelist_rejects_symlink_even_if_name_allowed 与 python -B -m unittest discover -s services/api/tests -p test_staging.py -k test_redirect -v 各通过 1/1。本次未复现链接或目录联接权限错误。
- python -B apps/web/tests/http_test.py 基线第 87 行旧标题失败。诊断时精确核对实际 title “万象引流·本地生活短视频工作台”后通过静态页和门店检查，但第 106 行仍失败，HTTP 200、照片数 0、推荐数 5，断言要求 4。因不止标题一项过时，已还原标题测试，未放宽推荐断言。后续步骤未执行。

## 推荐回归复核

独立导出 07476b28 和 9b48cde 到临时目录，各启回环服务、空数据库。两版网页标题均为“万象引流·本地生活短视频工作台”，两版火锅空店返回相同的五项。原 HTTP 测试的旧标题及四项假设在基线就已失效。以下按空店顺序列出，预期依据 services/api/db.py 的行业映射、目录、candidates 排序与授权规则，以及 contracts/industry-catalog.json、openapi.local.json。

|版本|适用范围|配置资格|
|---|---|---|
|hotpot-promo@1|火锅|12 秒，仅推荐，无渲染配置|
|hotpot-classic@1|火锅|15 秒，渲染配置|
|hotpot-person@1|火锅|18 秒，需人物，仅推荐，无渲染配置|
|hotpot-signature@1|火锅|20 秒，渲染配置|
|local-tour@1|通用，契约 782 个行业 ID 含火锅|15 秒，门头、室内、特色各 5 秒，按店隔离预览，缺素材仅预览|

五项目录规则均为 authorized=true、vertical、visit。火锅专用模板按成本升序，通用项排在行业精确匹配之后。目录允许推荐不代表获得生产授权。两版空库均无可用视频，未生成预览或重复渲染。洗浴对照仅有 bathhouse-tour@1、bathhouse-relax@1、local-tour@1。测试固定检查两组顺序、唯一性、版本、行业和不可用状态，两店未登录均 401，跨用户和跨租户均 403 且不返回推荐。保留补齐照片后的首位检查和原授权断言。

- python -B apps/web/tests/http_test.py 全程通过。相同测试指向临时导出的 07476b28 也全程通过。
- node --test apps/web/tests/unit.test.mjs 75/75 通过。
- node apps/web/tests/industry.chrome.cjs 使用本地 playwright-core 与 Chrome，五行业模拟下载通过，仅验证模拟前端。
- python -B services/api/tests/test_api.py MainApiTests.test_06_local_recommendation_missing_hints_and_preview_placeholder MainApiTests.test_07_contract_upload_and_recommend_without_video 通过 2/2。
