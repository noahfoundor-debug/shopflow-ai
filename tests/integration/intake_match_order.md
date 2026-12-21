# 入库视频匹配顺序复验

基于 4099b754ffa807653b176e7c6aac353ac5f235dc。docs/phase3/intake.md 的匹配条款给出优先级及同分规则，docs/phase3/scope.md 补充筛选要求。contracts/openapi.intake.json 限定请求、Hit 与空结果结构。币种由受控模板固定为 CNY，Hit 不返回币种。未测试跨币种换算、实际渲染、支付或授权发放。

运行 python -B services/api/tests/test_intake.py IntakeMatchTests，5/5 通过。test_match_positive_and_auth_ownership 检查门店资产归属，test_filter_authorized_channel_and_template_rules 检查授权和模板，test_filter_video_state_and_modes 检查视频状态及适配，test_asset_slot_filtering_and_missing_slots 检查素材，test_sorting_and_missing_gap 检查初始顺序和部分边界。旧排序测试同时改变目标与成本，未逐步核对同分与撤权后的完整序列。

运行 python -B tests/integration/intake_match_order.py -v，2/2 通过。每项独立临时库和真实回环 POST /api/videos/match。使用已批准合成视频、显式标签和模板关联，全部模板在夹具中明确配置为 cross 且允许火锅，统一必选槽位。此处模板配置仅用于隔离变量，不代表默认生产目录。固定店员、店、渠道、目标和素材。每步断言所有视频 ID、修订、模板版本、成本的有序组合及命中理由。下列简称对应 A 火锅片 hotpot-classic@1、B 另一火锅片 hotpot-signature@1、C 影院片 local-tour@1。

- test_order 初始成本 A 200、B 100、C 1，顺序 B A C。仅让 B 不命中目标，变为 A C B，单独把 C 提到 300 仍为 A C B。逐项恢复后只改 A 成本，50 时 A B C，未知时 B A C，100 时按版本 A B C。再将 B 片关联 A 模板，同版本按视频 ID 字典升序，重复请求一致。把 A 片也关联 C 模板，完全同价同版本的精确来源优先。逐一撤销 A、B、C 片授权，依次只剩 B 片的两版及 C 片、仅 C 片、空结果。
- test_cheap_ineligible 把 A 降到零，先确认排首。分别关闭授权、改错渠道、改错目标标签、增加未满足必选槽位，每步只剩 B C，逐一恢复后 A 回到首位。撤销 A 后再让 B 缺槽、C 渠道不符，200 no_match 仅提示 B 的 interior，取消 B 授权后缺项也清空。

上述结果验证对外筛选和排序行为，不推断内部权重或执行耗时。
