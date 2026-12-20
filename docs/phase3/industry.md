# 本地行业接口

门店创建和读取沿用 category。旧店 hotpot 无需迁移，洗浴中心用 bathhouse。推荐请求沿用 industry，客户端发送门店的 category 值，旧火锅别名“火锅”和 huoguo 保持兼容。服务端以租户下的实际门店为准，拒绝不一致的行业和模板，预览、确认和入队均需复核。

openapi.local.json 的 x-render-profiles 仅列出无人物 9:16 渲染模板。每槽 5 秒，全部必填。历史推荐模板、上传标签和 general 占位仍保留。

| templateVersion | 顺序 | 秒 |
| --- | --- | --- |
| hotpot-classic@1 | pot → dish → storefront | 15 |
| hotpot-signature@1 | storefront → interior → pot → dish | 20 |
| bathhouse-tour@1 | storefront 门头 → interior 大厅 → lounge 休息区 | 15 |
| bathhouse-relax@1 | storefront → interior → amenity 设施空景 → lounge | 20 |
| bbq-tour@1 | storefront → interior → dish 烧烤特色菜 | 15 |
| chinese_restaurant-tour@1 | storefront → interior → dish 中餐招牌菜 | 15 |
| cafe_drinks-tour@1 | storefront → interior → drink 招牌饮品 | 15 |
| ktv-tour@1 | storefront → interior → room 包厢空景 | 15 |
| billiards-tour@1 | storefront → interior → amenity 球台 | 15 |
| board_games-tour@1 | storefront → interior → amenity 棋牌设施 | 15 |

原片目录按模板 ID 加 .mp4 查找，例如 bathhouse-tour.mp4 对应 video:bathhouse-tour，originalVersion 为 1。sourceHash 取实际文件 SHA-256。无有效视频时仅展示照片占位，has_video 为 false。缺槽仍可预览，missingSlots 列出缺项。缺槽或无视频时 confirmable 为 false。齐备后仍需通过原片播放覆盖、快照和授权检查。

洗浴仅允许已授权合成公共区域空景，禁止顾客、私密空间和个人信息。模板匹配和文件存在均不能证明素材授权。音轨单独核验 authorized-local-test、未撤销、未过期及哈希一致，不替代画面授权。

运行 python tests/integration/industry_contract.py 验证本地契约和按行业筛选后的工作流快照。测试不启动 HTTP 服务，不验证实际授权来源或渲染。

## 分批接入行业（本地契约）

首批契约包含餐饮 food_service（hotpot、bbq、chinese_restaurant、cafe_drinks）与休闲娱乐 leisure（bathhouse、ktv、billiards、board_games）。category 和 industry 始终传细分 ID。实际服务接入需单独验收。

前后端可读取生成的 contracts/industry-catalog.json。industries 按细分 ID 索引，提供 label、group 和 shopEnabled。templates 按含版本的完整 ID 索引。按店型检查 applicableCategories，不能按大类、名称前缀或相同槽位推断适用性。未知店型返回空候选。示例见 tests/integration/video_intake_contract.py 的 test_all_store_types。

目标覆盖全部本地生活行业。contracts/build.py 中 industries 是识别目录，输出为 x-industry-catalog。键为稳定细分 ID，group 为大类。新增细分只需加一条配置，例如 hotel 属于 lodging。shopEnabled 控制本地门店契约枚举，酒店示例为 false。识别目录不代表业务服务已接入。启用门店也不会自动获得渲染能力，必须有匹配的 x-render-profiles 版本。无模板时返回空候选，禁止回退到其他行业。历史行业 ID 不变。

## 视频入库草案（尚无服务端接口）

openapi.local.json 的 x-video-intake-draft 提供 JSON Schema 和一条合成记录。示例哈希来自测试标识，仅供离线验证。未新增 HTTP 路由。下一轮建议按以下规则接入。

1. authorized_fetch 先验获取权限，manual_import 校验提交方权利凭证。两者共用校验、计算原始字节 SHA-256、按 tenant 与 sourceHash 去重、分类、复核流程。sourceRef 记录可追溯且不含密钥的来源。缺授权仅保留待处理元数据，不抓取或生成。
2. sourceIndustry.group 和 category 记录视频来源。tags 下 scenes、sellingPoints、shots、replaceableTypes 分别多选场景、卖点、镜头和可替换素材类型。首版以槽位 ID 表示素材类型。evidence 记录标注依据，confidence 范围为 0 到 1。低可信或依据冲突送人工复核，分数不能直接放行。
3. review 初始 pending。人工纠错递增 revision，history 追加字段路径、修改前后标签、原因、审核人及 Unix 秒时间。按 videoId 和 revision 保留不可变历史快照，行业或标签改变后重新复核。只有 approved 可进入候选。
4. 服务端按真实门店租户和 category 过滤。来源行业必须在目录内且大类匹配。模板适用范围单独记录在 templates[].applicableCategories，须经审核明确列出，并与 templateVersion 对应渲染能力及必需素材类型同时匹配。来源行业不能自动授予适用范围。
5. authorization 以可信授权登记为准，按 grantId 核对租户、素材哈希、范围及有效期。仅 active 且含 ingest 和 generate 且 expires 晚于当前 Unix 秒才可生成。缺失、过期或撤销立即排除，入队及执行前重新核验。候选仍须通过现有门店素材、播放和确认门禁。

运行 python tests/integration/video_intake_contract.py 检查草案示例及筛选规则。测试中的授权状态为本地模拟，未接真实授权系统。
