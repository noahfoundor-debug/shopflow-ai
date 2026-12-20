# INT06 审核与取件

基线 c879249 的四个 POST 均保留 tenant、store、Idempotency-Key。示例公共字段为 `{"tenant":"t","store":"A"}`，下表只列其余请求字段。H 表示服务端按实际 MP4 字节计算的 64 位小写十六进制 SHA256，P 表示输入照片摘要。完整可校验示例见 contracts/openapi.local.json。

| POST | 其余请求字段 | 200 |
|---|---|---|
| /v1/review | `{"attempt":"r","outputHash":"H","passed":true,"reason":"OK"}` | `{"trace":"tr","state":"checking"}` |
| /v1/deliver | `{"attempt":"r"}` | `{"trace":"tr","ticket":"dl","outputHash":"H","expiresMs":2000000000000}` |
| /v1/download | `{"ticket":"dl"}` | 默认 video/mp4 二进制。Accept 为 application/json 时返回 `{"deliveryId":"d1","attempt":"r","outputHash":"H"}` |
| /v1/revoke | `{"assetHash":"P"}` | `{"trace":"tr","revoked":true}` |

GET /api/shops/A/attempts/r/result 从身份解析租户，始终回读当前状态，无请求体。例为获授权的复核人视图。

```json
{"attempt":"r","outputHash":"abababababababababababababababababababababababababababababababab","autoReview":"passed","humanReview":"pending","previewUrl":"/api/shops/A/attempts/r/preview/short","deliveryId":null,"canDownload":false,"issues":[]}
```

两个审核字段分别取 pending、passed、rejected。issues 是机器码数组。缺少摘要、地址、交付 ID 时对应字段为 null。自动检查仅由服务端执行。人工审核须由有审片权限且区别于提交者的身份进行，服务端校验身份，禁止客户端指定角色。只在自动通过后接受人工决定，绑定当前 attempt 和实际输出摘要。换尝试或换文件须重新审核。拒绝例用 passed=false、reason=BLUR。checking 不代表可下载。复核链接仅限同源短时鉴权，普通用户审核前不得预览，严禁将预览地址当取件凭证。

本地选择用 Accept 区分两种取件，分别用不同键，避免新增请求字段。仅同一输出双审通过才可交付。deliveryId 是稳定标识，ticket 是有期限的凭证。canDownload 为真还需要有效交付和当前权限。每次取件及回放均复核店权、授权、版本、文件摘要与票据，拒绝旧链接和失效文件。撤权针对输入素材及其派生物，已授权的撤权请求本身允许幂等回放。仍有店权时可读脱敏状态。

| 条件 | 响应 |
|---|---|
| 缺身份、越权或无审片权限 | 401 LOGIN、403 DENIED |
| 授权撤销或过期 | 403 REVOKED |
| 旧确认、快照或模板变化 | 409 STALE_CONFIRMATION |
| 同键异体、摘要不匹配或审核条件未满足 | 409 CONFLICT |
| 报文错误、字段非法、可披露的资源不存在 | 400 INVALID、422 INVALID、404 NOT_FOUND |
| 限流、临时不可用 | 429 LIMIT、503 BUSY，允许重试 |

沿用 X-Dev-User 与 X-Dev-Tenant 或门店令牌 X-Shop-Token / Bearer。普通店无默认商用授权。先鉴权，按租户、店、主体、操作隔离。已提交写入同键同体复用结果，校验失败、回滚和临时 5xx 不缓存。错误例 `{"trace":"tr","code":"REVOKED","retryable":false}`。

## 仅本地显式演示

| hotpot 模板 @1 | 原片及必填槽位顺序 | B7 |
|---|---|---|
| classic | 15 秒竖版，pot、dish、storefront | 每槽 5 秒 |
| signature | 20 秒竖版，storefront、interior、pot、dish | 每槽 5 秒。可选 person 不在渲染集合内 |
| promo | 12 秒横版，pot、dish、menu，可选 signature | 不支持 |
| person | 18 秒竖版，person、pot、dish | 不支持 |

运行 `python -B tests/integration/media.py --templates` 在临时目录合成并解码四条原片，24 fps 实测分别 360、480、288、432 帧。原批次浏览器套件使用 classic 和 promo。后续 B7 演示选 classic 和 signature，补 interior，逐项播放确认，禁用人物槽，拒绝静默丢弃绑定。显式隔离测试店和测试授权，绑定已确认裁剪与素材摘要，音频仅用 authorized-local-test 范围的临时合成音。

将本机 ffmpeg 与 ffprobe 加入当前进程 PATH，执行 `python -B -m unittest -v workers.test_render`。FFmpeg 9.0.1 两项通过，独立输出 H.264/AAC 360×640，15 秒与 20 秒。临时文件随测试清理。真实队列接入、审片权限和交付 HTTP 尚待联调。

运行 `python -B tests/integration/batch_contract.py` 在临时目录核验生成一致性，再运行 `python -B tests/integration/result_contract.py` 校验本地报文与反例。
