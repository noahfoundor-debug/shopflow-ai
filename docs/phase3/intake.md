# 本地视频入库 v1

规范为 contracts/openapi.intake.json 与本文，样例见 contracts/intake.examples.json。运行 python -B contracts/build.py 生成，python -B contracts/test_intake.py 离线验收。仅约定接口，未注册服务。旧 x-video-intake-draft 保留作历史回归，旧 group/category 经身份表明确解析后迁移，歧义进入人工复核。平台映射仅在 catalog.platform.json 维护，不参与身份、授权或排名。

所有路径使用 X-Dev-User 和 X-Dev-Tenant，服务端校验成员与角色。运营入库、纠错，复核员审批，门店成员仅匹配本人授权门店。GET /api/videos/{videoId} 仅同租户有研究或生产读取许可的运营及复核员可见。不得向门店返回来源证据或未授权候选。

## 写入与读取

POST /api/videos 接受 manual_import 或 authorized_fetch。sourceRef 为租户内已暂存视频句柄或许可连接器对象键，不接受任意网址和路径。sourceEvidence 为来源凭证引用，须能追溯权利人、原始对象和取得时间。先核实 grantId 绑定该来源、租户、法定用途、期限及 ingest，再读取并校验解码和原始字节 SHA-256。reference 另需 research，production 另需 adapt 和 generate，按内容核验肖像、商标、音乐等必要权利。禁止客户端自报权限。原子唯一键为租户与 sourceHash，首次 201，完全相同入库请求重放 200 返回当前记录，异体同摘要 409，不合并许可。每次重放先验权。

labels.industries 是当前 catalogVersion 下唯一有效 groupId/tagId 对数组，逐项查身份表。evidence 至少一条可核验片段或标注依据，confidence 为整组判断可信度。空数组表示未知，多项表示混合，低于 0.8 标为低置信（本地约定）。所有新记录 revision=1、pending、history=[]。未知不得批准，混合及低置信须人工逐项核证并写理由后方可批准，禁止自动推断默认行业。

POST /api/videos/{videoId}/corrections 全量替换 labels，重置 pending。POST /api/videos/{videoId}/reviews 仅允许从 pending 到 approved 或 rejected。两者在同一事务比较 expectedRevision，成功加一，追加不可变 history，含服务端 actor、at（Unix 秒）、reason、action、前后标签快照与新 revision，审批前后标签相同。旧版本关联、推荐和确认立即失效，保留上传。每次读取、匹配、预览、确认、入批、执行及交付均重查实时授权，撤销或到期立即阻断，已签链接和缓存不得绕过。

## 候选

POST /api/videos/match 由 shopId 读取当前目标标签，assetIds 只可取该店有效可用素材。先核门店访问和素材归属，再检查同租户、approved、production、当前版本授权覆盖门店和 channel、模板已发布且渠道支持、原片当前修订已关联模板版本并明批目标标签。specific 要求来源含目标且模板适用，cross 必须显式列出目标，generic 必须显式声明通用空列表或列出目标。逐槽核类型、比例、替换能力、用途与期限。必选缺失排除，可选仅允许 omit 或合法保留原片。按 objective 命中、来源精确命中降序，costMinor 同币种升序（null 最后且须人工核预算），templateVersion、videoId 字典升序。reasons 给出命中依据。无结果 200 no_match、matches=[]，missingSlots 仅列已授权适用候选的缺项并去重，无缺项提示补片或选择合规通用模板。matched 必有结果且 missingSlots=[]。匹配不授予生成权或付款权限。

错误体仅含 error。400 INVALID_REQUEST 结构、空理由或摘要不符，401 UNAUTHENTICATED 缺身份，403 FORBIDDEN 越权或直接访问失效授权，404 NOT_FOUND 对象不存在，409 CONFLICT 去重冲突、目录或修订过期及非法状态，415 UNSUPPORTED_MEDIA 不可解码，422 INVALID_LABELS 身份错配、停用、重复或未知行业送批。候选自身无权静默排除。
