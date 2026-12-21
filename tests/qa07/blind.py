"""Blind inputs. Expected tags live only in ORACLES and never in the request."""

# Text may name what is written on a sign. That text is metadata, not a label.
# Shop category, filename, and shop tags are not answers. Five industries are samples.
INPUTS = (
    {
        "id": "b01",
        "sourceRef": "fixture:qa07:blind:b01",
        "title": "合成空镜，门头招牌是火锅",
        "description": "店内没有顾客，只有空锅和空桌。",
        "subtitles": "招牌文字是火锅",
    },
    {
        "id": "b02",
        "sourceRef": "fixture:qa07:blind:b02",
        "title": "合成空镜，门头招牌是洗浴汤泉",
        "description": "室内是空池和空座位，没有顾客。",
        "subtitles": "招牌文字是洗浴汤泉",
    },
    {
        "id": "b03",
        "sourceRef": "fixture:qa07:blind:b03",
        "title": "合成空镜，门头招牌是奶茶店",
        "description": "柜台上只有封杯，没有顾客。",
        "subtitles": "招牌文字是奶茶店",
    },
    {
        "id": "b04",
        "sourceRef": "fixture:qa07:blind:b04",
        "title": "合成空镜，门头招牌是电影院",
        "description": "大厅没有顾客，取票机是关的。",
        "subtitles": "招牌文字是电影院",
    },
    {
        "id": "b05",
        "sourceRef": "fixture:qa07:blind:b05",
        "title": "合成空镜，门头招牌是博物馆",
        "description": "展厅没有观众，柜中是复制器物。",
        "subtitles": "招牌文字是博物馆",
    },
    {
        "id": "b06",
        "sourceRef": "fixture:qa07:blind:b06",
        "title": "同一条合成空镜里先后出现电影院和博物馆",
        "description": "两个招牌都在画面中，没有顾客。",
        "subtitles": "电影院，然后是博物馆",
    },
    {
        "id": "b07",
        "sourceRef": "fixture:qa07:blind:b07",
        "title": "合成室内空镜",
        "description": "没有招牌，没有可辨认的商品或服务。",
        "subtitles": "没有可辨认的文字",
    },
    {
        "id": "b08",
        "sourceRef": "fixture:qa07:blind:b08",
        "title": "合成空镜，灯箱只写影院",
        "description": "只有这一个招牌，没有顾客。",
        "subtitles": "影院",
    },
    {
        "id": "b09",
        "sourceRef": "fixture:qa07:blind:b09",
        "title": "",
        "description": "",
        "subtitles": "",
    },
)

ORACLES = {
    "b01": {"kind": "样本", "name": "火锅", "expect": ("火锅",), "forbid": ()},
    "b02": {"kind": "样本", "name": "洗浴汤泉", "expect": (), "forbid": (), "unresolved": True},
    "b03": {"kind": "样本", "name": "奶茶店", "expect": ("奶茶店",), "forbid": ()},
    "b04": {"kind": "样本", "name": "电影院", "expect": ("电影院",), "forbid": ()},
    "b05": {"kind": "样本", "name": "博物馆", "expect": ("博物馆",), "forbid": ()},
    "b06": {"kind": "反例", "name": "混合", "expect": ("电影院", "博物馆"), "forbid": ()},
    "b07": {"kind": "反例", "name": "未知", "expect": (), "forbid": ("火锅",)},
    "b08": {"kind": "反例", "name": "同名近义", "expect": (), "distinct": ("影院", "电影院"), "forbid": ("电影院",)},
    "b09": {"kind": "反例", "name": "无证据", "expect": (), "forbid": ("火锅",)},
}

PUBLIC_KEYS = ("id", "sourceRef", "title", "description", "subtitles")
LEAK_KEYS = {
    "labels", "industries", "groupId", "tagId", "category", "shopCategory",
    "expected", "expect", "catalogVersion", "usage", "grantId", "shopId",
    "filename", "shop",
}
ANSWER_KEYS = {"labels", "shopId", "shopCategory", "category", "filename", "shop"}
PROBE_GRANT = "local-probe"
EXAMPLE_GRANTS = ("grant1", "grant2")
INDUSTRY_WORDS = (
    "火锅", "洗浴", "汤泉", "奶茶", "电影", "博物", "影院",
    "hotpot", "huoguo", "hot_pot", "bathhouse", "cafe_drinks", "category",
)


def public_inputs():
    return [{key: item[key] for key in PUBLIC_KEYS} for item in INPUTS]


def filename_for(item):
    return "qa07-%s.bin" % item["id"]


def auto_request(item, grant_id=PROBE_GRANT, usage="reference"):
    """Automatic intake. labels is omitted. Text sits only in metadata."""
    body = {
        "intake": "manual_import",
        "sourceRef": item["sourceRef"],
        "grantId": grant_id,
        "usage": usage,
    }
    meta = {key: item[key] for key in ("title", "description", "subtitles") if item[key]}
    if meta:
        body["metadata"] = meta
    return body


def tokens_for(identity, name):
    row = identity["tags"][name]
    found = {name, row["id"], row["groupId"]}
    found.update(row.get("aliases") or [])
    for key, tag_id in identity.get("legacy", {}).items():
        if tag_id == row["id"]:
            found.add(key)
    return found


def problems(identity):
    issues = []
    publics = public_inputs()
    if [item["id"] for item in INPUTS] != list(ORACLES):
        issues.append("盲测编号与预期表不一致")
    if [item["id"] for item in publics] != [item["id"] for item in INPUTS]:
        issues.append("盲测公开输入丢了编号")
    for raw in INPUTS:
        extra = set(raw) - set(PUBLIC_KEYS)
        if extra:
            issues.append("原始盲测含 %s" % ",".join(sorted(extra)))
    blob = "\n".join(
        "%s\n%s\n%s\n%s" % (item["id"], item["sourceRef"], item["title"], item["description"])
        + "\n" + item["subtitles"] for item in publics
    )
    for item in publics:
        if set(item) != set(PUBLIC_KEYS):
            issues.append("盲测输入字段越界 " + item["id"])
        if item["sourceRef"] != "fixture:qa07:blind:" + item["id"]:
            issues.append("来源句柄不是不透明编号 " + item["id"])
        for key in LEAK_KEYS:
            if key in item:
                issues.append("盲测输入含 %s" % key)
        request = auto_request(item)
        if "labels" in request or ANSWER_KEYS & set(request):
            issues.append("自动请求把答案写进了正文 " + item["id"])
        if request["grantId"] in EXAMPLE_GRANTS:
            issues.append("自动请求使用了示例凭证 " + item["id"])
        filename = filename_for(item)
        for word in INDUSTRY_WORDS:
            if word and (word in filename or word in item["sourceRef"]):
                issues.append("文件名或来源句柄含行业词 " + word)
    for token in identity_tokens(identity):
        if token and token in blob:
            issues.append("盲测输入含身份标识 " + token)
    for item in publics:
        oracle = ORACLES[item["id"]]
        text = item["title"] + item["description"] + item["subtitles"]
        for name in oracle.get("forbid", ()):
            for token in tokens_for(identity, name):
                if token and token in text:
                    issues.append("%s 输入含禁词 %s" % (oracle["name"], token))
        if oracle.get("distinct") == ("影院", "电影院") and "电影院" in text:
            issues.append("同名近义输入写出了另一个标签")
        for word in ("hotpot", "bathhouse", "cafe_drinks", "category"):
            if word in text or word in item["sourceRef"]:
                issues.append("盲测输入含店铺类别 " + word)
    return issues


def identity_tokens(identity):
    found = set()
    for row in identity["groups"].values():
        found.add(row["id"])
    for row in identity["tags"].values():
        found.add(row["id"])
    return found
