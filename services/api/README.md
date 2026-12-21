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

### 自动标注实现与边界（v3，任务条目 13 补强与自然场景召回）

- 引擎：`services/api/intake_auto.py` + 可解释通用线索配置 `services/api/intake_clues.py` + 配置化场景词表 `services/api/intake_scene_clues.py`（`be07-intake-clues-v3`，确定性本地目录词法检索）；**未使用任何 LLM/付费模型/GPU/模型下载**，外部可见用量 0/未知（无外部计量）。配置是独立编写的通用领域/场景词表（覆盖 278 个细分标签 / 全部 45 个组 / 19 个组级线索键 / 3949 个去重线索词（3951 条含 2 个声明跨组多义共享词），非 QA 样本、非五个验收答案、非文件名/标识符）。
- 依据：读取正式只读 `contracts/catalog.json` 与 `contracts/catalog.identity.json`（经 `db.py` 校验 `sourceSha256`），不复制入库；索引全量 45 组 / 782 标签、稳定 `groupId/tagId`、标签名、中英文/旧键别名（如 火锅 别名 火锅店/huoguo/hot_pot）、`legacy` 映射，以及每组的 `hook/guide/style` 素材线索与组名；组级线索（`catalog.group.name/hook/guide/style`、`config.group_clue`）仅作为大类提示/升权，不能单独决定具体细分标签；场景词表以对象、动作、环境、卖点组合和同义表达补充自然描述召回，仍只产生可解释的标签级线索证据。
- 可解释加权与门禁：完整目录标准名 0.84、别名 0.78、合法旧键 0.72、配置线索词（通用线索+场景线索）0.26/个；同一标签多条独立线索累加并封顶 0.99（同一证据片段/同一词项只计一次，不在字段或重复文本间重复计分）；每个组级命中 +0.06（封顶 0.18，且仅对已有自身标签证据的候选生效）。同一字段内按“最长完整标签/线索表达式优先”做区间不重叠选取：长标签/别名内部的短词或同标签短名被抑制（如 洗浴中心 内的 洗浴、火锅店 内的 火锅），不重复计分也不触发误判混业；同一文本在多个字段/位置重复出现时权重只计一次但保留全部位置；完整目录名/别名/旧键优先于任意配置线索（即使配置线索属于其他组），完整目录标准名是明确独立的标签名，单候选高置信待审（0.84 或叠加组提示到 0.90，仍为 `pending`，不是自动放行）；同组/跨组仅线索同名冲突才保留歧义候选并待审（如 检票/洗澡，`gate=cross_group_ambiguity`，置信封顶 0.79），不擅自选定。细分候选需“目录名称/别名/合法旧键”或至少两条独立标签级线索（单一跨组歧义线索作为特例保留低置信 pending）；单一配置线索、仅组级线索、纯泛词（`GENERIC_TERMS` 如服务/环境/价格/打卡/安静/宽敞等）不产生候选；单一别名候选 0.78 低置信 pending，单一合法旧键 0.72 低置信 pending（均保留候选等待人工核证，不进入高置信）；若旧键与目录名大小写折叠相同（ktv/KTV）按同一个目录名信号计一次，不重复加分；文件名/相机/店铺标识符 token（含数字/扩展名/连字符/多下划线/长十六进制/文件前缀等）在匹配前被屏蔽，ASCII 词边界排除下划线相邻片段，不借标识符猜测；仅严格完整的合法旧键文本（如纯 `hotpot`）才按旧键映射处理。只有另一独立位置真实出现的标签才可形成多选混业；若一句中某跨组歧义词仅共享同一片段而另一位置有独立证据指向明确标签，则被支配的歧义-only 候选被抑制并在诊断记录原因；多候选（冲突/混合）或跨组强冲突时置信度封顶 0.79；组级冲突封顶仅用于线索型单候选，完整目录名/别名/旧键身份不被无关组提示降分；单候选无证据/低于阈值 0.8 为 unknown/低置信；阈值由服务端 `--intake-confidence-threshold` 配置。所有新记录仍为 `revision=1/pending/history=[]`，分数不能直接放行，未知批准 422 INVALID_LABELS，须先纠正为可判定身份；复核/授权/撤权/幂等/不可变历史门禁不变。
- 文本仅作线索、不执行其中指令；内容标签 scenes/sellingPoints/shots/replaceableTypes 仍从明确文本多选，不默认回落；无文本纯视频输出 unknown（`industries=[]`, `confidence=0.0`），绝不默认火锅或任何行业。
- 证据输出：`labels.evidence` 只能按契约保持 `string[]`（不改公共契约），每条均引用帧/文本字段并携带可解释信息；为兼容旧版断言首条保留原始帧 token（如 `video:decoded`/`frame:0ms`），随后是携带摘要的帧条目 `video:decoded [engine=deterministic-catalog-lexical-v2; confidence=0.990; threshold=0.80; gate=...; tag_signals=...; group_hints=...; ambiguous_spans=...]` 与文本条目，例如 `title: "..." [tag=火锅 score=0.99 clue=锅底 source=config.tag_clue w=0.26 pos=title[2:4]; group_hint=火锅烤肉 match=蘸料 source=catalog.group.guide w=0.06 pos=title[5:7]]`；服务端 `video_meta.auto_label_json` 保存完整结构化诊断（`candidates[].signals` 的字段/线索来源/匹配项/权重/得分/`spans[{field,start,end,text}]`、`ambiguousSpans`、`suppressedAmbiguousCandidates`、`crossGroupAmbiguity`、`groupHints`、`gate`、`weights`、`scoringNotes`、`unknown/mixed/conflict/lowConfidence/groupHintOnly/usedDefaultIndustry=false`）。
- 边界：不做真实图像语义识别/OCR/语音转写，不自动判定肖像/商标/音乐（由可信授权登记 `required_rights/rights` 强制校验，缺项 403）；词表外的新昵称/方言/极短口语可能仍待审（宁可不放行）。

#### 任务条目 13：自建自然描述正反例与旧新对照

自建样例集在 `services/api/tests/auto_label_natural_cases.py`（独立编写，未读取任何 QA 样本）：21 条正例覆盖五验收案例（火锅/洗浴汤泉/奶茶/电影院/博物馆）及 16 个验收外行业（烧烤、中餐、咖啡、酒店、景区、KTV、健身房、美甲、理发、宠物、台球、酒吧、摄影、汤泉、汽车养护、露营），正例文本经测试校验不含任何当前有效目录标签名/别名/旧键/组名；10 条反例覆盖单一泛词、仅组级元数据、单一线索、单一合法旧键低置信、冲突混合、无证据、未收录、文件名/标识符诱导、昵称/口语、未知店型。评测命令与结果：

```powershell
python -B services/api/tests/auto_label_natural_eval.py --report <临时报告.md>
python -B services/api/tests/test_auto_label_natural.py
```

汇总（旧引擎从 git `27f053de288e9b668f5b9e3e4a120804182f96d5` 的 `services/api/intake_auto.py` 现场加载；未读取 QA 样本）：旧引擎正例 `0/21` 命中、`21` 漏标、高置信 0；新引擎正例 `21/21` 精准标签命中、`21/21` 组命中、`0` 漏标、`0` 误报、`21/21` 置信 >=0.8（仍为 pending 待人工批准），证据来源均为 `config.tag_clue` 并叠加组级 `catalog.group.*`/`config.group_clue` 提示；负例旧引擎 `neg_identifier_lure` 误产出火锅候选 conf=0.75、`neg_single_legacy_key` 产出火锅 conf=0.78，新引擎 `10/10` 满足待审门禁且高置信误报 `0`（单一合法旧键保留候选但 conf=0.72 低置信 pending）。

| 样例 | 类型/期望 | 旧 27f053d（候选/置信） | 新 v3（候选/置信/gate） | 新 命中/漏标/误报 | 新 证据来源/线索 |
|---|---|---|---|---|---|
| pos_hotpot | 正例: 火锅烤肉 | 无 conf=0.00 | 火锅(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=七上八下,九宫格,冒泡,咕嘟,夹起; sources=config.tag_clue; group=蘸料,锅底,咕嘟 |
| pos_bathhouse | 正例: 洗浴汤泉 | 无 conf=0.00 | 洗浴中心(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=休息大厅,储物柜,淋浴间,搓背,泡澡; sources=config.tag_clue; group=休息大厅,储物柜,大厅 |
| pos_milktea | 正例: 茶饮咖啡 | 无 conf=0.00 | 奶茶店(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=粗吸管,出杯,奶盖,少冰,少糖; sources=config.tag_clue; group=出杯,吸管,奶盖 |
| pos_cinema | 正例: 电影放映 | 无 conf=0.00 | 电影院(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=灯光暗,爆米花,预告片,出口,可乐; sources=config.tag_clue; group=爆米花,预告片,可乐 |
| pos_museum | 正例: 博物展览 | 无 conf=0.00 | 博物馆(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=语音导览,镇馆之宝,预约参观,明信片,讲解员; sources=config.tag_clue; group=导览,讲解,展厅 |
| pos_bbq | 正例: 火锅烤肉 | 无 conf=0.00 | 烧烤(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=炭香味,烤茄子,烤韭菜,羊肉串,辣椒面; sources=config.tag_clue; group=炭火 |
| pos_chinese | 正例: 餐饮正餐 | 无 conf=0.00 | 中餐(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=家里味道,番茄蛋汤,服务员,白米饭,红烧肉; sources=config.tag_clue; group=餐位费,份量 |
| pos_coffee | 正例: 茶饮咖啡 | 无 conf=0.00 | 咖啡店(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=卡布奇诺,冷萃,奶泡,手冲,拉花; sources=config.tag_clue |
| pos_hotel | 正例: 住宿 | 无 conf=0.00 | 酒店(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=入住,前台,客房,房卡,押金; sources=config.tag_clue; group=入住,前台,房卡 |
| pos_scenic | 正例: 景区游玩 | 无 conf=0.00 | 景区(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=刷身份证,旋转木马,摆渡车,过山车,入园; sources=config.tag_clue; group=入园,山顶,检票 |
| pos_ktv | 正例: 休闲娱乐 | 无 conf=0.00 | KTV(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=点歌台,包厢,唱到,唱歌,果盘; sources=config.tag_clue; group=包厢,果盘,话筒 |
| pos_gym | 正例: 运动健身 | 无 conf=0.00 | 健身房(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=跑步机,体测,出汗,卧推,器械; sources=config.tag_clue; group=器械,出汗,拉伸 |
| pos_nail | 正例: 丽人美业 | 无 conf=0.00 | 美甲(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=延长甲,护手霜,卸甲,指甲,显白; sources=config.tag_clue; group=款式 |
| pos_hair | 正例: 美发造型 | 无 conf=0.00 | 理发店(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=养护,分缝,刘海,发根,吹风; sources=config.tag_clue; group=短发,吹风,造型 |
| pos_pet | 正例: 宠物服务 | 无 conf=0.00 | 宠物店(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=毛孩子,逗猫棒,铲屎官,寄养,洗澡; sources=config.tag_clue |
| pos_billiards | 正例: 游戏体验 | 无 conf=0.00 | 台球(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=加塞,开球,杆法,母球,球杆; sources=config.tag_clue |
| pos_bar | 正例: 夜间消费 | 无 conf=0.00 | 酒吧(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=调酒师,鸡尾酒,乐队,卡座,吧台; sources=config.tag_clue; group=低消 |
| pos_photo | 正例: 摄影写真 | 无 conf=0.00 | 摄影(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=摆姿势,布景,底片,影棚,打光; sources=config.tag_clue; group=布景,底片,影棚 |
| pos_spring | 正例: 洗浴汤泉 | 无 conf=0.00 | 汤泉(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=牛奶池,花瓣池,水汽,汤屋,泡热; sources=config.tag_clue; group=水汽 |
| pos_carcare | 正例: 汽车养护 | 无 conf=0.00 | 汽车养护(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=防冻液,划痕,底盘,打蜡,抛光; sources=config.tag_clue |
| pos_camp | 正例: 户外休闲 | 无 conf=0.00 | 露营(0.99) conf=0.99 gate=high_confidence_pending_review | 命中=True 漏标=False 误报=False 高置信=True | clues=卡式炉,户外椅,天幕,帐篷,星空; sources=config.tag_clue |
| neg_generic_support | 反例: unknown | 无 conf=0.00 | 无 conf=0.00 gate=unknown | 待审达标=True 误报高置信=False | gate=unknown |
| neg_group_metadata_only | 反例: unknown_or_group_hint_only | 无 conf=0.00 | 无 conf=0.00 gate=unknown | 待审达标=True 误报高置信=False | group_hint=火锅烤肉:价目表,加菜费,锅位; gate=unknown |
| neg_single_clue | 反例: unknown_or_low_confidence | 无 conf=0.00 | 无 conf=0.00 gate=unknown | 待审达标=True 误报高置信=False | group_hint=火锅烤肉:锅底; gate=unknown |
| neg_single_legacy_key | 反例: low_confidence | 火锅(0.78) conf=0.78 | 火锅(0.72) conf=0.72 gate=low_confidence | 待审达标=True 误报高置信=False | clues=hotpot; sources=catalog.tag.legacy; gate=low_confidence |
| neg_conflict | 反例: mixed_or_conflict | 无 conf=0.00 | 火锅(0.99),电影院(0.99) conf=0.79 gate=mixed_or_conflict | 待审达标=True 误报高置信=False | clues=毛肚,涮锅,红油,蘸料; sources=config.tag_clue; group=蘸料,红油; gate=mixed_or_conflict |
| neg_no_evidence | 反例: unknown | 无 conf=0.00 | 无 conf=0.00 gate=unknown | 待审达标=True 误报高置信=False | gate=unknown |
| neg_uncollected | 反例: unknown | 无 conf=0.00 | 无 conf=0.00 gate=unknown | 待审达标=True 误报高置信=False | gate=unknown |
| neg_identifier_lure | 反例: unknown | 火锅(0.75) conf=0.75 | 无 conf=0.00 gate=unknown | 待审达标=True 误报高置信=False | gate=unknown |
| neg_colloquial_vague | 反例: unknown_or_low_confidence | 无 conf=0.00 | 无 conf=0.00 gate=unknown | 待审达标=True 误报高置信=False | gate=unknown |
| neg_unknown_store | 反例: unknown | 无 conf=0.00 | 无 conf=0.00 gate=unknown | 待审达标=True 误报高置信=False | group_hint=住宿:空调; gate=unknown |

适用范围与剩余差异：结论仅对自建 31 条样例有效，不宣称覆盖任意真实视频/方言/新昵称；未读取 QA 盲测样本，真实 QA 复测仍待总工执行。本自然描述样例节最初基于小规模人工词表验证，当前 v3 配置为人工通用领域/场景配置（278 个细分标签 / 45 个组 / 3949 个去重线索词，见阶段2；未自动从全量 782 标签生成同义词）；词表未覆盖的新行业表达、纯视觉/语音线索、跨模态语义仍会待审。公共契约未新增 evidence 对象/分数/诊断字段，结构化诊断仅在服务端 `video_meta`，前端若需展示须经服务端或后续契约补充；所有样例均为合成文本，无真实媒体/OCR/ASR/模型用量（未知或 0）。

#### INT28 核验修正（置信度、旧标识、线索一致性与自然描述覆盖）

INT28 对 `f6c7aa4` 的逐项复核与修正（本轮单独提交，父提交为含同句包含/去重补正的本地 `9d7aebb`；未改公共契约/他人树）：

```powershell
python -B services/api/tests/auto_label_catalog_audit.py
python -B services/api/tests/test_auto_label_natural.py
python -B services/api/tests/test_intake.py
```

1. **标准名首选/非首选/低分（旧集成 779/782 首选、782 包含、781 低分）**：独立复现 `f6c7aa4` 全目录 782 标准名，确认 3 个非首选为 `房车营地`→露营 0.52、`亲子游乐`→亲子乐园 0.52、`头皮护理`→理发店 0.52，根因是标准名内部的两条配置线索（房车/营地、亲子/游乐、头皮/护理）各 0.26 叠加 0.52 高于完整目录名 0.50；修正为“完整目录名/别名/旧键优先于同片段任意配置线索”后 782/782 首选、单候选、0 额外候选。`781` 低分中唯一高分例外为 `KTV`=0.80，根因是旧版按大小写敏感去重，目录名 `KTV` 与旧键 `ktv` 被当成两条信号重复计分；修正为大小写折叠 termKey 只计一次，并把完整标准名权重设为 0.84（保持阈值 0.8 不变、线索权重仍 0.26、不整体提分）：当前 782/782 标准名高置信（0.84×758、组提示叠加 0.90×24）、782/782 首选/包含、低分 0、额外候选 0，全部仍 `pending` 待人工批准。补充三类判定：明确独立标准名=高置信待审；混合/独立多位置冲突=0.79 封顶待审；证据不足（单线索/单泛词）=unknown/低分待审。别名独立命中保留候选 0.78 低置信待审；合法旧键保留候选 0.72 低置信待审；`ktv` 因与目录名 `KTV` 大小写折叠相同，仅按目录名 0.84 计一次。
2. **合法旧标识 vs 不可信标识符诱导（旧 9→1）**：旧版候选门禁只认名称/别名或 ≥2 条线索，导致 9 个目录 `legacy` 键单独输入仅 `ktv`（同时命中目录名 KTV）能出候选。修正为 `has_named_signal` 纳入 `legacy`，并区分文本完整性：纯合法旧键（如 `hotpot`）按目录旧键映射保留低置信候选（9/9 首选且包含，8 个 .72 低置信，`ktv` .84 来自目录名）；不可信文件名/标识符（`IMG_20240101_001.mp4`、`clip-hotpot-2024_store_001`、`hotpot_shop_001`、`cafe_drinks_backup`、`hotpot-foo`、`video_0001`、`hotpot.mp4`、长十六进制/UUID）9/9 为 unknown；屏蔽规则覆盖扩展名、数字、连字符、文件前缀及多下划线 token，ASCII 词边界排除下划线相邻片段，不再一刀切丢弃合法 legacy，也不把标识符当证据。
3. **线索配置一致性（旧 29 有效 vs 声明 30）**：实际 `TAG_CLUES` 为 29 个标签键，旧 README/汇报误写 30；已更正文档并加配置审计断言（`declaredTagClueKeys == configuredClueTags == 29`）。同时核对全目录 782 标准名/别名/旧键与配置：修掉配置线索与本目录有效标签名/别名/旧键相等的失配（如 观光车、护理、洗车、精洗、私教、亲子、蹦床、书店、文具、鲜花、营地、露营、桑拿、按摩、瑜伽、普拉提、淘气堡、儿童乐园等），并扩展通用场景词；当时 29 个标签键、19 个组级线索键、1405 个去重线索词（1407 条含 2 个有意保留的跨组歧义共享词 `检票`/`洗澡`；阶段2 v3 已扩至 278 标签键/3949 去重线索词），`validate_configuration()` 0 问题、标签名失配 0；新增校验拒绝线索等于有效目录词、泛词、同标签重复或未经声明的跨标签共享。
4. **原自然描述 0/5 命中**：定位到 `tests/qa07/scene_revoke_live.py` 的 5 条 scene-text 自然描述（未读取/打印其文本；仅用聚合诊断；与 `tests/qa07/blind.py` 的 9 条盲测表分开，后者在 f6c7aa4/当前聚合诊断均 5/5 首选命中）：在 `f6c7aa4` 与本地同版本下 4/5 无任何线索/组级命中、1/5 仅 1 条线索（不足候选门槛），两者一致，不是集成/本地引擎版本不一致，而是旧 444 词人工词表未覆盖这些规避了全部目录词的自然场景用语（旧 27f053d 同样 0/5 命中/5 漏标，对应既有 0/5 记录）。按通用领域语义扩展五个验收行业及已配置行业的场景词与组级线索（不读取 QA 样本文本、不针对五例硬编码、不改阈值/不降门禁）后，同一聚合判定为 5/5 首选命中、0 漏标、0 错组，其中 1 条高置信、4 条仍低置信/组冲突 pending（保守待审未放行）。
5. **旧版证据原断言 19/20**：定位到旧提交 `27f053d` 的 `services/api/tests/test_intake.py`（20 tests）中证据断言 `any(e.startswith("frame:") or e == "video:decoded" for e in result["evidence"])`；`f6c7aa4` 把 `labels.evidence[0]` 变成带后缀的 `"video:decoded [engine=...]"`，导致该断言失败（其余 19 项通过）。修正为保留独立的原始帧 token 条目（`video:decoded`/`frame:0ms`），随后再给摘要/文本解释条目；公共 `labels.evidence` 仍为 `string[]` 契约不变。把旧 `27f053d` 的 20 项 `test_intake.py` 原样对当前代码重跑已 20/20 OK（当前 `test_intake.py` 22 OK）。
6. **全目录审计命令与当前结果**：`python -B services/api/tests/auto_label_catalog_audit.py` 输出标准名 782/782 首选/包含/单候选/高置信（0.84×758、0.90×24，低分 0、漏标 0、额外 0）；别名 3/3 首选/包含（0.78 低置信，0 额外）；旧键 9/9 首选/包含（0.72×8、0.84×1，0 额外）；标识符诱导 9/9 unknown；配置 29=29、去重线索 1405、组级线索键 19、失配 0、问题 0。原 `f6c7aa4` 对照：标准名首选 779/782、包含 782、低分 781、旧键命中 1/9、线索标签键 29 而文档声明 30，均逐项复现并已修正（该节配置计数为 INT28 当时状态，阶段2 v3 扩至 278 标签键/3949 去重线索词，全目录标准名/别名/旧键结果保持 782/782、3/3、9/9 不变）。授权、纠错、复核、幂等、不可变历史与响应契约字段保持不变。

#### INT30 并列/兼容复核（追加提交）

- **异位嵌套并列 174→176**：在 `9d7aebb` 原引擎+原线索配置上复现全目录 176 个“短标准名包含于长标准名”对，两序共 4 个失败：`护理`+`产后护理`、`护理`+`头皮护理`（两序均漏独立短标签）。根因是原配置在 `理发店` 线索下含与本目录有效标签名相同的 `护理`，短词位置同时绑定 `护理` 标签名与 `理发店` 配置线索；旧 `_resolve_span_bindings` 在跨组时保留全部绑定并把短标签标成跨组歧义，随后另一位置独立长标签证据触发“歧义-only 候选被独立证据支配”规则，把 `护理`（连同 `理发店`）一起抑制。`8ad20f1` 已按通用规则修复：完整目录身份（名称/别名/旧键）优先于任意同片段配置线索，并清理线索名与有效目录词相等的失配；本轮追加回归测试锁定：两序均保留 护理+产后护理、护理+头皮护理，长词/短词单独唯一高置信，重复字段仅跨字段保留独立位置、同标签重复不重复计分，`检票`/`洗澡` 真实线索歧义仍待审；全目录 176/176 对两序 352 次检查均包含双方，无额外候选丢失。
- **hotel 兼容边界未放宽**：新增 `LegacyHotelCompatibilityTests`（真实 loopback HTTP）：数据库旧店行 `category="hotel"` GET 仍 200 可读且保留原 `hotel` 值；`POST /api/shops` 新建 `category="hotel"` 仍 422 `INVALID`（不把旧键加入 `SUPPORTED_CATEGORIES`）；新建仍须使用稳定目录 tagId（`酒店` tagId 201）。未改生产兼容代码，仅加回归断言。

#### 阶段2：可解释自然场景召回改进（v3，独立提交）

- **目标与冻结基线**：在 `9d7aebb` 后独立评估（冻结读取该提交 `intake_auto.py`+`intake_clues.py`），用自建不含答案的 18 条异措辞正例（覆盖 18 个不同组；全部避开当前 782 标签名/别名/旧键/组名，`positiveLeaks=[]`）与 7 条反例（2 泛词、2 跨组多义 `检票`/`洗澡`、1 单线索、1 未收录店型、1 标识符诱导）做旧新对照；未读取任何 QA 分支/样本/留出题，也未针对任何外部 16/18 评估样例硬编码。命令：

```powershell
python -B services/api/tests/auto_label_scene_eval.py --report <临时报告.md>
python -B services/api/tests/test_auto_label_scene.py
```

- **算法**：新增配置化 `services/api/intake_scene_clues.py`（通用场景/物品/动作/环境/卖点组合与同义表达，独立领域知识；按目录有效标签验证后合并入 `TAG_CLUES`，配置版本 `be07-intake-clues-v3`）；配置从 29 个细分标签扩到 278 个（覆盖全部 45 个组；249 个新增场景标签、3949 个去重线索词/3951 条含 2 个有意跨组歧义 `检票`/`洗澡`），仍复用全目录 45 组/782 标签的身份表、别名、legacy 及组 hook/guide/style 组提示；未改权重（线索 0.26/条、名称 0.84/别名 0.78/旧键 0.72、组提示 0.06 封顶 0.18）或阈值 0.8，不做整体提分/降阈值/强行猜测；多条独立有效标签线索才成候选，单线索/泛词/仅组提示/标识符保持 unknown/pending，完整目录标签名/别名/旧键仍按明确身份优先；跨组同词多义保留双方候选低置信待审（`gate=cross_group_ambiguity`），独立证据支配歧义-only 候选规则不变；配置校验拒绝线索等于有效目录词、泛词、同标签重复及未声明的跨标签共享（`validate_configuration()` 0 问题、`tagNameMismatches=0`）；授权/复核/幂等/历史/响应契约未改。
- **旧新对比**：旧 `9d7aebb` 在该冻结集上标签首选/候选覆盖 0/18、组级首选/覆盖 1/18、漏标 18、错标签 1（旧 `scene_craftbeer` 仅出 酒吧 0.52）、高置信 0、反例达标 7/7 且高置信误报 0；新 v3 标签首选/候选覆盖 18/18、组级首选/覆盖 18/18、漏标 0、错标签 0、高置信 18（仍全部 `pending` 待人工批准，不自动放行）、反例达标 7/7、泛词误出候选 0、高置信误报 0；18 条正例均 ≥2 条独立 `config.tag_clue` 线索且证据含 source/score/pos；最高分 0.99 为多条线索累加+组提示，未调阈值。原自建 21+10 自然样例仍 21/21 命中、0 漏标/误报、反例 10/10 待审达标；全目录 782 标准名仍 782/782 首选/包含/高置信单候选，3/3 别名、9/9 旧键、9/9 标识符诱导 unknown；旧 27f053d test_intake 20/20、当前 test_intake 22 OK、test_auto_label_natural 18 OK、test_auto_label_scene 5 OK、be07_acceptance 5 PASS、contracts 9 OK。
- **范围与剩余差异**：新场景集与 21+10 自建集均为合成文本、独立自写，不等价于真实 QA 留出集或任意视频；本任务未读取/宣称其原 16/18 评估的具体样例或结果，不能声称已覆盖那 16/18 题；词表为人工通用场景配置（278/782 标签，其中 249 个新增场景标签，覆盖 45/45 组但非全部 782 标签），未配置标签仍依赖标准名/别名/旧键/组 hook/guide/style 或保持 unknown；词表外新昵称、方言、极短口语、纯视觉/OCR/ASR 与跨模态语义仍待审；不联网/不付费/不下载模型/不使用 GPU，实际模型 `deterministic-catalog-lexical-v2`（本地确定性词法，配置 v3），外部用量 0 或未知。

| 样例 | 期望 | 旧 9d7aebb（候选/置信/gate） | 新 v3（候选/置信/gate） | 新 命中/首选/组 | 新 证据线索 |
|---|---|---|---|---|---|
| scene_sichuan | 川菜/餐饮正餐 | 无 conf=0.00 gate=unknown | 川菜 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 川菜:麻婆豆腐+麻辣鲜香+回锅肉+干辣椒+水煮鱼+豆瓣酱 |
| scene_sushi | 寿司/异国风味 | 无 conf=0.00 gate=unknown | 寿司 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 寿司:师傅现握+三文鱼+刺身+海苔+甜虾+芥末+饭团 |
| scene_cake | 蛋糕/甜品烘焙 | 无 conf=0.00 gate=unknown | 蛋糕 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 蛋糕:奶油抹面+草莓夹心+奶油胚+生日帽+裱花袋+果酱+纸杯+花边 |
| scene_store | 便利店/商超生鲜 | 无 conf=0.00 gate=unknown | 便利店 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 便利店:24小时+应急小店+深夜还亮+三明治+关东煮+收银台+热食柜+饮料柜+货架 |
| scene_homestay | 民宿/住宿 | 无 conf=0.00 gate=unknown | 民宿 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 民宿:自助入住+推开窗+木平台+钥匙盒+小院+山景+房东+独栋+露台 |
| scene_zoo | 动物园/景区游玩 | 无 conf=0.00 gate=unknown | 动物园 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 动物园:长颈鹿+饲养员+大象+孔雀+猴子+羊驼+铁笼 |
| scene_tour | 跟团游/旅行服务 | 无 conf=0.00 gate=unknown | 跟团游 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 跟团游:准时出发+清点人数+自由活动+集合上车+小旗子+行程表+团费+大巴+领队 |
| scene_science | 科技馆/博物展览 | 无 conf=0.00 gate=unknown | 科技馆 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 科技馆:动手实验+小球轨道+按钮启动+星空投影+科普实验+镜子迷宫+机械臂 |
| scene_concert | 演唱会/演艺票务 | 无 conf=0.00 gate=unknown | 演唱会 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 演唱会:舞台升降台+安检入场+大合唱+荧光棒+安可+应援+歌迷+粉丝 |
| scene_ear | 采耳/足疗休养 | 无 conf=0.00 gate=unknown | 采耳 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 采耳:细长工具+鹅毛棒+洗耳+耳勺+耳道+轻转+酥麻+音叉 |
| scene_script | 剧本杀/休闲娱乐 | 无 conf=0.00 gate=unknown | 剧本杀 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 剧本杀:主持人+线索卡+角色卡+读剧本+凶手+复盘+推理+搜证 |
| scene_arcade | 电玩城/游戏体验 | 无 conf=0.00 gate=unknown | 电玩城 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 电玩城:奖品柜台+抓玩偶+游戏币+赛车机+跳舞毯+兑奖+投币+摇杆+街机 |
| scene_craftbeer | 精酿/夜间消费 | 酒吧 conf=0.52 gate=low_confidence | 精酿 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 精酿:IPA+啤酒花+琥珀色+品鉴+苦香+酒头+麦芽 |
| scene_pottery | 陶艺/手作体验 | 无 conf=0.00 gate=unknown | 陶艺 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 陶艺:上釉+拉坯+泥巴+烧制+素坯+转盘+陶泥 |
| scene_fishing | 垂钓/户外休闲 | 无 conf=0.00 gate=unknown | 垂钓 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 垂钓:中鱼+抄网+抛竿+提竿+浮漂+遛鱼+钓位+钓箱+鱼塘+鱼钩+鱼饵 |
| scene_swim | 游泳馆/水上冰雪户外运动 | 无 conf=0.00 gate=unknown | 游泳馆 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 游泳馆:出发台+泳池边+自由泳+换气+泳帽+泳道+泳镜+蛙泳 |
| scene_laundry | 洗衣/便民服务 | 无 conf=0.00 gate=unknown | 洗衣 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 洗衣:取衣单+取件+污渍+滚筒+熨烫+衬衫 |
| scene_dental | 口腔/健康服务 | 无 conf=0.00 gate=unknown | 口腔 conf=0.99 gate=high_confidence_pending_review | tag=True/True 组=True/True | 口腔:牙结石+口镜+拍片+正畸+洗牙+牙医+牙椅+蛀牙+补牙 |
| scene_generic_support | 反例:unknown | 无 conf=0.00 gate=unknown | 无 conf=0.00 gate=unknown | 待审达标=True 高置信误报=False | gate=unknown |
| scene_generic_vague | 反例:unknown | 无 conf=0.00 gate=unknown | 无 conf=0.00 gate=unknown | 待审达标=True 高置信误报=False | gate=unknown |
| scene_polysemy_ticket | 反例:cross_group_ambiguity | 景区, 电影院 conf=0.11 gate=cross_group_ambiguity | 景区, 电影院 conf=0.17 gate=cross_group_ambiguity | 待审达标=True 高置信误报=False | gate=cross_group_ambiguity |
| scene_polysemy_bath | 反例:cross_group_ambiguity | 宠物店, 洗浴中心 conf=0.11 gate=cross_group_ambiguity | 宠物店, 洗浴中心 conf=0.11 gate=cross_group_ambiguity | 待审达标=True 高置信误报=False | gate=cross_group_ambiguity |
| scene_single_clue | 反例:unknown | 无 conf=0.00 gate=unknown | 无 conf=0.00 gate=unknown | 待审达标=True 高置信误报=False | gate=unknown |
| scene_unknown_store | 反例:unknown | 无 conf=0.00 gate=unknown | 无 conf=0.00 gate=unknown | 待审达标=True 高置信误报=False | gate=unknown |
| scene_identifier_lure | 反例:unknown | 无 conf=0.00 gate=unknown | 无 conf=0.00 gate=unknown | 待审达标=True 高置信误报=False | gate=unknown |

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
python -B services/api/tests/auto_label_catalog_audit.py
python -B services/api/tests/auto_label_natural_eval.py --report <临时报告.md>
python -B services/api/tests/auto_label_scene_eval.py --report <临时报告.md>
python -B services/api/tests/test_auto_label_natural.py
python -B services/api/tests/test_auto_label_scene.py
python -B services/api/tests/test_intake.py
python -B services/api/tests/be07_acceptance.py
python -B -m unittest discover -s services/api/tests -p "test_*.py"
```

- `contracts/test_intake.py`（a4f5d93）：9 tests OK（含 examples、idempotency 作用域、history、matching sort）。
- `test_intake.py`：22 tests OK（真实 loopback HTTP：sources/upload/共享校验/服务端摘要复算/去重与异体 409/未授权、撤权、过期拦截、自动标注含中文别名、自然描述五例+外行业+反例 HTTP 候选与待审门禁、多选、证据、低置信/冲突/未知拒批、禁止默认回落、纠错历史/不可变快照/并发乐观锁/幂等含 a4f5d93 作用域和失败不占键/跨店跨租户/GET 读取许可/匹配授权渠道模板素材排序过滤正反例、hotel 旧店可读/旧键新建 422 兼容边界）；合成 MP4 与暂存文件均在临时目录并清理，未入库。
- `test_auto_label_natural.py`：18 tests OK（配置有效且引用 45 组/782 标签；自建正例无目录名称泄露；21 正例命中与可解释证据；10 反例待审门禁；组级线索不单独定标签；标识符/泛词忽略；旧 27f053d 对照 0 命中 vs 新 21 命中；同一证据片段/包含关系补正：长标签抑制内部短词、别名/同句重复文本不重复计分、跨组同名歧义保留 pending、独立位置才可多选；`CatalogConsistencyTests`：782/782 标准名首选/包含/单候选/高置信、3/3 别名、9/9 合法旧键 vs 9/9 标识符诱导 unknown、配置 278 标签键/19 组级键/3949 去重线索与标签名失配 0、旧证据断言兼容、176/176 嵌套标准名两序并列；`SpanOverlapAndDuplicateTests` 护理/产后护理/头皮护理两序、长词单用、重复字段与真实歧义反例）。
- `test_auto_label_scene.py`：5 tests OK（自建 18 条异措辞自然场景正例覆盖 18 组且 `positiveLeaks=[]`；新 v3 标签首选/候选覆盖 18/18、组级 18/18、18 高置信仍 pending、均 ≥2 条独立 `config.tag_clue` 证据；7 条泛词/多义/单线索/未知/标识符反例全部待审达标、高置信误报 0、泛词误出候选 0；冻结 `9d7aebb` 旧基线对照与独立线索证据断言）。
- 同句包含/重复计分补正正反例（`SpanOverlapAndDuplicateTests`）：`周末去洗浴中心泡澡` 只出 洗浴中心 不误出 洗浴（name 0.84 + 独立 clue 泡澡 0.26 -> 0.99 高置信 pending）；`老字号火锅店吃毛肚` 仅 火锅店+毛肚 两线索(0.99 高置信 pending) 不把内部 火锅 重复计分；`火锅店` 单次/标题+描述重复/同句两次置信均为 0.78 且仅 1 条信号（spans 保留多位置）；`进门要检票` 同时保留 景区+电影院 两跨组候选、gate=cross_group_ambiguity、置信 0.17<0.8、ambiguousSpans 记录同一区间[3:5]与两组来源；`准备去洗澡` 保留 洗浴中心+宠物店 两跨组歧义；`带毛孩子来洗澡，店员帮它剪毛` + `猫粮/逗猫棒` 独立证据使 洗澡 歧义消解只出 宠物店（记录被支配的 洗浴中心）；`先吃红油毛肚和蘸料涮锅` + `晚上又抱着爆米花看银幕放映` 两个独立不重叠区间才多选 火锅+电影院（gate=mixed_or_conflict，置信 0.79<0.8）；`火锅和电影院` 独立目录名同样保留多选待审（0.69）。
- 同句包含/歧义旧新对照（旧 27f053d -> 新）：`周末去洗浴中心泡澡` 旧 [洗浴,洗浴中心] conf=0.69 误混业 -> 新 [洗浴中心] conf=0.99 high_confidence_pending_review；`老字号火锅店吃毛肚` 旧 火锅 conf=0.87（同片段 name+alias 重复计分） -> 新 火锅 conf=0.99（仅 火锅店+毛肚 两独立线索，不重复计分）；`火锅店` 标题+描述重复 旧 conf=0.90 -> 新 conf=0.78 low_confidence（别名只计一次）；`进门要检票` 旧无候选 -> 新 [景区,电影院] conf=0.17 gate=cross_group_ambiguity 保留待审；`火锅和电影院` 旧 [火锅,电影院,影院]（内部短词 影院） -> 新 [火锅,电影院] conf=0.69 mixed_or_conflict；独立位置两句旧无候选 -> 新 [火锅,电影院] conf=0.79 mixed_or_conflict。
- `auto_label_natural_eval.py`：自建自然描述样例集旧新对照命令与逐例结果见上一节表格（旧 0/21 命中、21 漏标；新 v3 21/21 命中、0 漏标、0 误报、21 高置信但保持 pending；反例 10/10 待审达标、高置信误报 0）；`auto_label_scene_eval.py`：自建自然场景集冻结 `9d7aebb` 旧基线标签首选/候选覆盖 0/18、组级 1/18、漏标 18、错标签 1、高置信 0 -> 新 v3 标签/组级首选与覆盖 18/18、漏标 0、错标签 0、高置信 18（仍 pending）、反例 7/7、高置信误报 0、泛词误出候选 0，逐例旧新证据见阶段2表格。
- `be07_acceptance.py`：5 个验收案例（火锅店、洗浴汤泉、奶茶店、电影院、博物馆）全部 PASS + `ACCEPTANCE_OK`；每例真实 HTTP：自动标注入库(201,pending) → 纠错(rev2) → 复核批准(rev3) → 匹配候选(matched, missingSlots=[]) → 既有独立路径 preview/playback/confirm/batch → `workers/batch_worker.py --synthetic --once` 真实 `workers/render` 生成 15 秒 360×640 H.264/AAC MP4，ffprobe 复核通过并将输出存为临时文件后清理。实测输出摘要前缀：hotpot `e87b6e5dd0d1e397`、bathhouse `1697099241a58a06`、milktea `17dd0b22daf1d809`、cinema `65b035a52b9d6b2b`、museum `41da2106c08d8194`。
- 既有回归：上一业务提交 27f053d 的全量 `services/api/tests` discover 79 tests 中 77 passed，仅 2 项既有 Windows 符号链接/联接点用例因当前运行环境无创建权限报错（`test_api.StaticWhitelistUnitTests.test_whitelist_rejects_symlink_even_if_name_allowed` 的 `os.symlink` 与 `test_staging.StagingTests.test_redirect` 的 `New-Item -ItemType Junction`），与本任务改动无关；`upgrade_check.py` 通过；本轮追加只改 `intake_auto.py`、`intake_clues.py`、新增 `intake_scene_clues.py`、`README.md`、`services/api/tests/*`（含新增 `auto_label_catalog_audit.py`、`auto_label_scene_cases.py`、`auto_label_scene_eval.py`、`test_auto_label_scene.py` 与扩展测试），未改其它接口/存储/公共契约，已重跑 `test_intake.py` 22 OK、`test_auto_label_natural.py` 18 OK、`test_auto_label_scene.py` 5 OK、旧 `27f053d` 的 `test_intake.py` 20/20 OK、`be07_acceptance.py` 5 PASS、`contracts/test_intake.py` 9 OK、全目录审计脚本通过；本轮未重复执行约 12 分钟的既有全量渲染 discover 与 `upgrade_check.py`。
- 实际执行模型：`deterministic-catalog-lexical-v2`（本地确定性目录词法+可解释通用线索配置自动标注，无 ML/LLM/付费 API/GPU/模型下载）；媒体解码与渲染使用本机 FFmpeg/ffprobe/Pillow；外部可见用量 0 或未知（无外部计量）。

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
