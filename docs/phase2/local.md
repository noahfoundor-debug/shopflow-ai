# 千店千面 · ShopFlow 开发组 | 本地首版

仓库根目录运行 `python -B contracts/build.py`。一期检查逐路径读取 POST，因此保留 openapi.json，完整开发契约为 contracts/openapi.local.json。以下均同源，成功返回 200。

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | / | apps/web/index.html |
| POST | /api/shops | JSON name、category 固定 hotpot，返回 id、name、category |
| GET | /api/shops/{id} | 按创建结果回读，未找到返回 404 |
| POST | /v1/upload | multipart，tenant、store、grant、expiresMs、sha256、size、file，取 assetHash |
| POST | /v1/recommend | JSON tenant、store、photos 摘要数组、industry 为火锅，检查 matches 的 original 和 slots 候选 |

后端入口约定为 `python -B services/api/server.py`，仅监听 127.0.0.1:8765。前端从 http://127.0.0.1:8765/ 打开。仅在隔离开发库运行 `python -B tests/integration/smoke.py`，会新建门店并保留上传。可用 --port 指向另一回环端口。API 使用 Bearer 和 POST 幂等键，SHOPFLOW_TOKEN 默认 local，SHOPFLOW_TENANT 默认 t，示例授权 g 需后端测试数据支持，禁止使用生产凭证。入口缺失或拒绝连接退出 2，其他失败非零。

独立运行 `python -B tests/integration/smoke.py --self-test` 使用契约响应和一期合成 1×1 PNG 校验传输逻辑，无法证明 HTTP、鉴权、图片清晰度或界面播放通过。推荐依赖后端允许该样例参与候选。

运行 `python -B tests/integration/media.py original.mp4` 生成无声 360×640 H.264 测试图，24 fps 共 5 秒，不覆盖已有文件。优先 PATH 中的 FFmpeg，兼容本机 LOCALAPPDATA 下 hermes/tools/ffmpeg*/bin。全片解码检查 120 帧和画面变化，输出 SHA256。自测在临时目录生成并清理。模板服务需自行挂载到授权 original 地址并按实际文件计算摘要，编码器版本变化可能改变摘要。
