# INT08 双模板本地试用

在仓库根目录运行 `python -B tests/integration/result_flow.py --trial`。使用本机 Chrome、Python 3.11、Pillow、Node 24 和 FFmpeg、ffprobe。按终端显示的本机地址打开工作台，保持终端运行。仅用演示店和终端所示目录里的合成 PNG，勿填真实店铺资料。

1. 新建测试店。按 pot 锅底、dish 菜品、storefront 门头、interior 店内环境分类上传四张图。
2. 选“沸腾锅底招牌”与“烟火气探店”，不选人物。检查三槽和四槽，裁剪填 `0.1,0.1,0.8,0.8` 后按回车。等预览刷新，分别从头播放 15 秒和 20 秒再确认。
3. 普通试用店没有自动渲染授权。横版促销和人物模板不入批。遇到旧确认提示时停止提交，勿将原片当成交付片。关闭页面并在终端回车可清理临时数据。

## 独立复测

下表参数均接在 `python -B tests/integration/result_flow.py` 后。各次启动使用独立临时库和本地服务。内部合成样片及截图留在终端打印的 %LOCALAPPDATA%/ShopFlowEvidence/INT08 随机子目录，禁止外发。

| 参数 | 检查范围 |
|---|---|
| --workbench | 全新 Chrome 恢复合成店，逐项设置裁剪，检查确认报文和双击单次提交。成功入批后启动真实 worker，再用独立 HTTP 身份审片、交付、下载和撤权 |
| --inputs-only | HTTP 选片、槽位、浏览器完整播放及两次确认 |
| --stale | 改变裁剪形成新修订，旧确认必须 409 且尝试数为零 |
| --queue-only | 按页面算法计算公开 paramsHash，通过 --synthetic --once 消费队列，核对已提交的 BLOB、任务摘要和两条 checking |
| --isolated-delivery | 单独使用后端 RenderQueue.seed 受信夹具，每模板独立测试店。真实 worker 生成、店主禁审、审核员鉴权预览、错摘要拒绝、人工通过、签票回放、MP4 和清单、撤权后旧票均拒绝。此路径不代表工作台通过 |
| 不带参数 | 公开摘要同店双条入批后继续双审、下载及撤权 |

MP4 均按实际字节核验 SHA256，检查 H.264、360×640、AAC 和两轨时长，完整解码音视频。JSON 清单逐字段核对 deliveryId、attempt 和 outputHash。测试审核由脚本以独立开发身份执行，未进行商用人工验收。

## 修复前后与审片边界

INT07 的前端 fc04fab 和后端 e94ea52 两次确认 200 后提交返回 409 STALE_CONFIRMATION。INT08 保持同一前端，合入 c0d9c26 后，七个必填槽均使用非默认裁剪，两条确认和整批提交均返回 200。前端原请求未重写。公开摘要保留原始裁剪字符串与数组顺序。私有摘要冒充 paramsHash 返回 409，额外传 renderDigest 返回 422。更改裁剪并生成新修订后，旧确认提交返回 409，尝试数为零。

店主交给审核员的定位信息只含 store 和 attempt。审核员用本店获授权的 inspector 身份独立请求 result 和短时预览，不使用店主令牌或 status。店主不能代审，审核员不能签票或下载。店主重新查询批次和双审结果后签票取件，撤权后原票据的两种格式均返回 403 REVOKED。当前工作台自动化覆盖至入批，后续检查由真实 HTTP 完成。独立审片页面的复制、粘贴及店主界面下载仍待前端版本验证。

原 `python -B tests/integration/check_all.py` 保持四组。旧 `python -B tests/integration/start.py --batch` 的 promo 用例在新门槛下验证其被排除、未配置渲染的 classic 被拒绝。原双条取消重试路径仅适用于支持相应模板的版本。

## INT08 前端 87b6a98 回归（本地合并 640bf4b）

node --test apps/web/tests/unit.test.mjs 通过 25/25。上表工作台成功记录限 fc04fab。新版 --workbench 在 Chrome 完播两片，七槽非默认裁剪、两次确认 200，提交前首个确认回读 200 后停止，/v1/batch 实发 0 次，portrait.mjs 第 42 行断言失败。失败截图保留在 INT08/57e6c97b355141beb9150a4be83510bc。预览阶段也观察到 409、确认查询 404 后恢复。app.js 1947 和 slots.js 321 要求回读 confirmation，server.py 2424 仅给 confirmation_id，数据库保存令牌散列。需对齐非敏感标识校验，保留提交时服务端令牌验证。

--stale 通过。无参独立 HTTP 同店双片 queued → checking → delivered，角色限制、双审、清单、下载、四次全解码及撤权通过。INT08/fa494c7d7a304917a096d56eacb5d504 中 15 秒和 20 秒源片与下载 SHA256 分别一致，前缀 5fd2a30b 和 5852d30e。此结果不能证明新版页面入批或 FE05 审片。
