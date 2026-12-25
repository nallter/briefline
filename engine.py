"""Offline collaborators for the content studio. No model or network required.

Strategy hands off three editable fields, independent desks write in parallel,
and review reads the actual drafts. check() also works on model/human output.
"""
import re
import unicodedata


SCENES = {
    # Message, first visual, detail, context, CTA, outstanding checks
    "产品种草": ("用一次真实操作说明产品的特点", "手进入画面，拿起产品",
             "特写材质与手部动作", "切回使用场景，展示实际效果", "看看实物，再选适合自己的那款",
             "请对照实物核实规格、演示效果与适用条件。"),
    "品牌推广": ("通过一个可见的工作细节介绍品牌", "由品牌标识移向工作现场",
             "固定机位记录关键工序", "由局部拉远，呈现完成的作品", "关注我们，看看下一次创作",
             "请确认品牌标识、合作方名称及案例展示权限。"),
    "活动宣传": ("先给出参与理由，再交代到场方式", "从活动主视觉切入现场",
             "近距离呈现活动亮点", "沿参与路线移动镜头", "收藏活动信息，出发前再看一眼",
             "请核对具体日期、地点、费用、报名入口及截止时间。"),
    "直播预热": ("从观众的问题切入，留下开播提醒", "镜头从直播间推向主持人",
             "拍主持人演示本期主题", "切换到观众视角展示互动内容", "记得开播时来直播间聊聊",
             "请核对开播时间、账号、预约入口和福利条件。"),
}
TONES = {
    # Palette, typography, camerawork, opening by brief type
    "自然松弛": ("苔绿、暖白与原木棕", "疏朗宋体，搭配细黑体小字", "窗边柔光，缓慢推近，保留环境声",
             ("用起来，哪个细节让你愿意多看一眼？", "你会从哪个细节记住一个品牌？",
              "给自己留点时间，来这里逛逛？", "如果能当面聊聊，你最想先问什么？")),
    "专业简洁": ("墨蓝、白与石墨灰", "中黑体左对齐，数字单独成行", "中性布光，固定机位，动作点硬切",
             ("先看实际使用，再看产品细节。", "从创作过程认识我们。", "参加前，先看活动要点。", "本期直播，先看重点。")),
    "活泼轻快": ("橘红、柠檬黄与深蓝", "粗黑体短句与对比色标注", "明亮侧光，卡动作切镜，保留清脆的现场声",
             ("来，动手试试看！", "镜头翻过来，看看幕后！", "准备好了吗？一起去现场！", "开播前，先来猜猜看！")),
    "温暖叙事": ("琥珀、米黄与深褐", "温润宋体，留出段落呼吸感", "暖调逆光，平视跟拍，收录细小的动作声",
             ("平常的一天，会被什么小细节点亮？", "有些故事，要从一双手说起。", "有些相遇，值得专程去一趟。", "想把屏幕两端的故事，放到一起聊聊。")),
}
CHANNELS = {
    "小红书": ("封面给出体验细节，正文保留可收藏的信息", "收藏与评论", "3:4 竖版"),
    "抖音": ("首帧展示动作，口播用短句承接", "完播与互动", "9:16 竖版"),
    "微信公众号": ("用标题交代主题，分段说明背景和参与方式", "阅读与转发", "横版，主体靠近中央"),
    "视频号": ("从具体场景切入，结尾给好友分享的理由", "转发与完播", "9:16 竖版"),
}
DESKS = {"copy": "平台文案", "story": "视频分镜", "design": "视觉设计"}


def _sentence(text):
    text = text.strip().rstrip("，,；;")
    return text if text.endswith(("。", "！", "？", "!", "?", ".")) else text + "。"


def _table(head, rows):
    def line(row):
        return "| " + " | ".join(str(cell).replace("|", "｜").replace("\n", " ") for cell in row) + " |"
    return "\n".join([line(head), line(["---"] * len(head)), *map(line, rows)])


def _field(strategy, key):
    # Keep tagged fields editable even when the editor removes bold markup.
    for s in strategy.replace("**", "").splitlines():
        match = re.match(key + r"\s*[：:]\s*(.+)$", s.lstrip(" \t-•"))
        if match:
            return match[1].strip()[:400]
    return ""


def _directive(note, key):
    m = re.search(r"(?:修改)?" + key + r"\s*(?:修改为|改成|改为|换成|调整为|为|[：:])\s*([^；;\n]+)", note)
    return m[1].strip(" 「」“”\"")[:400] if m else ""


def _cta(brief):
    goal = re.sub(r"^(?:希望|引导|邀请|鼓励|吸引|让|请|大家|用户|观众|顾客|消费者|更多人|目标受众)+", "", brief["goal"])
    # Avoid publishing internal goals like “提升品牌认知”.
    if (len(goal) < 64 and not goal.endswith(("量", "率", "人数", "曝光", "转化", "人次"))
            and re.match(r"^(?:到|来|去|前往|参与|参加|体验|购买|收藏|关注|预约|报名|点击|转发|评论|分享|扫码|走进|了解|加入|观看|试用|试穿|打卡|进店|私信)", goal)):
        return _sentence(goal)
    for keyword, action in (("咨询", "还有想了解的细节？欢迎留言咨询。"),
                            ("预约", "有兴趣的话，记得提前预约。"),
                            ("报名", "想参与的话，记得查看报名信息。"),
                            ("关注", f"关注{brief['brand']}，下次见。")):
        if keyword in goal:
            return action
    return _sentence(SCENES[brief["scene"]][4])


def _plan(b, strategy, note):
    tone = next((x for x in TONES if x in note), "")
    tone = tone or (_field(strategy, "语气") if _field(strategy, "语气") in TONES else b["tone"])
    facts = [s.strip() for s in re.split(r"[\r\n；;]+|(?<=[。！？])", b["facts"]) if s.strip()]
    facts = [_sentence(f[:400]) for f in facts[:8]] or [_sentence(b["title"])]
    # A handcrafted concept for the included fictional demo; never borrow
    # its product, venue or invitation when a different brief is supplied.
    stamps = (b["scene"] == "产品种草" and b["goal"] == "邀请大家到市集体验手工盖章"
              and "".join(b["facts"].split()) ==
              "春日植物印章套装，内含银杏、蕨叶、野花三枚木质印章。周末在湖畔创意市集设有体验摊位，可自带手账试印。")
    if stamps:
        opener = {"自然松弛": "一页手账，能装下多少春天？", "专业简洁": "用三枚木章，排一页植物手账。",
                  "活泼轻快": "啪！春天落在纸上了！", "温暖叙事": "想留住春天，就从一片银杏叶开始。"}[tone]
        cta = "周末带上手账，来湖畔创意市集试印吧。"
    else:
        opener = TONES[tone][3][list(SCENES).index(b["scene"])]
        cta = _cta(b)
    if strategy and not any(_field(strategy, k) for k in ("开场", "核心信息", "行动引导")):
        opener = next((s.strip("* -")[:180] for s in strategy.splitlines()
                       if s.strip() and not s.lstrip().startswith(("#", "|"))), opener)
    hook = _directive(note, "开场") or ("" if tone in note else _field(strategy, "开场")) or opener
    lead = _directive(note, "核心信息") or _field(strategy, "核心信息") or facts[0]
    cta = _directive(note, "行动引导") or _field(strategy, "行动引导") or cta
    return dict(b, hook=hook, lead=lead, cta=cta, details=facts[1:], tone=tone, stamps=stamps,
                concise=bool(re.search("精简|简短|简洁一点|缩短", note)), note=note)


def _strategy(p):
    scene = SCENES[p["scene"]]
    rows = [(ch, *CHANNELS[ch][:2]) for ch in p["channels"]]
    plan = _table(["渠道", "内容重点", "观察指标"], rows)
    if p["stamps"]:
        arc = "空白手账开场，依次盖出银杏、蕨叶和野花，最后切到市集摊位。"
        assets = "空白手账、木章与印泥、试印样张、获准拍摄的摊位画面"
    else:
        arc = f"{scene[1]}，{scene[2]}，{scene[3]}。"
        assets = f"{p['brand']}的标识源文件、《{p['title']}》的主体近景、环境全景与现场声"
    outline = (f"## 创意主线\n\n**开场**：{p['hook']}\n\n**核心信息**：{p['lead']}\n\n"
               f"**行动引导**：{p['cta']}\n\n**语气**：{p['tone']}\n\n"
               f"## 传播计划\n\n面向{p['audience']}，{scene[0]}。\n\n"
               f"- **目标**：{p['goal']}\n- **{p['duration']} 秒叙事**：{arc}")
    if p["concise"]:
        return outline
    return (outline + f"\n\n{plan}\n\n## 素材准备\n\n- {assets}。\n- {scene[5]}"
            + (f"\n- **表达限制**：{p['avoid']}" if p.get("avoid") else ""))


def _copy(p):
    hook, lead, cta = map(_sentence, [p["hook"], p["lead"], p["cta"]])
    title, brand = p["title"], p["brand"]
    soft = p["tone"] in ("自然松弛", "温暖叙事")
    lively = p["tone"] == "活泼轻快"
    parts = []
    for ch in p["channels"]:
        extra = p["details"][:(6 if ch == "微信公众号" else 2)]
        tags = [brand, title]
        prompt = {
            "产品种草": "你选购时最看重哪个细节？", "品牌推广": "下次想看哪一段幕后故事？",
            "活动宣传": "你会约谁一起去？", "直播预热": "想在直播间听到什么？评论区见。"
        }[p["scene"]]
        if p["stamps"]:
            tags = [brand, "手账拼贴", "植物印章", "周末逛市集"]
            extra = ["银杏落在页角，蕨叶沿着日期舒展开，空白处再补一朵小野花。"
                     if soft else "先印银杏，再加蕨叶，最后用野花点缀页角。"]
        if ch == "小红书":
            headline = ("🌿 " if lively else "") + title
            body = [hook, lead, *extra, prompt, cta]
            if p["stamps"] and soft:
                body = [hook, *extra, f"这次带去市集的，是{brand}的{lead}", cta]
        elif ch == "抖音":
            headline = f"{brand}｜{title}"
            body = [hook, lead + (extra[0] if extra and not p["stamps"] else ""), cta]
        elif ch == "微信公众号":
            headline = f"{brand} · {title}"
            section = {"产品种草": "产品细节", "品牌推广": "关于" + brand,
                       "活动宣传": "活动信息", "直播预热": "直播看点"}[p["scene"]]
            body = [hook, f"**{section}**\n\n{lead}", *extra, f"**{cta}**"]
        else:
            headline = f"{title} · {brand}"
            body = [lead, *extra[:1], cta, f"如果你身边也有人在关注「{title}」，不妨分享给他。"]
            if p["stamps"]:
                body = [hook, lead, "把这条消息发给也爱写手账的朋友。", cta]
        if p["concise"]:
            body = [hook, lead, cta]
        no_tags = re.search(r"(去掉|删除|不要|去除|不加|取消|移除|无)(话题|标签)", p["note"])
        if ch != "微信公众号" and not no_tags and not p["concise"]:
            body.append(" ".join("#" + re.sub(r"[#\s]+", "", tag) for tag in tags))
        elif ch == "小红书":
            headline = f"{brand}｜{headline}"
        parts.append(f"## {ch}\n\n**标题**：{headline}\n\n" + "\n\n".join(dict.fromkeys(body)))
    return "\n\n".join(parts)


def _story(p):
    duration = p["duration"]
    hook, lead, cta = map(_sentence, [p["hook"], p["lead"], p["cta"]])
    title, brand = p["title"], p["brand"]
    _, first, detail, wide, _, _ = SCENES[p["scene"]]
    setting = p["details"][0] if p["details"] else ""
    if p["stamps"]:
        first = "翻开手账，木章悬在空白页上方"
        detail = "俯拍木章蘸墨，依次落下银杏、蕨叶、野花"
        wide = "手指翻动纸页，露出完整的植物拼贴"
        setting = "银杏放在页角，野花留给空白。"
        close = "切到湖畔创意市集摊位，定格试印样张"
    else:
        close = f"回到{brand}标识，定格行动提示"
    # Select complete clauses for speech. Long source sentences can instead
    # be read in the post body. Never crop a price/date to fit a time slot.
    times = {15: (0, 3, 10, 15), 30: (0, 4, 13, 22, 30),
             60: (0, 6, 17, 29, 40, 50, 60)}[duration]
    shots = [(first, hook, title), (detail, lead, brand)]
    if duration == 60:
        shots.append(("微距跟拍木章抬起时的纸面纹理" if p["stamps"] else "切至近景，留出观察细节的时间",
                      "抬起木章的时候，慢一点，看看纸上留下的叶脉。" if p["stamps"] else "", title))
    if duration >= 30:
        shots.append((wide, setting, "手账试印" if p["stamps"] else title))
    if duration == 60:
        shots.append(("拉远交代摊位环境" if p["stamps"] else "以环境全景交代场景，接主体特写",
                      p["details"][1] if len(p["details"]) > 1 else ("你想把哪一朵花印在手账里？" if p["stamps"] else ""), brand))
    shots.append((close, cta, "周末 · 湖畔创意市集" if p["stamps"] else cta))
    silent = bool(re.search("无口播|去掉口播|不要口播|纯画面", p["note"]))
    rows, overflow = [], []
    for i, (visual, line, caption) in enumerate(shots):
        a, z = times[i:i+2]
        if len(line) > (z - a) * 5:
            overflow.append(f"第{i+1}镜")
            line = ""
        if silent and line:
            caption, line = line, ""
        rows.append((f"{a}–{z} 秒", visual, line or "—", caption))
    table = _table(["时段", "画面与动作", "口播", "屏幕文字"], rows)
    result = f"## 分镜脚本（{duration} 秒）\n\n{table}"
    if overflow:
        result += "\n\n" + "、".join(overflow) + "的原句偏长，保留环境声，完整信息放在发布正文。"
    if not p["concise"]:
        result += f"\n\n## 拍摄提示\n\n{TONES[p['tone']][2]}。片尾留足阅读时间，字幕避开平台按钮。"
    return result


def _design(p):
    palette, font, light, _ = TONES[p["tone"]]
    palette = _directive(p["note"], "色调") or palette
    lead = p["lead"].rstrip("。.！!")
    if p["stamps"]:
        subject = "俯拍摊开的手账，银杏、蕨叶与野花印迹从右下向页面中央舒展，木章散放在纸边"
        detail = "用真实试印样张校准图案，用印泥的颗粒感衬托纸张纹理"
    else:
        subject = f"以「{p['title']}」为主题，{SCENES[p['scene']][1]}，画面聚焦「{lead}」"
        detail = SCENES[p["scene"]][2] + "，用前后景明暗差突出主体"
    specs = "\n".join(f"- **{ch}**：{CHANNELS[ch][2]}，建议{('主体居中，预留左右裁切空间' if ch=='微信公众号' else '标题放在左上，底部留白')}。"
                      for ch in p["channels"])
    prompt = f"{subject}。{light.split('，')[0]}，{palette}，自然材质，左上保留干净负空间。画面内不生成文字、商标或水印。"
    result = (f"## 视觉方向\n\n**色调**：{palette}\n\n**字体**：{font}\n\n"
              f"## 封面排版\n\n- 主标题：{p['title']}\n- 引题：{p['hook']}\n- 落款：{p['brand']}")
    if not p["concise"]:
        result += (f"\n- 尾卡：{p['cta']}\n\n{specs}\n\n{detail}。"
                   f"以「{lead}」为核对依据，主体和标识请使用已获授权的实拍或源文件。")
    return result + "\n\n## 图像提示词\n\n" + prompt


# Local checks are prompts to verify, never a declaration of compliance.
_CLAIMS = re.compile(r"全网(?:最低|第一|首创|首发)|最低价|(?:全国|行业|销量|全球|世界)第一|"
                     r"最(?:佳|好用|顶级|优质|划算|便宜)|顶级|国家级|绝对(?:有效|安全)|"
                     r"独一无二|唯一指定|包(?:治|过|赚)|零风险|永久有效|百分之百|100\s*%|保证(?:收益|有效)")
_PRIVATE = re.compile(r"(?<!\d)(?:1[3-9](?:[ -]?\d){9}|\d{17}[0-9Xx])(?!\d)|"
                      r"[\w.+-]{1,64}@[\w.-]{1,254}\.[a-zA-Z]{2,}|(?:微信号|私人电话|身份证号)\s*[:：]?\s*[A-Za-z0-9_-]{5,}")
_PERIOD = re.compile(r"(?<!\d)(\d{1,3})\s*(?:秒|s)?\s*[-–—~至]\s*(\d{1,3})\s*(?:秒|s)(?![a-z\d])", re.I)
_LAYOUT = re.compile(
    r"^[ \t]*(?:[-*#>]+[ \t]*)?(?:\(?\d{1,3}\)?[.、)](?!\d)|\d{1,3}\s*\|)|"
    r"\b\d{1,2}:\d{2}\s*[-–—~至]\s*\d{1,2}:\d{2}\b|"
    r"第?\d{1,5}\s*(?:镜|步|段|秒|帧|px|mm|pt|fps)|(?:镜头|分镜|标题|方案|画面)\s*\d+|"
    r"(?<!\d)(?:9:16|16:9|3:4|4:3|4:5|1:1|2\.35:1|\d{3,4}[×x]\d{3,4})(?!\d)|"
    r"#[\da-fA-F]{6}\b|(?<!\d)\d{1,3}\s*s\b", re.M | re.I)
_NUMBER = re.compile(
    r"(?:\d+(?:\.\d+)?(?:万|亿)?(?:%|折|元|件|个|人|名|份|款|场|年|月|日|号|点|天|小时|枚|套|种|张|倍|家|位|次|赠)?|"
    r"[两二三四五六七八九十百千万亿零〇][一二三四五六七八九十百千万亿零〇]{0,19}(?:折|元|件|名|份|款|场|枚|套|种|倍|次))")


def _normalize(text):
    return unicodedata.normalize("NFKC", text).replace("**", "")


def _numbers(text):
    scrubbed = _LAYOUT.sub(" ", _PERIOD.sub(" ", text))
    return _NUMBER.findall(re.sub(r"(?<=\d)\s+(?=[%元折])", "", scrubbed))


def _banned(text):
    for part in re.split(r"[、,;；，。\n|/]+", _normalize(text)):
        part = re.sub(r"^(?:禁用词|敏感词|避免|禁止|禁用|不要|不能|不得|不|使用|包含|出现|提及|写|说|宣传|[ :])+",
                      "", part.strip()).strip(" 「」“”\"'【】")
        if part and part not in ("无", "暂无", "无要求", "不限", "没有", "无特殊要求"):
            yield part


def check(brief, artifacts):
    """Review the current public-facing drafts only. Group repeated findings."""
    result = {}
    banned = set(_banned(brief.get("avoid", "")))
    source = _normalize("\n".join(brief.get(k, "") for k in ("title", "brand", "facts")))
    numbers = set(_numbers(source))
    for key, desk in DESKS.items():
        text = re.sub(r"\[\s*K[0-9]+(?:\s*[,、;]\s*K[0-9]+)*\s*\]", "", _normalize(artifacts.get(key, "")), flags=re.I)
        if not text:
            continue

        def note(message):
            result.setdefault(message, []).append(desk)

        if _PRIVATE.search(text):
            note("疑似含个人联系方式或证件号码，请核实公开授权，必要时脱敏。")
        # Redact private strings before providing evidence to avoid echoing them in reports.
        text = _PRIVATE.sub(" ", text)
        matched = sorted(token for token in banned if token.casefold() in text.casefold())
        if matched:
            note("出现简报禁用词“" + "、".join(matched) + "”，请删除或换用具体描述。")
        claims = sorted(set(_CLAIMS.findall(text)) - set(matched))
        if claims:
            note("含强承诺或绝对化表述“" + "、".join(claims) + "”，请改写并核对依据。")
        missing = [n for n in dict.fromkeys(_numbers(text)) if n not in numbers]
        if missing:
            note("简报未列出“" + "、".join(n[:24] for n in missing[:8]) + "”等数字，请核实单位、日期或数值来源。")
    return ["、".join(desks) + "：" + msg for msg, desks in result.items()]


def _review(p, artifacts):
    flags = check(p, artifacts)
    copy, story = artifacts.get("copy", ""), artifacts.get("story", "")
    periods = [(int(a), int(b)) for a, b in _PERIOD.findall(_normalize(story))]
    duration = p["duration"]
    valid = (periods and periods[0][0] == 0 and periods[-1][1] == duration
             and all(a < b for a, b in periods)
             and all(one[1] == two[0] for one, two in zip(periods, periods[1:])))
    missing = [channel for channel in p["channels"] if channel not in copy]
    absent = [name for key, name in DESKS.items() if p["brand"] not in artifacts.get(key, "")]
    checks = [
        ("渠道覆盖", "请补齐或标明" + "、".join(missing) if missing else "文案已标明" + "、".join(p["channels"])),
        ("品牌名称", "请在" + "、".join(absent) + "核对品牌写法" if absent else f"三稿均使用「{p['brand']}」"),
        ("镜头时长", f"共 {len(periods)} 镜，连续覆盖 {duration} 秒" if valid else f"未识别到连续的 {duration} 秒时段，请核对分镜表"),
    ]
    for label, line in [("核心信息", p["lead"]), ("行动引导", p["cta"])]:
        fragment = re.sub(r"[。！？!?]+$", "", line)
        present = [name for k, name in DESKS.items() if fragment in artifacts.get(k, "")]
        checks.append((label, ("、".join(present) + "沿用原句" if present else "未找到策划原句")
                       + ("，请复核改写是否一致" if len(present) < 3 else "")))
    summary = ("\n".join("- " + flag for flag in flags)
               if flags else "未命中本地禁用词、强承诺、个人信息或数字来源规则。请继续人工审稿。")
    summary = ("需修改。" if flags else "可交人工复核。") + "\n" + summary
    return (f"## 审校结论\n\n{summary}\n\n## 跨稿核对\n\n"
            + _table(["检查项", "核对结果"], checks)
            + f"\n\n## 人工核验\n\n- {SCENES[p['scene']][5]}\n"
              "- 核验实拍素材、画面中人物、字体及标识的使用授权。\n"
              "- 发布前试读口播，并逐一核对封面、字幕及正文中的关键信息。")


def run(id, brief, artifacts, feedback=""):
    """Render one Markdown artifact; branch-specific feedback affects only that branch."""
    p = _plan(brief, artifacts.get("strategy", "") if id != "strategy" else "", feedback)
    if id == "review":
        return _review(p, artifacts)
    result = {"strategy": _strategy, "copy": _copy, "story": _story, "design": _design}[id](p)
    for command in re.split(r"[；;\n]", feedback):
        change = re.fullmatch(r"\s*(?:请)?(?:把|将)?(.+?)(?:替换为|替换成|→)(.+)", command)
        if change:
            old, new = (field.strip(" 「」“”\"'") for field in change.groups())
            if old and len(result) + result.count(old) * (len(new) - len(old)) <= 20000:
                result = result.replace(old, new)
    return result
