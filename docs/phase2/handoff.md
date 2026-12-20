# 二期集成交接（2026-12-19）

用户确认无可复用旧版，按独立开发推进。集成分支从 f954d00 合入前端 aab7c51 与后端 66b27a3，合并点 ea0c443。早期阻断见 acceptance.md。

## 本机启动

在仓库根目录用 PowerShell 运行以下命令，打开终端打印的 /web/index.html 地址。仅绑定本机。开发凭据留在数据目录，勿共享。Ctrl+C 停止。

    python -B tests/integration/start.py --video --port 8765 --data-dir "$env:LOCALAPPDATA/ShopFlowDemo"

数据库为 %LOCALAPPDATA%/ShopFlowDemo/shopflow.sqlite3。去掉 --video 可检查无片模式。验收使用随机端口和临时目录下的 db/shopflow.sqlite3、浏览器配置与 preview 下的 15 秒竖片和 12 秒横片，退出清除。截图附件单独保存在 %LOCALAPPDATA%/ShopFlowEvidence/INT03，08 为增选，09 为两项独立确认。仅合成数据，截图隐藏店铺徽标，未提交媒体。

## 本轮通过的命令

    python -B contracts/build.py
    python -B tests/check.py
    python -B tests/qa02/run.py --self-start
    python -B services/api/tests/test_api.py
    python -B apps/web/tests/http_test.py
    node --test apps/web/tests/unit.test.mjs
    python -B tests/integration/check_all.py

契约再次生成无差异。后端 44 项、前端单测 9 项通过。四组联调覆盖真实同源 HTTP 与 Chrome 的无片和有片模式。分类上传后刷新、补齐缺项、无片拒绝确认、100 字节与中段缺口拒绝发证、完整播放确认、双模板切换、替换后重确认、刷新与移除后另一项保持均通过。浏览器取消部分媒体请求时服务日志出现连接重置，四组断言均完成。播放区间由客户端上报，不能证明人眼观看。
