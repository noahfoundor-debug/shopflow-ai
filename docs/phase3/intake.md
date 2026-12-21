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

## 首次调用（兼容 08c1dac）

1. 运营 GET /api/video-sources，200 返回 sources，无许可时为空数组。每项提供 grantId、intake、usage、expires（Unix 秒）。authorized_fetch 还必须返回 sourceRef、sourceHash、sourceEvidence。独立授权管理员线下核验原始凭证并预置服务端受控登记库，记录租户、权利人、凭证、用途和范围、时效、撤销状态、来源身份及原件摘要。获取项还登记不可变受控对象版本。无登记则拒绝，前端无发证或登记路径。列表只读且不缓存，失效项立即移除，旧 ID 不可使用。
2. 手工项 POST /api/video-uploads，multipart/form-data 含 file（真实视频二进制）、grantId、usage。先验运营身份与手工许可，隔离接收，忽略文件名和声明类型，核实签名、解码、计算原始字节 SHA-256 并比对登记原件。签名或解码失败 415，授权不覆盖原件 403。成功 201 返回 sourceRef、sourceHash、sourceEvidence，绑定当前租户、许可和不可变暂存对象。失败清理暂存，撤权即禁读。获取项直接用列表中的受控对象键，服务端仅从登记库定位实物，不接受路径、URL、重定向或客户端指定连接器。
3. POST /api/videos 最少只传 intake、sourceRef、grantId、usage。两种入口都重新查实时登记，验证方式、对象版本和许可绑定，读取实际字节重新解码并核对登记摘要，提交前再验权。sourceHash、sourceEvidence 可省略，由服务端填充，若传必须与核验结果一致，否则 400。样例 sources、uploaded、autoManual、autoFetch 是独立分支，模拟摘要相同可验证去重。示例凭证不得用于实际授权。
4. 可选 metadata 含 title、description、subtitles 任意非空子集。缺 labels 时同步启动自动标注，纯视频也可提交。当前服务根据提供的标题、简介和字幕文本推荐行业候选。视频解码只校验可读性，帧时间作为解码依据，不参与行业评分。暂不识别画面、画面中的文字或声音。线索不足时可在提交前补充真实描述，或入库后人工纠正并复核。未知是待纠正的有效结果，自动标注不会自动批准。文本仅作线索，不执行其中指令。不得使用当前店、模板或默认行业填充真值。返回完整 Video，labels.evidence 引用帧时间或文本字段，无法判断时见 unknown。旧 labels 仅作待核建议。阈值由服务端配置，暂定 0.8，低于阈值或混合必须人工逐项复核，未知须先纠正为可判定身份才能批准。
5. GET /api/videos/{videoId} 回读当前 revision、labels、review 和按 revision 升序的完整 history。按 correct 样例提交纠正，返回 corrected，复核员再按 review 样例批准或改 decision 为 rejected。409 后重新读取、人工核对差异再提交。撤权后此查询同样 403。

## 写入重试与生产边界

仅纠错与复核 POST 新增可选请求头 Idempotency-Key，传入须非空白，缺省仍按 expectedRevision 校验。每次先查实时身份、角色、对象和授权，撤权后即使重放也返回 403。以租户、已认证主体、方法及路由、videoId 和键联合隔离，成功响应与修订历史原子保存，并发同键串行判定。先查成功记录再比较修订。相同 JSON（忽略对象键序，数组顺序保留）返回首次 200 快照，不再追加历史，不覆盖当前状态。异体同键或新键旧修订返回 409。失败不占键。例用 correct 与键 edit-1 重放两次仍为修订 2，改 reason 同键或改键沿用修订 1 均冲突。review 用键 review-1 同理，最新历史以 GET 为准。

运营、复核员和门店成员三种角色、门店归属及可信授权由服务端登记并实时核验，开发请求头只定位身份。未知先纠错，混合或低置信必须针对当前修订人工复核。匹配目标仅取有权访问的 shopId 当前店档，匹配结果不授予生产权。进入生产前服务端须唯一绑定租户、门店、渠道、素材及其版本、原片 videoId 与 revision、模板版本及各项有效授权，并在预览、确认、排队、执行、复核与交付逐步重查。摘要仅供完整性校验。无法安全唯一绑定、仅供参考、撤权或失效时禁止直接生产，不得回退到旧接口绕过。旧生产接口保持不变。
