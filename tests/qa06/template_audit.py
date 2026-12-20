"""Split the template inventory. No server, no render, and no paid calls.

92c1331 counted distinct template_version values from GET /api/templates.
That number is the returned list. INT11's x-render-profiles is the
generatable declaration. Recommendation rows and repeated clips of one
template are not template counts.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import catalog

INT11_COMMIT = "c7382fea24ae844f530e6c304f8a6aa690c50747"
BACKENDS = (
    "a2f78c8bba8a2fe39785e0edb2a4450ea0d9e9ab",
    "2fe8eb26124b6d911c9bdf17af76f0dc9069c4ad",
)
OLD_RETURNED = 13
# Retained decode evidence. This module does not render these again.
DECODED = {
    "a2f78c8": {
        "hotpot-classic@1": ("火锅店",),
        "bathhouse-tour@1": ("洗浴汤泉",),
        "bathhouse-relax@1": ("洗浴汤泉",),
        "local-tour@1": ("奶茶店", "电影院", "博物馆"),
    },
    "2fe8eb2": {
        "local-tour@1": ("火锅店", "洗浴汤泉", "奶茶店", "电影院", "博物馆"),
        "bbq-tour@1": ("中餐",),
    },
}


def generatable_item(item):
    required = (item.get("material_requirements") or {}).get("required_slots") or []
    return (
        item.get("duration_ms") in (15000, 20000)
        and item.get("aspect_ratio") == "9:16"
        and "person" not in required
    )


def _show(repo, commit, path):
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", "%s:%s" % (commit, path)],
        capture_output=True, check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        detail = proc.stderr.decode("utf-8", "replace").strip() or path
        raise OSError(detail)
    return proc.stdout


def _industries(keys, categories):
    found = []
    generic = 0
    for key in keys:
        category = categories[key]
        if category == "generic":
            generic += 1
            continue
        if category not in found:
            found.append(category)
    return found, generic


def _load_seed(repo, commit, contracts):
    folder = Path(tempfile.mkdtemp(prefix="qa06-tpl-"))
    previous = os.environ.get("SHOPFLOW_CONTRACTS")
    try:
        target = folder / "db.py"
        target.write_bytes(_show(repo, commit, "services/api/db.py"))
        os.environ["SHOPFLOW_CONTRACTS"] = str(contracts)
        name = "qa06_tpl_" + commit[:12]
        spec = importlib.util.spec_from_file_location(name, target)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        categories = {key: module.CATALOG[key]["category"] for key in module.CATALOG}
        specs = {key: module.CATALOG[key] for key in module.CATALOG}
        return tuple(sorted(module.CATALOG)), tuple(sorted(module.RENDER_CONFIG)), categories, specs
    finally:
        if previous is None:
            os.environ.pop("SHOPFLOW_CONTRACTS", None)
        else:
            os.environ["SHOPFLOW_CONTRACTS"] = previous
        shutil.rmtree(folder, ignore_errors=True)


def _contracts(repo):
    folder = Path(tempfile.mkdtemp(prefix="qa06-tplcat-"))
    blobs = catalog.load_blobs(repo)
    (folder / "catalog.json").write_bytes(blobs["catalog"])
    (folder / "catalog.identity.json").write_bytes(blobs["identity"])
    return folder


def _profiles(repo):
    raw = _show(repo, INT11_COMMIT, "contracts/openapi.local.json")
    doc = json.loads(raw.decode("utf-8"))
    profiles = doc.get("x-render-profiles")
    if not isinstance(profiles, dict):
        raise ValueError("INT11 契约没有 x-render-profiles")
    return profiles


def _decoded_text(label, rows):
    industries = []
    parts = []
    for version in sorted(rows):
        names = rows[version]
        parts.append("%s %s" % (version, " ".join(names)))
        for name in names:
            if name not in industries:
                industries.append(name)
    return "%s 沿用模板 %s 行业 %s：%s" % (label, len(rows), len(industries), "；".join(parts))


def evaluate(repo):
    contracts = _contracts(repo)
    try:
        profiles = _profiles(repo)
        loaded = [_load_seed(repo, commit, contracts) for commit in BACKENDS]
    finally:
        shutil.rmtree(contracts, ignore_errors=True)
    first, second = loaded
    returned, generatable, categories, specs = first
    if second[0] != returned or second[1] != generatable:
        raise ValueError("a2f78c8 与 2fe8eb2 的模板清单不一致")
    preview = tuple(key for key in returned if key not in set(generatable))
    declared = tuple(sorted(profiles))
    if declared != generatable:
        raise ValueError("可生成清单与 INT11 契约 11 版不一致")
    for key, profile in profiles.items():
        spec = specs[key]
        if profile.get("category") != spec["category"]:
            raise ValueError(key + " 行业与契约不一致")
        if profile.get("duration_ms") != spec["duration_ms"]:
            raise ValueError(key + " 时长与契约不一致")
        if profile.get("requiredSlots") != spec["material_requirements"]["required_slots"]:
            raise ValueError(key + " 槽位与契约不一致")
        if not generatable_item(spec):
            raise ValueError(key + " 被规则排除出可生成")
    for key in preview:
        if generatable_item(specs[key]):
            raise ValueError(key + " 应只预览却满足可生成规则")
    if len(returned) != OLD_RETURNED or len(generatable) != 11 or len(preview) != 2:
        raise ValueError("清单数量不是返回 13、可生成 11、仅预览 2")
    preview_industries, preview_generic = _industries(preview, categories)
    render_industries, render_generic = _industries(generatable, categories)
    if preview_generic or render_generic != 1 or preview_industries != ["hotpot"]:
        raise ValueError("仅预览或通用模板的行业数不对")
    decoded_now = set(DECODED["2fe8eb2"])
    if not decoded_now <= set(generatable):
        raise ValueError("实测模板不在可生成清单内")
    missing = [key for key in generatable if key not in decoded_now]
    rows = [
        ("info", "返回清单", "%s %s" % (len(returned), " ".join(returned))),
        ("info", "仅预览", "%s 行业 %s %s" % (
            len(preview), len(preview_industries), " ".join(preview))),
        ("info", "可生成", "%s 行业 %s %s" % (
            len(generatable), len(render_industries), " ".join(generatable))),
        ("info", "契约差异",
         "92c1331 旧数 %s 是模板接口按 template_version 去重的返回清单，不是推荐条数，也不是同模板多条成片；"
         "INT11 契约 %s 的 x-render-profiles 是可生成声明；修正后可生成 %s，仅预览 %s" % (
             OLD_RETURNED, INT11_COMMIT[:12], len(generatable), len(preview))),
        ("info", "实测全解码", _decoded_text("a2f78c8", DECODED["a2f78c8"])
         + "。" + _decoded_text("2fe8eb2", DECODED["2fe8eb2"]) + "。本轮未重跑出片"),
        ("info", "未测模板", "2fe8eb2 可生成但未全解码 " + " ".join(missing)),
        ("pass", "模板分档", "返回 %s，可生成 %s，与 INT11 契约一致，仅预览 %s" % (
            len(returned), len(generatable), len(preview))),
    ]
    return rows
