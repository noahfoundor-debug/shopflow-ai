# 千店千面 · ShopFlow 开发组 | 一期设计基线
仅供总工本地审查。main 3701fe4 为隔离起点，docs/phase1 未合并。没有上线服务或真实媒体处理。
从根目录执行 python -B tests/check.py（3.11 标准库，内存 SQLite，无网络），读取 ops 实账和独立样例，检查契约结构及数据库约束。
- docs/environment.md 环境与复用
- docs/product.md 需求与验收
- docs/design.md 架构和模型决策
- docs/data.md 数据与接口，contracts 下 schema.sql、openapi.json、task.json
- docs/plan.md 排期与协作，ops/README.md 记账
- apps/web、services/api、workers 为实现边界。

python -B contracts/build.py 重生成契约。检查仅覆盖示例使用的结构、类型、枚举、正则、最小值与部分跨接口关联，不含完整规范验证、真实 HTTP、鉴权及媒体处理。
