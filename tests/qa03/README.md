# QA03 批次黑盒测试

在仓库根目录运行 `python tests/qa03/run.py`，仅用 Python 3.11 标准库。
脚本只连接本工作区 services/api/server.py 在回环地址打印的随机端口。
以临时数据目录启动，先验证 /health 的 status、service 和源码版本。
只结束自启进程并清理临时目录。使用 X-Dev-User local、X-Dev-Tenant 取请求 tenant，
每次 POST 带 Idempotency-Key。没有默认地址回退。

全部通过退出 0，已执行的业务断言失败退出 1，其余待联调退出 2。
启动失败、身份不符不评分。依赖路由返回 404、405、501 或明确未实现时该组待联调。
基线四个 POST 均返回 501。OpenAPI 仅声明 200、401 LOGIN、403 DENIED、
409 CONFLICT、422 INVALID、429 LIMIT、503 BUSY。请求示例仅用于探测，
没有预置有效确认的保证，示例被拒绝不能证明业务隔离有效。

|组|通过条件，违反即失败|待联调所需样本|
|---|---|---|
|跨店隔离|拒绝重复、跨店和未确认项，响应无外店 ID 和资源字节|两店真实确认、未确认项、资源标记|
|重复与并发|串行和并发同键同体返回同一 batch，异体冲突 409|两份可独立提交的有效请求|
|部分失败重试|只允许失败项生成新 attempt，parent 指向旧尝试，成功项不变|同批 delivered 与 failed|
|撤权与过期确认|撤权、过期和旧版本均在提交时被拦截，不能交付|撤权操作及可控过期和版本数据|
|重启恢复|同目录换端口后按原 batch 查回相同行、状态及失败原因|稳定且含失败项的批次|
|排队取消|queued 变 cancelled，running、failed、delivered 禁止取消，复查状态|可稳定复现各状态的批次|

status 仅返回 trace、lines，按请求 batch 验证恢复。reason 在 status 中读取。
retry 按 batch、lineId、attempt，cancel 按 attempt。当前契约没有测试数据初始化、
指定执行结果、冻结队列或推进确认时钟的约定。入口只接入契约示例，
后续需将真实夹具接入 isolation、replay、authorization 的可选参数，并给其余组
分别准备独立批次，避免状态互相影响。脚本不会伪造确认凭据或写数据库。
