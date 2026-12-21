"""Self-authored frozen natural-scene evaluation set for BE07 (v3 recall).

Every case was written independently from general daily-life scenes, objects,
actions and environments; no QA sample, holdout question, acceptance answer,
filename or shop name was read or copied.  Positive descriptions avoid all
active catalog tag names, aliases, legacy keys and group names so only
natural clues can drive retrieval.  Negatives cover generic praise/vague
chatter, cross-group polysemous clues, a single clue and identifier lures.
"""
CASES = [
    {
        "id": "scene_sichuan",
        "kind": "positive",
        "expectedTag": "川菜",
        "expectedGroup": "餐饮正餐",
        "metadata": {
            "title": "水煮鱼片端上桌",
            "description": "热油泼在干辣椒上，鱼片滑嫩，配着豆瓣酱炒的回锅肉和麻婆豆腐",
            "subtitles": "麻辣鲜香，越吃越下饭",
        },
    },
    {
        "id": "scene_sushi",
        "kind": "positive",
        "expectedTag": "寿司",
        "expectedGroup": "异国风味",
        "metadata": {
            "title": "厚切三文鱼刺身",
            "description": "铺在碎冰上，旁边是芥末酱油和味增汤，还有师傅现握的饭团",
            "subtitles": "海苔卷着甜虾，一口满足",
        },
    },
    {
        "id": "scene_cake",
        "kind": "positive",
        "expectedTag": "蛋糕",
        "expectedGroup": "甜品烘焙",
        "metadata": {
            "title": "刚出炉的奶油胚，纸杯里鼓起小圆顶",
            "description": "抹上果酱，用裱花袋挤出一圈花边，再抹一层奶油抹面",
            "subtitles": "草莓夹心，生日帽放在旁边",
        },
    },
    {
        "id": "scene_store",
        "kind": "positive",
        "expectedTag": "便利店",
        "expectedGroup": "商超生鲜",
        "metadata": {
            "title": "深夜还亮着灯的小店",
            "description": "货架上摆着饭团和关东煮，收银台旁有饮料柜和热食柜",
            "subtitles": "冰柜里三明治，24小时应急小店",
        },
    },
    {
        "id": "scene_homestay",
        "kind": "positive",
        "expectedTag": "民宿",
        "expectedGroup": "住宿",
        "metadata": {
            "title": "山里独栋小院",
            "description": "木平台边，房东留下钥匙盒，自助入住，推开窗能看见山景",
            "subtitles": "露台看云，房间收拾得很干净",
        },
    },
    {
        "id": "scene_zoo",
        "kind": "positive",
        "expectedTag": "动物园",
        "expectedGroup": "景区游玩",
        "metadata": {
            "title": "围栏里的长颈鹿",
            "description": "大象甩着鼻子，孩子拿着胡萝卜喂羊驼，饲养员在旁边看着",
            "subtitles": "孔雀开屏，猴子爬上铁笼",
        },
    },
    {
        "id": "scene_tour",
        "kind": "positive",
        "expectedTag": "跟团游",
        "expectedGroup": "旅行服务",
        "metadata": {
            "title": "清早集合上车",
            "description": "领队举着小旗子清点人数，发下行程表，大巴准时出发",
            "subtitles": "团费包含两处停留点，下午自由活动",
        },
    },
    {
        "id": "scene_science",
        "kind": "positive",
        "expectedTag": "科技馆",
        "expectedGroup": "博物展览",
        "metadata": {
            "title": "按一下按钮启动",
            "description": "小球轨道上滚下去，机械臂演示抬手打招呼，孩子仰头看星空投影",
            "subtitles": "镜子迷宫和科普实验，动手实验区围满人",
        },
    },
    {
        "id": "scene_concert",
        "kind": "positive",
        "expectedTag": "演唱会",
        "expectedGroup": "演艺票务",
        "metadata": {
            "title": "全场亮起荧光棒",
            "description": "舞台升降台升起，粉丝跟着大合唱，安检入场排起长队",
            "subtitles": "安可声不断，歌迷举着应援灯牌",
        },
    },
    {
        "id": "scene_ear",
        "kind": "positive",
        "expectedTag": "采耳",
        "expectedGroup": "足疗休养",
        "metadata": {
            "title": "细长工具在耳道里轻转",
            "description": "酥麻得让人放松，耳勺和鹅毛棒轮换，音叉摆在旁边",
            "subtitles": "洗耳后整个人清爽，师傅动作很稳",
        },
    },
    {
        "id": "scene_script",
        "kind": "positive",
        "expectedTag": "剧本杀",
        "expectedGroup": "休闲娱乐",
        "metadata": {
            "title": "围桌坐下翻开角色卡",
            "description": "每人读剧本，主持人递来线索卡，大家开始搜证找凶手",
            "subtitles": "房间里很安静，最后复盘推理",
        },
    },
    {
        "id": "scene_arcade",
        "kind": "positive",
        "expectedTag": "电玩城",
        "expectedGroup": "游戏体验",
        "metadata": {
            "title": "投币后屏幕亮起",
            "description": "握着摇杆，街机赛车机开始轰鸣，旁边跳舞毯踩着节拍",
            "subtitles": "游戏币兑奖，奖品柜台摆满抓玩偶",
        },
    },
    {
        "id": "scene_craftbeer",
        "kind": "positive",
        "expectedTag": "精酿",
        "expectedGroup": "夜间消费",
        "metadata": {
            "title": "吧台一排酒头",
            "description": "杯里琥珀色液体带泡沫，入口有啤酒花和麦芽苦香",
            "subtitles": "IPA品鉴，木桶旁闻着麦香",
        },
    },
    {
        "id": "scene_pottery",
        "kind": "positive",
        "expectedTag": "陶艺",
        "expectedGroup": "手作体验",
        "metadata": {
            "title": "双手扶着转盘上的泥巴",
            "description": "慢慢拉坯，成型后上釉，等一周再来取烧制好的杯子",
            "subtitles": "陶泥沾满手指，素坯晾在架子上",
        },
    },
    {
        "id": "scene_fishing",
        "kind": "positive",
        "expectedTag": "垂钓",
        "expectedGroup": "户外休闲",
        "metadata": {
            "title": "找好钓位抛竿",
            "description": "浮漂一动赶紧提竿，抄网捞起一条大鱼，鱼饵挂满鱼钩",
            "subtitles": "鱼塘边支起钓箱，中鱼后慢慢遛鱼",
        },
    },
    {
        "id": "scene_swim",
        "kind": "positive",
        "expectedTag": "游泳馆",
        "expectedGroup": "水上冰雪户外运动",
        "metadata": {
            "title": "泳道里来回换气",
            "description": "划水时水花四溅，泳镜泳帽戴好，出发台边准备跳下",
            "subtitles": "自由泳和蛙泳轮流练，泳池边放着小包",
        },
    },
    {
        "id": "scene_laundry",
        "kind": "positive",
        "expectedTag": "洗衣",
        "expectedGroup": "便民服务",
        "metadata": {
            "title": "把外套送进滚筒",
            "description": "取衣单夹在袋子口，烘干熨烫好，明早来取件",
            "subtitles": "衣服上的污渍处理干净，衬衫折叠整齐",
        },
    },
    {
        "id": "scene_dental",
        "kind": "positive",
        "expectedTag": "口腔",
        "expectedGroup": "健康服务",
        "metadata": {
            "title": "躺在牙椅上张开嘴",
            "description": "医生拿着口镜查看蛀牙，洗牙机喷水，旁边屏幕显示拍片结果",
            "subtitles": "补牙前先看牙结石，牙医建议正畸",
        },
    },
    {
        "id": "scene_generic_support",
        "kind": "negative",
        "expectedGate": "unknown",
        "metadata": {
            "title": "环境干净整洁，空间宽敞明亮",
            "description": "服务热情周到，价格实惠，排队的人很多",
            "subtitles": "适合周末和朋友来打卡",
        },
    },
    {
        "id": "scene_generic_vague",
        "kind": "negative",
        "expectedGate": "unknown",
        "metadata": {
            "title": "周末出来随便逛逛",
            "description": "找个小店坐一坐，看看热闹",
            "subtitles": "感受一下氛围",
        },
    },
    {
        "id": "scene_polysemy_ticket",
        "kind": "negative",
        "expectedGate": "cross_group_ambiguity",
        "expectedTags": ["电影院", "景区"],
        "metadata": {
            "title": "进门要检票",
            "description": "队伍排得很长",
            "subtitles": "前面人很多",
        },
    },
    {
        "id": "scene_polysemy_bath",
        "kind": "negative",
        "expectedGate": "cross_group_ambiguity",
        "expectedTags": ["洗浴中心", "宠物店"],
        "metadata": {
            "title": "准备去洗澡",
            "description": "带好随身物品",
            "subtitles": "一会儿就出发",
        },
    },
    {
        "id": "scene_single_clue",
        "kind": "negative",
        "expectedGate": "unknown",
        "metadata": {
            "title": "今天就点了个锅底",
            "description": "其他都没选",
            "subtitles": "随便吃吃",
        },
    },
    {
        "id": "scene_unknown_store",
        "kind": "negative",
        "expectedGate": "unknown",
        "metadata": {
            "title": "空调滤芯要换，冷媒不够",
            "description": "工时费怎么算",
            "subtitles": "老板报个价",
        },
    },
    {
        "id": "scene_identifier_lure",
        "kind": "negative",
        "expectedGate": "unknown",
        "metadata": {
            "title": "clip-hotpot-2024_store_001.mp4",
            "description": "IMG_20240101_001.mp4",
            "subtitles": "video_0001",
        },
    },
]


def active_catalog_terms(identity=None):
    import db
    identity = db.IDENTITY if identity is None else identity
    terms = set()
    for name, entry in (identity.get("tags") or {}).items():
        if not entry.get("active"):
            continue
        terms.add(name)
        for alias in entry.get("aliases") or []:
            if alias:
                terms.add(alias)
    for legacy, tag_id in (identity.get("legacy") or {}).items():
        if any(entry.get("id") == tag_id and entry.get("active")
               for entry in (identity.get("tags") or {}).values()):
            terms.add(legacy)
    for name, entry in (identity.get("groups") or {}).items():
        if entry.get("active"):
            terms.add(name)
    return sorted(term for term in terms if term)


def case_text(case):
    return "\n".join(str(case["metadata"].get(field) or "")
                     for field in ("title", "description", "subtitles"))


def positive_leaks(identity=None):
    terms = active_catalog_terms(identity)
    leaks = []
    for case in CASES:
        if case["kind"] != "positive":
            continue
        text = case_text(case)
        for term in terms:
            if term and term in text:
                leaks.append((case["id"], term))
    return leaks
