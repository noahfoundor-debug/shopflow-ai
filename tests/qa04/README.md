# QA04 交付验收设计

在仓库根目录运行 python tests/qa04/run.py。只用标准库和本地 git show。
入口核对固定契约和本地 result 校验器，未接入 HTTP。离线断言异常退出 1，
无服务逐项打印待验并退出 2。空值自检不代表有真实交付。不得写库或改夹具存储制造 delivered。

## 字段基线和 INT06 差异

只读 c879249f7c2bd7b3642bc9522f2218c79676dc85 的 contracts/openapi.json。
四个 POST 都以 tenant、store 和请求头 Idempotency-Key 为基础，请求体不加其他扩展。

|路径|其余请求字段|200 响应|
|---|---|---|
|/v1/review|attempt、outputHash、passed、reason|trace、state|
|/v1/deliver|attempt|trace、ticket、outputHash、expiresMs|
|/v1/download|ticket|video/mp4 二进制|
|/v1/revoke|assetHash|trace、revoked|

review 的 passed 是人工判断布尔值，state 是任务状态。审核人由鉴权身份区分。
自动检查由服务端执行。现有 outputHash 只要求非空，本地按实际输出 SHA256 核验。
assetHash 来自关联资产，不能用输出摘要代替。原 403、409 描述为 DENIED、CONFLICT，
按冻结规则另查 REVOKED、STALE_CONFIRMATION 和 retryable=false。

新增期望仅限本地 GET /api/shops/{store}/attempts/{attempt}/result。
必须返回 attempt、outputHash、autoReview、humanReview、previewUrl、deliveryId、canDownload、issues。
两审各限 pending、passed、rejected。无摘要、链接或交付 ID 时对应键必须显式为 null。
现有 ticket 与 deliveryId 不假定相同。清单路径、字段、预览有效时长和审核身份配置待 BE05 明确。

## 实测矩阵

每行使用隔离样本。无服务、路由未实现（404、405、501 或明确占位）或缺表中前置条件时待验。
已实现路由的业务拒绝不能当作占位。所有取件均重复检查店权、授权、版本和文件摘要，
拒绝时不得返回文件字节或敏感凭证。每步记录 HTTP 码、机器码、attempt、审核状态及真实摘要，隐藏令牌。

|用例|通过条件|失败条件|待验所缺|
|---|---|---|---|
|双审交付|分别尝试单审与双审，只有服务端自动通过且独立审核人绑定真实 attempt 和摘要通过才发 MP4 和 JSON|客户端可代自动审核、错绑其他真实输出、提前交付或双通过仍不可交付|两份真实输出和角色|
|拒审拦截|自动拒绝、人工拒绝分别阻断交付与下载，canDownload 为假|任一拒绝后仍签票或取件|两种拒审结果|
|混店隔离|B 店用 A 店 attempt、摘要、票据审片或取件均 403 DENIED，无泄漏|可审、可取或泄漏标识|两店身份与真实票据|
|撤销旧链|先验证可访问，再以关联 assetHash 撤销，旧预览与下载在原有效期内立即失效，同键也失效|旧链返回任何媒体或重放绕过撤销|有效旧链和资产|
|文件篡改|对隔离测试实例已交付文件经受控故障注入改变字节，原票和新取件均阻断|仍返回文件、沿用旧摘要放行|真实交付及隔离故障能力|
|清单校验|解析真实 JSON，按约定映射核对店、attempt、交付、文件及摘要，verify_bytes 比较实算值与审核、交付、清单值|解析失败、缺项、错绑、摘要不一致|清单结构、获取方式、真实 MP4|
|两条 MP4 全解码|两条不同 attempt 的下载分别用已有解码器全程解码到 EOF，视频帧数大于零且无错误|任一损坏、截断、零帧或解码失败|两份文件及解码能力，标准库不能据文件头判定|
|已交付行不可取消|对真实 delivered attempt 发 cancel，拒绝后同键 status 仍 delivered 且交付 ID、摘要不变|接受取消或状态、成片变化|QA03 待验，缺 delivered|
|相邻失败重试|同批失败项重试只更新其子尝试，复取相邻已交付条目，行 ID、attempt、状态、交付 ID 和实算 SHA256 均不变|任何已交付字段或摘要变化|QA03 待验，缺同批交付与失败|
|鉴权和幂等|四 POST 成功键重放前先验身份，缺身份 401 LOGIN、越权 403 DENIED，同体复用、异体 409 CONFLICT，status 同键在变更后读最新|缓存绕权、重复执行、旧进度或跨租户、店、主体、操作串键|有效身份和可变状态|
|授权和版本复核|新店无自动商用授权，撤权或过期 403 REVOKED，旧确认、快照或模板变更 409 STALE_CONFIRMATION，均不可重试，旧键也复核|默认授权、错误码不符或可绕过|普通店、授权及版本变更|
|复核预览|审核前仅有权审核人可用同源鉴权短链，匿名、普通用户和到期访问均拒绝，不能当下载票使用|跨源、无鉴权、过期可读或可替代交付|审核身份和已知有效期|
