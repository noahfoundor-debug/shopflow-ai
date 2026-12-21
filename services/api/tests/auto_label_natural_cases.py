"""Self-authored natural-description evaluation set for BE07 auto-labeling.

Independently written for this service (NOT QA samples and NOT copied from any
acceptance fixture).  Positive descriptions avoid all active catalog tag
names/aliases/legacy keys and group names, so they exercise natural clues
rather than keyword echo.  Negative cases cover single generic words,
group-level-only metadata, conflicts, no evidence, uncollected domains,
filename/identifier lures and vague colloquial/nickname phrasing.
"""
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
API_DIR = TESTS_DIR.parent
REPO_ROOT = API_DIR.parents[1]
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))
import db  # noqa: E402

# kind: positive / negative
# positives: expectedGroupName and expectedTags (any one acceptable exact tag)
CASES = [
    # ---- five acceptance industries ----
    {
        "id": "pos_hotpot",
        "kind": "positive",
        "expectedGroup": "火锅烤肉",
        "expectedTags": ["火锅"],
        "metadata": {
            "title": "红油锅底咕嘟冒泡，排了半小时才坐下",
            "description": "夹起毛肚和鸭肠七上八下，蘸料台自己调麻酱和香油，油碟很香",
            "subtitles": "漏勺捞起黄喉，九宫格越煮越辣",
        },
    },
    {
        "id": "pos_bathhouse",
        "kind": "positive",
        "expectedGroup": "洗浴汤泉",
        "expectedTags": ["洗浴中心"],
        "metadata": {
            "title": "周末来泡澡放松一下",
            "description": "搓背师傅手法很到位，淋浴间水压大，换好浴袍去蒸房出汗",
            "subtitles": "休息大厅有免费茶水，储物柜和浴巾都很干净",
        },
    },
    {
        "id": "pos_milktea",
        "kind": "positive",
        "expectedGroup": "茶饮咖啡",
        "expectedTags": ["奶茶店"],
        "metadata": {
            "title": "点了一杯少糖少冰的珍珠奶盖",
            "description": "加了椰果和布丁，插上粗吸管，杯底还剩好多料",
            "subtitles": "现摇果茶出杯很快，杯套上印着可爱图案",
        },
    },
    {
        "id": "pos_cinema",
        "kind": "positive",
        "expectedGroup": "电影放映",
        "expectedTags": ["电影院"],
        "metadata": {
            "title": "买了爆米花和可乐进场",
            "description": "巨幕厅里灯光暗下来，放映前的预告片很长，座位很舒服",
            "subtitles": "散场从另一边出口走，选座时靠中间视野更好",
        },
    },
    {
        "id": "pos_museum",
        "kind": "positive",
        "expectedGroup": "博物展览",
        "expectedTags": ["博物馆"],
        "metadata": {
            "title": "周末带孩子去看青铜器文物",
            "description": "讲解员讲得很生动，展厅里灯光很暗，镇馆之宝前面围了好多人",
            "subtitles": "还能预约参观和语音导览，出口小店卖明信片",
        },
    },
    # ---- extra industries outside the five acceptance cases ----
    {
        "id": "pos_bbq",
        "kind": "positive",
        "expectedGroup": "火锅烤肉",
        "expectedTags": ["烧烤"],
        "metadata": {
            "title": "炭火炉子端上来，羊肉串滋滋冒油",
            "description": "撒上孜然和辣椒面，还点了烤茄子和烤韭菜，铁签子很香",
            "subtitles": "自己刷油翻面，炭香味扑鼻",
        },
    },
    {
        "id": "pos_chinese",
        "kind": "positive",
        "expectedGroup": "餐饮正餐",
        "expectedTags": ["中餐"],
        "metadata": {
            "title": "点了几个热炒，一盆白米饭",
            "description": "红烧肉和番茄蛋汤端上来一大桌，份量很足",
            "subtitles": "服务员上菜很快，圆桌还收了餐位费，大厨手艺像家里味道",
        },
    },
    {
        "id": "pos_coffee",
        "kind": "positive",
        "expectedGroup": "茶饮咖啡",
        "expectedTags": ["咖啡店"],
        "metadata": {
            "title": "早上来一杯拿铁，拉花很漂亮",
            "description": "现磨豆香很浓，手冲和美式也有，卡布奇诺上面撒了肉桂",
            "subtitles": "奶泡细腻，冷萃装在玻璃瓶里",
        },
    },
    {
        "id": "pos_hotel",
        "kind": "positive",
        "expectedGroup": "住宿",
        "expectedTags": ["酒店"],
        "metadata": {
            "title": "前台办了入住，拿到房卡",
            "description": "标间里两张单人床，窗外能看到江景，自助早饭种类多",
            "subtitles": "退房很快，押金原路退回，客房打扫得干净",
        },
    },
    {
        "id": "pos_scenic",
        "kind": "positive",
        "expectedGroup": "景区游玩",
        "expectedTags": ["景区"],
        "metadata": {
            "title": "提前在网上买了门票，刷身份证入园",
            "description": "检票后坐摆渡车到山顶，园区很大，排队等项目开放",
            "subtitles": "过山车和旋转木马都玩了，缆车上看风景很壮观",
        },
    },
    {
        "id": "pos_ktv",
        "kind": "positive",
        "expectedGroup": "休闲娱乐",
        "expectedTags": ["KTV"],
        "metadata": {
            "title": "几个朋友开了包厢唱歌",
            "description": "点歌台屏幕很大，话筒音质不错，果盘和瓜子也送了",
            "subtitles": "麦霸唱到半夜，灯光跟着节奏闪",
        },
    },
    {
        "id": "pos_gym",
        "kind": "positive",
        "expectedGroup": "运动健身",
        "expectedTags": ["健身房"],
        "metadata": {
            "title": "办了张年卡来撸铁",
            "description": "器械区人不少，跑步机要靠抢，教练还带我做体测",
            "subtitles": "卧推和深蹲练完出汗很爽，有氧区拉伸一下",
        },
    },
    {
        "id": "pos_nail",
        "kind": "positive",
        "expectedGroup": "丽人美业",
        "expectedTags": ["美甲"],
        "metadata": {
            "title": "做了个裸色延长甲，贴了几颗小钻",
            "description": "卸甲的时候有点疼，店员还给我涂了护手霜",
            "subtitles": "这款式很显白，指甲边修得很整齐，甲片也很自然",
        },
    },
    {
        "id": "pos_hair",
        "kind": "positive",
        "expectedGroup": "美发造型",
        "expectedTags": ["理发店"],
        "metadata": {
            "title": "去剪了个短发，洗头的时候水温很舒服",
            "description": "师傅问我要不要染个颜色，刘海修薄一点，吹风后造型很满意",
            "subtitles": "还做了个养护，发根蓬松，分缝也自然",
        },
    },
    {
        "id": "pos_pet",
        "kind": "positive",
        "expectedGroup": "宠物服务",
        "expectedTags": ["宠物店"],
        "metadata": {
            "title": "带毛孩子来洗澡，店员帮它剪了毛",
            "description": "顺便买了猫粮和逗猫棒，这里还能寄养，撸猫区很干净",
            "subtitles": "铲屎官表示很省心，猫砂也一起带回家了",
        },
    },
    {
        "id": "pos_billiards",
        "kind": "positive",
        "expectedGroup": "游戏体验",
        "expectedTags": ["台球"],
        "metadata": {
            "title": "开了张球桌，球杆手感不错",
            "description": "开球没进球，母球走位太难，朋友还打了个黑八",
            "subtitles": "加塞和杆法很讲究，球袋口有点紧",
        },
    },
    {
        "id": "pos_bar",
        "kind": "positive",
        "expectedGroup": "夜间消费",
        "expectedTags": ["酒吧"],
        "metadata": {
            "title": "吧台点了杯鸡尾酒，驻唱乐队正好在唱歌",
            "description": "现打啤酒也不错，灯光暗暗的，微醺着聊到很晚",
            "subtitles": "调酒师摇酒动作很帅，卡座低消不贵",
        },
    },
    {
        "id": "pos_photo",
        "kind": "positive",
        "expectedGroup": "摄影写真",
        "expectedTags": ["摄影"],
        "metadata": {
            "title": "约了一次棚拍，换了三套衣服",
            "description": "影棚里打光很专业，摆姿势有点紧张，底片全给",
            "subtitles": "精修十张，相册做成硬壳的，布景也好看",
        },
    },
    {
        "id": "pos_spring",
        "kind": "positive",
        "expectedGroup": "洗浴汤泉",
        "expectedTags": ["汤泉"],
        "metadata": {
            "title": "先在暖汤池里泡半小时，水汽很足",
            "description": "还有花瓣池和牛奶池，泡完觉得浑身轻松",
            "subtitles": "汤屋里很安静，泡热了去休息区喝杯热茶",
        },
    },
    {
        "id": "pos_carcare",
        "kind": "positive",
        "expectedGroup": "汽车养护",
        "expectedTags": ["汽车养护"],
        "metadata": {
            "title": "车漆有点划痕，来做个抛光打蜡",
            "description": "顺便换了机油和机滤，师傅还检查了胎压",
            "subtitles": "雨刮和防冻液也看了，底盘没有异响",
        },
    },
    {
        "id": "pos_camp",
        "kind": "positive",
        "expectedGroup": "户外休闲",
        "expectedTags": ["露营"],
        "metadata": {
            "title": "草地上搭起帐篷和天幕",
            "description": "晚上点起篝火，睡袋很暖和，卡式炉煮了热汤",
            "subtitles": "抬头能看到星空，户外椅坐着很舒服",
        },
    },
    # ---- negative cases ----
    {
        "id": "neg_generic_support",
        "kind": "negative",
        "expectedGate": "unknown",
        "metadata": {
            "title": "环境安静宽敞，服务很热情",
            "description": "价格实惠，性价比高，适合周末打卡",
            "subtitles": "整体不错，值得再来",
        },
    },
    {
        "id": "neg_group_metadata_only",
        "kind": "negative",
        "expectedGate": "unknown_or_group_hint_only",
        "metadata": {
            "title": "价目表、锅位、加菜费都写得很清楚",
            "description": "入口、游线、闭园和二消说明也有",
            "subtitles": "身高限制和退改规则要提前看",
        },
    },
    {
        "id": "neg_single_clue",
        "kind": "negative",
        "expectedGate": "unknown_or_low_confidence",
        "metadata": {
            "title": "今天就点了个锅底",
            "description": "其他什么都没要",
            "subtitles": "坐了一会儿就走了",
        },
    },
    {
        "id": "neg_single_legacy_key",
        "kind": "negative",
        "expectedGate": "low_confidence",
        "metadata": {
            "title": "hotpot",
            "description": "随便看看",
            "subtitles": "",
        },
    },
    {
        "id": "neg_conflict",
        "kind": "negative",
        "expectedGate": "mixed_or_conflict",
        "metadata": {
            "title": "先吃红油毛肚和蘸料涮锅",
            "description": "晚上又去银幕前捧着爆米花看放映",
            "subtitles": "预告片很长",
        },
    },
    {
        "id": "neg_no_evidence",
        "kind": "negative",
        "expectedGate": "unknown",
        "metadata": {},
    },
    {
        "id": "neg_uncollected",
        "kind": "negative",
        "expectedGate": "unknown",
        "metadata": {
            "title": "实验室里调试光刻机和真空腔体",
            "description": "穿着无尘服记录参数，等待晶圆测试结果",
            "subtitles": "设备报警后重新校准",
        },
    },
    {
        "id": "neg_identifier_lure",
        "kind": "negative",
        "expectedGate": "unknown",
        "metadata": {
            "title": "IMG_20240101_001.mp4",
            "description": "clip-hotpot-2024_store_001",
            "subtitles": "video_0001",
        },
    },
    {
        "id": "neg_colloquial_vague",
        "kind": "negative",
        "expectedGate": "unknown_or_low_confidence",
        "metadata": {
            "title": "老铁推荐来的宝藏小店",
            "description": "随手拍了两张，氛围感拉满",
            "subtitles": "整两口小酒，随便坐坐",
        },
    },
    {
        "id": "neg_unknown_store",
        "kind": "negative",
        "expectedGate": "unknown",
        "metadata": {
            "title": "给车子换了空调滤芯",
            "description": "顺便检查了电路和冷媒",
            "subtitles": "工时费另算",
        },
    },
]


def active_catalog_terms():
    """All active tag names/aliases/legacy keys and active group names."""
    terms = set()
    for name, entry in (db.IDENTITY.get("tags") or {}).items():
        if entry.get("active"):
            terms.add(name)
            for alias in entry.get("aliases") or []:
                if alias:
                    terms.add(alias)
    for legacy, tag_id in (db.IDENTITY.get("legacy") or {}).items():
        if tag_id in {e["id"] for e in (db.IDENTITY.get("tags") or {}).values() if e.get("active")}:
            terms.add(legacy)
    for name, entry in (db.IDENTITY.get("groups") or {}).items():
        if entry.get("active"):
            terms.add(name)
    return sorted(terms)


def positive_leaks(case):
    """Return active catalog terms found in a positive description."""
    raw = " ".join(str(case["metadata"].get(f, "")) for f in ("title", "description", "subtitles"))
    lowered = raw.casefold()
    leaks = []
    import re
    for term in active_catalog_terms():
        term_cf = term.casefold()
        if re.search(r"[a-z0-9]", term_cf):
            if re.search(r"(?<![a-z0-9])" + re.escape(term_cf) + r"(?![a-z0-9])", lowered):
                leaks.append(term)
        elif term_cf in lowered:
            leaks.append(term)
    return sorted(set(leaks))


if __name__ == "__main__":
    for case in CASES:
        if case["kind"] == "positive":
            leaks = positive_leaks(case)
            if leaks:
                print(case["id"], "LEAKS", leaks)
        print(case["id"], case["kind"])
