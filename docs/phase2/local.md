# 千店千面 · ShopFlow 开发组 | BE02 本地联调

本页为历史记录。当前启动方式及验收结果见 [集成交接](handoff.md)。

在仓库根目录使用 Python 3.11，保持断言开启。仅使用测试身份和合成素材。

| 命令 | 范围 |
|---|---|
| python -B contracts/build.py | 再生成一期契约及 openapi.local.json，后者保留一期推荐示例，显式列出可选扩展并封闭对象字段 |
| python -B tests/check.py | 一期回归 |
| python -B tests/integration/smoke.py --self-test | PNG 解码、像素比对、multipart 回解析、摘要、推荐样例与未知字段拒绝、5 秒片全解码 |
| python -B tests/integration/smoke.py | 启动 services/api/server.py --host 127.0.0.1 --port 0 --data-dir 临时目录 --max-upload-bytes 200000，结束时停服清理 |
| python -B tests/integration/media.py --browser --templates | 临时网页播放与四个模板文件生成、逐帧解码，退出时清理 |

可用 smoke.py --port 8765 连接已启动的隔离测试服务，此模式会留下两个测试店和照片，跳过依赖特定上限的 413 检查。仅用 X-Dev-User 和 X-Dev-Tenant 测试值，写请求带 Idempotency-Key。建档返回的开发令牌不打印。正式鉴权、素材授权和成片确认不在本次验证范围。

## 同源接口与实测

| 方法和路径 | BE02 931842c 行为 |
|---|---|
| GET / 和 /web/index.html | 根路径为服务信息。静态页面对应 apps/web/index.html，文件合入后脚本检查 HTTP 和 HTML，目前待联调 |
| POST /api/shops 和 GET /api/shops/{id} | name 和 category=hotpot，创建 201，回读 200，异主读取 403 |
| POST /api/shops/{id}/photos | multipart 传 file、slot、size、sha256，首次 201。按响应 url 下载，逐字节核对 |
| POST /v1/recommend | tenant、store、photos、industry，实测 200，四模板排名、槽位候选和缺项提示一致。异主 403，另一店引用未上传摘要 422 |
| POST /v1/upload | multipart 传 tenant、store、grant、expiresMs、sha256、size、file，固定 general，另测 200、403 DENIED、413 TOO_LARGE、415 UNSUPPORTED_MEDIA |

Pillow 13.0.0 在内存绘制 1080×1440 RGB 招牌 signature、菜品 dish、门店 storefront。三张均无锅底，预期有缺项。一期 1 像素仅作边界样例。上传按文件字节重算 SHA256，版本不同可能改变编码。当前推荐 original 是照片，has_video=false、video_status=not_available、original_preview.video=null。

## 播放与模板

本机已有 FFmpeg n9.0.1，优先 PATH，其次 %LOCALAPPDATA%/hermes/tools/ffmpeg*/bin。media.generate 使用 lavfi testsrc2、libx264、24 fps、yuv420p、faststart，再用 framemd5 检查帧数和变化。media.templates(directory) 接收调用方的临时目录，生成 hotpot-classic.mp4、hotpot-signature.mp4、hotpot-promo.mp4、hotpot-person.mp4，依次为 15、20、12、18 秒，实测 360、480、288、432 帧。promo 为 640×360，其余为 360×640。

Chrome 159.0.8154.108 来自 Program Files/Google/Chrome/Application，可用 CHROME 指定路径。临时回环页面内嵌 5 秒合成 MP4，原生 video 以 requestVideoFrameCallback 和 seeked 检查播放，实测 0.396 秒跳到 3 秒并继续到 3.4177 秒。该验证不覆盖业务页面、鉴权媒体请求或 Range。固定后端尚无 --preview-dir，接入后需按新响应重新核验视频契约。
