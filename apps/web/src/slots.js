import { normalizeCrop, canonicalJson, computeParamsHash } from "./sha256.js";
import { videoIdentity } from "./playback.js";
import { isValidCrop } from "./contract.js";
import { checkVideoPlayable, isPlaybackExpired } from "./playback.js";

export const PHOTO_CATEGORIES = [
  { id: "pot", label: "锅底", shortLabel: "锅底照", keywords: ["pot", "锅底", "底料"] },
  { id: "dish", label: "菜品", shortLabel: "菜品照", keywords: ["dish", "food", "product", "菜品", "商品"] },
  { id: "storefront", label: "店面门头", shortLabel: "店面门头照", keywords: ["storefront", "signboard", "sign", "门头", "招牌", "店面"] },
  { id: "interior", label: "店内环境", shortLabel: "店内环境照", keywords: ["interior", "environment", "hall", "店内", "环境"] },
  { id: "menu", label: "菜单/价格", shortLabel: "菜单/价格照", keywords: ["menu", "price", "菜单", "价格", "价目"] },
  { id: "person", label: "人物出镜", shortLabel: "人物出镜照", keywords: ["person", "people", "staff", "host", "人物", "出镜"] },
  { id: "signature", label: "招牌标识", shortLabel: "招牌标识照", keywords: ["signature", "logo", "qrcode", "qr", "brand", "标识", "二维码"] },
  { id: "general", label: "通用素材", shortLabel: "通用素材", keywords: ["general", "other", "misc", "通用", "其他"] },
];

const bathCategories = Object.entries({
  storefront:"门头", interior:"大厅", lounge:"休息区", amenity:"设施空景"
}).map(([id,label])=>({id,label,shortLabel:label+"照",keywords:[id,label]}));

export const noTemplates = "该行业暂未开通模板，敬请期待";
export const industries = new Map([
  ["hotpot", {
    group:"food_service", name:"火锅店", mark:"锅", aliases:["火锅","huoguo"], categories:PHOTO_CATEGORIES,
    example:"江城老火锅（滨江店）", hint:"按模板槽位上传照片（pot / dish / storefront / menu 等）",
    selling:"基于已上传照片匹配火锅行业模板",
    empty:"服务端暂无照片。建议先按模板上传「锅底 pot」「菜品 dish」「店面门头 storefront」照片。",
    rights:"确认本店拥有该照片商用授权；若含人物，已取得出镜同意。",
    review:"独立审片请核对菜品与门店信息，双审通过并交付后可下载。",
    batch:[
      {id:"hotpot-classic",name:"沸腾锅底招牌",ms:15000,slots:["pot","dish","storefront"]},
      {id:"hotpot-signature",name:"门店招牌菜",ms:20000,slots:["storefront","interior","pot","dish"]}
    ],
    legacy:true
  }],
  ["bathhouse", {
    group:"leisure", name:"洗浴中心", mark:"浴", aliases:[], categories:bathCategories,
    example:"江城洗浴中心", hint:"仅上传门头、大厅、休息区和设施空景",
    selling:"突出大厅空间、休息环境与设施特色", empty:"请上传门头、大厅、休息区或设施空景。",
    rights:"确认本店仅授权使用合成空景（门头、大厅、休息区、设施空景），不含顾客、私密空间或个人信息。",
    review:"独立审片请核对空景，排除顾客、私密空间及个人信息，双审通过并交付后可下载。",
    batch:[
      {id:"bathhouse-tour",name:"到店导览",ms:15000,slots:["storefront","interior","lounge"]},
      {id:"bathhouse-relax",name:"休闲体验",ms:20000,slots:["storefront","interior","amenity","lounge"]}
    ]
  }]
]);

// Each tour owns its copy and slot labels, even when two tours use the same slot IDs.
for (const [id,group,name,mark,interior,last,label,selling,review] of [
  ["bbq","food_service","烧烤","烤","烤串用餐区","dish","招牌烤串","突出炭火色泽和拼盘分量","检查烤串品类与份量，避免烟雾遮挡"],
  ["chinese_restaurant","food_service","中餐","餐","堂食大厅","dish","特色中菜","展示桌席布局与招牌菜摆盘","核对菜名、摆盘及桌席信息"],
  ["cafe_drinks","food_service","茶饮咖啡","茶","点单吧台","drink","招牌饮品","展示吧台风格与饮品层次","核对杯型和饮品，遮蔽订单信息"],
  ["ktv","leisure","KTV","歌","接待大厅","room","包房空景","展示包房空间和灯光氛围","确认包房无人且屏幕无私人歌单"],
  ["billiards","leisure","台球","球","球厅全景","amenity","球台设施空景","突出球台间距、台呢与照明","检查球台完整度及照明，排除镜面人像"],
  ["board_games","leisure","棋牌室","棋","接待区","amenity","桌游设施空景","展示桌面布局与休闲设施","检查桌面道具，排除赌资与个人信息"]
]) {
  const labels = {storefront:"门头",interior,[last]:label};
  industries.set(id,{
    name,group,mark,aliases:[],example:"江城"+name,
    categories:Object.entries(labels).map(([id,label])=>({id,label,shortLabel:label+"照",keywords:[id,label]})),
    hint:"上传门头、"+interior+"和"+label+"，仅限无人素材",
    selling,empty:"还缺门头、"+interior+"和"+label+"，请按槽位补齐。",
    rights:"确认本店已授权使用"+name+"无人素材，不含顾客、私密空间或个人信息。",
    review:"独立审片请"+review+"，双审通过并交付后可下载。",
    batch:[{id:id+"-tour",name:name+"到店导览",ms:15000,slots:Object.keys(labels)}]
  });
}
// Offline fixture from d0729d7. No platform mappings are shipped.
export const catalogFixture = {catalogVersion:1,catalog:[
  {"group": "餐饮正餐", "tags": ["餐饮", "美食", "中餐", "家常菜", "地方菜", "川菜", "湘菜", "粤菜", "鲁菜", "江浙菜", "闽菜", "徽菜", "东北菜", "云贵菜", "新疆菜", "陕西菜", "北京菜", "上海菜", "西北菜", "客家菜", "潮汕菜", "海南菜", "私房菜", "农家菜", "素菜", "创意菜", "海鲜", "江鲜", "烤鱼", "龙虾", "烤鸭", "铁锅炖", "家宴", "宴会", "自助餐", "餐厅"], "hook": "这一桌，够几个人吃？", "guide": "全桌、主菜、份量对比；人数、餐位费、可换菜品", "style": "detail"},
  {"group": "火锅烤肉", "tags": ["火锅", "串串香", "铜锅", "涮肉", "牛肉火锅", "椰子鸡", "酸汤锅", "烤肉", "烧烤", "烤串", "自助烤肉", "烤全羊", "砂锅", "麻辣香锅"], "hook": "锅底和蘸料也包含吗？", "guide": "锅底、涮品、价目表；锅位、蘸料、加菜费", "style": "price"},
  {"group": "小吃快餐", "tags": ["快餐", "小吃", "面馆", "粉面", "早餐", "早餐店", "粥铺", "包子", "饺子", "馄饨", "米线", "螺蛳粉", "肉夹馍", "炸鸡", "汉堡", "便当", "盖饭", "麻辣烫", "冒菜", "熟食", "卤味", "轻食", "沙拉", "宵夜", "美食广场", "团餐", "外卖"], "hook": "赶时间，这一餐怎么选？", "guide": "出餐、成品、打包；供应时段、取餐与打包费", "style": "scene"},
  {"group": "异国风味", "tags": ["西餐", "牛排", "披萨", "意面", "日料", "寿司", "拉面", "韩餐", "泰餐", "越南菜", "东南亚菜", "印度菜", "土耳其菜", "法餐", "意大利菜", "墨西哥菜", "俄餐", "融合菜"], "hook": "第一次来，怎么点？", "guide": "主菜、配菜、用餐环境；份量、辣度、过敏原", "style": "ask"},
  {"group": "茶饮咖啡", "tags": ["奶茶店", "奶茶", "茶饮", "饮品", "果汁", "鲜榨果汁", "咖啡", "咖啡店", "咖啡馆", "茶馆", "茶楼", "茶室", "下午茶", "鲜奶", "酸奶", "冰淇淋", "冰品", "气泡水", "柠檬茶"], "hook": "选杯型，还是先选口味？", "guide": "杯型、用料、出杯；容量、甜冰、加料、适用门店", "style": "detail"},
  {"group": "甜品烘焙", "tags": ["烘焙", "蛋糕", "甜品", "面包", "生日蛋糕", "月饼", "糕点", "甜点", "中式点心", "西点", "糖水", "巧克力"], "hook": "这份甜，几个人分？", "guide": "切面、尺寸、包装；预订、取货、配料与保存条件", "style": "detail"},
  {"group": "商超生鲜", "tags": ["商超", "超市", "便利店", "量贩零食", "零食", "水果店", "水果", "生鲜", "菜市场", "农贸市场", "肉铺", "水产", "粮油", "副食", "特产", "茶叶", "鲜花水果篮", "社区团购"], "hook": "这份能拿到多少？", "guide": "称重、规格、货架；提货时间、限购、储存", "style": "price"},
  {"group": "住宿", "tags": ["住宿", "酒旅", "酒店", "民宿", "客栈", "青旅", "青年旅社", "公寓酒店", "度假村", "旅馆", "露营住宿", "温泉酒店", "电竞酒店", "宠物友好酒店", "乡村民宿", "精品酒店", "汽车旅馆"], "hook": "订的房型长什么样？", "guide": "对应房型、窗景、早餐；房差、床型、入住与取消", "style": "scene"},
  {"group": "景区游玩", "tags": ["景区", "游玩", "景点", "旅游景点", "古镇", "公园", "主题乐园", "游乐园", "动物园", "植物园", "海洋馆", "水族馆", "水上乐园", "观光塔", "观景台", "冰雪乐园", "动物世界", "旅游度假区", "园林", "纪念地"], "hook": "一张门票能玩哪些项目？", "guide": "入口、游线、项目牌；闭园、二消、身高、预约", "style": "rule"},
  {"group": "旅行服务", "tags": ["旅行社", "跟团游", "一日游", "自由行", "周边游", "定制游", "出境游", "旅游线路", "导游", "地接", "研学", "旅游包车", "游轮", "邮轮", "旅拍旅行"], "hook": "行程里还有哪些自费项？", "guide": "线路、集合点、实景；出发日、成团、保险与退改", "style": "rule"},
  {"group": "博物展览", "tags": ["博物馆", "博物院", "科技馆", "天文馆", "美术馆", "展览馆", "展览", "展会", "特展", "艺术展", "画廊", "文化馆", "纪念馆", "非遗馆", "文创馆", "艺术中心", "科普馆", "图书馆"], "hook": "看展之前，要先预约吗？", "guide": "外观、导览、获准拍摄的展品；展期、闭馆、讲解与拍照权限", "style": "ask"},
  {"group": "演艺票务", "tags": ["演出", "剧院", "剧场", "音乐剧", "话剧", "演唱会", "音乐节", "相声", "脱口秀", "喜剧", "戏曲", "舞剧", "马戏", "演艺秀", "实景演出", "体育赛事", "赛事票务", "漫展", "展会票务", "Livehouse"], "hook": "这张票能看哪一场？", "guide": "入口、座区图、授权海报；档期、座席、实名和退改", "style": "rule"},
  {"group": "电影放映", "tags": ["电影院", "影院", "影城", "私人影院", "汽车影院", "电影票", "IMAX", "点播影院"], "hook": "看这场电影，需要补差吗？", "guide": "售票区、空厅、座位；可用场次、特殊厅与补差，不用未授权正片", "style": "rule"},
  {"group": "洗浴汤泉", "tags": ["洗浴", "洗浴中心", "澡堂", "汤泉", "汗蒸", "汗蒸馆", "温泉", "温泉馆", "水疗", "水会", "桑拿", "浴场", "水疗会所"], "hook": "这张浴票，能用哪些区域？", "guide": "门头、空休息厅、收费牌；过夜、超时、餐饮与儿童价，避开私密区", "style": "ask"},
  {"group": "足疗休养", "tags": ["足疗", "足浴", "按摩", "推拿", "SPA", "采耳", "养生馆", "盲人按摩", "头疗", "艾灸", "拔罐", "刮痧", "经络养护"], "hook": "一次体验包含多长时间？", "guide": "空房、工具、流程表；时长、指定费、资质，不许诺疗效", "style": "rule"},
  {"group": "休闲娱乐", "tags": ["休闲娱乐", "KTV", "量贩KTV", "音乐房", "桌游", "斗地主", "棋牌室", "麻将馆", "剧本杀", "密室逃脱", "狼人杀", "轰趴", "轰趴馆", "团建", "聚会", "露天电影", "派对空间"], "hook": "几个人来，开哪种房？", "guide": "空包间、设备、场景；人数、包时、低消、续时和年龄", "style": "scene"},
  {"group": "游戏体验", "tags": ["电玩", "游戏厅", "网吧", "网咖", "电竞馆", "VR体验", "VR体验馆", "电玩城", "娃娃机", "潮玩", "乐园机台", "模拟赛车", "卡丁车", "保龄球", "台球", "桌球", "飞镖"], "hook": "第一次来，时间怎么算？", "guide": "设备、场地、操作演示；时长、押金、年龄与安全条件", "style": "ask"},
  {"group": "夜间消费", "tags": ["酒吧", "清吧", "小酒馆", "啤酒屋", "精酿", "餐酒吧", "音乐酒吧", "夜店", "舞厅"], "hook": "今晚的座位怎么订？", "guide": "环境、舞台、无酒精选项；适用年龄、低消、场次、资质", "style": "rule"},
  {"group": "手作体验", "tags": ["手作", "DIY", "陶艺", "烘焙体验", "手工坊", "银饰制作", "香水调制", "香薰", "蜡烛", "彩绘", "绘画体验", "木工", "皮具", "手工编织", "簪花", "传统工艺", "花艺体验", "录音棚", "排练室"], "hook": "亲手做完，能带走吗？", "guide": "材料、过程、成品；制作时长、材料费、取件时间", "style": "detail"},
  {"group": "户外休闲", "tags": ["露营", "营地", "露营地", "野餐", "垂钓", "钓鱼", "农家乐", "采摘", "果园", "农场", "牧场", "骑行", "徒步", "登山", "溯溪", "团体拓展", "户外营地", "烧烤营地", "房车营地"], "hook": "出发前，需要自带什么？", "guide": "营位、设施、路线；天气改期、装备、交通和安全条件", "style": "scene"},
  {"group": "运动健身", "tags": ["运动健身", "健身", "健身房", "私教", "瑜伽", "普拉提", "团操", "舞蹈健身", "拳击", "武术", "搏击", "跆拳道", "柔道", "体适能", "健身工作室", "运动中心", "体育馆"], "hook": "第一次体验，先选哪节课？", "guide": "空场、器械、课程表；预约、次数、私教与有效期", "style": "ask"},
  {"group": "球类场馆", "tags": ["球馆", "篮球", "足球", "羽毛球", "网球", "乒乓球", "壁球", "棒球", "高尔夫", "排球", "橄榄球", "匹克球", "高尔夫练习场", "笼式足球"], "hook": "订一片场，器材另收费吗？", "guide": "场地、灯光、休息区；人数、峰谷、器材与更衣", "style": "price"},
  {"group": "水上冰雪户外运动", "tags": ["游泳", "游泳馆", "潜水", "冲浪", "皮划艇", "桨板", "帆船", "漂流", "滑雪", "滑冰", "旱冰", "轮滑", "攀岩", "蹦床", "马术", "滑板", "射箭", "飞盘", "蹦极", "跳伞", "滑翔伞", "山地越野"], "hook": "新手去之前，需要确认什么？", "guide": "场地与装备；教练、天气、年龄与安全门槛，不演示危险动作", "style": "rule"},
  {"group": "亲子玩乐", "tags": ["亲子", "儿童乐园", "亲子乐园", "淘气堡", "室内乐园", "儿童游乐场", "亲子农场", "儿童剧", "亲子餐厅", "儿童体验馆", "儿童职业体验", "儿童手作", "小小运动馆", "亲子游乐"], "hook": "一张票能带几位家长？", "guide": "空场动线、设施、家长区；身高、陪同、防滑袜、加时，不露儿童脸", "style": "rule"},
  {"group": "母婴服务", "tags": ["母婴", "婴儿游泳", "儿童理发", "母婴店", "月子中心", "月嫂", "育儿嫂", "产后护理", "产后修复", "婴童用品", "托育", "早教", "亲子摄影", "新生儿摄影"], "hook": "预约之前，先确认哪些服务？", "guide": "空房、用品、服务表；适用年龄、资质、陪护与隐私", "style": "rule"},
  {"group": "美发造型", "tags": ["美发", "理发店", "理发", "发型设计", "染发", "烫发", "养发", "护发", "假发", "接发", "男士理发", "头皮护理"], "hook": "长发和短发，价格一样吗？", "guide": "工具、工序、授权造型；发长、发量、指定老师与补差", "style": "price"},
  {"group": "丽人美业", "tags": ["丽人", "美业", "美容", "美容院", "美甲", "美睫", "美妆", "化妆", "皮肤管理", "美体", "脱毛", "纹绣", "美瞳线", "形象设计", "彩妆", "形象管理", "美容美体"], "hook": "做完这一套，还要另付什么？", "guide": "耗材、工位、步骤；卸除、款式、时长与资质，禁夸大效果", "style": "detail"},
  {"group": "婚庆婚宴", "tags": ["结婚", "婚庆", "婚礼", "婚宴", "婚礼策划", "婚礼堂", "婚车", "新娘跟妆", "婚礼主持", "婚礼布置", "礼服租赁", "婚纱礼服", "西装定制", "喜糖", "婚戒", "珠宝定制"], "hook": "预算里，都含哪些服务？", "guide": "空场、布置、样品；档期、桌数、人员、加项与取消", "style": "price"},
  {"group": "摄影写真", "tags": ["摄影", "写真", "婚纱摄影", "旅拍", "儿童摄影", "全家福", "证件照", "商业摄影", "拍照", "自助照相馆", "汉服写真", "古装写真", "摄像", "跟拍", "影棚租赁", "航拍"], "hook": "拍完能拿到多少张？", "guide": "影棚、样册、布景；底片、精修、服装、肖像许可", "style": "ask"},
  {"group": "教育培训", "tags": ["教育培训", "教育", "培训", "成人教育", "职业培训", "职业技能", "语言培训", "外语", "编程培训", "会计培训", "留学咨询", "学习中心", "培训机构", "自习室", "共享自习室", "阅读空间"], "hook": "体验课都包含什么？", "guide": "教室、课程安排、资质；课时、适用对象、退款，不承诺结果", "style": "rule"},
  {"group": "兴趣与素质", "tags": ["艺术培训", "音乐培训", "声乐", "乐器", "钢琴", "舞蹈", "美术", "书法", "围棋", "国象", "机器人", "科创", "素质教育", "体育培训", "少儿运动", "夏令营", "冬令营", "研学营", "茶艺", "插花"], "hook": "第一次上课，要带材料吗？", "guide": "课程作品、空教室、器材；年龄、材料、课时、资质与监护同意", "style": "ask"},
  {"group": "宠物服务", "tags": ["宠物", "宠物店", "宠物洗护", "宠物美容", "宠物寄养", "猫咖", "狗咖", "宠物训练", "宠物用品", "宠物摄影", "宠物乐园"], "hook": "不同体型，要补多少差价？", "guide": "洗护台、寄养空间、用品；体重、毛量、接送、接待要求", "style": "price"},
  {"group": "汽车养护", "tags": ["汽车服务", "汽车养护", "洗车", "精洗", "汽车美容", "镀膜", "贴膜", "改色", "汽车维修", "保养", "轮胎", "钣喷", "汽车装饰", "汽车音响", "汽配", "汽车检测", "充电站", "加油站"], "hook": "这款车也能用这个套餐吗？", "guide": "工位、耗材、工序；车型、用量、工时、追加费用，遮挡车牌", "style": "detail"},
  {"group": "交通出行", "tags": ["交通出行", "租车", "租车行", "接送机", "包车", "旅游巴士", "代驾", "停车场", "机场服务", "接驳车", "客运", "轮渡", "船票", "观光车", "自行车租赁", "电动车租赁", "摩托车服务"], "hook": "这段行程，费用怎么算？", "guide": "车型、上车点、路线；里程、等待、押金、资质与保险", "style": "rule"},
  {"group": "车辆销售与驾培", "tags": ["汽车销售", "新车", "二手车", "车展", "试驾", "新能源汽车", "4S店", "摩托车", "电动车", "自行车", "驾校", "驾培", "陪练"], "hook": "到店体验，要提前约吗？", "guide": "展厅、车况或训练场；适用车型、资质、报价边界，不承诺通过", "style": "ask"},
  {"group": "家政到家", "tags": ["家政", "到家服务", "保洁", "开荒保洁", "深度保洁", "日常保洁", "家电清洗", "油烟机清洗", "空调清洗", "沙发清洗", "收纳整理", "保姆", "陪护", "家居清洁", "灭虫", "除螨", "空气治理"], "hook": "这笔费用能做多少面积？", "guide": "工具、服务范围、清单；面积、工时、上门半径、增项及隐私", "style": "price"},
  {"group": "维修安装", "tags": ["维修", "家电维修", "手机维修", "电脑维修", "数码维修", "家具维修", "水电维修", "上门安装", "管道疏通", "家居维修", "门窗维修", "防水补漏", "钟表维修", "皮具维修", "灯具安装", "锁具服务"], "hook": "上门费里，含不含配件？", "guide": "工位、配件、验收表；检测、工时、零件、保修", "style": "price"},
  {"group": "便民服务", "tags": ["生活服务", "便民服务", "搬家", "搬家公司", "货运", "快递", "同城配送", "行李寄存", "仓储", "自助仓", "洗衣", "干洗", "洗鞋", "修鞋", "奢侈品养护", "裁缝", "衣物织补", "回收", "旧物回收", "二手回收", "跑腿", "打印", "复印", "图文快印", "手机贴膜", "租赁"], "hook": "交给门店，多久能取？", "guide": "交接点、服务过程、回执；计件、预约、范围、赔付约定", "style": "ask"},
  {"group": "家装建材", "tags": ["家装", "装修", "装饰设计", "全屋定制", "软装", "局部改造", "设计工作室", "建材", "瓷砖", "地板", "门窗", "橱柜", "卫浴", "厨卫", "五金", "墙面", "涂料", "智能家居", "施工监理"], "hook": "这份报价，具体包到哪一步？", "guide": "样板、材料、工地授权图；计量、合同范围、增项和工期", "style": "detail"},
  {"group": "家居家电", "tags": ["家居", "家具", "家电", "床垫", "沙发", "桌椅", "窗帘", "灯饰", "家纺", "床品", "装饰画", "家居卖场", "厨电", "办公家具", "园艺", "花卉", "绿植"], "hook": "搬回家之前，先量什么？", "guide": "尺寸、材质、场景；安装、运输、楼层、售后", "style": "detail"},
  {"group": "购物零售", "tags": ["购物", "零售", "商圈", "商场", "购物中心", "百货", "奥特莱斯", "步行街", "夜市", "市集", "服饰", "服装", "鞋靴", "箱包", "童装", "运动用品", "户外用品", "饰品", "珠宝", "黄金", "钟表", "眼镜", "验光配镜", "美妆店", "护肤品", "香水", "潮牌", "集合店", "折扣店"], "hook": "这张券，哪些柜台能用？", "guide": "门头、货架、商品规格；门店、适用品类、叠加与退换", "style": "rule"},
  {"group": "数码文创", "tags": ["数码", "手机", "电脑", "摄影器材", "耳机", "通讯", "数码体验店", "书店", "文具", "玩具", "漫画", "潮玩店", "模型店", "乐器店", "礼品", "文创", "印章", "花店", "鲜花", "花艺", "气球", "派对用品", "纪念品"], "hook": "到店之前，先看哪款？", "guide": "规格、实物、取货点；库存、定制周期、保修与退换", "style": "detail"},
  {"group": "健康服务", "tags": ["医疗健康", "医疗", "体检", "口腔", "牙科", "眼科", "中医", "医院", "诊所", "医美", "医疗美容", "药房", "药店", "康复", "护理", "助听器", "心理咨询", "健康管理", "养老", "养老院", "宠物医院", "动物诊疗"], "hook": "到访前，需要准备哪些资料？", "guide": "仅使用获批信息和公共区域；核查资质、平台准入和广告要求，禁止自动发布", "style": "rule"},
  {"group": "房产空间", "tags": ["房产", "房地产", "新房", "二手房", "租房", "公寓出租", "房屋中介", "商铺出租", "联合办公", "共享办公", "会议室出租", "场地租赁", "展馆租赁", "产业园", "商务中心"], "hook": "实地看场地，要先约吗？", "guide": "真实空间、面积依据、动线；资质、用途、收费，不作回报承诺", "style": "scene"},
  {"group": "商务与综合", "tags": ["商务服务", "会展服务", "活动策划", "广告制作", "印刷", "企业服务", "园区服务", "餐饮配送", "社区服务", "公共服务", "本地向导", "其他综合服务"], "hook": "这项服务交付到哪一步？", "guide": "场地、过程、交付样本；授权、服务地域、工期、增项", "style": "ask"},
],identity:{
  version:1,
  sourceSha256:"c277f1f77b82ca992d0fef67ba45bac642e872397b1f43b4f07e31da6d3776db",
  groups:{
    "餐饮正餐": {"id":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "火锅烤肉": {"id":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "小吃快餐": {"id":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "异国风味": {"id":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "茶饮咖啡": {"id":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "甜品烘焙": {"id":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "商超生鲜": {"id":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "住宿": {"id":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "景区游玩": {"id":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "旅行服务": {"id":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "博物展览": {"id":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "演艺票务": {"id":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "电影放映": {"id":"g_083571a6b24f4148a759ee96784cc03e","aliases":[],"active":true},
    "洗浴汤泉": {"id":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "足疗休养": {"id":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "休闲娱乐": {"id":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "游戏体验": {"id":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "夜间消费": {"id":"g_8fdd00aa5e304e71b1f2799378dc9f31","aliases":[],"active":true},
    "手作体验": {"id":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "户外休闲": {"id":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "运动健身": {"id":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "球类场馆": {"id":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "水上冰雪户外运动": {"id":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "亲子玩乐": {"id":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "母婴服务": {"id":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "美发造型": {"id":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "丽人美业": {"id":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "婚庆婚宴": {"id":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "摄影写真": {"id":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "教育培训": {"id":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "兴趣与素质": {"id":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "宠物服务": {"id":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "汽车养护": {"id":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "交通出行": {"id":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "车辆销售与驾培": {"id":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "家政到家": {"id":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "维修安装": {"id":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "便民服务": {"id":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "家装建材": {"id":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "家居家电": {"id":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "购物零售": {"id":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "数码文创": {"id":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "健康服务": {"id":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "房产空间": {"id":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "商务与综合": {"id":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true}
  },
  tags:{
    "餐饮": {"id":"t_eb167e092e08499da63e78271c41d5ee","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "美食": {"id":"t_3d0906534a4d4aa394b2f501623548ca","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "中餐": {"id":"t_83b18ee158484fa6987b06b04dd6d411","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "家常菜": {"id":"t_9f620903ed7a4716b6075b7033a92f11","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "地方菜": {"id":"t_22bf4717c80246fda51df5ddf6eb53b2","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "川菜": {"id":"t_82439975179e4beb831be328f8b33edd","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "湘菜": {"id":"t_9760ecd3d5524e9986858b236c9233f8","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "粤菜": {"id":"t_4e7540c9f53544d294e6da0fc897b3e5","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "鲁菜": {"id":"t_4a0f00b3ec764f968b0dc9f42bf43779","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "江浙菜": {"id":"t_9c35d8eede7645078a3533c84c6ea5e7","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "闽菜": {"id":"t_c62ba805e2f740bca03a36df1b9234d2","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "徽菜": {"id":"t_47656a322cda4c3eb70129f960cb3846","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "东北菜": {"id":"t_da9731ec3b844e7eb307056c3e9c30a9","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "云贵菜": {"id":"t_7fe2f119d3ee4f4a828109ef8d3d27fa","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "新疆菜": {"id":"t_86b4d997134f4685a4cd04a6bdfe713a","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "陕西菜": {"id":"t_e2fa2492d796424191effe2e62e9b67a","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "北京菜": {"id":"t_1c083525bcff4d47b50f2eac079f9111","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "上海菜": {"id":"t_8b6b2a6900954148aaf3983aaa1c2d90","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "西北菜": {"id":"t_7f31a2a378534c7aae5797c0100b5958","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "客家菜": {"id":"t_e6c278b237784959b459543d066d8287","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "潮汕菜": {"id":"t_e89cb4bd8f424dedadfe767481a7e479","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "海南菜": {"id":"t_376b1e230fbc4cc2ab9c353b51242e21","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "私房菜": {"id":"t_4fbf21d2b2b44bdf8bd0f1f0f483bf1b","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "农家菜": {"id":"t_700f2d0f54c6435fa84f96c4b3d349d1","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "素菜": {"id":"t_3c115066cbed4e13868042eefabd9f95","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "创意菜": {"id":"t_37e75cd93c8841d7b39ef6bb6981b844","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "海鲜": {"id":"t_e3737e05ee5a49b39244a4c33d8d1c87","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "江鲜": {"id":"t_594e0f939c95443fa6fcc9ae7643d787","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "烤鱼": {"id":"t_e31f62e1d5ff48ce838e14ca9c4ec4bc","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "龙虾": {"id":"t_790ebf6d9f6542c8881bcbc3d8c307d2","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "烤鸭": {"id":"t_c586cda44af24e608c33c7587b7d5774","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "铁锅炖": {"id":"t_3a88af61083a40d280638af2caf6afab","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "家宴": {"id":"t_a8412e48cf944ccebd09562001d94d2e","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "宴会": {"id":"t_be1312ec46fb4fd3a2ca1ad21d915718","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "自助餐": {"id":"t_c26a772c191645cb920b441b2c2f9798","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "餐厅": {"id":"t_03450817d45e419a8afcb9d0b9bd5ae0","groupId":"g_8449d31680d84872abce4f110a293e61","aliases":[],"active":true},
    "火锅": {"id":"t_465422b0007e4b2bbd4f5b2a4eb07cce","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":["火锅店","huoguo","hot_pot"],"active":true},
    "串串香": {"id":"t_ab80a7f411f34ebca16d99f79e331695","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "铜锅": {"id":"t_4376e7d89a59421b86d235de9b736b24","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "涮肉": {"id":"t_ad87c89cece04ffeb45de21f7cf0a7b9","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "牛肉火锅": {"id":"t_3b61dd6ec2bd4ca1a1d8a2f3c3151a46","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "椰子鸡": {"id":"t_7e5cf0a7932e4d1892794600866aa901","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "酸汤锅": {"id":"t_394f312676474297bbda4791daad100b","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "烤肉": {"id":"t_4cd275ec7e424f8d972d792fe8193069","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "烧烤": {"id":"t_f6c158cc0b3c4512bb3388242e02777b","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "烤串": {"id":"t_8beafc2f673845a0b336fd7e7047b87f","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "自助烤肉": {"id":"t_3a7c36ef78c542089839cb204acfc45b","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "烤全羊": {"id":"t_038f62f28b8a47d78b2f570142effb40","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "砂锅": {"id":"t_6c57f83bec25466e9c7238063a2114d1","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "麻辣香锅": {"id":"t_b16e46c34ac94f6cae30578be19adc74","groupId":"g_24882d622f7c47399410bf67da2e6e30","aliases":[],"active":true},
    "快餐": {"id":"t_ce5941d3076a42be986bdeeb37583454","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "小吃": {"id":"t_63dfdd83b628403d8cdff8e463528006","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "面馆": {"id":"t_32fc3f9cebc441c89fda0d3d36adb1bb","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "粉面": {"id":"t_4e5eee7cbd644eda99280910891dfe4d","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "早餐": {"id":"t_4f2c20dd14424a0c82f85ed5961ef7d7","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "早餐店": {"id":"t_61cfa51a1faa4f0791c0406fb87afe1a","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "粥铺": {"id":"t_ff8379e9432e4b5fb3d5d37c1af62523","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "包子": {"id":"t_0e7cb5686532449f92553aa1b24a0713","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "饺子": {"id":"t_0cc6450d15ca4591a0ee36984a5062aa","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "馄饨": {"id":"t_17dc84df09e044a98bbb2944605134da","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "米线": {"id":"t_4a28692f07634f2ea732925904972016","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "螺蛳粉": {"id":"t_f5a83ef1574348cba285dba7a0ce957c","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "肉夹馍": {"id":"t_9c08930b6a5c4cc1b0a8a081a42c2736","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "炸鸡": {"id":"t_ce37ee096dd64edd9898ca5f216dd17a","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "汉堡": {"id":"t_b764de27573e420fa6be0a3bebc4280e","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "便当": {"id":"t_53a473ba919a4814bdd67961863aada0","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "盖饭": {"id":"t_9762adb8fc494df39be7bbd98a2d7652","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "麻辣烫": {"id":"t_d77223effc634617baa37a78116c2f91","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "冒菜": {"id":"t_2270f3e765d6420cb0997bfab243e20e","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "熟食": {"id":"t_a6ba0d229dba4f3cab7349d9e34d0641","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "卤味": {"id":"t_0bac457f1d2f4faab3a535266a7ee9eb","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "轻食": {"id":"t_51ae38d8270944a78890640e339bf591","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "沙拉": {"id":"t_de7e35bf6e9d4285936dc91c29f412e8","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "宵夜": {"id":"t_b5edaf99633840369d385ed136978ab6","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "美食广场": {"id":"t_a1a6e60a8f284dd387199a8b6f08369a","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "团餐": {"id":"t_e7d2982558664195abcd8cc6e0601bd9","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "外卖": {"id":"t_40f344ad28174192b1eb5facaafd1033","groupId":"g_e0347120fa93428fb38ff7fee9425be6","aliases":[],"active":true},
    "西餐": {"id":"t_dc76ab8969e34f9fabaa58a045bfad1a","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "牛排": {"id":"t_48311590686c4cd2bf7babb3e708b233","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "披萨": {"id":"t_52d67626fc714ae797e9be8206f2e459","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "意面": {"id":"t_7de7fa07ff4041508c32a420836e34c9","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "日料": {"id":"t_a4d625e28a5f49b59c23c969f51dd0dc","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "寿司": {"id":"t_866d66c87f9f4fdbbf76f504d6428f04","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "拉面": {"id":"t_50bd3458262840adad58f29bf2e12d98","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "韩餐": {"id":"t_a00dfb230cfa461dbe45a6f1d782c468","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "泰餐": {"id":"t_6eeb624fe6f147d7a5f119cfd368df07","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "越南菜": {"id":"t_4c811ead53784091a3c60a856d3ca473","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "东南亚菜": {"id":"t_5a40a8162dbd4210a8e42174e788e955","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "印度菜": {"id":"t_d8a22a8415b54c47998ada40eeddddc2","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "土耳其菜": {"id":"t_ec59394c4bae4b7db0668d960e147abc","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "法餐": {"id":"t_4fe6e98db91145db943f42458ea7b6a2","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "意大利菜": {"id":"t_641de55f884a476db759ba4f30646397","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "墨西哥菜": {"id":"t_037905b5d04d4e53a93e14460d91abd9","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "俄餐": {"id":"t_fd3ec73998c745548b501531f8223637","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "融合菜": {"id":"t_d0d2da2bd4f648ab99172876373b4499","groupId":"g_0d7fda55c69e486fb5eaaceb20dc2e99","aliases":[],"active":true},
    "奶茶店": {"id":"t_199eec74851643639037f9e60a27f917","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "奶茶": {"id":"t_d27b44d0885c406f98bf0e1b479a4b32","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "茶饮": {"id":"t_bc7d761e3eef43dfb5b90b7d21873f19","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "饮品": {"id":"t_d78e493dcd074e02a82f2619f953f679","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "果汁": {"id":"t_e8bee731a5c94bfbb9de038cfdec3bdd","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "鲜榨果汁": {"id":"t_a8d663f2cd6e44f9bec84a128460b3ad","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "咖啡": {"id":"t_00e1bd7507674afcb4dca95a7366f979","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "咖啡店": {"id":"t_45af8732beb945e8bae2580b2e00d644","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "咖啡馆": {"id":"t_187fb0d919844f50b891f291b8d409cc","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "茶馆": {"id":"t_77b1e77cc64c476d9e3b9a823b894320","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "茶楼": {"id":"t_496d2fccc7714b4bbdd371b614f96eb7","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "茶室": {"id":"t_c88ec486e5ea4d99bcfb5136721f1098","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "下午茶": {"id":"t_86b1d5f74fb04311b078a85a3270704c","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "鲜奶": {"id":"t_359c32185b5d4f0eb9936a3a27e67751","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "酸奶": {"id":"t_eac0e40c586442db90c3fcbc38faa82b","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "冰淇淋": {"id":"t_400a58ebe7d84c00ab3f4a6fa45837a5","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "冰品": {"id":"t_e6f9fff9fbae4815be490e0a8231e128","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "气泡水": {"id":"t_47f488abb68c4f988a9bea7feb3ad978","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "柠檬茶": {"id":"t_f177a58c5cb341cab4fda0d9d1e84023","groupId":"g_11929dbe8b644758b9c32cc287f2deed","aliases":[],"active":true},
    "烘焙": {"id":"t_c384bf95fd634f0ea4b2ad93aadc3152","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "蛋糕": {"id":"t_554948664af848fdb22766653b91d4e5","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "甜品": {"id":"t_67cbaddfd59a406abfc91249150dc9d6","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "面包": {"id":"t_524b756bda944e7fae848302c7b53b53","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "生日蛋糕": {"id":"t_bb083fecdfeb41218425a384c90cc7b0","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "月饼": {"id":"t_547ff70188034e66936a7b1536e5726f","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "糕点": {"id":"t_9ec8b895548243698abf43d4918e59b2","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "甜点": {"id":"t_ab1667d511ef44edb65f3f6cbbfcc9c0","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "中式点心": {"id":"t_5ae10d712fd24ac78760ca57d83938f7","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "西点": {"id":"t_1ceb8f08fd9f45cebf58e629dbe10c58","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "糖水": {"id":"t_10459328b01549008da1a0928f6d783c","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "巧克力": {"id":"t_8e2b1a7ed43e49e4b145c722b70ed738","groupId":"g_7d8be6cbd34149b1b17da4fefdd024f6","aliases":[],"active":true},
    "商超": {"id":"t_16c3cbd4d37241329b7398d7bf0d5444","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "超市": {"id":"t_5eb88b7ea3bd4faf9c708da1eb484577","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "便利店": {"id":"t_c24ad8743aa44e66b991bc9f3a5a2952","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "量贩零食": {"id":"t_16265149aa0940e48dbce4deea935ef3","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "零食": {"id":"t_4ac669dcc518450d81743dbbbce2181b","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "水果店": {"id":"t_3ddc9bd839244ff3b63e844ee8980c6d","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "水果": {"id":"t_ad295c4fd54f45c7b9bcd111efe6406b","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "生鲜": {"id":"t_3ad3717b2d044872af8c85eafbace1e2","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "菜市场": {"id":"t_ab5203f7c06948f4b4b462856a2eb87a","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "农贸市场": {"id":"t_0c1089d3c9fe4f52a4c067d7af33d965","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "肉铺": {"id":"t_012dacb0dd364128abf3352f0d178981","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "水产": {"id":"t_cff061a270014aeb9e0abb2309dfa9a4","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "粮油": {"id":"t_49ca4c8fab654964aad12d9ed015abce","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "副食": {"id":"t_6e03c5bd45f341039521cbc16847c514","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "特产": {"id":"t_41cfc6f56c4a419a9bf244f5f0bb8244","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "茶叶": {"id":"t_89fa2ef20ea048a197b94f5994205dee","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "鲜花水果篮": {"id":"t_eafa6f4804d644f19a91ae5671b64b5a","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "社区团购": {"id":"t_38938cf9c5244e30a95f79590ef5eac6","groupId":"g_f7b978fe87ac4159beecd22c660f7054","aliases":[],"active":true},
    "住宿": {"id":"t_2e6b2f5d47fc45e0880ebf34c711462f","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "酒旅": {"id":"t_10594f7ab61c4b76af7634108ba1fb9f","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "酒店": {"id":"t_4e3318ec33a44dea9e9eb8b0cecc3c79","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "民宿": {"id":"t_7458cc3be7e54c65bb8e892e946e620e","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "客栈": {"id":"t_e92415efc2d44701a0e37941d3f43d47","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "青旅": {"id":"t_7f7a1d94c3e140178e78e6da8407edef","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "青年旅社": {"id":"t_9b481f99be734cb89b44189099096edf","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "公寓酒店": {"id":"t_b518b8d0ebf04c22b4e80b3e94b355b2","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "度假村": {"id":"t_fa1974a13dcd4b1e8a4f657758327713","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "旅馆": {"id":"t_96f4d7e88bc94e99aaca388859a24089","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "露营住宿": {"id":"t_5052411a99a546a18a75f291c2283bd7","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "温泉酒店": {"id":"t_da22359cb8314871b587202f21edcdec","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "电竞酒店": {"id":"t_2f193822cfe345d7bcbe13ab7d420eb6","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "宠物友好酒店": {"id":"t_9b8f26c0d4f44584b87dcbe4ad786c6c","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "乡村民宿": {"id":"t_13cfa71fc60640a68f30a3d298586884","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "精品酒店": {"id":"t_11d41c75036f4c2e9c826c859a8ca855","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "汽车旅馆": {"id":"t_b4496c150a0545a7b0dd0e6de06807d1","groupId":"g_c503d930afa440ab8d8ea4d21e062613","aliases":[],"active":true},
    "景区": {"id":"t_0dd1c9deff724ec5894b1fc2180d4571","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "游玩": {"id":"t_7c0a70e94b0e4f4992736d8ff16de8de","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "景点": {"id":"t_a328766039624c8ebd6e23bd1c5a6750","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "旅游景点": {"id":"t_48671de8e1334515bfe6dbc2b5e0a7c7","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "古镇": {"id":"t_e11fc45a03614c8f9f09ec9e5a10b1c0","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "公园": {"id":"t_fd5e124325b94bab8aa1889b5a229b75","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "主题乐园": {"id":"t_4a6fff885e514298b73177cfc5728d9e","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "游乐园": {"id":"t_2d8e19a71db64476b1f341b14e62a9c4","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "动物园": {"id":"t_3a05844475564837b0c7ef6b96e99068","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "植物园": {"id":"t_ecd5d2b196684666ac16b57b36742669","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "海洋馆": {"id":"t_7be8578ae69f42c09a791f44887ba143","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "水族馆": {"id":"t_a3cd68dc00584961933195eeb6aed22d","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "水上乐园": {"id":"t_3e11ee561a3e4e959d3dcc91d6558fd6","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "观光塔": {"id":"t_79cb099d865f4cdbaf9ec9a021bf2bd0","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "观景台": {"id":"t_98ee3eba351d42ea8ca00d52f6cc45ee","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "冰雪乐园": {"id":"t_c8f38bdda4284f439979a649fcc43f9d","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "动物世界": {"id":"t_9d959d3270b542cfa6228b87f543ef3d","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "旅游度假区": {"id":"t_bcf8c347de2849f5a659b593d37769b0","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "园林": {"id":"t_a2f6c882bab145d99352864a13693708","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "纪念地": {"id":"t_e98f1ff0741544cfaa8856c31f6968c6","groupId":"g_0ff61ea3369d441c91892a95c65b069c","aliases":[],"active":true},
    "旅行社": {"id":"t_5731fc7e84e640bdb9bb267558574a10","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "跟团游": {"id":"t_e462a1d99e484a088ae981004b76ab96","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "一日游": {"id":"t_66758f8e095944919276e27cea2b6be6","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "自由行": {"id":"t_dc26808a88614c73a0c8211ffa1d4917","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "周边游": {"id":"t_d6c29e20a5cc4252bc97d512f703f3e0","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "定制游": {"id":"t_33143dfe7aed43db9d01a59f4ea46da6","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "出境游": {"id":"t_18fbd97cf2f246e1a6fd231594ca3886","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "旅游线路": {"id":"t_c95688bd4b90441ea1768466fbd8e118","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "导游": {"id":"t_fc135edd22cf456a9e2de649a173608a","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "地接": {"id":"t_73651c1d243b44c880ad01ccaabada46","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "研学": {"id":"t_e5a07cbc975d4c44a109dd54222e4f9c","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "旅游包车": {"id":"t_7347b5ea557a4b2bba640b8825c99e4a","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "游轮": {"id":"t_266f92af4f914f30a643df994a0f1701","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "邮轮": {"id":"t_9dfaa0611b324329949acca322444117","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "旅拍旅行": {"id":"t_954a6967a21b466983bee1c8f2505f0f","groupId":"g_05e87dc9154e4a179e21d6eac129763b","aliases":[],"active":true},
    "博物馆": {"id":"t_335c404aae7f498b8b20b9209afb9e0d","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "博物院": {"id":"t_7598c704c8584bab9990539aa7c1fb34","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "科技馆": {"id":"t_8880ab5ca36441e7a02df0512c9a6124","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "天文馆": {"id":"t_666e935eb70f48a6b5dbc0455bd66dac","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "美术馆": {"id":"t_4ed742b6f2874df6b795631b9c173e66","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "展览馆": {"id":"t_9e9dbc6ce5794ff38b7340a2c20ab65e","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "展览": {"id":"t_d073b4827245417dbfd9763f7e5a5462","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "展会": {"id":"t_ee60a052787341c5bc00f27b751c6095","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "特展": {"id":"t_84cd3b8383624fc4ae5269051e83691a","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "艺术展": {"id":"t_c8ff8bca0cd84d9a90392897a83f8853","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "画廊": {"id":"t_eef52bc3170148bd9d1e976565980c87","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "文化馆": {"id":"t_88bf86e2cf3b41479592b19156662b4d","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "纪念馆": {"id":"t_f0641b9264454645a0bc24905873599f","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "非遗馆": {"id":"t_d90cedaab78f4fae94b3761f2049dfdf","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "文创馆": {"id":"t_5ee0b775e32044c5a1eb535e9d93bf84","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "艺术中心": {"id":"t_94dcbe0c85ea42b991204dfe216f8505","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "科普馆": {"id":"t_2585fb14e0e5455196a75507859c17ba","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "图书馆": {"id":"t_8d9ab89e59e94b20aed006711a7d1013","groupId":"g_72d7013d0eb443129c77847a9f33ae66","aliases":[],"active":true},
    "演出": {"id":"t_8d2cf13ac0c84a54987a811ae6d36185","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "剧院": {"id":"t_7e23ca4901c540d2bc8fc5cc866695a5","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "剧场": {"id":"t_72051a9e5c7143f4b6c3bebd95fb657f","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "音乐剧": {"id":"t_e2cc8182a9e248a7940c3eb014753ee4","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "话剧": {"id":"t_1406471843f94eac8b1b1ef1d09a6c15","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "演唱会": {"id":"t_5c354fd70df64817a83dd1f86158f394","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "音乐节": {"id":"t_aa9c1a1e7c5349859d13b3344a105fb7","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "相声": {"id":"t_cd5116515f57422fb163dc47c95cb822","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "脱口秀": {"id":"t_44f8dc749b614a4785c3a367bbafee58","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "喜剧": {"id":"t_a890f88ce1784014aa03c025c29aaf02","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "戏曲": {"id":"t_d3c8a2068c7c4247a3ca0036b178de5a","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "舞剧": {"id":"t_366ea9795a3540358f797d7b96a6c2d5","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "马戏": {"id":"t_6a11aac2d62c4795b796d94e2c94063f","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "演艺秀": {"id":"t_233a65abe7b843a6982e31d39902f834","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "实景演出": {"id":"t_b85db52a7ec9496eb02a52e25878a9b7","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "体育赛事": {"id":"t_43fc6b5a194d421c93a5f028ad05a5ad","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "赛事票务": {"id":"t_99a6893f4d234fe6a3832b953765949e","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "漫展": {"id":"t_5646d7a9d441446cabae7832514ad962","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "展会票务": {"id":"t_509ecc7706f9486cad8266239d0e631c","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "Livehouse": {"id":"t_6fb606b0199a4546bf5b89018fa89d27","groupId":"g_060e435cab3b4f5a85d6c270a848b3e5","aliases":[],"active":true},
    "电影院": {"id":"t_b8fb2aa5982e4eab8d01b5389af45ef7","groupId":"g_083571a6b24f4148a759ee96784cc03e","aliases":[],"active":true},
    "影院": {"id":"t_6bd43155ceab46bf97c6dded3dfdbf1e","groupId":"g_083571a6b24f4148a759ee96784cc03e","aliases":[],"active":true},
    "影城": {"id":"t_3fcce3f54d7a4ccb9d39e14408fb6fe5","groupId":"g_083571a6b24f4148a759ee96784cc03e","aliases":[],"active":true},
    "私人影院": {"id":"t_703fbf6400c640618d2bf5e2a4c1483e","groupId":"g_083571a6b24f4148a759ee96784cc03e","aliases":[],"active":true},
    "汽车影院": {"id":"t_518bbd047b064b3eb8d5f7b966e9bf5f","groupId":"g_083571a6b24f4148a759ee96784cc03e","aliases":[],"active":true},
    "电影票": {"id":"t_380be63f85a14007861c93b0e6536c75","groupId":"g_083571a6b24f4148a759ee96784cc03e","aliases":[],"active":true},
    "IMAX": {"id":"t_95a45e9416644b92a2eee53e1d37931b","groupId":"g_083571a6b24f4148a759ee96784cc03e","aliases":[],"active":true},
    "点播影院": {"id":"t_c5f64053900e4a1491e281de5bf480a4","groupId":"g_083571a6b24f4148a759ee96784cc03e","aliases":[],"active":true},
    "洗浴": {"id":"t_9fe7b91166db4483a6072d9c9cf76a93","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "洗浴中心": {"id":"t_d7cebab855be40c4b51d1f0a96b8fef3","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "澡堂": {"id":"t_8a8a5f81e6594108b6ccb36f919a5604","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "汤泉": {"id":"t_60fc5854648c43789ab6da06660b0f18","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "汗蒸": {"id":"t_1b6c81394ed54e6dac29209c8ac14479","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "汗蒸馆": {"id":"t_c51459a148074351aa17d95731a86ade","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "温泉": {"id":"t_cd17cd4e8a75482da49957cbbaaf9238","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "温泉馆": {"id":"t_04e39f8bb11544d0a6d681133d41ae84","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "水疗": {"id":"t_d17070acd9d04ec4835a300abba521ea","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "水会": {"id":"t_b6c6723fa85b47b3a1bc04676794d087","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "桑拿": {"id":"t_ab1d62663254469fb107afbb76128136","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "浴场": {"id":"t_273201449fa4418e9cec302a378b80c2","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "水疗会所": {"id":"t_3d09a4215db94b48b25b849466dfa40f","groupId":"g_870e6f2c63394ac3ad5a727bb54c1d8e","aliases":[],"active":true},
    "足疗": {"id":"t_8c3b080c1a1442188b2abe2a74700a99","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "足浴": {"id":"t_4b0ab6b003d04fe395063185f2399bf0","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "按摩": {"id":"t_c83a0a837e5144aba02c7929b521dbf6","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "推拿": {"id":"t_738b3bf9fab248e88df2105923556652","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "SPA": {"id":"t_2d914a23d7f74e2d958ec4315582a723","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "采耳": {"id":"t_4b83ae076f984aceacffb1a36c96ba93","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "养生馆": {"id":"t_f24e18a1f2db42bab72842d107399472","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "盲人按摩": {"id":"t_512a7359689d4dea98af5462b2111b23","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "头疗": {"id":"t_a09f2b54f80d4b95a7fd80563c3c5eb9","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "艾灸": {"id":"t_71ac90a115404ce7aa2fbe5ec056decb","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "拔罐": {"id":"t_a6eba164c38d4e0ba89d92452c9dc78f","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "刮痧": {"id":"t_7ba50fdb97fb4332a4ae143fdb49de44","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "经络养护": {"id":"t_c1de2d81412d48e5b1c4bfe1c786ef83","groupId":"g_74d25e86ae334e3e8200fd078a193786","aliases":[],"active":true},
    "休闲娱乐": {"id":"t_9f9d34544d624e35bc052dc9e4a16fa8","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "KTV": {"id":"t_75cb32416e894505acdb51fdb795eb4b","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "量贩KTV": {"id":"t_696cbbc047cc498a88044d9b658e8827","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "音乐房": {"id":"t_6965b50427a549c4b80f2c4935b2e4ac","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "桌游": {"id":"t_ff090a646a2043a5abd6c963bd6294b8","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "斗地主": {"id":"t_02e655ed6bcd4644bef218114f0505e9","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "棋牌室": {"id":"t_280073d87fb24c22808923a6a7d0bd0b","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "麻将馆": {"id":"t_2ccdb329db1341d1be6ea1051c2785a9","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "剧本杀": {"id":"t_115b71607ee148179193e0b9e8365fce","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "密室逃脱": {"id":"t_a223449f273e43f7bf231b0cef6a7ebc","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "狼人杀": {"id":"t_0e1aca6264a9478ba2975171e4fea233","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "轰趴": {"id":"t_d1974acec7e94849bc043399b0a1d344","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "轰趴馆": {"id":"t_977a93d0b30a435a8bab20227fbe3d25","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "团建": {"id":"t_dce379eafcb240ea8485144a2f55d761","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "聚会": {"id":"t_e7fc3e9b998247cd93b6c40a59b9f6c8","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "露天电影": {"id":"t_afb5e9ce1a1f4b4fa6f5f11abf514149","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "派对空间": {"id":"t_3825d0d85ede469d914be56311630df6","groupId":"g_82d7f1f93ef84fe5b2cc5cdb464fb5bd","aliases":[],"active":true},
    "电玩": {"id":"t_0365324d08e94f798a64cdd8385564af","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "游戏厅": {"id":"t_5dd5bd73d10e4c4587e929f271007915","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "网吧": {"id":"t_9fed05f4b270425c8c68f9b8fa81e028","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "网咖": {"id":"t_7efd8057b943483d95cfe4d26d879107","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "电竞馆": {"id":"t_d144022b5be441bc999baaf97af0532d","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "VR体验": {"id":"t_7b7da7eafea744c39bc68eacb67cb3b4","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "VR体验馆": {"id":"t_c53bb923c70c43ebae2bafa31e119221","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "电玩城": {"id":"t_6fc6b5c7900840858a258b9d815d535c","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "娃娃机": {"id":"t_fe617761dc5d417fb93158aa651016f1","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "潮玩": {"id":"t_66160e9b6b8d4f2794ddfdc386925617","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "乐园机台": {"id":"t_f812084ae1404711807899b5e9ac67e6","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "模拟赛车": {"id":"t_1103ae284c3743f68522b8d33f4257fe","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "卡丁车": {"id":"t_c352592a121344c88188c52db5d91b9c","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "保龄球": {"id":"t_c51b8f23866f4831a22955dadf4e6f43","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "台球": {"id":"t_c124337cc9c14b408953e395e276784a","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "桌球": {"id":"t_aba19e4874a848c6b7e94aa3e19817d8","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "飞镖": {"id":"t_6457d113d60d470c8a3756488a24a528","groupId":"g_8bdaff8e8cf64895a6dcf8544a44c5d3","aliases":[],"active":true},
    "酒吧": {"id":"t_c02ab76b9a1040bcbe66b32788be45c5","groupId":"g_8fdd00aa5e304e71b1f2799378dc9f31","aliases":[],"active":true},
    "清吧": {"id":"t_14e4d217afae492aaefca35a9e8106d6","groupId":"g_8fdd00aa5e304e71b1f2799378dc9f31","aliases":[],"active":true},
    "小酒馆": {"id":"t_06068cb6ba474ba5ac8773d1311e3f66","groupId":"g_8fdd00aa5e304e71b1f2799378dc9f31","aliases":[],"active":true},
    "啤酒屋": {"id":"t_631596cae88e4f2a9b8cbffcf91ffe59","groupId":"g_8fdd00aa5e304e71b1f2799378dc9f31","aliases":[],"active":true},
    "精酿": {"id":"t_151dae3907a54f6192ca5e060bd343fd","groupId":"g_8fdd00aa5e304e71b1f2799378dc9f31","aliases":[],"active":true},
    "餐酒吧": {"id":"t_2b135ccd819a4c279de62d36d3216881","groupId":"g_8fdd00aa5e304e71b1f2799378dc9f31","aliases":[],"active":true},
    "音乐酒吧": {"id":"t_8e1ff3d1f84a42c3830baa06a2ac6d2e","groupId":"g_8fdd00aa5e304e71b1f2799378dc9f31","aliases":[],"active":true},
    "夜店": {"id":"t_3f93da6396e248bb98b81c5fb20f046e","groupId":"g_8fdd00aa5e304e71b1f2799378dc9f31","aliases":[],"active":true},
    "舞厅": {"id":"t_74640d3fd9704b54b0201c3acc5e5701","groupId":"g_8fdd00aa5e304e71b1f2799378dc9f31","aliases":[],"active":true},
    "手作": {"id":"t_a67ca6150edf452c94936fa13cd1a535","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "DIY": {"id":"t_c2452b6d9aca436c9f1b6bbec2b2e36d","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "陶艺": {"id":"t_11ce52dd2bb74825a57a1f6e428d9e81","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "烘焙体验": {"id":"t_304e16fe597e4c05834738fbf35f9232","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "手工坊": {"id":"t_3d25590eeccc48839f6cd25c485b2d7e","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "银饰制作": {"id":"t_13f3f66fd3bc467699813620be2de797","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "香水调制": {"id":"t_ec0c3b3eed97459ebfed6853ef10b03a","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "香薰": {"id":"t_096474a523d0463ea170a15cf67789a8","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "蜡烛": {"id":"t_94ee9b83d8934f908f38b7da36f3a243","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "彩绘": {"id":"t_e8ac6fd804a645f59a95bdffe3882f28","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "绘画体验": {"id":"t_aa4d6895cc804bd99b6f2bf9b071b0a0","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "木工": {"id":"t_2dcdb56bedd34eaebe51bcfaea4a71c0","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "皮具": {"id":"t_fa3ebd4ae071486d8381d52e24180e3e","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "手工编织": {"id":"t_e4979953b8ba49b6b6ebe872accd53a5","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "簪花": {"id":"t_abb364adcce44f41a453651405b8eadb","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "传统工艺": {"id":"t_a83904bc071141428fa7ccb8791e6aa8","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "花艺体验": {"id":"t_c35dc4d41ad14f50836bd20c54d0e54a","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "录音棚": {"id":"t_8bc2d4c6ae8f4c3da30ba975faced991","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "排练室": {"id":"t_abb0b3896ee84dc09e9219b2f0238355","groupId":"g_1570692a132541e68fc323b666a37ac2","aliases":[],"active":true},
    "露营": {"id":"t_97eaec8e2a43405ebf460b090d7d70f2","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "营地": {"id":"t_c73297eb71844644a39fa76b9f5d1f7d","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "露营地": {"id":"t_8c997c40b1424ab09a3a6fcb755af9d3","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "野餐": {"id":"t_36b185511777446787b63249b289cae8","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "垂钓": {"id":"t_73a69a6b033d44f2a2108669f201f386","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "钓鱼": {"id":"t_866f63f1f9494303ab9f8aac4b830758","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "农家乐": {"id":"t_346c423f23fe4e6b88a21bba2276d7d7","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "采摘": {"id":"t_c8905a9fa12e4eaca0b4ac80383ad335","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "果园": {"id":"t_75cdb12a79ac4982bdd37524768443a1","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "农场": {"id":"t_0e4a95189d6744019b20aca2fb48aa31","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "牧场": {"id":"t_3a8664e53d9e4f50a1def04c3a3c3e3a","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "骑行": {"id":"t_0d6f1a3281944d95938b4bb9be7f132e","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "徒步": {"id":"t_7926017f738541a8bc2dd9f8e19d3859","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "登山": {"id":"t_56925db3f2ca49fe9b71a2c8448e572a","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "溯溪": {"id":"t_8f954d8071394010b3b4a0010342c753","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "团体拓展": {"id":"t_00cc4fa0669947eca4ad9e869debe9c9","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "户外营地": {"id":"t_a476ddf3e3504333aef25593a7a4f22a","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "烧烤营地": {"id":"t_e1e8a18fc70a46eeb41e95e73d954ec5","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "房车营地": {"id":"t_7f3996aa5ee246a0b40d1f2de4ca7c64","groupId":"g_ee4774c7d106466385e8dcfd5f532cd7","aliases":[],"active":true},
    "运动健身": {"id":"t_cb1b3f9ceb604ad7ad28150ca843691c","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "健身": {"id":"t_03198f83c3424761868e5685eefed1b0","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "健身房": {"id":"t_4349bb12ff5548868bae7c48f194d2b9","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "私教": {"id":"t_1bfcd2a8de4145fab0c9aea7ca10b685","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "瑜伽": {"id":"t_a77b1364d5814a08bde9ce45766be897","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "普拉提": {"id":"t_b5285a22c1fc43d9bb75808df2bca327","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "团操": {"id":"t_e6ad1821e3f64599a0226e920956861b","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "舞蹈健身": {"id":"t_d8ce422f575f465094fe727d34314acf","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "拳击": {"id":"t_9741ff9f2f11470791d65f3c43867fcb","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "武术": {"id":"t_23902db3256f4b69a760d7818f504752","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "搏击": {"id":"t_425c93002b004a1498b7f8fed69166fa","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "跆拳道": {"id":"t_7e506e56cf8e483ca85a316b7e2b1f56","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "柔道": {"id":"t_e25e6d114f9a453ba117cf16ebcbf080","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "体适能": {"id":"t_d12e2d9e52ed4f4c9a1be37a7ecb96a1","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "健身工作室": {"id":"t_3a7d53a7390344fda1956888be2d9ae9","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "运动中心": {"id":"t_f5e8f18522914bd3ac8d91c97371554b","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "体育馆": {"id":"t_2afa29e77f944864b34149f76334f90f","groupId":"g_0dc9f1d3f8fc4d3c849481eaf50565cf","aliases":[],"active":true},
    "球馆": {"id":"t_0b4beedf91b34636b6c4a580ad87bb0f","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "篮球": {"id":"t_289d50d34566478aa0a921ee2d8b1e3e","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "足球": {"id":"t_398ddf9e844a4e8d941ea4eadfafb570","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "羽毛球": {"id":"t_3b58a47adbd64c76b88bd13274f4652b","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "网球": {"id":"t_6cc87579ee7a45ad9d32ee20f599c576","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "乒乓球": {"id":"t_b2018655dbf54649851abe24764216c8","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "壁球": {"id":"t_797943d9b89a4d75bee0f376815d7cfe","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "棒球": {"id":"t_6a890cc308a6402bab937c447324a9e0","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "高尔夫": {"id":"t_980ebad93f994f94afb4bbb0b40865fa","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "排球": {"id":"t_20ab2c167f744eadadfeea2fe884d1d0","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "橄榄球": {"id":"t_0b2447f1c3804a84a6f98640bc5a96e0","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "匹克球": {"id":"t_584dea00aaab44ac8c3c81b627181c1e","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "高尔夫练习场": {"id":"t_f34790926d3f4bf5b7194fdb527c68be","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "笼式足球": {"id":"t_43ff6be5562444c89360ea069b577ea0","groupId":"g_cd0b9fdbac044234962799d1d55eaf19","aliases":[],"active":true},
    "游泳": {"id":"t_f205f89a914b447288f7e397920ea95b","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "游泳馆": {"id":"t_f70a5b594b0d4ad1a53dd62a5d601586","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "潜水": {"id":"t_c03b8e9b9a7b42a493ca352e862a18c7","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "冲浪": {"id":"t_c85f895fe0f84a909abe989a1ea1301d","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "皮划艇": {"id":"t_91576a6ba83e4aecadbacc0d49ce986a","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "桨板": {"id":"t_95b70a957e8e4e849a1c6b1cf129187e","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "帆船": {"id":"t_4c2b5e43ba0c4790bbc16faf6e54fa78","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "漂流": {"id":"t_6585f14512fa4dc69df5acfc6058f01d","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "滑雪": {"id":"t_1faed5328eba42cdba41e3139ab4623c","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "滑冰": {"id":"t_8240b851ac894d22a2db6012d310ef20","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "旱冰": {"id":"t_102dd7eac5ff46ad9e7635cc2e6c6add","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "轮滑": {"id":"t_c8f0cf70db8a4eeca1f0143ce7451776","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "攀岩": {"id":"t_c5230855a1fc45909ae22af848c5e846","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "蹦床": {"id":"t_8e1028735ae04ab4aa41ab725814b57e","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "马术": {"id":"t_2b273d5ac87f4ebbb5ce8609b54e424e","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "滑板": {"id":"t_bdf6cc550ee643868ac3d6ab1a540e73","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "射箭": {"id":"t_02f7871c2e8640f8af5cfe9fbea2b84d","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "飞盘": {"id":"t_b2632cbc37134b63b9a0314f68d6ed58","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "蹦极": {"id":"t_6b81b9f68b95428596eaaa9c339509be","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "跳伞": {"id":"t_5d7a488fb3c44b4ca90797b2aa1590b4","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "滑翔伞": {"id":"t_5767472dda0e4ec0b0d741806395b6a0","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "山地越野": {"id":"t_045d8b89bfc9438ea4adb39a61babc0e","groupId":"g_2802d5147fba46dbba81945a1a898cc5","aliases":[],"active":true},
    "亲子": {"id":"t_739dce61178345d785354b23322d7995","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "儿童乐园": {"id":"t_b4ae9443db32434999aa61cea5bd4305","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "亲子乐园": {"id":"t_ae38268a11e54e708fd255078b912b8a","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "淘气堡": {"id":"t_98d8c5d6e8ac488d8083ce8992781c47","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "室内乐园": {"id":"t_9635ac5486984d89a2eb228f439c3162","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "儿童游乐场": {"id":"t_777cc184efbe443bbd367e5ae1d3e84d","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "亲子农场": {"id":"t_b8a977dd10ba44f78949ea023cd60c1e","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "儿童剧": {"id":"t_8dc469acaaae491b9ee77948591b24d7","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "亲子餐厅": {"id":"t_cc4ef6d828d84fa7b8716e6992d56557","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "儿童体验馆": {"id":"t_21a67b99b8d048abb7afc2759fe261af","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "儿童职业体验": {"id":"t_1bea920a45224f958318ea3f70a97fac","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "儿童手作": {"id":"t_9f5ae78f64a649609ac014a806cb644e","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "小小运动馆": {"id":"t_29d64e0c9da1442f80abcca9951ddc68","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "亲子游乐": {"id":"t_d04068e3c23440c98366b291d83a762a","groupId":"g_52239ba57d2548c58df392309c400e2e","aliases":[],"active":true},
    "母婴": {"id":"t_f0fb09b89a704c58b24d02253db04352","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "婴儿游泳": {"id":"t_e14a1512ac52461192e5bcc3465c2e10","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "儿童理发": {"id":"t_64c8b17749464ecc82fec2ccaebed2b1","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "母婴店": {"id":"t_29a52d6238b74874952254f28b2e66b7","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "月子中心": {"id":"t_68d813fef6da48f1a7cc87824a0ac692","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "月嫂": {"id":"t_dee57fc3054b47c0ad49be1c80cd758b","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "育儿嫂": {"id":"t_6a1e5dc969fd41bfb6afac746c236461","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "产后护理": {"id":"t_3d4597b2ff85419786a82b6978f7009f","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "产后修复": {"id":"t_1dbf031ff95a43b684f2b9942d45be19","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "婴童用品": {"id":"t_962696c39cee4b5ebb7704a63272a067","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "托育": {"id":"t_2fc5e2e4be7444bda298ac98c5d2b824","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "早教": {"id":"t_9a2511f1e3c54580b8ffa1477cdc68ec","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "亲子摄影": {"id":"t_5619a0c4318749b3935b55d9af488229","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "新生儿摄影": {"id":"t_9c86b357ad5f4edeac85c7aba961d8be","groupId":"g_43c73dfed9fc44f28b5a5e501d3dc775","aliases":[],"active":true},
    "美发": {"id":"t_d8a4b9c6b9744103a84756bef4aecf80","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "理发店": {"id":"t_83e111d3b63142aca262b7998a2a2627","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "理发": {"id":"t_e507b502a25a45fdb4d04c495c0ed59d","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "发型设计": {"id":"t_5948e5df60c04f5c89db84abae329842","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "染发": {"id":"t_5ec9a9bcd6424babad8b0449bb41f381","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "烫发": {"id":"t_1105d6250d9d42beace69358a47e6c0d","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "养发": {"id":"t_122ab6caa0d74f8da9afbc0854af5ae8","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "护发": {"id":"t_75d2366b7dcf4f159b851b256190a4e4","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "假发": {"id":"t_4392f261755842ff91f5113764e37251","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "接发": {"id":"t_f88c2fabcda144d294475babdc08ea0f","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "男士理发": {"id":"t_93deb25d1ac34403a92c20c2158faddb","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "头皮护理": {"id":"t_4799f4f5f5a54ce49aae4395b151944c","groupId":"g_dc7dec12dc47425f8a1448925d572ea1","aliases":[],"active":true},
    "丽人": {"id":"t_09af4dc7fc374ca98d788f6321096cbd","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "美业": {"id":"t_43b3caf6cb9049fb8f2f2913947d6021","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "美容": {"id":"t_4f7024c21f8a4b63a78833b3be029f45","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "美容院": {"id":"t_2a303fbac87447848d93d07f7429f8bc","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "美甲": {"id":"t_ffabdacef9a046d7adf65649a4fd5d89","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "美睫": {"id":"t_ec7ec52a04b24c2abca85d2e5bff0bd1","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "美妆": {"id":"t_43d6b68482984b169b5aa3b14eb0359d","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "化妆": {"id":"t_1f2dbbff28e54f089e1c37b7dfeaf11a","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "皮肤管理": {"id":"t_3d6d287043254ae3bf9475d744023b0c","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "美体": {"id":"t_7cece3562fee4f83ba64558892fb84a5","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "脱毛": {"id":"t_49cdcd1ff7ab4612acc373e3dfa1d090","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "纹绣": {"id":"t_e41b50f8433a4a99979584ceef991740","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "美瞳线": {"id":"t_6cb015676a2145049c2d9daaa70464ef","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "形象设计": {"id":"t_4d2f1022c24745c2b4e9ef60eab67700","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "彩妆": {"id":"t_8e1b03851962405c9853aff1fce28e95","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "形象管理": {"id":"t_a22639ccb5024722bd6ea2f11908f627","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "美容美体": {"id":"t_af94dcb62ee942b5b755d79cded0c83c","groupId":"g_6cc8a4855cc646d6832d812e5d078ba6","aliases":[],"active":true},
    "结婚": {"id":"t_06b539ab4bd6413da8cfeec2dc113bde","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "婚庆": {"id":"t_431e8a8fd75b49e8a559dbdb42cb7da8","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "婚礼": {"id":"t_4eb4a6e880a04c3cac5694e85d9021e9","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "婚宴": {"id":"t_958cffa3539e409b96f633a004ad7ba2","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "婚礼策划": {"id":"t_3e4aa540e93b4c129d95ac01a11d197c","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "婚礼堂": {"id":"t_73a52c1b2cbe498ea6b27e6b0cb3e973","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "婚车": {"id":"t_a265a835e8eb468eaf47e2fa2947b17f","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "新娘跟妆": {"id":"t_ee3e47d434d34fd4a2e15d6a7b0120aa","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "婚礼主持": {"id":"t_45bdd5b66ead48eba985bd93a744ef4e","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "婚礼布置": {"id":"t_d10b20cda4164bd6917192b33bec777b","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "礼服租赁": {"id":"t_efd3de92e5bc4018937b20843b3953a2","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "婚纱礼服": {"id":"t_36f5023f62114cf895aca634ead30c9e","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "西装定制": {"id":"t_03afc14cb58d4bf69b7ba1745d5e66d1","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "喜糖": {"id":"t_d0f283b865f04409abe801aed3b03b16","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "婚戒": {"id":"t_45086e8ec44d4bd29a8373b538730cc1","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "珠宝定制": {"id":"t_e84e60dbe29247ab94fb5322f75e9004","groupId":"g_983cfe5cc10f47c4b1ec38f6b4cefec0","aliases":[],"active":true},
    "摄影": {"id":"t_2071ad70f9364a98ac7c74eafaec097f","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "写真": {"id":"t_ea0024b48fe940c4856fa00075043a00","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "婚纱摄影": {"id":"t_cee9004af3694350a3880aee7137b9e1","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "旅拍": {"id":"t_4fa6dd8adbe74b338f8487a76dd55120","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "儿童摄影": {"id":"t_27f06a7699b34e9d9bab964053bae017","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "全家福": {"id":"t_ee143602f3014388956dce006a0ae51f","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "证件照": {"id":"t_6175f8bfe2ea40ada86d52a6eda225e1","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "商业摄影": {"id":"t_4f3eec2fa1cf4df9ae1ce250132dfe66","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "拍照": {"id":"t_f9f30c8424ca4a51944f4a4fb062710f","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "自助照相馆": {"id":"t_21090b72250543c1b01cbe4656962515","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "汉服写真": {"id":"t_220a51874d9241a1a9d571cd45f31ca9","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "古装写真": {"id":"t_5a6072a3c5c74d4b866893fc32d752c7","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "摄像": {"id":"t_0e47729fe0dd4d3fb8b4e220c37fd50c","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "跟拍": {"id":"t_7520b9d61648410f97df761385d890fa","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "影棚租赁": {"id":"t_2d70d8e0353f4bd9aaf98f2dc427b52d","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "航拍": {"id":"t_724d2483545f4a2c9c068365ff1d486d","groupId":"g_664fa1bfba414b00afbe519c957c2d20","aliases":[],"active":true},
    "教育培训": {"id":"t_ecec9202b66b445f9889f02554c9cecd","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "教育": {"id":"t_61a5949fa751453495c40a92fd756522","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "培训": {"id":"t_0889518aada54ef0a690833e6df04cd6","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "成人教育": {"id":"t_288c3e5a23fb4da09c26633a9a15a984","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "职业培训": {"id":"t_3c1bcd26aee74dea908f2e1369953bc7","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "职业技能": {"id":"t_999852d2c4ee495bb18c7efb1a03129e","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "语言培训": {"id":"t_104126b4c39b445ead9bfa750030339f","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "外语": {"id":"t_5b2d901f683c4af5a66666f265d9bc3a","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "编程培训": {"id":"t_f6e6d1c9311348df866a0798598a9670","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "会计培训": {"id":"t_18453c62ab8948398ccd0570d642121b","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "留学咨询": {"id":"t_4a82630c82bf467b8bdd6b35b33d04ad","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "学习中心": {"id":"t_3fc27bca91974b498b359b9bcf20f898","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "培训机构": {"id":"t_8ab1bb2c0b0a4de4b981541417a5df24","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "自习室": {"id":"t_12ffba0214f049faa3da2b25da64e417","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "共享自习室": {"id":"t_d09ee50ebf2240aeb073051ffc2d79d9","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "阅读空间": {"id":"t_a40fe93c3e104cdb8c2d7b89309150eb","groupId":"g_c279d5521b144980a79f1262c065371f","aliases":[],"active":true},
    "艺术培训": {"id":"t_3905d9945dfc4a67b6f00947edcef38b","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "音乐培训": {"id":"t_e66a02cf1e384a09b8f91751e623e832","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "声乐": {"id":"t_6ed7745a9a6e4266b28b6ba7180650d4","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "乐器": {"id":"t_cdbc0cc73c7a48ff8f2b53067fabd01a","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "钢琴": {"id":"t_c3bc080e7556448aa1e645d8a2e70df3","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "舞蹈": {"id":"t_6dbf483b38b7454f9f67560d82fb4db9","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "美术": {"id":"t_eb0a90afab5245d0a37965ca44230558","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "书法": {"id":"t_2001ce4fa29b4a6693ce0f64f8166b27","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "围棋": {"id":"t_c29dfd79aaa445d7a9755409a0f9e4a5","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "国象": {"id":"t_be00664e344848b3a591f8f55574546c","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "机器人": {"id":"t_6506d6d1c56343c5aab4181a8ff55ea6","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "科创": {"id":"t_77bc65004c33405da6b734ce5e599f8b","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "素质教育": {"id":"t_e00f9a316d5540839e27bf108c111a3d","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "体育培训": {"id":"t_461a1bc8c1734a538ea1abba6d031f2b","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "少儿运动": {"id":"t_5d5e5895c71640b9ba3ea8553f3c7e7c","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "夏令营": {"id":"t_94bf1b98a60d4938bfbee62939d240a6","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "冬令营": {"id":"t_513cd505bdf849a5a8df65cafd466d00","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "研学营": {"id":"t_521cf0f1b4ee4a4bb444830da4795c8f","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "茶艺": {"id":"t_504ae2d45a3d4807bdad46c091263949","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "插花": {"id":"t_bc8a4f3af0e54ddf815974b6d16227f4","groupId":"g_b150f687d962449cab1b2dd2339a6a38","aliases":[],"active":true},
    "宠物": {"id":"t_790f1c6da5ed4ccba0b3a1fd6727edd0","groupId":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "宠物店": {"id":"t_3dee1e718b4f4156bf10bb1b0a0c8240","groupId":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "宠物洗护": {"id":"t_1c74b1e1169d4fd3a33569191aebbc71","groupId":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "宠物美容": {"id":"t_54c83aa9d3ab47ae8624df0a3d7a2ca4","groupId":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "宠物寄养": {"id":"t_8998013e945f4d57992ff0d9764529e7","groupId":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "猫咖": {"id":"t_18c8722a13f74c2eb4d7dc0fcfdcf30b","groupId":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "狗咖": {"id":"t_1ebfda2b99a14c90b0d4aa075e52abc6","groupId":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "宠物训练": {"id":"t_781ff8b8823d4462814bc00bf6e386e9","groupId":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "宠物用品": {"id":"t_9bdf88cbc82d43d5bb1df558b4fe295c","groupId":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "宠物摄影": {"id":"t_7a2c6130761647708b71989478cada2a","groupId":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "宠物乐园": {"id":"t_66eb0bb9c597494684768a5503d7a254","groupId":"g_e64ee26e9b6a4dbebb6ee96dc0e5f93d","aliases":[],"active":true},
    "汽车服务": {"id":"t_4509f6af52354ca38cc21d00219e9ed8","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "汽车养护": {"id":"t_2a3a1f47948448b99362476baf3f6ea3","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "洗车": {"id":"t_ea4c6021d4b143dc82b00e4dfc2aa138","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "精洗": {"id":"t_86cd020216b7417b85d0a931ddb8e5bd","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "汽车美容": {"id":"t_07e95dfbd72e47a9879e59adc86d5a8d","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "镀膜": {"id":"t_b681d8faa27c4423b43f718424931d3b","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "贴膜": {"id":"t_d2984a0feda240a7b26f8f5c176531e2","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "改色": {"id":"t_19d9462604fd4d82b48471b53cf8c2b3","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "汽车维修": {"id":"t_50c3addda72e4f88b2f6ac3996028253","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "保养": {"id":"t_3173aef841e74d278d57c87b39ba3b10","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "轮胎": {"id":"t_982a7f5685004853a250f6f4bd44b4ad","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "钣喷": {"id":"t_b402b652b50948f38f679c9e4410a5ba","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "汽车装饰": {"id":"t_bc61dba4acde4e7f8a53c89eb8b28f4d","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "汽车音响": {"id":"t_d05b6006ae9448b68d4db20b5c4d9011","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "汽配": {"id":"t_713d3c300739471b9256b0ba68d71fe7","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "汽车检测": {"id":"t_16db3c73c88c43b3893e71e8eedfc6f6","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "充电站": {"id":"t_05b6326ed9ec446c936fb5f459d14d6d","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "加油站": {"id":"t_120871d548244374be268ac4203fb5be","groupId":"g_9fd5a1247b9b429eace0303019394d91","aliases":[],"active":true},
    "交通出行": {"id":"t_8daadf550b1544e2bf658cd009cb0109","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "租车": {"id":"t_788c35cd86684feba3d163f41ca4a316","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "租车行": {"id":"t_b137791256f848a3a082e7f30a26588b","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "接送机": {"id":"t_0c6ca54890d5470ca17e2d9780359df5","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "包车": {"id":"t_07a1e3daccb648eaa5f6119768a2f323","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "旅游巴士": {"id":"t_f50bf1c16bb34909b86af6a8d3d5a26f","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "代驾": {"id":"t_12daab2dd3fa4f92b78576f8e6543b1c","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "停车场": {"id":"t_c0adcb6057c8468aad5b94fb7eabd880","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "机场服务": {"id":"t_c0975fbb9a58468ba7585658699caa04","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "接驳车": {"id":"t_ccfba4ba3c9e4abf9fca04245ee0a593","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "客运": {"id":"t_15dc21bccb6c477f974d81ba465b88dd","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "轮渡": {"id":"t_c95e75f5a790451c9412866388a7d4de","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "船票": {"id":"t_31343f201bfb406c80d65b2c5dbbfabb","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "观光车": {"id":"t_29ab7f16fef74a67beeb332d8a050c5a","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "自行车租赁": {"id":"t_493b01e241244a98ae88e7a0d33e170a","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "电动车租赁": {"id":"t_0731198a4d4c4d0a88819ab3e75761ca","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "摩托车服务": {"id":"t_0df2a495dad7485c8a5c49c1d11626ac","groupId":"g_bda4f451891849e4ae16cc5c84b9eab5","aliases":[],"active":true},
    "汽车销售": {"id":"t_aa1a3b1deb4c43f082a55e64a92d4f09","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "新车": {"id":"t_41428a55a34541848f82e02fba30ef57","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "二手车": {"id":"t_185e21094a054b97bb35e84a63d35c95","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "车展": {"id":"t_a90643274a0d4fa0bdcebc75ee76fb71","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "试驾": {"id":"t_0d954c334f774c098cec8c07c019ce3b","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "新能源汽车": {"id":"t_b588d681258e4d0a88d19c6aa7e3e19b","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "4S店": {"id":"t_74cc958d37e54c2596d864055abe8a7d","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "摩托车": {"id":"t_9f3ad3bb23514629b9fceaaf5b985424","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "电动车": {"id":"t_5024ad8c44664243be02c79e535777a8","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "自行车": {"id":"t_0ebc0c53eebd4337838bfe6d137cd25d","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "驾校": {"id":"t_7dc81ff588984f3eb8d75a3edbee9f96","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "驾培": {"id":"t_3c125ab50ed740289992f923d54cabc6","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "陪练": {"id":"t_2eff127de6e447b18a9cec0d04aeb924","groupId":"g_5843257ed89c45019415dede9d027f04","aliases":[],"active":true},
    "家政": {"id":"t_5115b8d593c94bbf9343dd8eed021171","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "到家服务": {"id":"t_1ce8bb0c71f74de5bd981ab4bfc3ca00","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "保洁": {"id":"t_8e8c277138de41d9a81f60b01acc1cf5","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "开荒保洁": {"id":"t_b2b8870cd5fc4437b48df5dd3a8bea0d","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "深度保洁": {"id":"t_8de00f460b5b4e1f8bd3099c16909cf2","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "日常保洁": {"id":"t_62ca3abd11bf42ce8b349548de58f243","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "家电清洗": {"id":"t_9d466fca7bb04bb8b36b288e3101d063","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "油烟机清洗": {"id":"t_4543489d3f5b4bcb8221bc75347e59f1","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "空调清洗": {"id":"t_053a87d905da43ef9c330f6d3d55e5a5","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "沙发清洗": {"id":"t_ebe9f21daadb4c3287733b59b769f374","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "收纳整理": {"id":"t_9dc7a9df55eb4a51b09d827f5c86ef87","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "保姆": {"id":"t_30aaf0e2bc76406c8396099657dbfe5c","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "陪护": {"id":"t_9ce1f76cb38448abb22492dc60e75e49","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "家居清洁": {"id":"t_c2f9cfe24a23483cb30f54d19d682699","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "灭虫": {"id":"t_8164f1a92b1349eba9e591273812a879","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "除螨": {"id":"t_620abe1fc5494cfc923dc5d31b373787","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "空气治理": {"id":"t_139a95bdefff4f4197febd395aac46d4","groupId":"g_257588183b1847e09da371f7ce106be9","aliases":[],"active":true},
    "维修": {"id":"t_8e32f5f9281248358b56e1779a2d2235","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "家电维修": {"id":"t_c26b383b3ac445fd87e656f347679038","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "手机维修": {"id":"t_0b624ab74d354e608bc17f920dfff047","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "电脑维修": {"id":"t_f737c3a4a0fa460a98e3e376d3ca6bb6","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "数码维修": {"id":"t_07b766a455b14b60b0dd7f42b2236fb1","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "家具维修": {"id":"t_41d880c45a2746acb4caec6e47d8a073","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "水电维修": {"id":"t_dcb37d9fe9c346208f75efb07234ff8c","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "上门安装": {"id":"t_20f943b2afd8460a891fef8002385521","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "管道疏通": {"id":"t_55c5a1e9f70f4c1f8bed83feebb1bf34","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "家居维修": {"id":"t_41f70830fc514736948916959603c50e","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "门窗维修": {"id":"t_ccf0a2267acb4f7a94f477cff09f2c18","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "防水补漏": {"id":"t_028fc353dc8c4af987f74338de136e92","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "钟表维修": {"id":"t_2fc1fb799f184809bdf0156b47e8ade1","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "皮具维修": {"id":"t_0dc7e84c67814f999c8694db70f07d68","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "灯具安装": {"id":"t_06f144fd27de4b14b70d2990cddbb970","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "锁具服务": {"id":"t_040616eab5a348a8bc5945dc3fca1c3d","groupId":"g_dcbb4c32651e4e00a3f48b6ba63b2dfd","aliases":[],"active":true},
    "生活服务": {"id":"t_c9eb79b3fa9b4698a410569660861e8c","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "便民服务": {"id":"t_139961d94d9c4e61b6bde3f44a173b71","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "搬家": {"id":"t_3f75b323ed224debb1496eb631a47635","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "搬家公司": {"id":"t_8ee8a864b58842bf8838a3b3a3b32d2c","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "货运": {"id":"t_66f344aed85d415b9d23d048af3c3a6b","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "快递": {"id":"t_9e20d2f6e4ed472da231cb2dab380a01","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "同城配送": {"id":"t_81a137a19a75444292b2489829040b44","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "行李寄存": {"id":"t_6011a8ba8ce74bbea43f6bc695b7005a","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "仓储": {"id":"t_fc61909375a4492e920e03aa2cb02d6d","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "自助仓": {"id":"t_81588addf2a84a8593247b671a7ba17b","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "洗衣": {"id":"t_956ab9f1509f4bf3911453074a4744de","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "干洗": {"id":"t_9c4321884b1c483e9cc26b0d8cf94cc5","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "洗鞋": {"id":"t_0145a5646d5b4b8f8212ef943e5fea69","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "修鞋": {"id":"t_4ff43f408d0c49eb87df0760c9cb6064","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "奢侈品养护": {"id":"t_08cbf7fa7e4745e9bac71e8527779e23","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "裁缝": {"id":"t_2d360d990da340fda5c311b2cde6609c","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "衣物织补": {"id":"t_bed0ae822fbe45a3b2c071a4ea8f66da","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "回收": {"id":"t_a59097f4e6da476993a9df5303ae319e","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "旧物回收": {"id":"t_58b767f65544487fb8cbedd6f3232925","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "二手回收": {"id":"t_a3c2ff0c084240089fc6d453f39464c5","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "跑腿": {"id":"t_4ed9448ac8614cabb67121a989c82525","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "打印": {"id":"t_fed9f3800d5947d4aa527319bd1b2413","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "复印": {"id":"t_f6678c0e5ad6438ba0480d6fce7158cc","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "图文快印": {"id":"t_0065bd6248bb4630add20948ccf855f9","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "手机贴膜": {"id":"t_7571bb1122d94e8aa1bf9d6f228ccf0e","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "租赁": {"id":"t_e85ef4f33acd4c5bace06ac2ee1183a3","groupId":"g_5b251b76629d4de0ba5a6bc7a3254f73","aliases":[],"active":true},
    "家装": {"id":"t_5dca227e85f94d57993a62d060ea8009","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "装修": {"id":"t_5050d216592849698feb4143c161d75c","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "装饰设计": {"id":"t_a0dd4caa9c1c45c498ae17b3e33aebe2","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "全屋定制": {"id":"t_9bcbd60da0d54da383d76383e647bcef","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "软装": {"id":"t_7b4ef75d135c4c39b5df63e76c186923","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "局部改造": {"id":"t_75314df9b2a44700bdfee768fee6547e","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "设计工作室": {"id":"t_52f6077c070945318a6f19dc2f93472d","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "建材": {"id":"t_097ae2727cf7460db8e219dbc1c4384b","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "瓷砖": {"id":"t_5579e752d49e4429a872715d7cdd33ff","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "地板": {"id":"t_a1e27b432f834b9096ca16a143d68b3a","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "门窗": {"id":"t_199e2a8b19a3458696a4304dcb821ad7","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "橱柜": {"id":"t_081b8d1cd14d4fd4a5fd0f1e6cf2da36","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "卫浴": {"id":"t_502760cd43fd4464929140b055a94121","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "厨卫": {"id":"t_7d35f7d1fe784725866c1cee16aec2b1","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "五金": {"id":"t_968f783dec7b480abe9dd93f0a0cf66e","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "墙面": {"id":"t_963aad02eba04b69a4a9b9a5893d2997","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "涂料": {"id":"t_a5a179b406524a0e9ae90d863957d205","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "智能家居": {"id":"t_ddee82eba85b42bd97557ca8d8bc80de","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "施工监理": {"id":"t_57fd0b6ac63148dbb599dabd1a41b681","groupId":"g_c532e4248dd34c1abf7762251be5025e","aliases":[],"active":true},
    "家居": {"id":"t_fc157d5cdf734f2da8175c564867c4e3","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "家具": {"id":"t_bed9e80deb354b36b8606cafbe10ab54","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "家电": {"id":"t_4877a10f249546ca84b523d8bb9c012a","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "床垫": {"id":"t_ec638c2fac3d452fa5b111036e5f34d0","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "沙发": {"id":"t_d6ed479218a84a6485f3a0543323080b","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "桌椅": {"id":"t_60d48221d8f24181a21d02c746f11f32","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "窗帘": {"id":"t_01ba5208cf4d41c6b93cf897e255b48b","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "灯饰": {"id":"t_99fef01b8340419c8dc2095fee5e60af","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "家纺": {"id":"t_a43b095dd4ae4a7bb3263936e62a9ed3","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "床品": {"id":"t_6d7f991d13194149bbb408725315e373","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "装饰画": {"id":"t_97bf76cd8df7490b947b52bffcf5be72","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "家居卖场": {"id":"t_139d9fec131a4d2998929e5f7b3ecf41","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "厨电": {"id":"t_e1e851db96594adf8974665ab6eee93f","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "办公家具": {"id":"t_8f59878ef4444074821b2ac94c0d3cf9","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "园艺": {"id":"t_a3479889815e4c379ffbd4f06051af43","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "花卉": {"id":"t_8108e43eb8914d23a4d0fc4d2e56d694","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "绿植": {"id":"t_6f62a516b3f14b2f8d168df421885288","groupId":"g_f8ec914734af4621a2f8957d6910c326","aliases":[],"active":true},
    "购物": {"id":"t_40a20035c7ca4b30bd1ab613348821ab","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "零售": {"id":"t_6b9c8b99064b4e278cc8e908841ef822","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "商圈": {"id":"t_142196694df04e2d8d71f4bd5e92f39d","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "商场": {"id":"t_536c75f240b1439d80c0d045d0e9b1a3","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "购物中心": {"id":"t_2e8f02f96e71453db8b71a38a842707a","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "百货": {"id":"t_69e48ae897d744968f400cbef1a7feab","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "奥特莱斯": {"id":"t_ac65987ac9544ef0a9b0174d57a4f0c7","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "步行街": {"id":"t_bf66635caf8f46c08e310cffb37aad19","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "夜市": {"id":"t_9ca385d394034059aee492abf3fe71aa","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "市集": {"id":"t_b1b8c2f9db694d9baed28c092446e6e0","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "服饰": {"id":"t_a9e79587406d42b8a8b50e492a8aada0","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "服装": {"id":"t_43942403daaf44f7918c50d269112c55","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "鞋靴": {"id":"t_5c0289da50f84ed5b095cc8d8c2a5f7d","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "箱包": {"id":"t_c36af5794421426ea81ad8447d5d1334","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "童装": {"id":"t_0ea3bae0c1624d51b6cbb45bcc6d1ef7","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "运动用品": {"id":"t_1ccde7aa02ee46b48bf0ac2feba80152","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "户外用品": {"id":"t_4f5ab43bd1a74e608b5e2b07d17bcfb1","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "饰品": {"id":"t_5e146c9e88304c719ac78c800ddf78be","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "珠宝": {"id":"t_44f2fd7960f14566bb476d965dd58a5d","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "黄金": {"id":"t_fd682f1e2a2c41b0849db61d86072e68","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "钟表": {"id":"t_5525cd6f8f864b1099d7707407dee8aa","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "眼镜": {"id":"t_f3d46629f367403cac75ae217e87040b","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "验光配镜": {"id":"t_848e7da5ad6b48b48725346154e8abf0","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "美妆店": {"id":"t_0752ebd47fe241eb9f8884334de4c93c","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "护肤品": {"id":"t_5bea51f8e9df4c31a1faadad9046351c","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "香水": {"id":"t_9f86005ebe034a88abb4d1f8ccb6638b","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "潮牌": {"id":"t_c77326a6700b4acf8e28ceadeaf2922f","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "集合店": {"id":"t_ac1ea43f6c63447f8a17c7f9827f56a1","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "折扣店": {"id":"t_9fca1f8eaa91407da3591b19cad096f7","groupId":"g_a47287e278df4142a28a7a83a1a76409","aliases":[],"active":true},
    "数码": {"id":"t_3d5e94d9369e451e86bbd5fa1295543c","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "手机": {"id":"t_55d1c34f65ab4f889adbe157c88dbfdb","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "电脑": {"id":"t_3c79fbb0631f471fa2ca525766cebe03","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "摄影器材": {"id":"t_da9c558875bb4bd4b3c05e16f5bdeff7","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "耳机": {"id":"t_b59c7056488842e0ab021a8071cf92c3","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "通讯": {"id":"t_e546ef5b51d34353ab68ea7eca5c7895","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "数码体验店": {"id":"t_34ca294378224a249eb3ace883c7a566","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "书店": {"id":"t_60ad501db951417087d6f20013d9dcf6","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "文具": {"id":"t_43cc2ea913cc4005a96fdebed366e8f4","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "玩具": {"id":"t_8686bb39f8b146e1902862cffbd5586b","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "漫画": {"id":"t_7aa460b9438c454eaee3ac335258d191","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "潮玩店": {"id":"t_9cc4982ef38442169705cbac45f85fad","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "模型店": {"id":"t_502caa6970dc4a3a9a4ce0088b95a638","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "乐器店": {"id":"t_3e2bdbeba0bf4f06b5d2f50e3f4d288f","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "礼品": {"id":"t_262f0a3774474b1582e142a8d8caeadf","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "文创": {"id":"t_d9dbfeecf99e4afe90e53df66b9d2710","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "印章": {"id":"t_479ac4d5e857489c9b66fbe302d6ceec","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "花店": {"id":"t_385deac953f447e990ecc5c0337a5eb2","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "鲜花": {"id":"t_1f27d47fa5a34a57abe8b84e00904028","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "花艺": {"id":"t_9149b0011eb44763a2f038cf2287ec37","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "气球": {"id":"t_3b653e0b583748c7b06c066d578a655c","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "派对用品": {"id":"t_02c523cbffe54096a049a480cbbd2c8c","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "纪念品": {"id":"t_c2361c7633934dfbbc15886401011da5","groupId":"g_051bdf8a02984fc58bfa98d8e69742ed","aliases":[],"active":true},
    "医疗健康": {"id":"t_87bec0397add409b9a974b028527fa02","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "医疗": {"id":"t_2db4ab1c7ff140fea9b0d9a1a33b6e10","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "体检": {"id":"t_e51a02917c464792b9b1233352712169","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "口腔": {"id":"t_eba68aef2d2b495f9da63bf5d50a3f6d","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "牙科": {"id":"t_393d05eee6f648909e53c548b5f37427","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "眼科": {"id":"t_f3cd61d4cfe240d49df869dc9c91c83b","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "中医": {"id":"t_fcd08066d23c433397c0ad3e399a48ac","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "医院": {"id":"t_f8e294f9a6304be587b451f5bbedd61a","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "诊所": {"id":"t_0f342d5deb0647469d5e2e64711fa180","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "医美": {"id":"t_bd30c28788fb4f27a9c0a2cb27a2832d","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "医疗美容": {"id":"t_611d144aa8194bdabf87f5fb24305da7","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "药房": {"id":"t_61cb239858584df0bf97ba466e146f82","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "药店": {"id":"t_c960b86b50a74ba4afa1a7a50c6c2336","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "康复": {"id":"t_95f87c0b44f849f892d8e19e702cb42e","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "护理": {"id":"t_34fc0652a1654b85b59e8b6fe930e45a","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "助听器": {"id":"t_2a6756be7bc04159a90aa2b2ecc9f93a","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "心理咨询": {"id":"t_b8dfecab38c14474b4f44b5c816a1087","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "健康管理": {"id":"t_7a77773014de4f61bed293cf5ccf5885","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "养老": {"id":"t_d95a2dd6f57b49b88dc5a7b92b2dc1de","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "养老院": {"id":"t_d5477b4931b147e0bb82e45fe11a525a","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "宠物医院": {"id":"t_a4f5b8c2208240078b0e216832e2bfc0","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "动物诊疗": {"id":"t_d32070d85ca54d2689ac36ff947ffaa9","groupId":"g_9356f7c9e6484ea8ae3e68a8be6a479b","aliases":[],"active":true},
    "房产": {"id":"t_4c734de6be1640c08cca31176d65197f","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "房地产": {"id":"t_a90dbc007bb0449c8b06e27bec316d2f","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "新房": {"id":"t_2278f1804ec64dbca24ec6eaa14baffb","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "二手房": {"id":"t_c035bb967ec245dda7ca5eacb640e459","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "租房": {"id":"t_7d7fa9b59b324a30a848c7be7166ef95","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "公寓出租": {"id":"t_28f94f299d8d43758051675dd1529ae8","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "房屋中介": {"id":"t_53c638a12e1c48b684be897a1f7d4759","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "商铺出租": {"id":"t_9a1c469e66b94b6fb71b6190b4bb2d09","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "联合办公": {"id":"t_18917586e16d4952af7f8265194bcb32","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "共享办公": {"id":"t_e994e4c799d84e758f024c6510a79dcc","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "会议室出租": {"id":"t_fe52c5337edb41ffa15494eee1366b5e","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "场地租赁": {"id":"t_e5fae011f5fb4a7984f764e5e1dc3389","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "展馆租赁": {"id":"t_cbdc82543ff043f1bbf3bf29dae93d56","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "产业园": {"id":"t_e86323bc8c4e41c2afaffe98ce101076","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "商务中心": {"id":"t_d6f66cab65d1434298c1b94dbf2aabbf","groupId":"g_a4a8b7441b144ce4a5d7cb14fc5e5458","aliases":[],"active":true},
    "商务服务": {"id":"t_70fb1cf4f9ea40539e617c016913753b","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true},
    "会展服务": {"id":"t_05b6c9da652540fb90d0cf35d3275292","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true},
    "活动策划": {"id":"t_01db18cde86040c8a38302b6c0945a68","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true},
    "广告制作": {"id":"t_08da0cdb75e44400b59c3303eacc8a65","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true},
    "印刷": {"id":"t_fbf440a1cddd4951879dec9e6bc82288","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true},
    "企业服务": {"id":"t_78c8054ab12946acbd60f2b28ed145d3","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true},
    "园区服务": {"id":"t_65f9c45d0d5348148fe777bc70ff8e21","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true},
    "餐饮配送": {"id":"t_206e0b2050264feba7c972f69a28a9a1","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true},
    "社区服务": {"id":"t_b397304b60d14516b21be87c7dfd3d97","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true},
    "公共服务": {"id":"t_bb16c844be8e4425b80c02644a3b74cb","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true},
    "本地向导": {"id":"t_6a4cbd2d2edb41dcb0b80c072ec3097c","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true},
    "其他综合服务": {"id":"t_34561a9cb3b94c80be3bdc94a59435d5","groupId":"g_56e755effec247c89ff4f4897e80ca04","aliases":[],"active":true}
  },
  legacy:{
    "hotpot": "t_465422b0007e4b2bbd4f5b2a4eb07cce",
    "bbq": "t_f6c158cc0b3c4512bb3388242e02777b",
    "chinese_restaurant": "t_83b18ee158484fa6987b06b04dd6d411",
    "cafe_drinks": "t_bc7d761e3eef43dfb5b90b7d21873f19",
    "bathhouse": "t_d7cebab855be40c4b51d1f0a96b8fef3",
    "ktv": "t_75cb32416e894505acdb51fdb795eb4b",
    "billiards": "t_c124337cc9c14b408953e395e276784a",
    "board_games": "t_280073d87fb24c22808923a6a7d0bd0b",
    "hotel": "t_4e3318ec33a44dea9e9eb8b0cecc3c79"
  }
}};

const profiles = new Map(industries);
export const catalog = [];
export const catalogIdentity = {version:0,sourceSha256:"",groups:{},tags:{},legacy:{}};
export const genericDemo = {id:"demo-overview",name:"通用展示（已授权测试占位）",
  slots:["general"],ms:5000,applicable:[]};

export function configureCatalog(payload) {
  if (!payload || Object.keys(payload).sort().join(",")!=="catalog,catalogVersion,identity")
    throw Error("目录响应字段不正确");
  const {catalogVersion,catalog:rows,identity} = payload;
  if (catalogVersion<1 || !/^[0-9a-f]{64}$/.test(identity?.sourceSha256))
    throw Error("目录版本或摘要不正确");
  if (!Number.isInteger(catalogVersion) || catalogVersion!==identity?.version || !Array.isArray(rows) || !rows.length)
    throw Error("行业目录版本或结构不正确");
  const legacy = new Map(Object.entries(identity.legacy).map(([key,id])=>[id,key]));
  const next = new Map();
  const seen = new Set();
  const styles = {ask:"问答",rule:"规则说明",detail:"细节展示",price:"价格说明",scene:"到店场景"};
  for (const {group,tags,hook,guide,style} of rows) {
    for (const tag of tags) {
      const entry = identity.tags[tag], parent = identity.groups[group];
      if (!entry?.id || !parent?.id || entry.groupId!==parent.id || seen.has(entry.id))
        throw Error("行业身份缺失、重复或分组错误");
      seen.add(entry.id);
      const category = legacy.get(entry.id) || entry.id;
      const existing = profiles.has(category) ? structuredClone(profiles.get(category)) : null;
      const config = existing || {
        mark:tag[0], aliases:[], example:"江城"+tag,
        categories:[{id:"general",label:"已授权素材",shortLabel:"已授权素材",keywords:[]}],
        empty:"尚无适配素材，可先添加本店已授权照片。",
        rights:"确认本店拥有商用授权，不含顾客、私密空间或个人信息，参考素材不用于生成。",
        review:"独立审片请核对"+guide+"。双审通过并交付后可下载。",
        batch:[]
      };
      const copy = hook.includes("锅底") && !config.categories.some(c=>c.id==="pot")
        ? {hook:"到店体验有哪些亮点？",guide:"环境、特色项目、价目表与使用限制"} : {hook,guide};
      Object.assign(config,{group,tag,style,name:tag,...copy,
        aliases:[...config.aliases,...entry.aliases,...parent.aliases],
        active:entry.active===true && parent.active===true,
        tagId:entry.id,groupId:parent.id,catalogVersion,
        selling:copy.hook+" · "+styles[style]+(config.selling ? " · "+config.selling : ""),
        hint:copy.guide+(config.hint ? "。"+config.hint : "")});
      for (const template of config.batch) template.applicable = [category];
      next.set(category,config);
    }
  }
  industries.clear();
  for (const [key,value] of next) industries.set(key,value);
  catalogIdentity.version = catalogVersion;
  catalogIdentity.sourceSha256 = identity.sourceSha256;
  catalogIdentity.groups = identity.groups;
  catalogIdentity.tags = identity.tags;
  catalogIdentity.legacy = identity.legacy;
  catalog.splice(0,catalog.length,...rows);
  genericDemo.applicable = [...industries].filter(([,c])=>c.active && !c.batch.length).map(([id])=>id);
}
// Browser startup must wait for the authenticated response, including in explicit mock mode.
// Node-only logic tests use the offline fixture without a DOM.
if (typeof window==="undefined") configureCatalog(catalogFixture);

export function industryFields(category) {
  const config = industries.get(category);
  if (!config?.active) throw Error("行业未收录或已停用，请重新选择");
  const {groupId,tagId,catalogVersion} = config;
  return {category,groupId,tagId,catalogVersion};
}

export function resolveShop(shop) {
  const id = shop.tagId || shop.category;
  const pair = [...industries].find(([,c])=>c.tagId===id);
  if (shop.tagId && shop.category && shop.category!==shop.tagId && shop.category!==pair?.[0])
    throw Error("门店行业标签与兼容字段不一致");
  const category = pair?.[0] || shop.tagId || shop.category;
  const config = industries.get(category);
  if (shop.groupId && config && shop.groupId!==config.groupId) throw Error("门店行业分组不一致");
  return {...shop,category,tagId:shop.tagId || config?.tagId,groupId:shop.groupId || config?.groupId,
    catalogVersion:shop.catalogVersion || config?.catalogVersion};
}

export function shopTypes(group,query="") {
  const value = query.trim().toLowerCase();
  return [...industries].filter(([id,c])=>c.active && (!group || c.group===group) &&
    [id,c.tagId,c.tag,c.group,...c.aliases].some(label=>label.toLowerCase().includes(value)));
}

export function categoriesFor(category="hotpot") {
  return industries.get(category)?.categories || [];
}

export function shopIndustry(shop, requested) {
  const category = shop.category || "hotpot";
  const config = industries.get(category);
  const id = requested?.trim().toLowerCase();
  if (!config || (id && id!==category && id!==config.tagId && !config.aliases.includes(id)))
    throw Error("请求行业与当前门店品类不一致");
  return category;
}

export function acceptsSlot(category,slot) {
  const id = LEGACY_SLOT_ALIASES[slot] || slot;
  return categoriesFor(category).some(c=>c.id===id);
}

export function declaredCategories(templates,category) {
  const config = industries.get(category);
  const options = new Map();
  for (const t of templates) {
    if (!config?.active || t.authorized===false || !t.applicableCategories?.some(id=>id===category || id===config.tagId)) continue;
    for (const s of t.slots) options.set(s.slot,{id:s.slot,label:s.label || s.slot});
  }
  return [...options.values()];
}

export function templateHint(category,count) {
  if (!category) return "请先选择行业";
  return count ? "请按模板逐项补齐必选照片" : "暂无适配模板，可先添加已授权素材";
}

export function industryError(match,category) {
  const config = industries.get(category);
  if (!config?.active) return noTemplates;
  const version = match?.templateVersion || "";
  const demo = match?.demoAuthorized===true && version===genericDemo.id+"@1";
  const rule = demo ? genericDemo : config.batch.find(t=>t.id+"@1"===version);
  if (match?.referenceOnly || match?.authorized===false) return "参考素材或未授权模板不可用于生成";
  if (match?.declaration) {
    const d = match.declaration;
    if (d.authorized===false || !d.applicableCategories?.some(id=>id===category || id===config.tagId))
      return "模板未授权或不适用于当前行业";
    if (d.template_version!==version || d.duration_ms!==match.durationMs || d.aspect_ratio!==match.aspectRatio ||
        !d.slots?.length || d.slots.length!==match.slots.length ||
        d.slots.some(s=>!match.slots.some(m=>m.slot===s.slot && m.required===(s.required!==false) &&
          m.startMs===s.startMs && m.endMs===s.endMs))) return "推荐与门店模板声明不一致";
    return "";
  }
  const foreign = [...industries.keys()].some(key=>key!==category &&
      [version,match?.templateId,match?.originalId].some(id=>id?.startsWith(key+"-")));
  if (foreign || (rule && !rule.applicable.includes(category))) return config.name+"不能使用其他店型模板";
  if (config.legacy) {
    return match?.slots?.some(s=>[s.slot,s.category].some(id=>CATEGORY_MAP.has(id) && !acceptsSlot(category,id)))
      ? "模板或槽位与当前门店行业不符" : "";
  }
  if (!rule || (match.templateId && match.templateId!==rule.id) ||
      (match.version && match.version!==1) ||
      match.aspectRatio!=="9:16" || match.durationMs!==rule.ms ||
      match.slots?.length!==rule.slots.length ||
      !rule.slots.every((id,i)=>{
        const slot = match.slots[i];
        return slot.slot===id && slot.required && (!slot.category || slot.category===id) &&
          (slot.startMs===undefined || slot.startMs===i*5000) &&
          (slot.endMs===undefined || slot.endMs===(i+1)*5000);
      }))
    return config.name+"仅支持配置内的无人物竖版模板，请核对行业、版本和槽位";
  return "";
}

const CATEGORY_MAP = new Map([...industries.values()].reverse().flatMap(c=>c.categories.map(item=>[item.id,item])));
const LEGACY_SLOT_ALIASES = {
  signboard: "storefront",
  logo: "signature",
  qrcode: "signature",
  other: "general",
};

export function getCategory(categoryId) {
  const normalized = LEGACY_SLOT_ALIASES[categoryId] || categoryId;
  return CATEGORY_MAP.get(normalized) || CATEGORY_MAP.get("general");
}

export function inferSlotCategory(slot) {
  if (slot?.declared) return slot.slot;
  const explicit = String(slot?.category || "").toLowerCase();
  if (CATEGORY_MAP.has(explicit)) return explicit;
  if (LEGACY_SLOT_ALIASES[explicit]) return LEGACY_SLOT_ALIASES[explicit];
  const rawSlot = String(slot?.slot || "").toLowerCase();
  if (CATEGORY_MAP.has(rawSlot)) return rawSlot;
  if (LEGACY_SLOT_ALIASES[rawSlot]) return LEGACY_SLOT_ALIASES[rawSlot];
  const haystack = `${rawSlot} ${slot?.label || ""}`.toLowerCase();
  for (const category of PHOTO_CATEGORIES) {
    if (category.id === "general") continue;
    if (category.keywords.some((keyword) => haystack.includes(keyword.toLowerCase()))) {
      return category.id;
    }
  }
  return "general";
}

export function slotLabel(slot) {
  if (slot?.label) return slot.label;
  return getCategory(inferSlotCategory(slot)).label;
}

export function formatMs(ms) {
  const safe = Math.max(0, Number(ms) || 0);
  return `${(safe / 1000).toFixed(1)}s`;
}

function normalizeServerReason(slot, label) {
  const raw = String(slot?.missingReason || "").trim();
  if (!raw) return "";
  if (raw.startsWith("缺")) return raw;
  return `缺：${label}（${raw}）`;
}

export function photoMatchesSlot(photo, slot) {
  if (!photo || !photo.assetHash || photo.referenceOnly) return false;
  if (slot.declared) return slot.available!==false && slot.candidates.includes(photo.assetHash) &&
    (LEGACY_SLOT_ALIASES[photo.slot] || photo.slot)===slot.slot;
  if (Array.isArray(slot.candidates) && slot.candidates.includes(photo.assetHash)) {
    return true;
  }
  if (slot.available === false) return false;
  const inferred = inferSlotCategory(slot);
  if (inferred === "general") return true;
  const photoSlot = photo.slot || photo.category;
  return (LEGACY_SLOT_ALIASES[photoSlot] || photoSlot) === inferred;
}

export function getSlotOptions(slot, photos) {
  const byHash = new Map(photos.map((photo) => [photo.assetHash, photo]));
  const options = [];
  const seen = new Set();
  for (const hash of slot.candidates || []) {
    const local = byHash.get(hash);
    if (slot.declared && !photoMatchesSlot(local,slot)) continue;
    options.push({
      assetHash: hash,
      name: local ? local.name : `服务端候选 ${hash.slice(0, 8)}…`,
      category: local ? local.slot || local.category : inferSlotCategory(slot),
      source: "server",
      missingLocal: !local,
    });
    seen.add(hash);
  }
  for (const photo of photos) {
    if (seen.has(photo.assetHash)) continue;
    if (photoMatchesSlot(photo, slot)) {
      options.push({
        assetHash: photo.assetHash,
        name: photo.name,
        category: photo.slot || photo.category,
        source: "upload",
        missingLocal: false,
      });
      seen.add(photo.assetHash);
    }
  }
  return options;
}

export function evaluateSlot(slot, bindings, photos) {
  const label = slotLabel(slot);
  const categoryId = inferSlotCategory(slot);
  const categoryText = getCategory(categoryId).label;
  const binding = (bindings || []).find((item) => item.slot === slot.slot);
  const serverReason = normalizeServerReason(slot, label);
  const serverCandidates = Array.isArray(slot.candidates) ? slot.candidates : [];

  if (slot.available === false) {
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: Boolean(binding?.assetHash),
      ok: false,
      reason: serverReason || `缺：${label}（缺少 ${slot.slot} 槽位素材）`,
    };
  }

  if (!binding || !binding.assetHash) {
    if (slot.available === true && serverCandidates.length > 0) {
      return {
        slot: slot.slot,
        label,
        required: slot.required,
        bound: false,
        ok: true,
        reason: "",
      };
    }
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: false,
      ok: false,
      reason: serverReason || `缺：${label}（需${categoryText}）`,
    };
  }

  if (!isValidCrop(normalizeCrop(binding.crop))) {
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: true,
      ok: false,
      reason: `缺：${label}（裁剪参数越界或格式不正确）`,
    };
  }

  const localPhoto = (photos || []).find((photo) => photo.assetHash === binding.assetHash);
  const isServerCandidate = serverCandidates.includes(binding.assetHash);
  if (!localPhoto && !isServerCandidate) {
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: true,
      ok: false,
      reason: `缺：${label}（所选素材不在本店已上传列表中，请重新选择）`,
    };
  }

  if (localPhoto && !photoMatchesSlot(localPhoto, slot)) {
    return {
      slot: slot.slot,
      label,
      required: slot.required,
      bound: true,
      ok: false,
      reason: `缺：${label}（当前照片槽位为「${getCategory(localPhoto.slot || localPhoto.category).label}」，需要「${categoryText}」）`,
    };
  }

  return {
    slot: slot.slot,
    label,
    required: slot.required,
    bound: true,
    ok: true,
    reason: "",
  };
}

export function evaluateTemplate(match, bindings, photos) {
  const slots = Array.isArray(match?.slots) ? match.slots : [];
  const evaluations = slots.map((slot) => evaluateSlot(slot, bindings, photos));
  const requiredMissing = evaluations.filter((item) => item.required && !item.ok);
  const optionalMissing = evaluations.filter((item) => !item.required && !item.ok);
  const requiredTotal = evaluations.filter((item) => item.required).length;
  const photoCountShort =
    Number.isInteger(match?.minPhotos) && match.minPhotos > (photos?.length || 0)
      ? `照片不足：当前 ${photos?.length || 0} 张，模板建议至少 ${match.minPhotos} 张`
      : "";
  return {
    evaluations,
    requiredMissing,
    optionalMissing,
    requiredTotal,
    requiredSatisfied: requiredTotal - requiredMissing.length,
    slotsReady: requiredMissing.length === 0,
    photoCountShort,
    missingText: requiredMissing.length ? `缺：${requiredMissing.map((item) => item.label).join("、")}` : "",
  };
}

export function defaultBindingsForMatch(match, photos) {
  const bindings = [];
  for (const slot of match?.slots || []) {
    if (!slot.available || (match.templateVersion==="hotpot-signature@1" && slot.slot==="person")) continue;
    const options = getSlotOptions(slot, photos);
    if (options.length > 0) {
      bindings.push({ slot: slot.slot, assetHash: options[0].assetHash, crop: "0,0,1,1" });
    }
  }
  return bindings;
}

export function buildParams(template, bindings) {
  return {
    originalId: template.originalId,
    originalVersion: template.originalVersion,
    sourceHash: template.sourceHash,
    templateVersion: template.templateVersion,
    bindings: bindings.map((binding) => ({
      slot: binding.slot,
      assetHash: binding.assetHash,
      crop: normalizeCrop(binding.crop),
    })),
  };
}

export function evaluateConfirmGate(input) {
  const {
    shopReady = false,
    template = null,
    bindings = [],
    photos = [],
    preview = null,
    previewDirty = false,
    playback = null,
    busy = false,
  } = input || {};

  const reasons = [];
  if (template && input.category) reasons.push(industryError(template,input.category));
  if (!shopReady) reasons.push("请先完成门店建档");
  if (!template) reasons.push("请先选择推荐模板");
  if (busy) reasons.push("请求处理中，请稍候");

  const slotEval = template ? evaluateTemplate(template, bindings, photos) : null;
  if (slotEval && !slotEval.slotsReady) {
    reasons.push(slotEval.missingText);
  }
  if (slotEval?.photoCountShort) {
    reasons.push(slotEval.photoCountShort);
  }

  const playable = checkVideoPlayable(template);
  const hasVideo = playable.ok && preview?.hasVideo !== false;
  if (template && !playable.ok) {
    reasons.push(playable.reason);
  } else if (template && preview?.hasVideo === false) {
    reasons.push("服务端预览返回 has_video=false，禁止确认");
  }
  if (preview?.confirmable === false) {
    reasons.push(
      preview.missingSlots?.length
        ? `服务端拦截：缺 ${preview.missingSlots.join("、")}`
        : "服务端预览标记 confirmable=false，禁止确认",
    );
  }

  if (hasVideo) {
    if (previewDirty) reasons.push("槽位素材已变更，需重新生成预览快照");
    if (template && !preview) reasons.push("尚未创建服务端预览快照");
    if (preview?.missingSlots?.length > 0) {
      reasons.push(`服务端缺项：${preview.missingSlots.join("、")}`);
    }
    const playbackValid =
      playback &&
      playback.playbackEvent &&
      (!playback.revision || !preview || playback.revision === preview.revision) &&
      !isPlaybackExpired(playback);
    if (isPlaybackExpired(playback)) {
      reasons.push("播放凭证已过期，请重新完整播放原片");
    } else if (!playbackValid) {
      reasons.push("需完整播放当前版本原片（覆盖片头、片尾与中间段）以获取有效播放凭证");
    }
  }

  const uniqueReasons = [...new Set(reasons.filter(Boolean))];
  return {
    allowed: uniqueReasons.length === 0,
    reasons: uniqueReasons,
    slotEval,
  };
}

export function captureContext(read) {
  const original = canonicalJson(read());
  return ()=>original === canonicalJson(read());
}

export function matchesSnapshot(saved, match, bindings, item, revision) {
  if (!match || !saved?.snapshot || !saved.preview || !Array.isArray(bindings)) return false;
  const {snapshot,preview} = saved;
  const params = buildParams(match,bindings);
  return snapshot.matchKey === match.key && snapshot.identity === videoIdentity(match) &&
    snapshot.paramsHash === computeParamsHash(params) &&
    canonicalJson(snapshot.bindings) === canonicalJson(params.bindings) &&
    preview.item === item && preview.revision === revision && revision > 0;
}

export function matchesConfirmation(status, entry, row) {
  if (!entry.confirmation || status?.valid !== true || status.item !== entry.item ||
      status.revision !== entry.revision || status.snapshot_changed ||
      status.needs_reconfirm || status.invalidated_at != null ||
      (status.current_revision ?? entry.revision) !== entry.revision) return false;
  // GET exposes a record ID only. The original POST secret stays in the session.
  if (!row) return status.confirmation === entry.confirmation;
  return row.valid && row.confirmation === entry.confirmation &&
    row.revision === entry.revision && row.item === entry.item &&
    status.shop_id === row.store && status.status === "valid" &&
    status.current_revision === entry.revision && status.snapshot_changed === false &&
    status.template_version === row.templateVersion &&
    status.current_template_version === row.templateVersion &&
    (!status.paramsHash || status.paramsHash === row.paramsHash) &&
    /^cfid_[a-f0-9]+$/.test(status.confirmation_id) &&
    (!row.confirmationId || row.confirmationId === status.confirmation_id) &&
    entry.confirmation.startsWith("cf_");
}

// A lost preview can advance the server before any confirmation exists.
export async function recoverRevision(read, item, freshItem) {
  try {
    const {data} = await read();
    const revision = data.current_revision ?? data.currentRevision;
    if (data.item !== item || !Number.isSafeInteger(revision) || revision < 0)
      throw Error("无法核实最新版本，请重新查询");
    return {item,revision};
  } catch (error) {
    if (error.status !== 404) throw error;
    return {item:freshItem(),revision:0};
  }
}
