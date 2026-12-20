# INT07 双模板本地试用

在仓库根目录运行 `python -B tests/integration/result_flow.py --trial`。使用本机 Chrome、Python 3.11、Pillow、Node 24 和 FFmpeg、ffprobe。按终端显示的本机地址打开工作台，保持终端运行。仅用演示店和终端所示目录里的合成 PNG，勿填真实店铺资料。

1. 新建测试店。按 pot 锅底、dish 菜品、storefront 门头、interior 店内环境分类上传四张图。
2. 选“沸腾锅底招牌”与“烟火气探店”，不选人物。检查三槽和四槽，裁剪填 `0.1,0.1,0.8,0.8` 后按回车。等预览刷新，分别从头播放 15 秒和 20 秒再确认。
3. 普通试用店没有自动渲染授权。横版促销和人物模板不入批。遇到旧确认提示时停止提交，勿将原片当成交付片。关闭页面并在终端回车可清理临时数据。

## 独立复测

下表参数均接在 `python -B tests/integration/result_flow.py` 后。各次启动使用独立临时库和本地服务。生成的内部合成样片及截图留在终端打印的 %LOCALAPPDATA%/ShopFlowEvidence/INT07 随机子目录，禁止外发。

| 参数 | 检查范围 |
|---|---|
| --workbench | 全新 Chrome 恢复合成店，逐项设置裁剪，检查确认报文和双击单次提交。成功入批后才启动两个真实 worker 任务。FE04 fc04fab 与后端 e94ea52 实测两次确认 200，整批 409 STALE_CONFIRMATION，退出 2 |
| --inputs-only | HTTP 选片、槽位、浏览器完整播放及两次确认 |
| --stale | 改变裁剪形成新修订，旧确认必须 409 且尝试数为零 |
| --queue-only | 按页面算法计算公开 paramsHash，成功后通过 --synthetic --once 消费队列，核对已提交的 BLOB、任务摘要和两条 checking。受同一 409 阻塞 |
| --isolated-delivery | 单独使用后端 RenderQueue.seed 受信夹具，每模板独立测试店。真实 worker 生成、店主禁审、审核员鉴权预览、错摘要拒绝、人工通过、签票回放、MP4 和清单、撤权后旧票均拒绝。此路径不代表工作台通过 |
| 不带参数 | 公开摘要同店双条入批后继续双审和下载，当前待修复 |

MP4 均按实际字节核验 SHA256，检查 H.264、360×640、AAC 和两轨时长，完整解码音视频。JSON 清单逐字段核对 deliveryId、attempt 和 outputHash。浏览器截图和独立后端下载来自不同运行。测试审核由脚本以独立开发身份执行，未进行商用人工验收。

原 `python -B tests/integration/check_all.py` 保持四组。旧 `python -B tests/integration/start.py --batch` 的 promo 用例在新门槛下验证其被排除、未配置渲染的 classic 被拒绝。原双条取消重试路径仅适用于支持相应模板的版本。
