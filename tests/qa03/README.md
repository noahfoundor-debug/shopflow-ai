# QA03 批次黑盒断言

运行 python tests/qa03/run.py 默认不启动服务、不发请求，六组待联调，退出 2。
接线后全部通过退出 0，断言失败退出 1，缺夹具、服务不可用、身份不符、
404、405、501 或明确未实现时对应组待联调，失败优先。

## 接线

1. 只读检查 noahfoundor-debug/be03-batch 已提交的 services/api/tests 和四个路由。
   当前检查到 9d42bbd，仍为占位实现。待夹具和实现都提交后锁定完整 SHA，
   用 git archive --format=zip -o 临时文件 SHA 解压到自己的临时目录。
   只从该副本导入夹具，关闭字节码写入。
2. 在 tests/qa03 内将夹具适配为 main(fixtures) 的映射。键为 GROUPS 中的组名，
   值为上下文管理器工厂，每组独立临时数据目录，返回 (含 tenant 和 store 的字典, 无参场景函数)。
   使用 Local(数据目录, 解压根目录, 开发身份请求头)，调用 start()，启动或身份异常转 Pending，
   finally 调用 stop() 后清理临时目录。只读 LISTENING 的随机端口，核对 /health 与归档源码。
   仅显式夹具可授权，普通门店保留未授权对照。队列暂停后再做写后读取。
3. 场景函数须运行下表所有相关检查，缺少前置条件抛 Pending。每次破坏性变更用独立样本。
   四个操作均调用 keyed，提供两个不同有效请求体和越权身份，验证先鉴权、401 LOGIN、
   403 DENIED、409 CONFLICT 及写回放。independent 用相同键分别跨租户、门店、主体、
   操作执行，并用各自 verify 校验归属。transient 的 inject_once 注入一次校验失败、
   回滚或临时 5xx，返回预期 HTTP 码，随后原键重试并验证唯一结果。

|组及函数|通过条件，违反即失败|待联调所需样本|
|---|---|---|
|跨店隔离 isolation|同店确认按序成功，重复、跨店、未确认被拒，响应不泄漏外店 ID 和资源字节|双店确认、未确认项和字节标记|
|重复与并发 replay、failed_replay|串并行同键同体复用，异体 409 CONFLICT，异步失败不重建|两份有效请求及可控失败|
|部分失败重试 retry|仅 TIMEOUT、WORKER_LOST、RENDER_ERROR 可重试，子尝试唯一、回放相同、其他键重复派生 409，成功项不变|同批成功和单条 TIMEOUT，另补其余原因及不可重试项|
|撤权与过期确认 authorization、ordinary_store、revoked_progress|普通新店无商用授权，撤权或过期 403 REVOKED，旧确认、快照或模板变化 409 STALE_CONFIRMATION，均不可重试，写回放复核，仍有访问权只能看脱敏进度，下载被拒|独立变更回调、真实下载回调及敏感字节标记|
|重启恢复 recovery|同目录换端口后按原 batch 查回相同行、状态及失败原因|稳定含失败项批次|
|排队取消 cancel|仅 queued 可取消，running、failed、delivered 不可取消，重试和取消后同键 status 读最新值|冻结各状态|

## INT04 差异

只读参考 57990b7e0e61f163928de9a768da3c37af1e0909 的 contracts/openapi.local.json。
四个 POST 请求字段不变，均带 Idempotency-Key、tenant、store。status 响应无 batch，
按原 ID 查询。冻结细则要求每行 reason，batch 示例和封闭行结构尚缺该字段，
status 示例 QUEUED 改按 NONE 断言，取消用 CANCELLED。除新键读取外必须验证同键刷新。
403 和 409 的枚举还需分别容纳 REVOKED 与 STALE_CONFIRMATION。夹具控制不扩展 HTTP 字段。
