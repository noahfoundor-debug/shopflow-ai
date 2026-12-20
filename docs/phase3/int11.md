# INT11 五行业真实 Chrome 联调

## 复现

在本地集成分支仓库根目录运行。需要 Python 3.11、Pillow、微软雅黑、Node 24、Chrome 和 PATH 中的 FFmpeg、FFprobe。可用 CHROME 指定本机浏览器。不要用 Python -O。

```powershell
python -B tests/integration/industry_cases.py
python -B tests/integration/batch_contract.py
python -B tests/integration/industry_http.py
python -B tests/integration/start.py --industry
```

首条核对目录原件、精确组与标签、35 张互异合成空景及负例。第二条在临时目录复建契约，第三条在临时服务验证真实请求响应。最后一条启动随机回环端口、独立 Chrome 配置、临时库和预览目录，只读本树 contracts。沿用 INT09 的 CDP、审核和下载流程。按声明收集所选模板必需照片，核对浏览器实际上传摘要后才为临时店生成合成原片、音轨、审片员和一小时授权。逐片播放确认，执行本地 synthetic worker，独立审片员看完再批准，店主交付。用 attempt 关联 render_inputs 与 render_results，核对清单和文件摘要、流时长、双流完整解码。最后从页面纠正行业，只读核对上传摘要、旧确认失效原因和修订。实机失败退出 1。QA06 未给后端提交的离线入口退出 2 表示待实机。本入口不循环发送全目录建档请求。

## 真实结果

4290c73 合入 FE 6e46297、BE 2fe8eb2 和 QA e38e7f8。真实目录与原件一致，45 组 782 标签。五例均建档 201，照片、模板和推荐请求均 200。五例均在模板声明阶段报 `templates is not iterable`，本轮确认可用版本 0，完成出片 0/5，改档验证 0/5。未触达的步骤待验。输入店名，搜索下表精确标签并建档即可复现。api.js 的 request 返回包装对象，app.js 将 templatesResult.value 直接赋给 declarations，slots.js 的 declaredCategories 无法遍历。未修改页面状态绕过。

| 测试样本 | 组 / 精确标签 | 6e46297 | 旧组合 0daf33a + a2f78c8 |
|---|---|---|---|
| 火锅店 | 火锅烤肉 / 火锅 | 模板声明失败 | classic、signature 两片通过 |
| 洗浴汤泉 | 洗浴汤泉 / 洗浴中心 | 模板声明失败 | tour、relax 两片通过 |
| 奶茶店 | 茶饮咖啡 / 奶茶店 | 模板声明失败 | 仅 general，缺通用三槽 |
| 电影院 | 电影放映 / 电影院 | 模板声明失败 | 仅 general，缺通用三槽 |
| 博物馆 | 博物展览 / 博物馆 | 模板声明失败 | 仅 general，缺通用三槽 |

旧组合实测 4 个去重版本、2/5 行业，四片均双审下载全解码通过。火锅 15、20 秒摘要前缀分别为 d240af91、192ab95b，洗浴分别为 6af2c0e0、4139c2a1。非火锅样本引导和模板列表未检出火锅话术。五例纠正均被旧页面阻止。样本只用于测试，不限定业务范围。

新版独立 HTTP 检查通过建店、读取、POST 更新分类与档案、非法字段及长度、空照片筛选、渠道不符和 11 版模板声明及推荐。适用性按稳定身份归一化，旧 cafe_drinks 指向茶饮，奶茶店使用独立标签。local-tour 要求 storefront、interior、feature。11 是声明覆盖数，不能据此推断可交付数。视频入库仍是 x-video-intake-draft 草案。冻结 openapi.json 和 task.json 保持不变。

## 历史增量离线扫描

```powershell
python -B -c "import tools.private_sync.sync as s; s.audit('8544b48..4290c73')"
```

23 次提交、216 个路径对象对，35 个命中，需复审。未调整同步规则或执行远端操作。按对象前缀列出原因。

- 路径限制：0c3dd7642 为 Chrome 测试 cjs，734920f52 为 contracts/.gitattributes。
- 稳定 ID 中的连续数字：ca7205609、df108b845、dfb672d05、d8ec6ecb0。
- 契约示例令牌：cff5534d6、401bfacfa、bfddca3f6、f53b6816a、49c8a630d、e223e7add、3f9bec1fb、ffc55f519、d155bc6b8、d01ee3598。最后一项也含上述 ID 数字。
- 前端令牌变量和测试值：90564a561、369bf2467、07aac53e2、c2bb2c642、bba6f0aa5。
- 服务端令牌变量与测试请求头：d218c2d26、6feb934eb、58c50d8cf、2d7a9e350、886981819、c49a0ef6d、e29e02472、b89538ce6、100be0918、60ce8960d、166ab9e0c。
- 渲染测试请求头及模板文件名被识别成邮箱格式：2ea81c018、89e5f608a、d64727787。
