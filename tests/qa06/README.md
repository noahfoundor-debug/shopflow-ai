# QA06 跨行业验收

只使用 Python 标准库。运行：

```text
python -B tests/qa06/run.py
```

未传入后端提交时，校验器自检和正式目录检查可以执行。目录原件与身份映射只读提取提交 d0729d7c1264345b53eac192aad4e914a520f16b，目录接口形状只读核对提交 2712a656f79972fbcf3b1425b35b000be6b80872 的 GET /api/industry-catalog，不 checkout。响应只认 catalogVersion、catalog、identity，沿用开发身份，不含平台映射。奶茶店使用自己的 tagId，不用 cafe_drinks。加载、搜索定位和保存回读按 45 组 782 标签测量。火锅店、洗浴汤泉、奶茶店、电影院、博物馆只是样例。未指定后端时，实机项和五例出片打印待验并退出 2。通用生产草案没有生产接口，不记为通过。离线的分类覆盖、可用模板数、实测出片行业数分开统计。不得把未跑的项写成通过。指定 a2f78c8bba8a2fe39785e0edb2a4450ea0d9e9ab 时，从该提交归档启动真实服务，只读目录放在临时目录，素材和授权只写临时库，端口由系统分配，拒绝 127.0.0.1:8765。实机覆盖、模板去重数、出片行业数和失败原因另起统计行，不改写离线结果。指定 2fe8eb26124b6d911c9bdf17af76f0dc9069c4ad 时不重跑 a2f78c8 已测项，只补测受影响项：五个行业出片，旧店和稳定标识同等使用 local-tour，临时进程配置明确加入的跨行业模板可以复用，未列入、无权和参考素材必须拦截。沿用结果注明 a2f78c8 版本。未测项单列。其他提交仍走原来的隔离实机路径：

```text
python -B tests/qa06/run.py --commit <sha>
```

样本是临时合成空景：门头 storefront、大厅 interior、休息区 lounge、设施空景 amenity，以及火锅旧槽位锅底 pot、菜品 dish。不含顾客、私密空间或个人信息。

洗浴 category 为 bathhouse。bathhouse-tour@1 使用 storefront、interior、lounge，15 秒。bathhouse-relax@1 使用 storefront、interior、amenity、lounge，20 秒。两者都是无人物竖版。火锅旧模板 hotpot-classic@1（15 秒）和 hotpot-signature@1（20 秒）保持原槽位。

断言为旧店兼容、跨行业错配、跨店隔离、缺项、改图失效、无授权及撤权拒下载、两片摘要和时长。缺项允许预览，不允许确认。未列入临时配置的跨行业模板不得预览成功。2fe8eb2 临时允许的那一项单独测量。两片时长以成片容器为准，目录里的 duration_ms 不能代替成片。

模板按 template_id 加版本去重。92c1331 的 13 是接口返回清单。INT11 契约 c7382fea24ae 的 x-render-profiles 是 11 个可生成版本。hotpot-promo@1 和 hotpot-person@1 只预览。推荐条数和同一模板的多条成片都不算多个模板。离线分档不重新出片。

指定 2fe8eb26124b6d911c9bdf17af76f0dc9069c4ad 时，目录与非出片回归只读提取契约 741393d7ed300bc6019e92444957ab7b16668d4e 的目录原件，不 checkout。它补测 45 组 782 标签的加载定位、逐项建档回读、旧店 category 回读、行业切换、跨店隔离、缺项和改图失效。改图只检查新图把旧修订换成新修订，不生成成片。此前 2fe8eb2 的出片结果只沿用核实，不重复渲染。五例 Chrome 不在本入口。两片摘要和撤权没有新的成片字节，仍记为未测。

退出 1 表示断言失败，2 表示仍有待验。契约冲突只打印文件和行号，不修改 contracts。
