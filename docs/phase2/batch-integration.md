# INT05 本地批次联调

在仓库根目录运行，使用 Python 3.11、Pillow、Node 24、Chrome 和带 libx264 的 FFmpeg。Chrome 可通过环境变量 `CHROME` 指定，FFmpeg 从 PATH 或本机 hermes/tools 查找。全程无需外部服务。

```powershell
python -B tests/check.py
python -B tests/integration/batch_contract.py
node --test apps/web/tests/unit.test.mjs
python -B tests/integration/check_all.py
python -B tests/integration/start.py --batch
python -B services/api/tests/batch_fixture.py
```

原四组回归与批次入口独立。批次入口只接受临时数据库和随机回环端口，启动本工作区的服务与全新 Chrome 配置，清除 SHOPFLOW 环境覆盖。启动和流程结束均检查健康响应与工作区页面字节。日志中的 Evidence 目录保留测试截图，临时数据和浏览器配置随入口退出清理。退出 0 表示断言通过，2 表示缺少批次实现、夹具或页面依赖而待联调，断言失败按错误退出。

浏览器上传测试图片，播放两条合成原片并逐项确认，替换素材后重新确认。仅在临时店用 BE03 的 BatchFixture.authorize 设置测试授权。双击提交后核对只发出一次建批写入，通过 Chrome 网络事件取得该请求和响应，再经 HTTP 用同键原体回放。核对两行 reason 均为 NONE，另测重复条目、旧版本、越权与同键异体。刷新页面恢复批次，取消第二行，调用 BatchFixture.timeout_once 让真实队列中的剩余任务超时。用相同 status 键验证 TIMEOUT 与 CANCELLED，重试第一行并核对 parent、唯一子尝试和第二行不变。撤权后验证写回放被拒且可读进度。测试不生成成片，行内不得出现下载链接。

独立运行末条命令还可检查服务重启、租约恢复、授权过期和旧确认。RENDERER_UNAVAILABLE 表示未配置渲染器。此路径与 B7 审核和 B8 下载验收分开。

一期台账原先对全部任务计数，追加 INT04 后在 tests/check.py 原第 94 行失败。现仅对 FE01、BE01、QA01 精确核对原有四对派发及回复 ID，覆盖新增任务、漏行、重复和错配，历史台账不变。
