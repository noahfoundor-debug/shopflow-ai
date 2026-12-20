# QA04 交付验收

运行 python -B tests/qa04/run.py。只读 45327542af86b8e2fc36281f5400b9a50687840a 的 contracts/openapi.local.json，按 docs/phase2/result.md 核对。退出 1 表示错误，2 表示矩阵仍有待验。空值和清单自检只测试校验器。

指定 BE05 后，在隔离测试店运行 python -B tests/qa04/run.py config.json。仅直连本机指定端口，禁止 8765。配置示意如下，端口和身份须替换为真实值。

```json
{"port":0,"tenant":"t","store":"A","otherStore":"B","owner":"提交人","reviewer":"独立审片人","attempt":"自动已过且人工待审的真实尝试","maxWaitSeconds":30}
```

使用 X-Dev-User 与 X-Dev-Tenant，两个身份均不得有 B 店权限。实际写入审核、交付并下载。默认等待票据自然过期，超过预算待验。终稿未单列过期票据错误码，暂接受不可重试的 403 DENIED、403 REVOKED 或 409 CONFLICT。另用全新样本加 assetHash 执行真实输入素材撤权，替代等待。两种模式都复测新旧键。禁止写库或改夹具制造 delivered。

可选 batchCases 为按模板版本索引的对象，每项含 confirmed（仅 item、revision、confirmation），正例另含 seconds、portrait=true、person=false。必须包括 hotpot-classic@1（15 秒）、hotpot-signature@1（20 秒）、hotpot-promo@1 和 hotpot-person@1。仅前两种无人物竖版允许建批，其余只预览。配置须来自独立真实确认记录，元数据检查不能替代成片解码。此选项会实际建批。模板拒绝暂按 422 INVALID 或 409 CONFLICT 检查。

四个 POST 均带 tenant、store 和 Idempotency-Key。review 绑定 attempt 和 outputHash，deliver 返回 ticket、expiresMs 和 outputHash。download 同一路径按 Accept 使用不同键，JSON 清单严格限定 deliveryId、attempt、outputHash。GET result 八字段必备，issues 为非空字符串组成的数组，可为空数组。完整矩阵包含尚未自动化的场景。

## 公开摘要隔离实测

将现有 ffmpeg、ffprobe 放入进程 PATH，运行 python -B tests/qa04/run.py --b8。入口通过 git archive 提取 c0d9c260e1859475b454145f9022210fe2ee20d9，每次新建临时库，使用 --port 0。断言失败退出 1，缺前置或明确占位退出 2，公开入批及全部实测断言通过退出 0。脱敏日志见 latest.txt。旧 evidence-b8.txt 仅为修复前历史记录。

同店准备 classic 和 signature，均不绑定人物，裁剪为 0.1,0.1,0.8,0.8。复用修复版的测试素材、授权和播放确认准备。服务端渲染仍要求该版本的测试配置，测试端丢弃 profile 返回的摘要，严格按 buildParams 的 originalId、originalVersion、sourceHash、templateVersion、bindings 计算 canonicalJson 的 UTF-8 SHA256。先测无授权，再授权并提交同一组确认项。公开入批失败直接停止，无私有摘要兜底。

独立审核人 GET result 核对两审。第二行 signature 注入 worker 超时，第一行 classic 交付后，重试后人工拒审，再用该公开确认项重新建批获取 signature 成片。两个下载用 ffprobe 检查竖版和时长，用 ffmpeg 解码至 EOF。QA03 两项与下表第八、九项共用。下载检查覆盖 MP4、JSON、新键和成功键回放。混用令牌用本店 X-Shop-Token 和另一店 Bearer。过期通过缩短临时库中的预览和下载有效期触发，另测新键重签。故障注入仅在临时库使确认失效、破坏真实已交付文件再恢复原字节，未写入 delivered。撤权走 HTTP。

## 实测矩阵

每行使用隔离样本。无服务、路由未实现（无业务码的 404、405、501 或明确占位）或缺表中前置条件时待验。
已实现路由的业务拒绝不能当作占位。所有取件均重复检查店权、授权、版本和文件摘要，
拒绝时不得返回文件字节或敏感凭证。每步记录 HTTP 码、机器码、attempt、审核状态及真实摘要，隐藏令牌。

|用例|通过条件|失败条件|待验所缺|
|---|---|---|---|
|双审交付|分别尝试单审与双审，只有服务端自动通过且独立审核人绑定真实 attempt 和摘要通过才发 MP4 和 JSON|客户端可代自动审核、错绑其他真实输出、提前交付或双通过仍不可交付|两份真实输出和角色|
|拒审拦截|自动拒绝、人工拒绝分别阻断交付与下载，canDownload 为假|任一拒绝后仍签票或取件|两种拒审结果|
|混店隔离|B 店用 A 店 attempt、摘要、票据审片或取件均 403 DENIED，无泄漏|可审、可取或泄漏标识|两店身份与真实票据|
|撤销旧链|先验证可访问，再以关联 assetHash 撤销，旧预览与下载在原有效期内立即失效，同键也失效|旧链返回任何媒体或重放绕过撤销|有效旧链和资产|
|文件篡改|对隔离测试实例已交付文件经受控故障注入改变字节，原票和新取件均阻断|仍返回文件、沿用旧摘要放行|真实交付及隔离故障能力|
|清单校验|解析真实 JSON，通过跨店拒绝验证店权，核对 attempt、交付及摘要，verify_bytes 比较实算值与审核、交付、清单值|解析失败、缺项、错绑、摘要不一致|真实清单、票据和 MP4|
|两条 MP4 全解码|两条不同 attempt 的下载分别用已有解码器全程解码到 EOF，视频帧数大于零且无错误|任一损坏、截断、零帧或解码失败|两份文件及解码能力，标准库不能据文件头判定|
|已交付行不可取消|对真实 delivered attempt 发 cancel，拒绝后同键 status 仍 delivered 且交付 ID、摘要不变|接受取消或状态、成片变化|QA03 待验，缺 delivered|
|相邻失败重试|同批失败项重试只更新其子尝试，复取相邻已交付条目，行 ID、attempt、状态、交付 ID 和实算 SHA256 均不变|任何已交付字段或摘要变化|QA03 待验，缺同批交付与失败|
|鉴权和幂等|四 POST 成功键重放前先验身份，缺身份 401 LOGIN、越权 403 DENIED，同体复用、异体 409 CONFLICT，status 同键在变更后读最新|缓存绕权、重复执行、旧进度或跨租户、店、主体、操作串键|有效身份和可变状态|
|授权和版本复核|新店无自动商用授权，撤权或过期 403 REVOKED，旧确认、快照或模板变更 409 STALE_CONFIRMATION，均不可重试，旧键也复核|默认授权、错误码不符或可绕过|普通店、授权及版本变更|
|复核预览|审核前仅有权审核人可用同源鉴权短链，匿名、普通用户和到期访问均拒绝，不能当下载票使用|跨源、无鉴权、过期可读或可替代交付|审核身份和已知有效期|

## latest.txt 实测判定

服务 PID 50856，端口 58004，已退出。未授权 403 REVOKED，授权后公开双条目建批 200，无机器码。混用令牌 403 DENIED，过期拒绝后重签取件 200，撤销后新键和原键均 403 REVOKED。依赖安装、模型下载、付费 API、GPU 租用均为 0。

通过：双审交付、混店隔离、撤销旧链、文件篡改、清单校验、两条 MP4 全解码、已交付行不可取消、相邻失败重试、授权和版本复核。QA03 两项均通过，取消和重试前后取件摘要一致。

待验：拒审拦截（两种拒审均阻断签票，自动拒审的 canDownload 未单独断言）、鉴权和幂等（缺匿名重放 review、deliver、revoke）、复核预览（缺预览凭证冒充下载票）。上述新增断言未重跑，原日志仅证明已有检查。未观察到失败。