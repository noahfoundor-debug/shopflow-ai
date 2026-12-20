# INT12 本地验收

741393d → e771c8b (FE c75dc5e) → 6ce6e06 (QA 92c1331)，含 BE 2fe8eb2。断点恢复读取 TEMP/int12.log，沿用 INT11 命令 python -B tests/integration/start.py --industry。未重复渲染。后续 c32250c、QA bf68fee、审计 c7382fe 仅改测试和工具。实连 Chrome 五店建档、素材卖点、授权合成原片逐条完整播放确认、批量生成、独立审核、清单下载及双流解码。改档保留照片、旧确认失效。末尾有连接异常提示，随后健康和结算页检查通过。

按 ID@版本去重，GET /api/templates 返回 13，其中 hotpot-person@1 和 hotpot-promo@1 仅预览，11 项有生成契约。以下 7 片来自 5 个版本、5 个行业，前三店共用 local-tour。另六项 bbq、chinese_restaurant、cafe_drinks、ktv、billiards、board_games 各自的 -tour@1 本轮未出片。旧 QA 清单不计入实测。

按日志顺序列确认、审核、下载、解码秒数与 SHA256、交付及改档。

~~~text
CONFIRMED local-tour@1
PASS inspector playback and approval
PASS owner downloads 0
PASS decoded decoded.mp4 15 54ddcdcaca9829e2377d0122c7509dbbdac72d9abac04e661f208fd28c5c8185
DELIVERED 奶茶店
PASS correction 3 photos retained 1 confirmations invalidated
CONFIRMED local-tour@1
PASS inspector playback and approval
PASS owner downloads 0
PASS decoded decoded.mp4 15 f7114fe46a27d128e476c5150c4fc650a71e8405c378faa25e1a726b1ecac004
DELIVERED 电影院
PASS correction 3 photos retained 1 confirmations invalidated
CONFIRMED local-tour@1
PASS inspector playback and approval
PASS owner downloads 0
PASS decoded decoded.mp4 15 2176a26c6abd4c92dc1c13932130e54b68935292162a98992e3488abfbf79501
DELIVERED 博物馆
PASS correction 3 photos retained 1 confirmations invalidated
CONFIRMED hotpot-classic@1
CONFIRMED hotpot-signature@1
PASS inspector playback and approval
PASS inspector playback and approval
PASS owner downloads 0
PASS owner downloads 1
PASS decoded decoded.mp4 15 22c16f1e584e70b8d588f4c17e1e3ad532dcd7fd5dd03c173c6bc8c2ed3b133a
PASS decoded decoded.mp4 20 3ad0504595ec63ce5be3f9f9b5826895f9b70b4ffbd44a5eed259abcfce60b20
DELIVERED 火锅店
PASS correction 4 photos retained 2 confirmations invalidated
CONFIRMED bathhouse-tour@1
CONFIRMED bathhouse-relax@1
PASS inspector playback and approval
PASS inspector playback and approval
PASS owner downloads 0
PASS owner downloads 1
PASS decoded decoded.mp4 20 4139c2a1a2fa6023a0eaf96000bbf5334f8143699ac2cd64b4cae65800a17356
PASS decoded decoded.mp4 15 6af2c0e08a1b40b933727309041617e40c6d59b406140a217516ba3d52e5165c
DELIVERED 洗浴汤泉
PASS correction 4 photos retained 2 confirmations invalidated
PASS post-run health and checkout page
~~~

python -B tests/integration/ 下分别执行 industry_cases.py、batch_contract.py、industry_http.py 均通过，45 组 782 标签、35 PNG、契约复建、旧 cafe_drinks 映射回读、无匹配频道时推荐为空及重置恢复。node --test apps/web/tests/unit.test.mjs 49/49，含旧店默认值。空声明数组仅单测覆盖，真实 HTTP 空推荐不等于空声明。

git check-attr text -- contracts/catalog.json 为 unset。contracts/.gitattributes 的提交内容仅 catalog.json -text，blob 734920f52f3bb6bbd3d69d7a0f3bf819c39c37ec。git hash-object --no-filters contracts/catalog.json 与 d0729d7 和 HEAD 的目录 blob 同为 db1944b0f791393eda097a567adcd5e40633dab6。

python -B -c "import tools.private_sync.sync as s; s.audit('8544b48..HEAD')" 在 63a805e 扫描未通过，待审如下，未放行。
eb8109ae846897e1b9e9e27f9f51f7106b5a94f8 apps/web/src/app.js
b3ac9411ca1487ff1ccee144df574938663d1642 apps/web/tests/unit.test.mjs
734920f52f3bb6bbd3d69d7a0f3bf819c39c37ec contracts/.gitattributes
c1f89f0ebde41a05548055a7295958b63d26f517 tests/qa06/live_http.py
46a2e2041217b8887323d0e664e2063d14e4bc76 tests/qa06/live_http.py
1e9b2132fdf9984f6d8d05ba904948ec1c1ebf04 tests/qa06/live_http.py
