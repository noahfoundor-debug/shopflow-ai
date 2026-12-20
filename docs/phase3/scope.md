# 共享项目记忆与首期验收
以 contracts/catalog.json 的 group、tags、hook、guide、style 为运营原文。catalog.identity.json 按原名查 groups 和 tags，持久 ID 随机一次分配，保存 groupId、tagId 和 catalogVersion（取 version）。改名保留 ID、原名加入 aliases，停用 active=false 后只读，禁止复用，变更升版。legacy 把旧 category 映射到 tagId，保留原始值供回读，宽泛旧类目需人工校准。平台映射独立保存在 catalog.platform.json，未核实留空。禁止用排序、名称前缀或官方编号猜测身份。旧 industry-catalog.json 是模板兼容资料，不限制分类。

验收分别记录分类覆盖、可用模板和实测出片行业。逐一加载、定位、保存回读 45 组 782 标签。火锅店、洗浴汤泉、奶茶店、电影院、博物馆仅作样例，各自建档、上传、选片、替换、预览、确认、生成、审核，记录真实输出或失败原因。非餐饮无锅底要求、餐饮文案或默认火锅素材。另验空模板、行业切换、旧项目、未授权拦截。保留租户隔离、授权、快照版本、播放确认、批量重试、质检及复核。
