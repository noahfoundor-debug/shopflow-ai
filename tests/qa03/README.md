# QA03 批次 HTTP 验收

在仓库根目录运行 python tests/qa03/run.py。需要本地 Git 对象和支持 libx264 的 FFmpeg（加入 PATH）。
脚本用 git archive 提取 9a3d6d7bec865753b81658ca018e4877838c70f0，
从副本导入 batch_fixture，每组单独生成预览与确认，使用随机端口、独立临时数据目录及门店令牌。
先比对 /health 与归档服务版本，结束时仅终止自启进程并清理临时目录。
对照 27fa150c70109b9acb29947b55c5a4c555d2685b 的本地四接口，按冻结细则复用 status 键。
退出 0 表示全部通过，1 表示断言或执行失败，2 表示有缺口且无失败。404、405、501 及明确未实现记待联调。

## 实测记录

evidence.txt 按组记录端口、进程、请求操作、HTTP 码、显式键、批次和尝试 ID、错误码及行元组
(lineId, attempt, state, reason)。None 表示调用时自动生成新键。进程退出 1 来自 Windows 主动终止。
以下条件违反即失败，缺少目标状态时保留缺口。

|组|判定与结果|
|---|---|
|隔离|同店 200 NONE，重复 422，跨店和未确认 403，未回显外店标识和确认令牌，通过|
|并发|同键同体批次一致，异体 409，缺身份 401、越权 403，通过|
|重试|TIMEOUT 子尝试同键回放，其他键 409，checking 不变，缺 delivered|
|授权|新店无授权、撤权及过期 403 REVOKED，进度脱敏、下载 403，旧确认与模板变化 409 STALE_CONFIRMATION，通过|
|恢复|同目录换端口读回原批次及 TIMEOUT，首次与回放均 NONE，通过|
|取消|failed、checking、running 均 409，queued 取消 200 后同键读取 CANCELLED，缺 delivered|

该夹具成功渲染只到 checking。未模拟交付。额外保留的事务故障、跨主体键隔离等辅助断言未在此次六组全部执行。
