# QA06 跨行业验收

只使用 Python 标准库。运行：

```text
python -B tests/qa06/run.py
```

未传入后端提交时，校验器自检可以执行，七项实机打印待验并退出 2。不得把未跑的项写成通过。指定提交后才从该提交归档启动隔离服务，端口由系统分配，拒绝 127.0.0.1:8765：

```text
python -B tests/qa06/run.py --commit <sha>
```

样本是临时合成空景：门头 storefront、大厅 interior、休息区 lounge、设施空景 amenity，以及火锅旧槽位锅底 pot、菜品 dish。不含顾客、私密空间或个人信息。

洗浴 category 为 bathhouse。bathhouse-tour@1 使用 storefront、interior、lounge，15 秒。bathhouse-relax@1 使用 storefront、interior、amenity、lounge，20 秒。两者都是无人物竖版。火锅旧模板 hotpot-classic@1（15 秒）和 hotpot-signature@1（20 秒）保持原槽位。

断言为旧店兼容、跨行业错配、跨店隔离、缺项、改图失效、无授权及撤权拒下载、两片摘要和时长。缺项允许预览，不允许确认。跨行业模板不得预览成功。两片时长以成片容器为准，目录里的 duration_ms 不能代替成片。

退出 1 表示断言失败，2 表示仍有待验。契约冲突只打印文件和行号，不修改 contracts。
