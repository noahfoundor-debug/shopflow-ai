# 数据与协议 0.2
contracts/build.py 生成 openapi.json 与 task.json。每操作有鉴权、幂等头、请求和各响应示例，下载成功为二进制流。样例 ID 与摘要用短代号，上传 SHA256 为实际值。上传示例 file 在文档中用 base64 展示，客户端解码为 multipart 文件字节；其余字段是同名表单项。1像素 PNG 仅验传输。其余请求 POST UTF-8 JSON，时间 UTC 毫秒。
## 顺序与服务责任
- 登录成员派生 tenant/store，对照请求与对象归属，不信客户端传值。upload 在私有临时目录限流写入，超20MiB、大小或SHA256不符、非JPEG/PNG、解码失败或超4000万像素返回422并清临时文件。校验商用凭证、用途、人物同意和期限，去定位并对净化文件重新摘要，按店域与摘要原子落盘，登记 rights 和媒体元数据，失败清孤儿。样例净化前后相同。预览前另查清晰度。
- recommend 的 photos 引用本店摘要。服务端校验候选类型、有效期与左闭右开时间段，缺项时 candidates 可为空，返回原因。preview 新增模板用新 item 和 expectedRevision=0，首次写1；换模板或改裁剪用原 item 和当前版本，比较成功才加一。仅 preview 允许空绑定或缺必选，此时返回授权原片、占位提示 missingSlots 和 confirmable=false，不发确认凭证，禁止确认、入批和渲染。补齐必须递增版本并重新播放。拒绝重复槽和越界裁剪（归一化 x,y,w,h），以服务端模板和规范化参数重算摘要。revision.snapshot 存完整快照与音轨授权引用，binding 同事务展开，确认前比对两者。
- playback 用服务端播放会话核本人完整播放与当前项、原视频ID/版本/摘要、模板版本。签发随机单次凭证，存摘要绑定用户、店域、项、版本、快照和五分钟期限。confirm 以服务端当前完整快照和凭证留存快照双向核对请求，含原片ID、版本、摘要、模板版本、逐槽素材摘要、裁剪与 paramsHash，同版篡改也拒绝。原子核销并留审计，冒用403、过期或变更409。同键回放不再核销。
- batch 整体复核确认数组，禁止同项重复，稳定 lineId 由店域、batch、item 唯一映射，status 每次新键轮询。retry 必须指向失败末次，返回新 attempt 与 parent；临时错误最多退避2/4秒两次。cancel 示例为排队分支。租约领取、心跳续期、超时核产物后再派；回调核完整任务与租约，回传 trace、attempt、outputHash 或 errorCode、计量键，晚到忽略。
- queued → running → checking → delivered。运行可 failed，审核可 blocked，非终态可 cancelled。checking 内先机器再独立人工，review 由角色决定 kind，成片摘要相同且两审通过才放行。deliver 用 BEGIN IMMEDIATE 复查当前版本、全链授权和输出文件摘要，写 delivered 和审计后发一次性短票。download 每次重验登录、店域、票据、有效版本、双审及权利再流式发送 MP4；revoke 同事务冻结引用与票据，中断活动流。禁止直接公开路径。
- 所有写请求在同一事务按 request 的店域、actor、op、键比较规范化摘要，同体回放，异体409；敏感票据回放仍鉴权、验撤销。401重登、403拒绝、409刷新、422修正或无匹配，429/503按 Retry-After 同键退避。
## 原型边界
SQLite 每连接开启 foreign_keys 和 recursive_triggers，禁止客户端直接写库。t/s 对应 tenant/store。服务端将模板必选槽名数组 requiredSlots 和 bindings 写入不可变 snapshot。eligible 检查当前版本、非空绑定、绑定数量和必选槽覆盖、原片与绑定权利；写绑定时校验快照内槽名与摘要，启动渲染再次检查。rights 按摘要撤销，失效后重新授权需另做证据版本迁移。review 的两种身份需服务端可信认证。原型未实现成员、播放凭证、票据、媒体存储、模板目录、快照语义比对、审计写入及账务事务。库文件管理者及关闭约束不在防护范围。私有媒体加密，交付后暂拟30天清理，撤权立即冻结再按约删除，备份恢复重验。