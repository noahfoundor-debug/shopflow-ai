"""Read-only checks for the formal industry catalog.

The source of truth is commit d0729d7 on noahfoundor-debug/int10-industry.
Loading uses git show. This module does not check out that commit, does not
write contracts, and does not open a socket.
"""
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

CATALOG_COMMIT = "d0729d7c1264345b53eac192aad4e914a520f16b"
API_COMMIT = "2712a656f79972fbcf3b1425b35b000be6b80872"
DRAFT_DIFFERENCE = (
    "x-production-draft 在 2712a656f79972fbcf3b1425b35b000be6b80872 只是数据草案，没有生产接口；"
    "同一提交的旧模板 cafe_drinks-tour@1 仍写 category=cafe_drinks，该键指向茶饮，不能代替奶茶店自己的 tagId"
)
GROUP_COUNT = 45
TAG_COUNT = 782
VERSION = 1
BLOBS = {
    "catalog": "contracts/catalog.json",
    "identity": "contracts/catalog.identity.json",
    "platform": "contracts/catalog.platform.json",
}
IDENTITY_KEYS = {"version", "sourceSha256", "groups", "tags", "legacy"}
GROUP_KEYS = {"id", "aliases", "active"}
TAG_KEYS = {"id", "groupId", "aliases", "active"}
ENTRY_KEYS = {"group", "tags", "hook", "guide", "style"}
SAVED_KEYS = {"groupId", "tagId", "catalogVersion"}
HOTPOT_ALIASES = {"火锅店", "huoguo", "hot_pot"}
EXAMPLES = (
    {"case": "火锅店", "query": "火锅店", "group": "火锅烤肉", "tag": "火锅", "kind": "tag-alias", "food": True},
    {"case": "洗浴汤泉", "query": "洗浴汤泉", "group": "洗浴汤泉", "tag": "洗浴中心", "kind": "group", "food": False},
    {"case": "奶茶店", "query": "奶茶店", "group": "茶饮咖啡", "tag": "奶茶店", "kind": "tag", "food": True},
    {"case": "电影院", "query": "电影院", "group": "电影放映", "tag": "电影院", "kind": "tag", "food": False},
    {"case": "博物馆", "query": "博物馆", "group": "博物展览", "tag": "博物馆", "kind": "tag", "food": False},
)


class CatalogIndex:
    def __init__(self, catalog, identity, platform):
        self.catalog = catalog
        self.identity = identity
        self.platform = platform
        self.version = identity["version"]
        self.groups = identity["groups"]
        self.tags = identity["tags"]
        self.legacy = identity["legacy"]
        self.by_tag_id = {}
        self.by_group_id = {}
        self.group_of_tag = {}
        self.tag_names = []


def load_blobs(repo):
    blobs = {}
    for key, path in BLOBS.items():
        proc = subprocess.run(
            ["git", "-C", str(repo), "show", "%s:%s" % (CATALOG_COMMIT, path)],
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            detail = proc.stderr.decode("utf-8", "replace").strip() or path
            raise OSError(detail)
        blobs[key] = proc.stdout
    return blobs


def _object(value, label):
    if not isinstance(value, dict):
        raise ValueError(label + " 不是对象")
    return value


def _names(rows, field):
    if not isinstance(rows, list):
        raise ValueError(field + " 不是数组")
    return rows


def parse(blobs):
    """Build an index or raise ValueError. Does not require the official counts."""
    try:
        catalog = json.loads(blobs["catalog"].decode("utf-8"))
        identity = json.loads(blobs["identity"].decode("utf-8"))
        platform = json.loads(blobs["platform"].decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("目录 JSON 无法解析") from exc
    identity = _object(identity, "identity")
    platform = _object(platform, "platform")
    if set(identity) != IDENTITY_KEYS:
        raise ValueError("identity 字段不是 version、sourceSha256、groups、tags、legacy")
    if identity.get("version") != VERSION:
        raise ValueError("catalog version 不是 1")
    digest = hashlib.sha256(blobs["catalog"]).hexdigest()
    if identity.get("sourceSha256") != digest:
        raise ValueError("sourceSha256 与 catalog.json 原文不一致")
    if set(platform) != {"version", "mappings"} or platform.get("version") != VERSION:
        raise ValueError("platform 不是独立的 version=1 映射")
    if not isinstance(platform.get("mappings"), list):
        raise ValueError("platform.mappings 不是数组")
    groups = _object(identity.get("groups"), "groups")
    tags = _object(identity.get("tags"), "tags")
    legacy = _object(identity.get("legacy"), "legacy")
    catalog = _names(catalog, "catalog")
    seen_groups = []
    seen_tags = []
    for entry in catalog:
        entry = _object(entry, "catalog 项")
        if set(entry) != ENTRY_KEYS:
            raise ValueError("catalog 项字段不是 group、tags、hook、guide、style")
        name = entry.get("group")
        if not isinstance(name, str) or not name or name in seen_groups:
            raise ValueError("组名重复或为空")
        if not isinstance(entry.get("hook"), str) or not entry["hook"]:
            raise ValueError("hook 为空 " + name)
        if not isinstance(entry.get("guide"), str) or not entry["guide"]:
            raise ValueError("guide 为空 " + name)
        if not isinstance(entry.get("style"), str) or not entry["style"]:
            raise ValueError("style 为空 " + name)
        entry_tags = entry.get("tags")
        if not isinstance(entry_tags, list) or not entry_tags:
            raise ValueError("组内没有标签 " + name)
        for tag in entry_tags:
            if not isinstance(tag, str) or not tag or tag in seen_tags:
                raise ValueError("标签重复或为空")
            seen_tags.append(tag)
        seen_groups.append(name)
    if set(groups) != set(seen_groups) or set(tags) != set(seen_tags):
        raise ValueError("identity 与 catalog 的组或标签对不上")
    index = CatalogIndex(catalog, identity, platform)
    for name in seen_groups:
        row = _object(groups.get(name), "group " + name)
        if set(row) != GROUP_KEYS:
            raise ValueError("group 字段不符 " + name)
        if not isinstance(row.get("id"), str) or len(row["id"]) != 34 or not row["id"].startswith("g_"):
            raise ValueError("group id 不符 " + name)
        if row["id"][2:] and any(ch not in "0123456789abcdef" for ch in row["id"][2:]):
            raise ValueError("group id 不是十六进制 " + name)
        if not isinstance(row.get("aliases"), list) or not isinstance(row.get("active"), bool):
            raise ValueError("group aliases 或 active 不符 " + name)
        if row["id"] in index.by_group_id:
            raise ValueError("group id 重复")
        index.by_group_id[row["id"]] = name
    for name in seen_tags:
        row = _object(tags.get(name), "tag " + name)
        if set(row) != TAG_KEYS:
            raise ValueError("tag 字段不符 " + name)
        if not isinstance(row.get("id"), str) or len(row["id"]) != 34 or not row["id"].startswith("t_"):
            raise ValueError("tag id 不符 " + name)
        if any(ch not in "0123456789abcdef" for ch in row["id"][2:]):
            raise ValueError("tag id 不是十六进制 " + name)
        if not isinstance(row.get("aliases"), list) or not isinstance(row.get("active"), bool):
            raise ValueError("tag aliases 或 active 不符 " + name)
        if not all(isinstance(item, str) and item for item in row["aliases"]):
            raise ValueError("alias 为空 " + name)
        if row["groupId"] not in index.by_group_id:
            raise ValueError("tag groupId 不存在 " + name)
        if row["id"] in index.by_tag_id or row["id"] in index.by_group_id:
            raise ValueError("tag id 重复或与组冲突")
        index.by_tag_id[row["id"]] = name
        index.tag_names.append(name)
    for entry in catalog:
        group_id = groups[entry["group"]]["id"]
        for tag in entry["tags"]:
            if tags[tag]["groupId"] != group_id:
                raise ValueError("标签没有落在原文所在组 " + tag)
            index.group_of_tag[tag] = entry["group"]
    claimed = set()
    for key, tag_id in legacy.items():
        if not isinstance(key, str) or not key:
            raise ValueError("legacy 键为空")
        if tag_id not in index.by_tag_id:
            raise ValueError("legacy 没有指向标签 " + key)
        if tag_id in claimed:
            raise ValueError("legacy 复用了同一个 tagId")
        claimed.add(tag_id)
    alias_owners = {}
    for name, row in list(groups.items()) + list(tags.items()):
        for alias in row["aliases"]:
            if alias in groups or alias in tags or alias in alias_owners or alias in legacy:
                raise ValueError("alias 与正式名称冲突 " + alias)
            alias_owners[alias] = name
    return index


def search(index, query):
    hits = []
    if query in index.groups:
        hits.append({"kind": "group", "name": query, "groupId": index.groups[query]["id"]})
    if query in index.tags:
        row = index.tags[query]
        hits.append({"kind": "tag", "name": query, "tagId": row["id"], "groupId": row["groupId"]})
    for name, row in index.groups.items():
        if query in row["aliases"]:
            hits.append({"kind": "group-alias", "name": name, "groupId": row["id"], "alias": query})
    for name, row in index.tags.items():
        if query in row["aliases"]:
            hits.append({
                "kind": "tag-alias", "name": name, "tagId": row["id"],
                "groupId": row["groupId"], "alias": query,
            })
    if query in index.legacy:
        tag_id = index.legacy[query]
        name = index.by_tag_id[tag_id]
        hits.append({
            "kind": "legacy", "name": name, "tagId": tag_id,
            "groupId": index.tags[name]["groupId"], "legacy": query,
        })
    return hits


def save_selection(index, tag_name):
    row = index.tags[tag_name]
    return {"groupId": row["groupId"], "tagId": row["id"], "catalogVersion": index.version}


def read_selection(index, saved):
    if not isinstance(saved, dict) or set(saved) != SAVED_KEYS:
        raise ValueError("保存字段只能是 groupId、tagId、catalogVersion")
    if saved.get("catalogVersion") != index.version:
        raise ValueError("回读 catalogVersion 变化")
    name = index.by_tag_id.get(saved.get("tagId"))
    group = index.by_group_id.get(saved.get("groupId"))
    if name is None or group is None:
        raise ValueError("回读找不到 groupId 或 tagId")
    if index.tags[name]["groupId"] != saved["groupId"]:
        raise ValueError("回读 groupId 与标签不符")
    if index.group_of_tag[name] != group:
        raise ValueError("回读组名变化")
    return name, group


def copy_text(index, group_name):
    entry = next(item for item in index.catalog if item["group"] == group_name)
    return " ".join([entry["hook"], entry["guide"], " ".join(entry["tags"])])


def assert_copy(index, group_name, forbidden):
    text = copy_text(index, group_name)
    found = [word for word in forbidden if word in text]
    if found:
        raise ValueError("污染 %s %s" % (group_name, " ".join(found)))


def assert_sample_copy(index, group_name, allow_food):
    """Hooks and tags must not borrow hotpot copy. Fee notes may mention 餐饮."""
    entry = next(item for item in index.catalog if item["group"] == group_name)
    text = entry["hook"] + " " + " ".join(entry["tags"])
    found = [word for word in ("火锅", "锅底", "蘸料") if word in text]
    if found:
        raise ValueError("污染 %s %s" % (group_name, " ".join(found)))
    if "火锅" in entry["tags"] or (not allow_food and "餐饮" in entry["tags"]):
        raise ValueError("污染 %s 标签" % group_name)
    if not allow_food and group_name in {"餐饮正餐", "火锅烤肉"}:
        raise ValueError("污染 %s 被归到餐饮组" % group_name)


def check_readback(index):
    rows = []
    for name in index.tag_names:
        saved = save_selection(index, name)
        restored, group = read_selection(index, saved)
        if restored != name or group != index.group_of_tag[name]:
            raise ValueError("回读标签变化 " + name)
        rows.append(saved)
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True).encode("utf-8")
    with tempfile.TemporaryDirectory(prefix="qa06-cat-") as directory:
        path = Path(directory) / "selections.json"
        path.write_bytes(raw)
        loaded = json.loads(path.read_bytes().decode("utf-8"))
    if loaded != rows:
        raise ValueError("保存文件回读不一致")
    if len(loaded) != len(index.tag_names):
        raise ValueError("保存条数不对")


def check_official(index):
    if len(index.groups) != GROUP_COUNT or len(index.tag_names) != TAG_COUNT:
        raise ValueError("不是 45 组 782 标签")
    if len(index.catalog) != GROUP_COUNT:
        raise ValueError("catalog 数组不是 45 组")
    hotpot = search(index, "hotpot")
    bath = search(index, "bathhouse")
    if len(hotpot) != 1 or hotpot[0]["kind"] != "legacy" or hotpot[0]["name"] != "火锅":
        raise ValueError("legacy hotpot 没有回到火锅")
    if len(bath) != 1 or bath[0]["kind"] != "legacy" or bath[0]["name"] != "洗浴中心":
        raise ValueError("legacy bathhouse 没有回到洗浴中心")
    if index.group_of_tag["洗浴中心"] != "洗浴汤泉":
        raise ValueError("洗浴中心不在洗浴汤泉")
    aliases = set(index.tags["火锅"]["aliases"])
    if not HOTPOT_ALIASES <= aliases:
        raise ValueError("火锅别名缺少 火锅店、huoguo 或 hot_pot")
    if "bbq" not in index.legacy or index.legacy["bbq"] == index.legacy["hotpot"]:
        raise ValueError("旧类目被收成了火锅")
    if len(index.legacy) <= 2:
        raise ValueError("legacy 被写成了两行业白名单")
    hotel = search(index, "hotel")
    if not hotel or hotel[0]["name"] == "火锅":
        raise ValueError("hotel 落到了火锅")
    if search(index, "night_market") or search(index, "hotpot-classic@1"):
        raise ValueError("未知行业或模板号被当成了标签")
    hotpot_id = index.tags["火锅"]["id"]
    for query in ("night_market", "hotpot-classic@1", "未知行业样例"):
        for hit in search(index, query):
            if hit.get("tagId") == hotpot_id or hit.get("name") == "火锅":
                raise ValueError("未知行业误用火锅 " + query)
    example_groups = set()
    for spec in EXAMPLES:
        example_groups.add(spec["group"])
        hits = search(index, spec["query"])
        if spec["kind"] == "group":
            matched = [hit for hit in hits if hit["kind"] == "group" and hit["name"] == spec["group"]]
        elif spec["kind"] == "tag":
            matched = [hit for hit in hits if hit["kind"] == "tag" and hit["name"] == spec["tag"]]
        else:
            matched = [hit for hit in hits if hit["kind"] == "tag-alias" and hit["name"] == spec["tag"]]
        if len(matched) != 1:
            raise ValueError("样例没有唯一定位 " + spec["case"])
        if index.group_of_tag[spec["tag"]] != spec["group"]:
            raise ValueError("样例组不对 " + spec["case"])
        if spec["tag"] not in next(item["tags"] for item in index.catalog if item["group"] == spec["group"]):
            raise ValueError("样例标签不在组内 " + spec["case"])
        if spec["case"] == "洗浴汤泉" and "汤泉" not in next(item["tags"] for item in index.catalog if item["group"] == "洗浴汤泉"):
            raise ValueError("洗浴汤泉组缺少汤泉")
        if spec["case"] == "火锅店":
            continue
        assert_sample_copy(index, spec["group"], spec["food"])
    if example_groups == set(index.groups) or len(example_groups) == len(index.groups):
        raise ValueError("五个样例被写成了行业白名单")
    if set(index.platform) & {"groups", "tags"}:
        raise ValueError("平台映射混入了运营目录")
    milk_id = index.tags["奶茶店"]["id"]
    cafe_id = index.legacy.get("cafe_drinks")
    if cafe_id not in index.by_tag_id or index.by_tag_id[cafe_id] != "茶饮" or cafe_id == milk_id:
        raise ValueError("奶茶店不能用 cafe_drinks 代替")
    if save_selection(index, "奶茶店")["tagId"] != milk_id:
        raise ValueError("奶茶店保存的不是自己的 tagId")
    milk_hits = search(index, "奶茶店")
    if [hit.get("tagId") for hit in milk_hits] != [milk_id]:
        raise ValueError("奶茶店搜索落到了其他标签")


def assert_endpoint(doc):
    """Judge the read-only GET /api/industry-catalog shape. No socket."""
    if not isinstance(doc, dict):
        raise ValueError("openapi 不是对象")
    paths = doc.get("paths")
    if not isinstance(paths, dict) or any("contracts" in path for path in paths):
        raise ValueError("开放了 contracts 目录")
    path = paths.get("/api/industry-catalog")
    if not isinstance(path, dict) or set(path) != {"get"}:
        raise ValueError("行业目录不是单独的 GET")
    operation = path["get"]
    if operation.get("security") != [{"User": [], "Tenant": []}]:
        raise ValueError("行业目录没有沿用开发身份")
    responses = operation.get("responses") if isinstance(operation.get("responses"), dict) else {}
    if "401" not in responses or "403" not in responses:
        raise ValueError("行业目录缺少未授权响应")
    schema = (((responses.get("200") or {}).get("content") or {}).get("application/json") or {}).get("schema")
    if not isinstance(schema, dict) or schema.get("additionalProperties") is not False:
        raise ValueError("行业目录允许额外字段")
    if set(schema.get("required") or []) != {"catalogVersion", "catalog", "identity"}:
        raise ValueError("行业目录响应字段不对")
    properties = schema.get("properties") or {}
    if set(properties) != {"catalogVersion", "catalog", "identity"}:
        raise ValueError("行业目录响应含有平台映射或其他字段")
    identity = properties["identity"]
    required = set(identity.get("required") or [])
    if not {"version", "sourceSha256", "groups", "tags", "legacy"} <= required:
        raise ValueError("identity 结构不完整")
    if identity.get("additionalProperties") is not False:
        raise ValueError("identity 允许平台映射")


def load_api_document(repo):
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", "%s:contracts/openapi.local.json" % API_COMMIT],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise OSError("接口提交不可读")
    try:
        return json.loads(proc.stdout.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("openapi JSON 无法解析") from exc


def evaluate(repo):
    """Return measured catalog rows. Unreadable commit is pending, not a pass."""
    try:
        blobs = load_blobs(repo)
    except OSError:
        return [("pending", "目录加载", "正式目录提交不可读，未写成通过")]
    try:
        index = parse(blobs)
        check_official(index)
        check_readback(index)
    except ValueError as exc:
        return [("fail", "目录断言", str(exc))]
    rows = [
        ("pass", "目录加载", "45 组 782 标签，version=1，sourceSha256 与原文一致，平台映射未并入"),
        ("pass", "搜索定位", "组名、标签、别名和 legacy 可定位，未知行业不会落到火锅"),
        ("pass", "保存回读", "782 条只保存 groupId、tagId、catalogVersion，回读后标签和组不变"),
        ("pass", "五例定位", "火锅店、洗浴汤泉、奶茶店、电影院、博物馆可定位，不是白名单"),
        ("pass", "奶茶店标识", "使用奶茶店自己的 tagId，legacy cafe_drinks 仍指向茶饮"),
        ("pass", "样例文案", "洗浴汤泉、电影院、博物馆的钩子和标签无火锅或餐饮标签，奶茶店无火锅文案"),
        ("info", "分类覆盖", "45/45 组，782/782 标签"),
        ("info", "可用模板数", "未实测"),
        ("info", "实测出片行业数", "0"),
        ("info", "草案差异", DRAFT_DIFFERENCE),
    ]
    try:
        assert_endpoint(load_api_document(repo))
    except OSError:
        rows.append(("pending", "目录接口", "提交 2712a65 的 openapi 不可读，未写成通过"))
    except ValueError as exc:
        rows.append(("fail", "目录接口", str(exc)))
    else:
        rows.append(("pass", "目录接口", "GET 只返回 catalogVersion、catalog、identity，沿用开发身份，不含平台映射"))
    return rows


def _mini_blobs():
    catalog = [
        {"group": "甲", "tags": ["火锅", "子"], "hook": "锅底和份量", "guide": "餐饮", "style": "detail"},
        {"group": "乙", "tags": ["馆"], "hook": "开放时间", "guide": "门票", "style": "ask"},
    ]
    raw = json.dumps(catalog, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    group_a = "g_" + ("a" * 32)
    group_b = "g_" + ("b" * 32)
    tag_hot = "t_" + ("c" * 32)
    tag_child = "t_" + ("d" * 32)
    tag_hall = "t_" + ("e" * 32)
    identity = {
        "version": 1,
        "sourceSha256": hashlib.sha256(raw).hexdigest(),
        "groups": {
            "甲": {"id": group_a, "aliases": [], "active": True},
            "乙": {"id": group_b, "aliases": [], "active": True},
        },
        "tags": {
            "火锅": {"id": tag_hot, "groupId": group_a, "aliases": ["火锅店", "huoguo", "hot_pot"], "active": True},
            "子": {"id": tag_child, "groupId": group_a, "aliases": [], "active": True},
            "馆": {"id": tag_hall, "groupId": group_b, "aliases": [], "active": True},
        },
        "legacy": {"hotpot": tag_hot, "bathhouse": tag_hall},
    }
    platform = {"version": 1, "mappings": []}
    return {
        "catalog": raw,
        "identity": json.dumps(identity, ensure_ascii=False).encode("utf-8"),
        "platform": json.dumps(platform, ensure_ascii=False).encode("utf-8"),
    }


def selftest():
    index = parse(_mini_blobs())
    alias = search(index, "火锅店")
    if len(alias) != 1 or alias[0]["name"] != "火锅" or alias[0]["kind"] != "tag-alias":
        raise ValueError("mini alias")
    if search(index, "night_market"):
        raise ValueError("mini unknown")
    if search(index, "hotpot")[0]["tagId"] != index.tags["火锅"]["id"]:
        raise ValueError("mini legacy")
    saved = save_selection(index, "火锅")
    if read_selection(index, json.loads(json.dumps(saved))) != ("火锅", "甲"):
        raise ValueError("mini readback")
    broken = dict(saved, catalogVersion=2)
    try:
        read_selection(index, broken)
    except ValueError:
        pass
    else:
        raise ValueError("mini version drift accepted")
    assert_copy(index, "乙", ("火锅", "锅底", "餐饮"))
    good = {
        "paths": {
            "/api/industry-catalog": {
                "get": {
                    "security": [{"User": [], "Tenant": []}],
                    "responses": {
                        "200": {"content": {"application/json": {"schema": {
                            "additionalProperties": False,
                            "required": ["catalogVersion", "catalog", "identity"],
                            "properties": {
                                "catalogVersion": {},
                                "catalog": {},
                                "identity": {
                                    "additionalProperties": False,
                                    "required": ["version", "sourceSha256", "groups", "tags", "legacy"],
                                },
                            },
                        }}}},
                        "401": {},
                        "403": {},
                    },
                }
            }
        }
    }
    assert_endpoint(good)
    leaked = json.loads(json.dumps(good))
    leaked["paths"]["/api/industry-catalog"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["properties"]["mappings"] = {}
    try:
        assert_endpoint(leaked)
    except ValueError as exc:
        if "平台映射" not in str(exc) and "额外字段" not in str(exc) and "其他字段" not in str(exc):
            raise
    else:
        raise ValueError("mini endpoint leak accepted")
    try:
        assert_copy(index, "甲", ("锅底",))
    except ValueError as exc:
        if "污染" not in str(exc):
            raise
    else:
        raise ValueError("mini pollution accepted")
    check_readback(index)
    return index
