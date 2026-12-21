# INT31 两阶段与 Chrome 入库复验

验收仍不完整。Chrome 九项现均已观察，八项达到原判据。纯画面语义识别 0/1，未知时的安全回退通过。扩充场景词表后，独立冻结评估的首选、覆盖和误漏计数均未改善。

## 版本与边界

从 27b75a0102da60ed98160ac5b9878910209a8276 起，先合入 8ad20f1 和 QA fa66128，再合入 ba06084 → df99549。QA 仅 tests/qa07。f6c7aa4 不在祖先链。各阶段 services/api 与目标树相同。

|阶段|集成提交|后端提交|人工标签线索覆盖|线索条数|
|---|---|---|---:|---:|
|A|23126d1318afcac7e17d785393994c097e607aff|8ad20f1ac347ccdce10fc16dde47b99bebc67a2c|29/782|1407|
|B|d3442f616b84e406040b126ddd11e7eddbb3fa21|df99549715aea63cd521642054dc1914dd3528d8|278/782|3951|

原八项在干净 B 上执行。apps/web/src 与 7b2a363b39dc1a916ce4e7a60fda238971ac1180 一致，前端目录仅 tests/http_test.py 有差异。复用 INT31 同版本回归，不重复生成生产视频。仅用临时库、随机回环端口、授权合成媒体和真实服务，未接共享服务。没有外部推理、真实门店或生产交付验证。

## INT31 回归与独立评估

两版结果相同。45 组 782 个标准名全部唯一首选，无漏报、额外候选或低分。176 对嵌套（同组 110，跨组 66）单提长名均不带短名，异位两序 352/352 同时保留且首选稳定，含产后护理、头皮护理分别与护理并列。别名 3/3、旧键 9/9 首选覆盖无多报，低分分别 3、8，文件名等诱导 9/9 无候选。

名称、别名、旧键权重由 0.50、0.40、0.30 调至 0.84、0.78、0.72。低分按整组置信度严格小于 0.80 统计。单一明确名 0.84 仍待审，混合和重叠双候选 0.69 仍待审，跨组同形歧义回归通过。空店、同类店、异类店结果一致。权限、目标、渠道、必需素材、目标偏好、精确性与成本排序通过。另以临时 MatchOrder 子类依次撤销三个授权至空，拦截测试客户端创建成功后的返回值，在审核前绑定有效模板并实查匹配，明确名与混合均未命中，审核后命中，再撤权归空。

|冻结口径（A、B 各自）|样本|首选|覆盖|误报|漏标|低分|实际 pending / approved|
|---|---:|---:|---:|---:|---:|---:|---|
|独立标签|16|6|6|1|10|未单采|16 / 0|
|独立组|18|8|8|0|10|15|18 / 0|
|原自然五例|5|5|5|0|0|4|5 / 0|
|对照|6|未测|未测|泛词子集 0/2|未测|5|6 / 0|
|全部响应|29|不合并|不合并|不合并|不合并|24|29 / 0|

标签与组样本重叠，误报和漏标也可重叠。原五例每条只有一个候选。HTTP 复核状态来自纠正前响应，不能用低分、候选个数或纠正后命中推算。人工词表的覆盖量不能代表泛化准确率。

## B 的五行业真实 HTTP

以下五行业表来自既有场景脚本，独立评估的标签 16 条、组 18 条以及另列的原五例回归均按各自脚本计分，不以本表改写分母或预期。入库不带人工行业。首选和误漏在纠正前统计。五条均 pending、零自动批准，均经人工纠正与复核才做下表匹配。

|场景|自动首选|置信度|按脚本误报 / 漏标|人工目标|复核后匹配|
|---|---|---:|---|---|---|
|火锅|火锅|0.99|0 / 0|火锅|命中|
|洗浴汤泉|洗浴中心|0.79|组级 0 / 0|洗浴|命中|
|奶茶店|奶茶店|0.58|0 / 0|奶茶店|命中|
|电影院|电影院|0.52|0 / 0|电影院|命中|
|博物馆|博物馆|0.58|0 / 0|博物馆|命中|

洗浴汤泉是组名，含 13 个有效细分，组名无法唯一指定洗浴。唯一自动首选洗浴中心与人工目标洗浴同组，按原脚本四条细分加一条组级判定为 5/5，零误漏。若额外严格对照人工目标，则洗浴中心错选一次且漏掉洗浴一次，细分一致 4/5。SCENE_REVOKE_OK。此表与独立冻结集分开。

## Chrome 九场景与失败记录

原八项脚本与当时的页面观察各运行一次，均退出 2，保留 INCOMPLETE。页面字节、健康检查及运行后复查通过。附加观察的脱敏路由见同目录 int31-chrome.json。身份切换期间有来源列表 403，关闭连接时服务端出现 WinError 10054，未见运行后健康检查失败。

|场景|结果与实测边界|
|---|---|
|authorized-fetch|通过。选择授权来源，无需本地文件，入库 201。|
|manual-file|通过。浏览器实际选取合成 MP4，暂存后提交。|
|omit-labels|通过。两入口自动模式省略 labels，未提供人工行业。|
|text-only|混合文本通过。页面可见词法 v2、两个标准名各 0.840、权重 0.84、整组 0.69、阈值 0.80、混合冲突与低分待审提示。|
|visual-only|原 intake.json 标为 untested。后续独立 Chrome 对照实测 0/1，空候选、零分。相同字节添加标题后命中，属于文本能力。|
|no-evidence|安全回退通过。手工无文字片未知且批准禁用。独立 HTTP 无文字画面强行批准返回 422，回读未变。|
|correct-review-history|通过。纠正至 r2，复核响应在服务端 200 后丢弃，同作用域同目标同键重试 200，回读 r3 仅两条历史。|
|revocation|通过。撤权后直接回读原匹配视频 403，详情隐藏、标签清空、列表无卡片。另一路手工片撤权后 403、清屏、来源移除。|
|shop-match|通过。同一作用域、门店、素材及渠道，已批 r3 命中 local-tour@1，撤权后 200 空匹配，旧命中消失。|

## 纯画面补测与实现边界

首次仓外补测固定在 90122a39dcbdefd13547a677ec7ea484ae60b4f7。其后 97049818c926f9ba4f0e1c70b682f0a274cb8897 仅增加同步工具的精确登记及负例。仓内新增独立入口复现相同结果，未更换前端、后端、QA 或原八项判据。原 int31-chrome.json 保留其采集时的未测状态。

1. 复用 HTTP 对照的 cinema_clip，生成一份自绘影院示意片。预定目标为电影院，画面为银幕、四排座椅与过道，320×240、12 帧/秒、24 帧，无文字或音轨，仅容器技术字段。此静态示意图不代表自然视频总体。
2. 两次使用独立空库和独立 Chrome 配置，随机回环端口。授权登记同一字节，按摘要在内存核实 201 响应。入库时无店、无行业预填，浏览器授权拉取请求不含文件名、标签、门店或文本。仅第二库的来源登记增加标题“电影院”。
3. 两次响应和可见页面均核对 video:decoded 与 frame:0ms。只对无标题片切换复核员回读原记录，再新建测试店，授予范围、绑定通用模板并补齐素材，页面发起实际匹配。

|观察|无文字原片|同片加登记标题|
|---|---|---|
|行业、整组分数、状态|空，0，pending r1|唯一首选电影院，0.84，pending r1|
|复核|可见批准按钮禁用，独立 HTTP 强行批准 422 INVALID_LABELS，历史仍空|未测|
|匹配|200 no_match，零命中，缺槽 0，页面无命中卡片|未测|
|语义计分|画面 0/1|只计文本命中|

上述匹配同时具备未知和未批条件，未单独归因。首次仓外驱动误用双入口 omit-labels 汇总而失败，改为直接核对唯一授权请求及授权来源。另有 Chrome 退出时配置目录短暂占用，仓内入口等待退出。独立入口退出 0 只表示回退及标题对照符合现状，原 --intake 仍返回 2，不能据此记为九项全过。

**文案风险。** apps/web/index.html 第 322 行“基于视频帧与文本线索同步自动标注”与 docs/phase3/intake.md 第 26 行的帧和文本表述相近，容易被理解为画面参与行业评分。services/api/intake_auto.py 第 547–555 行从元数据提取文本信号，第 710–719、777 行把帧引用写入依据。当前实现未按画面内容判行业。若将契约中的视频帧要求理解为语义识别，该项仍缺失。services/api/README.md 第 51、133 行已声明能力边界。页面第 318 行字幕是可选输入，未见自动 OCR 或 ASR 承诺。未改业务或契约。

## 重现

在对应阶段的独立检出根目录执行。需 Python 3.11、Pillow、Node 24、Chrome、FFmpeg 和 ffprobe 在本机可用。PowerShell 下按需设置 CHROME，勿指定共享库或固定端口。以下分阶段运行，B 额外运行场景单测及本轮页面检查。

~~~powershell
$env:PYTHONUTF8='1'
$env:PYTHONPATH='services/api;services/api/tests;tests/qa07'
python -B tests/integration/intake_catalog_control.py
python -B services/api/tests/auto_label_catalog_audit.py
python -B tests/integration/intake_shop_control.py
python -B tests/integration/intake_match_order.py
python -B -m unittest test_auto_label_natural test_intake.IntakeAutoLabelHttpTests test_intake.IntakeMatchTests
# A 的冻结脚本固定指向 8ad20f1
python -B tests/qa07/holdout_split.py
# 以下仅 B
python -B -m unittest test_auto_label_scene
node --test apps/web/tests/unit.test.mjs tests/integration/intake_evidence.test.mjs
python -B apps/web/tests/http_test.py
python -B tests/integration/video_intake_contract.py
python -B tests/integration/intake_visual_control.py
python -B tests/integration/start.py --intake
# 在包含补测入口的提交单独运行，无需重复前八项
python -B tests/integration/start.py --visual-control
~~~

INT31 后端单测 A 26、B 33，另各有门店 2、排序 2、临时门禁 1 通过。本轮前端与取证单测合计 81 通过，真实前端 HTTP 检查通过，契约 5、画面对照 2 通过。

B 冻结脚本只在仓外副本换目标 SHA 和父 SHA，五行业脚本用运行时同样替换。未改题目、预期或评分。以下 Python 从仓根各自独立运行一次，分别传入 holdout_split 和 scene_revoke_live，保留汇总即可。

~~~python
import runpy, sys
name = sys.argv.pop(1)
m = runpy.run_path("tests/qa07/" + name + ".py")
key = "BACKEND" if name == "holdout_split" else "COMMIT"
parent = "BACKEND_PARENT" if key == "BACKEND" else "PARENT"
m["main"].__globals__.update({
    key: "df99549715aea63cd521642054dc1914dd3528d8",
    parent: "ba06084f5f642cc37c8e8246d0a4dfb56c4546df",
})
raise SystemExit(m["main"]())
~~~

附加页面观察只在 Node 加载测试驱动时插入，未替换业务响应。将下段保存到仓外 probe.mjs，设置 NODE_OPTIONS 为 --import= 加该文件的 file URI，重新运行 start.py --intake，核对 VISIBLE_SCORE_OK 与 SAME_ID_CLEAR_OK，之后移除该环境设置。

~~~js
import {registerHooks} from 'node:module';
registerHooks({load(url,ctx,next){
 const r=next(url,ctx);
 if(!url.endsWith('/intake_flow.mjs')) return r;
 let s=String(r.source).replace("checks.push('mixed-pending');", `checks.push('mixed-pending');
 const shown=await js('Array.from(intakeDetailLabels.children).filter(x=>x.checkVisibility()).map(x=>x.innerText)');
 const ev=shown.find(x=>x.includes('标注依据 evidence'))||'';
 if(['engine=deterministic-catalog-lexical-v2','confidence=0.690','threshold=0.80','gate=mixed_or_conflict','tag=博物馆 score=0.840','tag=电影院 score=0.840','source=catalog.tag.name','w=0.84'].every(x=>ev.includes(x)) && shown.some(x=>x.includes('置信度 0.69（低置信 <0.80）'))) console.log('VISIBLE_SCORE_OK');
 else console.log('VISIBLE_SCORE_FAIL');`).replace("await choose('manual');",`await load();
 await wait('intakeSubmitStatus.innerText.includes("403")');
 if(await js('intakeDetailPanel.hidden && !intakeVideoList.querySelector(".video-card") && !intakeDetailLabels.innerText.trim()')) console.log('SAME_ID_CLEAR_OK');
 else console.log('SAME_ID_CLEAR_FAIL');
 await choose('manual');`);
 return {...r,source:s};
}});
~~~
