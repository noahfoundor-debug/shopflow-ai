# INT04 本地批次契约

总工冻结规则，契约组维护生成器、样例和离线检查，BE03 实现事务与队列，FE03 回读状态，QA03 独立验证。以 9d42bbd675e7d798480e420e3370e3df3a065279 为基线。运行 `python contracts/build.py` 后执行 `python -B tests/integration/batch_contract.py`。测试在临时目录重新生成并比较三份 JSON，校验报文与样例关联。下述业务结果供联调验收，离线通过不代表服务已实现。

四个 POST 均使用 JSON、非空 Idempotency-Key 和 tenant、store。开发夹具用 X-Dev-User 与 X-Dev-Tenant，或本店 X-Shop-Token，亦可用 Authorization Bearer 携带门店令牌。先查身份和店权限，再按租户、门店、主体、操作隔离键。仅显式夹具模拟素材授权，新店无默认商用授权。

## 两条夹具

以下各对 JSON 依次为请求和 200 响应。标识符仅供测试。POST /v1/batch 用键 batch-1，整批校验同店、不同 item 和当前已确认版本，按输入顺序建立稳定 lineId。

```json
{"tenant":"t","store":"A","items":[{"item":"i","revision":1,"confirmation":"c"},{"item":"j","revision":2,"confirmation":"d"}]}
```
```json
{"trace":"tr","batch":"b","lines":[{"item":"i","revision":1,"lineId":"l","attempt":"a","state":"queued","reason":"NONE"},{"item":"j","revision":2,"lineId":"l2","attempt":"a2","state":"queued","reason":"NONE"}]}
```

POST /v1/status 用键 status-1。保存门店和 batch，页面刷新或服务重启后重新鉴权回读，按 lineId 更新当前 attempt。同键同体始终读取最新进度，禁止缓存旧响应。

```json
{"tenant":"t","store":"A","batch":"b"}
```
```json
{"trace":"tr","lines":[{"item":"i","revision":1,"lineId":"l","attempt":"a","state":"failed","reason":"TIMEOUT"},{"item":"j","revision":2,"lineId":"l2","attempt":"a2","state":"queued","reason":"NONE"}]}
```

逐条状态为 queued 排队、running 执行、checking 待审、failed 失败、cancelled 已取消、blocked 阻断、delivered 已交付。reason 为非空机器码，正常 NONE，取消 CANCELLED。只有当前 failed 且原因为 TIMEOUT、WORKER_LOST、RENDER_ERROR 才可重试，其余默认禁止。夹具未产生成片，B7 审核和 B8 下载独立校验，不凭状态发放下载权限。

POST /v1/cancel 用键 cancel-1，仅允许当前 queued。

```json
{"tenant":"t","store":"A","attempt":"a2"}
```
```json
{"trace":"tr","state":"cancelled"}
```

POST /v1/retry 用新键 retry-1。保留 lineId，子尝试的 parent 指向失败 attempt。同键同体回放同一子尝试，其他键重复派生返回 409。取消、重试后均重新查 status，此例应看到 l 的当前尝试 r 和 l2 的取消原因 CANCELLED。

```json
{"tenant":"t","store":"A","batch":"b","lineId":"l","attempt":"a"}
```
```json
{"trace":"tr","item":"i","revision":1,"lineId":"l","attempt":"r","state":"queued","parent":"a"}
```

## 失败与回放验收

错误体例如 `{"trace":"tr","code":"REVOKED","retryable":false}`。仅 429 LIMIT、503 BUSY 标为可重试。传输中断可用原键原体恢复，校验未提交、事务回滚或临时 5xx 不缓存。已提交写入重启后仍回放原结果，须重新检查访问、授权及版本。异步失败后重放 batch-1 不创建第二批。

| 负例 | 预期 |
|---|---|
| 缺身份，或换成其他店主体读取已有批次 | 401 LOGIN，或 403 DENIED |
| 空数组、重复 item、缺 confirmation | 422 INVALID，整批无写入 |
| status-1 改查另一批，或 batch-1 交换条目顺序 | 409 CONFLICT |
| 取消运行项、重试正常项或未知失败原因 | 409 CONFLICT |
| 已确认后版本、快照、模板变化，再提交或回放写入 | 409 STALE_CONFIRMATION，不可重试 |
| 素材撤权或过期后回放写入 | 403 REVOKED，不可重试。有店权限仍可读脱敏进度，禁止下载 |
| 非法报文、可公开的资源不存在 | 400 INVALID、404 NOT_FOUND |
