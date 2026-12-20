"""SQLite persistence layer and seed data for the ShopFlow local API (BE02).

All schema creation and seeding is idempotent so restarting the server on an
existing data directory is safe.
"""
import hashlib
import os
import json
from pathlib import Path
import re
import sqlite3
import time

SCHEMA_VERSION = 7
DEFAULT_TENANT = "local"
INDUSTRIES = {
    "hotpot": dict(group="food_service", label="火锅", aliases=("huoguo",), legacy_jobs=True),
    "bathhouse": dict(group="leisure", label="洗浴中心", aliases=(), approved_scenes=True),
    "bbq": dict(group="food_service", label="烧烤", feature=("dish","炭烤串拼盘")),
    "chinese_restaurant": dict(group="food_service", label="中餐", feature=("dish","招牌家常菜")),
    "cafe_drinks": dict(group="food_service", label="茶饮咖啡", feature=("drink","现调饮品")),
    "ktv": dict(group="leisure", label="KTV", feature=("room","欢唱包厢")),
    "billiards": dict(group="leisure", label="台球", feature=("amenity","专业球台")),
    "board_games": dict(group="leisure", label="棋牌室", feature=("amenity","棋牌桌面")),
}
CONTRACTS = Path(os.environ.get("SHOPFLOW_CONTRACTS", Path(__file__).resolve().parents[2]/"contracts"))
GROUPS, IDENTITY = [], {}
if (CONTRACTS/"catalog.json").exists() or "SHOPFLOW_CONTRACTS" in os.environ:
    raw = (CONTRACTS/"catalog.json").read_bytes()
    IDENTITY = json.loads((CONTRACTS/"catalog.identity.json").read_bytes())
    if hashlib.sha256(raw).hexdigest() != IDENTITY["sourceSha256"]:
        raise ValueError("industry catalog digest mismatch")
    GROUPS = json.loads(raw)

TAGS = IDENTITY.get("tags", {})
ACTIVE_GROUPS = {g["id"] for g in IDENTITY.get("groups", {}).values() if g["active"]}
BY_ID = {entry["id"]: entry for entry in TAGS.values()}
LEGACY = IDENTITY.get("legacy", {})
for name, entry in TAGS.items():
    INDUSTRIES[entry["id"]] = dict(group=entry["groupId"], label=name,
        aliases=entry["aliases"], approved_scenes=True)


def active(category):
    tag = BY_ID.get(LEGACY.get(category, category))
    if tag is None:
        return not IDENTITY and category in INDUSTRIES
    return tag["active"] and tag["groupId"] in ACTIVE_GROUPS


SUPPORTED_CATEGORIES = tuple(k for k in INDUSTRIES if active(k))
CATEGORY_LABELS = {k: v["label"] for k,v in INDUSTRIES.items()}
INDUSTRY_IDS = {alias.lower(): k for k,v in INDUSTRIES.items()
                for alias in (k, v["label"], *v.get("aliases", ()))}


def industry_matches(value, category):
    requested = INDUSTRY_IDS.get(value.strip().lower())
    return active(category) and LEGACY.get(requested, requested) == LEGACY.get(category, category)


def save_industry(conn, shop_id, category):
    tag = BY_ID.get(LEGACY.get(category, category))
    if tag:
        conn.execute("INSERT OR REPLACE INTO shop_industry VALUES(?,?,?,?)",
                     (shop_id,tag["groupId"],tag["id"],IDENTITY["version"]))


def industry_fields(conn, shop_id):
    row = conn.execute("SELECT groupId,tagId,catalogVersion FROM shop_industry WHERE shop_id=?",
                       (shop_id,)).fetchone()
    return dict(row) if row else {}


def now_ms():
    return int(time.time() * 1000)


def connect(db_path):
    conn = sqlite3.connect(str(db_path), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def canonical_json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest_json(obj):
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS shops (
    id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    owner TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    shop_token TEXT NOT NULL UNIQUE,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shops_tenant_owner ON shops(tenant, owner);

CREATE TABLE IF NOT EXISTS authorization (
    shop_id TEXT PRIMARY KEY REFERENCES shops(id),
    tenant TEXT NOT NULL, status TEXT NOT NULL, expires_ms INTEGER NOT NULL,
    revoked_at INTEGER
);
CREATE TABLE IF NOT EXISTS batches (
    batch TEXT PRIMARY KEY, tenant TEXT NOT NULL, shop_id TEXT NOT NULL REFERENCES shops(id),
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS batch_items (
    lineId TEXT PRIMARY KEY, batch TEXT NOT NULL REFERENCES batches(batch),
    item TEXT NOT NULL, revision INTEGER NOT NULL, confirmation_id TEXT NOT NULL REFERENCES confirmations(id),
    snapshot_hash TEXT NOT NULL, attempt TEXT UNIQUE NOT NULL, UNIQUE(batch,item)
);
CREATE TABLE IF NOT EXISTS attempts (
    attempt TEXT PRIMARY KEY, lineId TEXT NOT NULL REFERENCES batch_items(lineId),
    parent TEXT UNIQUE REFERENCES attempts(attempt), state TEXT NOT NULL DEFAULT 'queued',
    reason TEXT NOT NULL DEFAULT 'NONE', lease_owner TEXT, lease_expires_at INTEGER,
    created_at INTEGER NOT NULL, artifact BLOB
);
CREATE INDEX IF NOT EXISTS pending_jobs ON attempts(state,lease_expires_at);
CREATE TABLE IF NOT EXISTS shop_industry (
    shop_id TEXT PRIMARY KEY REFERENCES shops(id), groupId TEXT NOT NULL,
    tagId TEXT NOT NULL, catalogVersion INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS merchant_profiles (
    shop_id TEXT PRIMARY KEY REFERENCES shops(id), data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approved_scenes (
    shop_id TEXT NOT NULL REFERENCES shops(id), slot TEXT NOT NULL, asset_hash TEXT NOT NULL,
    PRIMARY KEY(shop_id, slot, asset_hash)
);

CREATE TABLE IF NOT EXISTS synthetic_profiles (
    shop_id TEXT REFERENCES shops(id), template TEXT, captions TEXT NOT NULL,
    audio TEXT NOT NULL, preview_hash TEXT NOT NULL, preview_digest TEXT NOT NULL, PRIMARY KEY(shop_id,template)
);
CREATE TABLE IF NOT EXISTS render_previews (
    session_hash TEXT PRIMARY KEY REFERENCES preview_sessions(session_hash),
    snapshot_hash TEXT NOT NULL UNIQUE, digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS staging_leases (
    owner TEXT PRIMARY KEY, attempt TEXT NOT NULL REFERENCES attempts(attempt),
    cleaned_ms INTEGER, error TEXT
);
CREATE TABLE IF NOT EXISTS render_inputs (
    lineId TEXT PRIMARY KEY REFERENCES batch_items(lineId), job TEXT NOT NULL, digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS render_results (
    attempt TEXT PRIMARY KEY REFERENCES attempts(attempt), outputHash TEXT, record TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS submitters (
    batch TEXT PRIMARY KEY REFERENCES batches(batch), actor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviewers (
    shop_id TEXT REFERENCES shops(id), actor TEXT, PRIMARY KEY(shop_id,actor)
);
CREATE TABLE IF NOT EXISTS revoked_assets (
    shop_id TEXT REFERENCES shops(id), asset_hash TEXT, PRIMARY KEY(shop_id,asset_hash)
);
CREATE TABLE IF NOT EXISTS decisions (
    attempt TEXT PRIMARY KEY REFERENCES attempts(attempt), actor TEXT, output_hash TEXT,
    passed INTEGER, reason TEXT, delivery_id TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS access_tokens (
    digest TEXT PRIMARY KEY, kind TEXT, attempt TEXT REFERENCES attempts(attempt),
    actor TEXT, output_hash TEXT, expires INTEGER
);
CREATE TABLE IF NOT EXISTS photos (
    id TEXT PRIMARY KEY,
    shop_id TEXT NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    tenant TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL CHECK(size > 0),
    format TEXT NOT NULL,
    width INTEGER NOT NULL CHECK(width > 0),
    height INTEGER NOT NULL CHECK(height > 0),
    slot TEXT NOT NULL DEFAULT 'general',
    filename TEXT NOT NULL DEFAULT '',
    content_type TEXT NOT NULL,
    storage_path TEXT NOT NULL,
    grant_id TEXT,
    expires_ms INTEGER,
    actor TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'local',
    created_at INTEGER NOT NULL,
    UNIQUE(shop_id, sha256, slot)
);
CREATE INDEX IF NOT EXISTS idx_photos_shop_created ON photos(shop_id, created_at, id);

CREATE TABLE IF NOT EXISTS templates (
    template_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    aspect_ratio TEXT NOT NULL,
    min_photos INTEGER NOT NULL,
    slots_json TEXT NOT NULL,
    material_requirements_json TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (template_id, version)
);
CREATE INDEX IF NOT EXISTS idx_templates_category ON templates(category);

CREATE TABLE IF NOT EXISTS idempotency (
    tenant TEXT NOT NULL,
    shop_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    op TEXT NOT NULL,
    key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_body TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (tenant, shop_id, actor, op, key)
);

CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS revisions (
    tenant TEXT NOT NULL,
    shop_id TEXT NOT NULL,
    item TEXT NOT NULL,
    revision INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    template_id TEXT NOT NULL,
    template_version TEXT NOT NULL,
    original_id TEXT NOT NULL,
    original_version INTEGER NOT NULL,
    source_hash TEXT NOT NULL,
    params_hash TEXT NOT NULL,
    has_video INTEGER NOT NULL DEFAULT 0,
    confirmable INTEGER NOT NULL DEFAULT 0,
    missing_slots_json TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (tenant, shop_id, item, revision)
);
CREATE INDEX IF NOT EXISTS idx_revisions_item ON revisions(tenant, shop_id, item, revision DESC);

CREATE TABLE IF NOT EXISTS preview_sessions (
    session_hash TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    shop_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    item TEXT NOT NULL,
    revision INTEGER NOT NULL,
    snapshot_hash TEXT NOT NULL,
    original_id TEXT NOT NULL,
    original_version INTEGER NOT NULL,
    source_hash TEXT NOT NULL,
    template_version TEXT NOT NULL,
    has_video INTEGER NOT NULL DEFAULT 0,
    played_at INTEGER,
    expires_ms INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    first_original_get_ms INTEGER,
    last_original_get_ms INTEGER,
    original_get_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_item ON preview_sessions(tenant, shop_id, item);

CREATE TABLE IF NOT EXISTS media_tokens (
    token_hash TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('original', 'preview')),
    tenant TEXT NOT NULL,
    shop_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    item TEXT NOT NULL,
    revision INTEGER NOT NULL,
    snapshot_hash TEXT NOT NULL,
    session_hash TEXT NOT NULL,
    template_id TEXT NOT NULL,
    template_version TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    expires_ms INTEGER NOT NULL,
    used_at INTEGER,
    created_at INTEGER NOT NULL,
    FOREIGN KEY(session_hash) REFERENCES preview_sessions(session_hash)
);
CREATE INDEX IF NOT EXISTS idx_media_session ON media_tokens(session_hash);

CREATE TABLE IF NOT EXISTS playback_events (
    event_hash TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    shop_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    item TEXT NOT NULL,
    revision INTEGER NOT NULL,
    original_id TEXT NOT NULL,
    original_version INTEGER NOT NULL,
    source_hash TEXT NOT NULL,
    template_version TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    session_hash TEXT NOT NULL UNIQUE,
    has_video INTEGER NOT NULL DEFAULT 0,
    expires_ms INTEGER NOT NULL,
    used_at INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_item ON playback_events(tenant, shop_id, item, revision);

CREATE TABLE IF NOT EXISTS confirmations (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    tenant TEXT NOT NULL,
    shop_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    item TEXT NOT NULL,
    revision INTEGER NOT NULL,
    template_version TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    event_hash TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    invalidated_at INTEGER,
    invalidated_reason TEXT,
    FOREIGN KEY(event_hash) REFERENCES playback_events(event_hash)
);
CREATE INDEX IF NOT EXISTS idx_confirmations_item ON confirmations(tenant, shop_id, item, created_at DESC);

CREATE TABLE IF NOT EXISTS media_ranges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_hash TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    start_byte INTEGER NOT NULL,
    end_byte INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    FOREIGN KEY(session_hash) REFERENCES preview_sessions(session_hash)
);
CREATE INDEX IF NOT EXISTS idx_media_ranges_session ON media_ranges(session_hash);

CREATE TABLE IF NOT EXISTS template_media_tokens (
    token_hash TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    shop_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    template_id TEXT NOT NULL,
    template_version TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    expires_ms INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS videos (
    tenant TEXT NOT NULL,
    video_id TEXT NOT NULL,
    intake TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    source_evidence_json TEXT NOT NULL,
    grant_id TEXT NOT NULL,
    usage TEXT NOT NULL,
    labels_json TEXT NOT NULL,
    review TEXT NOT NULL,
    history_json TEXT NOT NULL,
    revision INTEGER NOT NULL,
    actor TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (tenant, video_id),
    UNIQUE (tenant, source_hash)
);
CREATE INDEX IF NOT EXISTS idx_videos_tenant_hash ON videos(tenant, source_hash);

CREATE TABLE IF NOT EXISTS video_snapshots (
    tenant TEXT NOT NULL,
    video_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    record_json TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    actor TEXT NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY (tenant, video_id, revision)
);

CREATE TABLE IF NOT EXISTS video_idempotency (
    tenant TEXT NOT NULL,
    video_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    op TEXT NOT NULL,
    key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_body TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (tenant, video_id, actor, op, key)
);

CREATE TABLE IF NOT EXISTS video_grants (
    tenant TEXT NOT NULL,
    grant_id TEXT NOT NULL,
    intake TEXT NOT NULL,
    usage TEXT,
    scopes_json TEXT NOT NULL,
    channels_json TEXT NOT NULL DEFAULT '[]',
    shop_ids_json TEXT NOT NULL DEFAULT '[]',
    rights_json TEXT NOT NULL DEFAULT '{}',
    required_rights_json TEXT NOT NULL DEFAULT '["portrait","trademark","music"]',
    status TEXT NOT NULL DEFAULT 'active',
    revoked_at INTEGER,
    expires_at INTEGER NOT NULL,
    source_ref TEXT,
    source_hash TEXT,
    source_evidence_json TEXT,
    source_metadata_json TEXT,
    object_version INTEGER,
    rights_holder TEXT,
    original_object TEXT,
    acquired_at INTEGER,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (tenant, grant_id)
);

CREATE TABLE IF NOT EXISTS video_objects (
    tenant TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    grant_id TEXT NOT NULL,
    intake TEXT NOT NULL,
    usage TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    storage_relpath TEXT NOT NULL,
    source_evidence_json TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    object_version INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (tenant, source_ref)
);

CREATE TABLE IF NOT EXISTS video_memberships (
    tenant TEXT NOT NULL,
    actor TEXT NOT NULL,
    roles_json TEXT NOT NULL,
    read_scopes_json TEXT NOT NULL DEFAULT '[]',
    shops_json TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL,
    PRIMARY KEY (tenant, actor)
);

CREATE TABLE IF NOT EXISTS video_templates (
    tenant TEXT NOT NULL,
    template_version TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    published INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (tenant, template_version)
);

CREATE TABLE IF NOT EXISTS video_template_links (
    tenant TEXT NOT NULL,
    video_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    template_version TEXT NOT NULL,
    applicable_categories_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'approved',
    created_at INTEGER NOT NULL,
    invalidated_at INTEGER,
    invalidated_reason TEXT,
    PRIMARY KEY (tenant, video_id, revision, template_version)
);

CREATE TABLE IF NOT EXISTS video_meta (
    tenant TEXT NOT NULL,
    video_id TEXT NOT NULL,
    media_json TEXT NOT NULL DEFAULT '{}',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    auto_label_json TEXT NOT NULL DEFAULT '{}',
    request_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL,
    PRIMARY KEY (tenant, video_id)
);
"""


TEMPLATES = [
    {
        "render_enabled": True,
        "template_id": "hotpot-classic",
        "version": 1,
        "name": "沸腾锅底招牌",
        "category": "hotpot",
        "description": "展示沸腾锅底、招牌菜品与门店门头，适合火锅店基础种草短视频模板。",
        "duration_ms": 15000,
        "aspect_ratio": "9:16",
        "min_photos": 3,
        "slots": [
            {"slot": "pot", "label": "锅底", "required": True, "startMs": 0, "endMs": 5000,
             "description": "沸腾锅底或锅底特写"},
            {"slot": "dish", "label": "招牌菜品", "required": True, "startMs": 5000, "endMs": 10000,
             "description": "菜品摆盘或下锅特写"},
            {"slot": "storefront", "label": "店面门头", "required": True, "startMs": 10000, "endMs": 15000,
             "description": "门店招牌、门头或店内环境"},
        ],
        "material_requirements": {
            "min_photos": 3,
            "preferred_aspect": "9:16",
            "accepted_formats": ["jpeg", "png", "webp"],
            "required_slots": ["pot", "dish", "storefront"],
            "optional_slots": [],
            "requires_person_consent": False,
            "notes": "原片仅使用本地已上传的真实照片，无视频要求。",
        },
    },
    {
        "render_enabled": True,
        "template_id": "hotpot-signature",
        "version": 1,
        "name": "烟火气探店",
        "category": "hotpot",
        "description": "从门头、店内环境、锅底到菜品的完整探店叙事，素材要求更完整。",
        "duration_ms": 20000,
        "aspect_ratio": "9:16",
        "min_photos": 4,
        "slots": [
            {"slot": "storefront", "label": "店面门头", "required": True, "startMs": 0, "endMs": 5000,
             "description": "门店招牌或门头"},
            {"slot": "interior", "label": "店内环境", "required": True, "startMs": 5000, "endMs": 10000,
             "description": "店内环境或就餐氛围"},
            {"slot": "pot", "label": "锅底", "required": True, "startMs": 10000, "endMs": 15000,
             "description": "沸腾锅底特写"},
            {"slot": "dish", "label": "招牌菜品", "required": True, "startMs": 15000, "endMs": 20000,
             "description": "招牌菜品或下锅画面"},
            {"slot": "person", "label": "人物出镜", "required": False, "startMs": 15000, "endMs": 18000,
             "description": "已取得肖像同意的食客或店员"},
        ],
        "material_requirements": {
            "min_photos": 4,
            "preferred_aspect": "9:16",
            "accepted_formats": ["jpeg", "png", "webp"],
            "required_slots": ["storefront", "interior", "pot", "dish"],
            "optional_slots": ["person"],
            "requires_person_consent": True,
            "notes": "人物出镜槽位为可选，但使用前须确认已取得肖像同意。",
        },
    },
    {
        "template_id": "hotpot-promo",
        "version": 1,
        "name": "超值套餐种草",
        "category": "hotpot",
        "description": "横屏套餐促销模板，突出锅底、菜品与菜单价格信息。",
        "duration_ms": 12000,
        "aspect_ratio": "16:9",
        "min_photos": 3,
        "slots": [
            {"slot": "pot", "label": "锅底", "required": True, "startMs": 0, "endMs": 4000,
             "description": "锅底特写"},
            {"slot": "dish", "label": "套餐菜品", "required": True, "startMs": 4000, "endMs": 8000,
             "description": "套餐菜品组合"},
            {"slot": "menu", "label": "菜单/价格", "required": True, "startMs": 8000, "endMs": 12000,
             "description": "菜单、价目牌或套餐说明"},
            {"slot": "signature", "label": "招牌标识", "required": False, "startMs": 8000, "endMs": 10000,
             "description": "品牌标识或招牌"},
        ],
        "material_requirements": {
            "min_photos": 3,
            "preferred_aspect": "16:9",
            "accepted_formats": ["jpeg", "png", "webp"],
            "required_slots": ["pot", "dish", "menu"],
            "optional_slots": ["signature"],
            "requires_person_consent": False,
            "notes": "横屏模板；价格信息须真实，不得虚构优惠。",
        },
    },
    {
        "template_id": "hotpot-person",
        "version": 1,
        "name": "食客出镜推荐",
        "category": "hotpot",
        "description": "真人出镜试吃推荐，突出人物、锅底与菜品。",
        "duration_ms": 18000,
        "aspect_ratio": "9:16",
        "min_photos": 3,
        "slots": [
            {"slot": "person", "label": "人物出镜", "required": True, "startMs": 0, "endMs": 6000,
             "description": "已同意出镜的食客或店员"},
            {"slot": "pot", "label": "锅底", "required": True, "startMs": 6000, "endMs": 12000,
             "description": "沸腾锅底"},
            {"slot": "dish", "label": "菜品", "required": True, "startMs": 12000, "endMs": 18000,
             "description": "招牌菜品"},
        ],
        "material_requirements": {
            "min_photos": 3,
            "preferred_aspect": "9:16",
            "accepted_formats": ["jpeg", "png", "webp"],
            "required_slots": ["person", "pot", "dish"],
            "optional_slots": [],
            "requires_person_consent": True,
            "notes": "人物素材须核验肖像同意与期限。",
        },
    },
]


BATH_CAPTIONS = {"storefront": "门头迎宾", "interior": "宽敞大厅",
                 "amenity": "设施空景", "lounge": "静享休息区"}
for key, title, names in (
    ("bathhouse-tour", "到店漫游", ["storefront", "interior", "lounge"]),
    ("bathhouse-relax", "休闲时光", ["storefront", "interior", "amenity", "lounge"]),
):
    note = "仅限授权合成公共空景，禁止顾客、私密空间和个人信息"
    TEMPLATES.append(dict(render_enabled=True, template_id=key, version=1, name=title, category="bathhouse",
        description=note, duration_ms=len(names)*5000, aspect_ratio="9:16", min_photos=len(names),
        slots=[dict(slot=n, label=BATH_CAPTIONS[n], description=note, required=True,
                    startMs=i*5000, endMs=(i+1)*5000) for i,n in enumerate(names)],
        material_requirements=dict(min_photos=len(names), preferred_aspect="9:16",
            accepted_formats=["jpeg","png","webp"], required_slots=names, optional_slots=[],
            requires_person_consent=False, notes=note)))

for category, industry in INDUSTRIES.items():
    if "feature" not in industry:
        continue
    feature, caption = industry["feature"]
    labels = {"storefront": industry["label"]+"门店", "interior": "店内环境", feature: caption}
    note = "仅限授权合成测试素材，不含人物或个人信息"
    TEMPLATES.append(dict(render_enabled=True, template_id=category+"-tour", version=1, name=industry["label"]+"探店",
        category=category, description="从门头走进店内，看看"+caption, duration_ms=15000,
        aspect_ratio="9:16", min_photos=3,
        slots=[dict(slot=n, label=label, description=label, required=True,
                    startMs=i*5000, endMs=(i+1)*5000) for i,(n,label) in enumerate(labels.items())],
        material_requirements=dict(min_photos=3, preferred_aspect="9:16",
            accepted_formats=["jpeg","png","webp"], required_slots=list(labels), optional_slots=[],
            requires_person_consent=False, notes=note)))

generic_labels = {"storefront":"到店一览","interior":"走进店内","feature":"特色展示"}
TEMPLATES.append(dict(template_id="local-tour", version=1, name="本地探访", category="generic",
    applicable_categories=list(BY_ID), render_enabled=True, description="展示场所和推广对象",
    duration_ms=15000, aspect_ratio="9:16", min_photos=3,
    slots=[dict(slot=n, label=label, description=label, required=True,
                startMs=i*5000, endMs=(i+1)*5000) for i,(n,label) in enumerate(generic_labels.items())],
    material_requirements=dict(min_photos=3, preferred_aspect="9:16",
        accepted_formats=["jpeg","png","webp"], required_slots=list(generic_labels), optional_slots=[],
        requires_person_consent=False, notes="仅使用本店授权素材，参考片不可用于生产")))

CATALOG = {}
for spec in TEMPLATES:
    spec.setdefault("applicable_categories", [spec["category"]])
    if spec["category"] in LEGACY:
        spec["applicable_categories"].append(LEGACY[spec["category"]])
    spec.setdefault("rules", dict(channel="vertical", goal="visit", cost=spec["duration_ms"]//1000,
                                  replacement="crop", missing="preview_only", authorized=True))
    CATALOG[spec["template_id"]+"@"+str(spec["version"])] = spec

RENDER_CONFIG = {v: t for v,t in CATALOG.items()
                 if t.get("render_enabled")
                 and t["duration_ms"] in (15000,20000) and t["aspect_ratio"] == "9:16"
                 and "person" not in t["material_requirements"]["required_slots"]}


def preview_name(template_id, store):
    # Generic fixtures have different approved scenes for each shop.
    if template_id == "local-tour":
        return template_id + "-" + hashlib.sha256(str(store).encode()).hexdigest() + ".mp4"
    return template_id + ".mp4"


def matches_category(spec, category):
    if not active(category):
        return False
    identity = LEGACY.get(category, category)
    return any(LEGACY.get(value, value) == identity for value in spec["applicable_categories"])


def legacy_job(spec, category):
    # Only historical owner jobs may omit the shop category from their digest.
    return category == spec["category"] and INDUSTRIES[category].get("legacy_jobs", False)


def applicable(template, category):
    spec = CATALOG.get(template["template_version"])
    return (spec is not None and spec["category"] == template["category"]
            and matches_category(spec, category))


RENDER_SLOTS = {v: t["material_requirements"]["required_slots"] for v,t in RENDER_CONFIG.items()}


def _upgrade_category(conn):
    # Released schemas use plain TEXT. Preserve custom indexes and triggers on
    # installations with the earlier single-category CHECK.
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='shops'").fetchone()[0]
    updated = re.sub(r"""(?i)CHECK\s*\(\s*category\s*(?:IN\s*\(\s*['"]hotpot['"]\s*\)|=\s*['"]hotpot['"])\s*\)""",
                     "CHECK(length(trim(category)) > 0)", sql)
    if updated == sql:
        return
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        extras = conn.execute("SELECT sql FROM sqlite_master WHERE tbl_name='shops' "
                              "AND type IN ('index','trigger') AND sql IS NOT NULL").fetchall()
        conn.execute("CREATE TABLE shops_new " + updated[updated.index("("):])
        conn.execute("INSERT INTO shops_new SELECT * FROM shops")
        conn.execute("DROP TABLE shops")
        conn.execute("ALTER TABLE shops_new RENAME TO shops")
        for row in extras:
            conn.execute(row[0])
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise sqlite3.IntegrityError("category migration foreign key violation")
        conn.commit()
    finally:
        conn.rollback()
        conn.execute("PRAGMA foreign_keys=ON")


def _migrate_photos_unique(conn):
    """Upgrade legacy photos(UNIQUE(shop_id,sha256)) to include slot.

    Idempotent: only runs when the existing table definition lacks the slot
    column in its unique constraint.
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='photos'"
    ).fetchone()
    if not row or not row[0]:
        return
    normalized = " ".join(row[0].split()).lower()
    if "unique(shop_id, sha256, slot)" in normalized:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DROP INDEX IF EXISTS idx_photos_shop_created")
        conn.execute("ALTER TABLE photos RENAME TO photos_legacy_v1")
        conn.execute(
            "CREATE TABLE photos ("
            " id TEXT PRIMARY KEY,"
            " shop_id TEXT NOT NULL REFERENCES shops(id) ON DELETE CASCADE,"
            " tenant TEXT NOT NULL,"
            " sha256 TEXT NOT NULL,"
            " size INTEGER NOT NULL CHECK(size > 0),"
            " format TEXT NOT NULL,"
            " width INTEGER NOT NULL CHECK(width > 0),"
            " height INTEGER NOT NULL CHECK(height > 0),"
            " slot TEXT NOT NULL DEFAULT 'general',"
            " filename TEXT NOT NULL DEFAULT '',"
            " content_type TEXT NOT NULL,"
            " storage_path TEXT NOT NULL,"
            " grant_id TEXT,"
            " expires_ms INTEGER,"
            " actor TEXT NOT NULL,"
            " source TEXT NOT NULL DEFAULT 'local',"
            " created_at INTEGER NOT NULL,"
            " UNIQUE(shop_id, sha256, slot)"
            ")"
        )
        conn.execute(
            "INSERT INTO photos(id, shop_id, tenant, sha256, size, format, width, height, slot,"
            " filename, content_type, storage_path, grant_id, expires_ms, actor, source, created_at)"
            " SELECT id, shop_id, tenant, sha256, size, format, width, height, slot,"
            " filename, content_type, storage_path, grant_id, expires_ms, actor, source, created_at"
            " FROM photos_legacy_v1"
        )
        conn.execute("DROP TABLE photos_legacy_v1")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_photos_shop_created ON photos(shop_id, created_at, id)"
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _migrate_preview_sessions_columns(conn):
    """Add playback-progress columns for existing v2 preview_sessions tables."""
    rows = conn.execute("PRAGMA table_info(preview_sessions)").fetchall()
    if not rows:
        return
    existing = {row["name"] for row in rows}
    additions = [
        ("first_original_get_ms", "INTEGER"),
        ("last_original_get_ms", "INTEGER"),
        ("original_get_count", "INTEGER NOT NULL DEFAULT 0"),
    ]
    missing = [(name, decl) for name, decl in additions if name not in existing]
    if not missing:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for name, decl in missing:
            conn.execute("ALTER TABLE preview_sessions ADD COLUMN %s %s" % (name, decl))
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_db(db_path):
    """Create tables and seed templates idempotently."""
    conn = connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.executescript(SCHEMA_SQL)
        _upgrade_category(conn)
        _migrate_photos_unique(conn)
        _migrate_preview_sessions_columns(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            ts = now_ms()
            for shop in conn.execute("SELECT id,category FROM shops WHERE id NOT IN (SELECT shop_id FROM shop_industry)"):
                save_industry(conn,shop["id"],shop["category"])
            for t in TEMPLATES:
                conn.execute(
                    "INSERT OR IGNORE INTO templates(template_id, version, name, category, description,"
                    " duration_ms, aspect_ratio, min_photos, slots_json, material_requirements_json, created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        t["template_id"], t["version"], t["name"], t["category"], t["description"],
                        t["duration_ms"], t["aspect_ratio"], t["min_photos"],
                        canonical_json(t["slots"]), canonical_json(t["material_requirements"]), ts,
                    ),
                )
            conn.execute(
                "INSERT INTO schema_meta(key, value) VALUES('schema_version', ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(SCHEMA_VERSION),),
            )
            current = conn.execute("PRAGMA user_version").fetchone()[0]
            if current < SCHEMA_VERSION:
                conn.execute("PRAGMA user_version = %d" % SCHEMA_VERSION)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Shops
# ---------------------------------------------------------------------------

def profile(conn, shop_id):
    row = conn.execute("SELECT data FROM merchant_profiles WHERE shop_id=?", (shop_id,)).fetchone()
    return json.loads(row[0]) if row else {}


def describe_template(template):
    spec = CATALOG.get(template["template_version"])
    if not spec:
        return template
    return dict(template, applicableCategories=spec["applicable_categories"],
                replacement=spec["rules"]["replacement"], missingPolicy=spec["rules"]["missing"])


def candidates(conn, shop, photos, templates):
    settings = profile(conn, shop["id"])
    revoked = {r[0] for r in conn.execute("SELECT asset_hash FROM revoked_assets WHERE shop_id=?", (shop["id"],))}
    photos = [p for p in photos if p["sha256"] not in revoked and p["source"] != "reference"
              and (p["expires_ms"] is None or p["expires_ms"] > now_ms())]
    if INDUSTRIES.get(shop["category"], {}).get("approved_scenes"):
        approved = {(r[0],r[1]) for r in conn.execute(
            "SELECT slot,asset_hash FROM approved_scenes WHERE shop_id=?", (shop["id"],))}
        photos = [p for p in photos if (p["slot"],p["sha256"]) in approved]
    selected = []
    for t in templates:
        rules = CATALOG[t["template_version"]]["rules"]
        if not rules["authorized"] or settings.get("channel", "vertical") != rules["channel"]:
            continue
        if not any(p["format"] in t["material_requirements"]["accepted_formats"] for p in photos) and photos:
            continue
        selected.append(dict(t, priority=(settings.get("goal", "visit") != rules["goal"],
                                          LEGACY.get(t["category"], t["category"]) != LEGACY.get(shop["category"], shop["category"]), rules["cost"])))
    return photos, selected


def get_shop(conn, shop_id):
    return conn.execute("SELECT * FROM shops WHERE id = ?", (shop_id,)).fetchone()


def count_photos(conn, shop_id):
    return conn.execute("SELECT COUNT(*) FROM photos WHERE shop_id = ?", (shop_id,)).fetchone()[0]


def serialize_shop(row, photo_count=0, include_token=False):
    data = dict(row)
    out = {
        "id": data["id"],
        "name": data["name"],
        "category": data["category"],
        "tenant": data["tenant"],
        "owner": data["owner"],
        "created_at": data["created_at"],
        "photo_count": photo_count,
        "has_video": False,
        "video_status": "not_available",
    }
    if include_token:
        out["shop_token"] = data["shop_token"]
        out["token_header"] = "X-Shop-Token"
        out["auth_note"] = (
            "使用 X-Shop-Token: <shop_token> 或 Authorization: Bearer <shop_token> 访问本店；"
            "也可用创建者 X-Dev-User 且 X-Dev-Tenant 与店铺租户一致。"
        )
    return out


# ---------------------------------------------------------------------------
# Photos
# ---------------------------------------------------------------------------

def get_photo_by_sha(conn, shop_id, sha256):
    return conn.execute(
        "SELECT * FROM photos WHERE shop_id = ? AND sha256 = ?"
        " ORDER BY created_at ASC, id ASC LIMIT 1",
        (shop_id, sha256),
    ).fetchone()


def get_photo_by_sha_slot(conn, shop_id, sha256, slot):
    return conn.execute(
        "SELECT * FROM photos WHERE shop_id = ? AND sha256 = ? AND slot = ?",
        (shop_id, sha256, slot),
    ).fetchone()


def list_photos(conn, shop_id):
    return conn.execute(
        "SELECT * FROM photos WHERE shop_id = ? ORDER BY created_at ASC, id ASC", (shop_id,)
    ).fetchall()


def serialize_photo(row):
    data = dict(row)
    shop_id = data["shop_id"]
    sha = data["sha256"]
    return {
        "id": data["id"],
        "shop_id": shop_id,
        "sha256": sha,
        "size": data["size"],
        "format": data["format"],
        "width": data["width"],
        "height": data["height"],
        "slot": data["slot"],
        "filename": data["filename"],
        "content_type": data["content_type"],
        "url": "/api/shops/%s/photos/%s/content" % (shop_id, sha),
        "metadata_url": "/api/shops/%s/photos/%s" % (shop_id, sha),
        "source": data["source"],
        "grant_id": data["grant_id"],
        "expires_ms": data["expires_ms"],
        "created_at": data["created_at"],
        "has_video": False,
        "video_status": "not_available",
    }


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------

def parse_template_row(row):
    data = dict(row)
    return {
        "template_id": data["template_id"],
        "version": data["version"],
        "template_version": "%s@%d" % (data["template_id"], data["version"]),
        "name": data["name"],
        "category": data["category"],
        "description": data["description"],
        "duration_ms": data["duration_ms"],
        "aspect_ratio": data["aspect_ratio"],
        "min_photos": data["min_photos"],
        "slots": json.loads(data["slots_json"]),
        "material_requirements": json.loads(data["material_requirements_json"]),
        "created_at": data["created_at"],
    }


def list_templates(conn, category=None):
    rows = conn.execute("SELECT * FROM templates ORDER BY category, template_id, version DESC")
    templates = [parse_template_row(r) for r in rows]
    if category is None:
        return templates
    return [t for t in templates if applicable(t, category)]


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------

def idem_get(conn, tenant, shop_id, actor, op, key):
    row = conn.execute(
        "SELECT request_hash, status_code, response_body FROM idempotency"
        " WHERE tenant=? AND shop_id=? AND actor=? AND op=? AND key=?",
        (tenant, shop_id, actor, op, key),
    ).fetchone()
    return dict(row) if row else None


def idem_put(conn, tenant, shop_id, actor, op, key, request_hash, status_code, response_body):
    conn.execute(
        "INSERT INTO idempotency(tenant, shop_id, actor, op, key, request_hash, status_code, response_body, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (tenant, shop_id, actor, op, key, request_hash, status_code, response_body, now_ms()),
    )


# ---------------------------------------------------------------------------
# Token hashing and workflow records (preview / playback / confirm)
# ---------------------------------------------------------------------------

def hash_token(token):
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def get_template(conn, template_id, version):
    return conn.execute(
        "SELECT * FROM templates WHERE template_id = ? AND version = ?",
        (template_id, int(version)),
    ).fetchone()


def get_latest_revision(conn, tenant, shop_id, item):
    return conn.execute(
        "SELECT * FROM revisions WHERE tenant = ? AND shop_id = ? AND item = ?"
        " ORDER BY revision DESC LIMIT 1",
        (tenant, shop_id, item),
    ).fetchone()


def get_revision(conn, tenant, shop_id, item, revision):
    return conn.execute(
        "SELECT * FROM revisions WHERE tenant = ? AND shop_id = ? AND item = ? AND revision = ?",
        (tenant, shop_id, item, int(revision)),
    ).fetchone()


def get_session(conn, session_hash):
    return conn.execute(
        "SELECT * FROM preview_sessions WHERE session_hash = ?", (session_hash,)
    ).fetchone()


def get_media_token(conn, token_hash):
    return conn.execute(
        "SELECT * FROM media_tokens WHERE token_hash = ?", (token_hash,)
    ).fetchone()


def get_template_media_token(conn, token_hash):
    return conn.execute(
        "SELECT * FROM template_media_tokens WHERE token_hash = ?", (token_hash,)
    ).fetchone()


def list_media_ranges(conn, session_hash):
    return conn.execute(
        "SELECT start_byte, end_byte, created_at FROM media_ranges"
        " WHERE session_hash = ? ORDER BY start_byte ASC, end_byte ASC",
        (session_hash,),
    ).fetchall()


def get_event(conn, event_hash):
    return conn.execute(
        "SELECT * FROM playback_events WHERE event_hash = ?", (event_hash,)
    ).fetchone()


def get_event_by_session(conn, session_hash):
    return conn.execute(
        "SELECT * FROM playback_events WHERE session_hash = ?", (session_hash,)
    ).fetchone()


def get_confirmation_by_token_hash(conn, token_hash):
    return conn.execute(
        "SELECT * FROM confirmations WHERE token_hash = ?", (token_hash,)
    ).fetchone()


def list_confirmations(conn, tenant, shop_id):
    return conn.execute(
        "SELECT * FROM confirmations WHERE tenant = ? AND shop_id = ?"
        " ORDER BY created_at DESC, id DESC",
        (tenant, shop_id),
    ).fetchall()


def get_latest_confirmation(conn, tenant, shop_id, item):
    return conn.execute(
        "SELECT * FROM confirmations WHERE tenant = ? AND shop_id = ? AND item = ?"
        " ORDER BY revision DESC, created_at DESC, id DESC LIMIT 1",
        (tenant, shop_id, item),
    ).fetchone()
