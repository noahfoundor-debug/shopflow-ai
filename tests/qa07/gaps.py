"""Absences in the intake contract. Requests never invent these fields."""

# kind schema: the field must stay off that component schema.
# kind paths: the OpenAPI document has only the intake paths.
# kind tag: the identity table has the group and no tag of that name.
GAPS = (
    {
        "file": "contracts/openapi.intake.json",
        "operation": "intakeVideo",
        "field": "title",
        "kind": "schema",
        "schema": "Intake",
        "checks": ("盲测",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "intakeVideo",
        "field": "description",
        "kind": "schema",
        "schema": "Intake",
        "checks": ("盲测",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "intakeVideo",
        "field": "subtitles",
        "kind": "schema",
        "schema": "Intake",
        "checks": ("盲测",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "intakeVideo",
        "field": "title",
        "kind": "schema",
        "schema": "Labels",
        "checks": ("盲测",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "intakeVideo",
        "field": "description",
        "kind": "schema",
        "schema": "Labels",
        "checks": ("盲测",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "intakeVideo",
        "field": "subtitles",
        "kind": "schema",
        "schema": "Labels",
        "checks": ("盲测",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "（无分类操作）",
        "field": "分类结果",
        "kind": "paths",
        "checks": ("盲测", "首选命中", "漏标", "误判"),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "（无授权种子操作）",
        "field": "授权绑定",
        "kind": "paths",
        "checks": ("重复导入", "参考禁直产"),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "（无撤权操作）",
        "field": "撤权",
        "kind": "paths",
        "checks": ("撤权",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "matchVideos",
        "field": "mode",
        "kind": "schema",
        "schema": "Query",
        "checks": ("跨行业显式适配",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "matchVideos",
        "field": "targets",
        "kind": "schema",
        "schema": "Query",
        "checks": ("跨行业显式适配",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "matchVideos",
        "field": "sources",
        "kind": "schema",
        "schema": "Query",
        "checks": ("跨行业显式适配",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "matchVideos",
        "field": "mode",
        "kind": "schema",
        "schema": "Hit",
        "checks": ("跨行业显式适配",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "matchVideos",
        "field": "targets",
        "kind": "schema",
        "schema": "Result",
        "checks": ("跨行业显式适配",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "matchVideos",
        "field": "门店成员",
        "kind": "schema",
        "schema": "Query",
        "checks": ("隔店",),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "getVideo",
        "field": "role",
        "kind": "schema",
        "schema": "Video",
        "checks": ("隔店", "撤权"),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "（无门店操作）",
        "field": "门店",
        "kind": "paths",
        "checks": ("隔店", "渠道", "缺素材"),
    },
    {
        "file": "contracts/openapi.intake.json",
        "operation": "（无素材登记操作）",
        "field": "素材登记",
        "kind": "paths",
        "checks": ("缺素材",),
    },
    {
        "file": "docs/phase3/intake.md",
        "operation": "预览、确认、入批、执行及交付",
        "field": "（openapi.intake.json 无此路径）",
        "kind": "paths",
        "checks": ("撤权",),
    },
    {
        "file": "contracts/catalog.identity.json",
        "operation": "tags",
        "field": "洗浴汤泉",
        "kind": "tag",
        "checks": ("洗浴汤泉",),
    },
)


def line(gap):
    schema = gap.get("schema")
    where = (" 模式 " + schema) if schema else ""
    return "文件 %s 操作 %s 字段 %s%s" % (gap["file"], gap["operation"], gap["field"], where)


def confirm(api, identity, field_names, paths, operations, expected_paths, expected_operations):
    """Fail when a recorded absence is no longer true, so the harness is updated."""
    problems = []
    for gap in GAPS:
        kind = gap["kind"]
        if kind == "schema" and gap["field"] in field_names(api, gap["schema"]):
            problems.append(line(gap) + " 已出现在 " + gap["schema"])
        elif kind == "tag":
            if gap["field"] in identity["tags"]:
                problems.append(line(gap) + " 已有同名标签")
            if gap["field"] not in identity["groups"]:
                problems.append(line(gap) + " 组名也不存在")
    if set(paths) != set(expected_paths):
        changed = sorted(set(paths) ^ set(expected_paths))
        problems.append("路径变化 " + ",".join(changed))
    if set(operations) != set(expected_operations):
        changed = sorted(set(operations) ^ set(expected_operations))
        problems.append("操作变化 " + ",".join(changed))
    names = {item["name"] for item in api["components"]["securitySchemes"].values()}
    if names != {"X-Dev-User", "X-Dev-Tenant"}:
        problems.append("身份头变化 " + ",".join(sorted(names)))
    return problems
