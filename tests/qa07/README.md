# QA07 入库验收

只使用 Python 标准库。运行：

```text
python -B tests/qa07/run.py
```

契约从提交 a9d3f2fe49dbb9957623948f46d05e09f863bd75 读取，不改工作区里的契约文件，也不快进。实机只归档这一提交，数据放临时库，端口由系统分配，拒绝 127.0.0.1:8765。传入其它提交会失败，不会改连别的后端。提交不在本地就停止，不 fetch，不 push。

自动入库省略 labels。标题、简介、字幕只放在 metadata。不传店铺行业，文件名和来源句柄不含行业词，也不把它们当答案。盲测预期标签留在单独的表里。火锅、洗浴汤泉、奶茶店、电影院、博物馆只是样本，不是白名单。洗浴汤泉在身份表里是组名，没有同名标签。

未知不得落到火锅。影院和电影院是同组的两个标签。示例凭证 grant1、grant2 只做模式核对，不用于实机授权。

契约没有声明的操作或字段保持待验，并打印文件、操作、字段。其中包含纠错和复核的 Idempotency-Key、撤权、授权登记、门店成员、role、匹配的 mode、targets、sources。404 且没有 intake 的 error、405、501、NOT_IMPLEMENTED 保持待验。旧服务用 code 表示路由不存在，不能记成通过。

文本证据和视频内容分开记录。本机没有 ffmpeg 时，视频内容保持待验，不下载、不安装。依赖安装、模型下载、付费接口、GPU 和外部平台都是 0。视频和凭证不提交进库。

五行业真实 HTTP 验收不改写撤权引用，也不在 a9d3f2f 上跑。下面的命令只归档 27f053de288e9b668f5b9e3e4a120804182f96d5，执行该提交已有的 services/api/tests/be07_acceptance.py。父提交必须是 a4f5d93a44d2dbe3e37cea04a3ea1b3691ba2d87。

```text
python -B tests/qa07/industries_live.py
```

总工正在复核真实视频导入和无预填标签入口。本验收不替代那项复核。`industries_live.py` 会在批准前把五例都纠正到用例类别，店铺也按该用例的标签建档，不能当作免预填盲测。

免预填、证据不足、混合、未知、纠错幂等、跨店、通用匹配和跨行业匹配用下面的命令。它只归档 27f053de288e9b668f5b9e3e4a120804182f96d5，父提交必须是 a4f5d93a44d2dbe3e37cea04a3ea1b3691ba2d87。服务命令是 `python -B services/api/server.py --host 127.0.0.1 --port 0 --data-dir` 临时目录 `--intake-media-dir` 受控媒体根。入库请求不传 labels。匹配请求只有 shopId、channel、objective、assetIds，不传 mode、targets、sources。

```text
python -B tests/qa07/http_live.py
```

场景描述入库，以及同一条已授权视频在撤权前后的来源、读取、重放和匹配，用下面的命令。标题和入库请求不放行业名、行业 ID 或别名。预期标签只在纠正时提交。服务仍只归档 27f053de288e9b668f5b9e3e4a120804182f96d5。

```text
python -B tests/qa07/scene_revoke_live.py
```

独立留出样本和预期冻结在 `holdout_live.py`。标题和入库请求不写行业名、行业 ID 或别名。下面的命令用同一套输入、预期和临时 HTTP 流程，先后归档 27f053de288e9b668f5b9e3e4a120804182f96d5、f6c7aa45decbedb14c9c1be46271f0fbfd391914 与 9d7aebb80a1a4c8d6e255026788926f96524f183。三个后端都用临时库、受控媒体根和随机端口，拒绝 8765。标签级和组级分开计，只计纠正前。泛词反例、多义和无证据对照不计入行业命中率。这次不覆盖 `scene_revoke_live.py` 里的原样本计数。

```text
python -B tests/qa07/holdout_live.py
```

退出 1 表示断言失败，2 表示仍有待验。

`8ad20f1ac347ccdce10fc16dde47b99bebc67a2c` 的拆分计数只归档这一提交。父提交必须是 `9d7aebb80a1a4c8d6e255026788926f96524f183`，不对就停止，不评分，不 fetch。输入、预期和分母仍用冻结表。不重跑 `27f053de288e9b668f5b9e3e4a120804182f96d5`、`f6c7aa45decbedb14c9c1be46271f0fbfd391914`、`9d7aebb80a1a4c8d6e255026788926f96524f183`。`1436b9631fb09b14e827021eb36bb7885146eb1e` 的汇总只作对照列引用。复核字符串不是 pending 时仍打完计数，不因此让整轮失败。低分只看置信度是否低于诊断门槛，门槛缺失时用 0.8，不并入候选数不等于 1。HTTP pending 和 HTTP approved 只计响应里恰好相等的字符串。

```text
python -B tests/qa07/holdout_split.py
```

`df99549715aea63cd521642054dc1914dd3528d8` 的拆分计数只归档这一提交。父提交必须是 `ba06084f5f642cc37c8e8246d0a4dfb56c4546df`，且该父提交的父提交必须是 `8ad20f1ac347ccdce10fc16dde47b99bebc67a2c`。不对就停止，不评分，不 fetch。输入、预期和分母仍用冻结表，`holdout_live.ROWS` 保持与 `bca9459929874ad525c3ebecff875c01c91a4154` 字节相同。不重跑 `8ad20f1ac347ccdce10fc16dde47b99bebc67a2c`。`fa6612897b0d867aec8f09989022b42a93cad1fc` 的汇总数只作对照列引用。泄露检查使用该后端目录里已有的行业名、别名和旧键，核对标题、描述和入库请求，只按队列报条数，不打印命中词或题目。旧键若现有检查看不到，打印未测并继续评分。复核字符串不是 pending 时仍打完计数。低分只看置信度是否低于诊断门槛，门槛缺失时用 0.8，不并入候选数不等于 1。标签级和组级没有单独的低分计数时打印未测。六个对照和泛词子集不计首选精确命中、候选覆盖和漏标，也不计入行业命中率。

```text
python -B tests/qa07/holdout_follow.py
```
