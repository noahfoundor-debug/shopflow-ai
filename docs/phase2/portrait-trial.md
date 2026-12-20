# INT09 双模板本地试用

在仓库根目录运行 `python -B tests/integration/result_flow.py --trial`。使用本机 Chrome、Python 3.11、Pillow、Node 24 和 FFmpeg、ffprobe。按终端显示的本机地址打开工作台，保持终端运行。仅用演示店和终端所示目录里的合成 PNG，勿填真实店铺资料。

1. 新建测试店。按 pot 锅底、dish 菜品、storefront 门头、interior 店内环境分类上传四张图。
2. 保持默认 local / employee。普通店没有渲染授权。仅在这次临时服务的终端输入大写 GRANT，核对四个槽和合成图片摘要后才授予一小时本地测试权限并登记 inspector。直接回车退出。看到授权成功后刷新页面。
3. 选“沸腾锅底招牌”与“烟火气探店”，不选人物。检查三槽和四槽，裁剪填 `0.1,0.1,0.8,0.8` 后按回车。等预览刷新，分别从头播放 15 秒和 20 秒再确认。两条一起提交，看到排队后回终端按一次回车运行两次本地 worker。
4. 等终端提示退出时先保留服务，店主刷新批次，逐条打开复核与交付并复制审片链接。用独立审片页打开链接，输入 inspector，预览后选通过并提交。回店主页面刷新批次，逐条正式交付、下载 MP4 和 JSON。撤销共享素材授权会影响两片。关闭页面，终端最后回车停止并删除临时库。手动下载的文件需另行保管。

自动复现用 `python -B tests/integration/result_flow.py --full`，此选项显式启用同样的临时授权。使用全新 Chrome 配置，复制链接会使用剪贴板。测试脚本代操作审核按钮，仅验证流程。独立入口检查审核请求身份，禁止调用店主批次状态。测试样片和截图在 %LOCALAPPDATA%/ShopFlowEvidence/INT09 下，禁止外发。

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

## INT09 实测记录

本地依次合入 1b05455、3564848、4d04b00、0a9acb4，合并点 e1d5770。可审候选 cf1891e，双片撤权与演示入口 c043db3。INT08 失败记录保留。新版 Chrome 首次联调在加载未完成的后半程测试模块时退出，第二次因剪贴板焦点超时，修复测试窗口焦点后重跑成功。

- Chrome 使用默认开发身份新建一店并上传四图。七槽非默认裁剪，15 秒和 20 秒从头播完，双确认、双回读、双击仅一次入批。真实 worker 两次消费，刷新恢复，复制仅 store 和 attempt 的链接，独立页面 inspector 逐片播完并提交通过，店主恢复后分别签发并下载两组 MP4 和 JSON。共享锅底图撤权后两条结果均提示撤销，四个下载按钮禁用。
- 仓外 INT09/e3f91717a17a48f58d40c10b0ef359de 保存三张截图和两条下载片，full4.log 记录全解码。15 秒摘要 c01e6f31c8fd0828035ddfa7e3d24ed25693fbb9003d2dae39427e51a9b9911f，20 秒摘要 03524b8ff2db2cbefae931d14141a58c4f806437e0c19d82ba7cafa87d00f8a9。
- 五组分开运行通过（原 check_all.py 四组与 --full），现在 check_all.py 收录第五组。前端 31/31，tests/check.py、batch_contract.py、result_contract.py、--stale 通过。接口 QA04 --b8 默认归档 c0d9c26，另以 b8.REV 指向 e1d5770 独立复测通过。取消、重试、票据过期重签、跨店与混用身份拒绝、撤权旧票拒取均为接口证据。
- --trial 实测启动与空回车退出。另可运行 python -B tests/integration/result_flow.py --demo，显式授权并用同一 Chrome 流程准备两条待审成片，自动打开专用窗口。只在该窗口操作，默认浏览器没有此店会话。授权自登记起一小时，服务自准备完成后最多运行 55 分钟。提前结束时关闭专用窗口，在本次终端所示证据目录创建空文件 STOP。无生产登录及授权。
