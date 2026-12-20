# 本地行业接口

门店创建和读取沿用 category。旧店 hotpot 无需迁移，洗浴中心用 bathhouse。推荐请求沿用 industry，客户端发送门店的 category 值，旧火锅别名“火锅”和 huoguo 保持兼容。服务端以租户下的实际门店为准，拒绝不一致的行业和模板，预览、确认和入队均需复核。

openapi.local.json 的 x-render-profiles 仅列出无人物 9:16 渲染模板。每槽 5 秒，全部必填。历史推荐模板、上传标签和 general 占位仍保留。

| templateVersion | 顺序 | 秒 |
| --- | --- | --- |
| hotpot-classic@1 | pot → dish → storefront | 15 |
| hotpot-signature@1 | storefront → interior → pot → dish | 20 |
| bathhouse-tour@1 | storefront 门头 → interior 大厅 → lounge 休息区 | 15 |
| bathhouse-relax@1 | storefront → interior → amenity 设施空景 → lounge | 20 |

原片目录按模板 ID 加 .mp4 查找，例如 bathhouse-tour.mp4 对应 video:bathhouse-tour，originalVersion 为 1。sourceHash 取实际文件 SHA-256。无有效视频时仅展示照片占位，has_video 为 false。缺槽仍可预览，missingSlots 列出缺项。缺槽或无视频时 confirmable 为 false。齐备后仍需通过原片播放覆盖、快照和授权检查。

洗浴仅允许已授权合成公共区域空景，禁止顾客、私密空间和个人信息。模板匹配和文件存在均不能证明素材授权。音轨单独核验 authorized-local-test、未撤销、未过期及哈希一致，不替代画面授权。

运行 python tests/integration/industry_contract.py 验证本地契约和按行业筛选后的工作流快照。测试不启动 HTTP 服务，不验证实际授权来源或渲染。
