"""Validate the five Markdown handoffs. Only checks structure, never truth or approval."""
import re
import unicodedata


_TIMESPAN = re.compile(r"(\d{1,3})\s*(?:秒|s)?\s*[-–—~至]\s*(\d{1,3})\s*(?:秒|s)", re.I)
_TITLE = re.compile(r"^[#]{1,4}\s+(.+?)\s*$")
_CHANNELS = ("小红书", "抖音", "微信公众号", "视频号")
_HEADER = ("时段", "画面与动作", "口播", "屏幕文字")


def _filled(value):
    core = "".join(ch for ch in value if ch.isalnum())
    return bool(core) and core.casefold() not in {
        "待补充", "待填写", "占位", "待定", "待提供", "空", "暂无", "无", "todo", "tbd", "na"}


def _fields(lines, key):
    found = []
    for raw in lines:
        label, sep, value = raw.lstrip("-• ").partition(":")
        if sep and label.strip() == key:
            found.append(value.strip())
    return found


def _sections(lines):
    sections = {}
    current = []
    for line in lines:
        match = _TITLE.fullmatch(line)
        if match:
            current = sections.setdefault(match[1].rstrip(" :"), [])
        else:
            current.append(line)
    return sections


def _strategy(lines):
    problems = []
    for key in ("开场", "核心信息", "行动引导"):
        values = _fields(lines, key)
        if len(values) != 1 or not _filled(values[0]):
            problems.append(f"请单独写一行“**{key}**：具体内容”，只填写一次。")
    return problems


def _copy(lines, channels):
    sections = _sections(lines)
    problems = []
    for channel in channels:
        if channel not in sections:
            problems.append(f"缺少“## {channel}”独立稿件，请补充标题与正文。")
            continue
        part = sections[channel]
        titles = _fields(part, "标题")
        if len(titles) != 1 or not _filled(titles[0]):
            problems.append(f"{channel}应有一行“**标题**：具体标题”。")
        body = [s for s in part if not s.startswith("#") and not _fields([s], "标题")]
        if not _filled("".join(body)):
            problems.append(f"{channel}缺少正文，请在标题下补写具体内容。")
    for channel in _CHANNELS:
        if channel in sections and channel not in channels:
            problems.append(f"请移除未选择的渠道“{channel}”稿件。")
    return problems


def _story(lines, duration):
    # Read the first column only. Time ranges in dialogue must not count as shots.
    header = False
    previous = 0
    count = 0
    issues = []
    for line in lines:
        if "|" not in line:
            continue
        parts = [x.strip() for x in line.removeprefix("|").removesuffix("|").split("|")]
        if tuple(parts) == _HEADER:
            header = True
            continue
        if all(re.fullmatch(r":?-+:?", x) for x in parts):
            continue
        count += 1
        if len(parts) != 4:
            return [f"第{count}镜请用四列，依次填写时段、画面与动作、口播、屏幕文字。"]
        span = _TIMESPAN.fullmatch(parts[0])
        if not span:
            return [f"第{count}镜首列请写整数秒区间，例如“0–4 秒”。"]
        start, end = map(int, span.groups())
        if start != previous:
            kind = "重叠" if start < previous else "缺口"
            issues.append(f"第{count}镜时间有{kind}，请从第{previous}秒开始。")
        if end <= start:
            issues.append(f"第{count}镜结束时间必须晚于开始时间。")
        if not _filled(parts[1]):
            issues.append(f"第{count}镜请描述画面主体与动作。")
        if not parts[2] or not parts[3]:
            issues.append(f"第{count}镜请补齐口播和屏幕文字，无内容时填写“—”。")
        previous = end
        if len(issues) >= 4:
            return issues[:4]
    if not header or not count:
        return ["请填写分镜表，表头为“时段 | 画面与动作 | 口播 | 屏幕文字”，每镜一行。"]
    if duration and previous != duration:
        issues.append(f"末镜结束于第{previous}秒，请调整为需求的第{duration}秒。")
    return issues


def _sections_check(lines, names, review=False):
    sections = _sections(lines)
    problems = []
    for key in names:
        if not _filled("".join(sections.get(key, []))):
            problems.append(f"请补全“## {key}”及其具体内容。")
    if review and sections.get("审校结论"):
        summary = "".join(sections["审校结论"])
        explicit = set(re.findall(r"(?<![无不])需修改|可交人工复核|材料不全", summary))
        # Existing offline reports may contain a list of concrete revision notes.
        legacy = "请继续人工审稿" in summary or (
            summary.startswith("- ") and "请" in summary and any(x in summary for x in ("平台文案", "视频分镜", "视觉设计")))
        if len(explicit) > 1 or not (explicit or legacy):
            problems.append("审校结论请明确选择“需修改”“可交人工复核”或“材料不全”中的一项。")
    return problems


def inspect(agent, brief, text, hits=()):
    """Return actionable Chinese issues. Source IDs are checked separately by retrieval."""
    if not isinstance(text, str) or not text.strip():
        return ["没有收到有效正文，请重新生成。"]
    # engine._table uses a full-width bar to escape user text inside cells.
    normalized = unicodedata.normalize("NFKC", text.replace("｜", "∣")).replace("**", "")
    normalized = re.sub(r"\[K\d+\]", "", normalized, flags=re.I)
    lines = [line.strip() for line in normalized.splitlines() if line.strip()]
    if agent == "strategy":
        return _strategy(lines)
    if agent == "copy":
        return _copy(lines, brief.get("channels") or _CHANNELS)
    if agent == "story":
        return _story(lines, brief.get("duration"))
    if agent == "design":
        return _sections_check(lines, ("视觉方向", "封面排版", "图像提示词"))
    if agent == "review":
        return _sections_check(lines, ("审校结论", "跨稿核对", "人工核验"), review=True)
    return ["未知岗位，请核对任务名称。"]


def benchmark():
    """Small labeled structural regression suite, independent of generation and network."""
    brief = dict(channels=["小红书", "抖音"], duration=15)
    strategy = "**开场**：路边的旧相机，还能拍下春天吗？\n**核心信息**：本周举办摄影交流会。\n**行动引导**：带上相机来现场。"
    red = "## 小红书\n标题：周末拍照计划\n来湖边一起试镜吧！"
    dou = "## 抖音\n标题：打开取景器\n周六带上相机，跟我们一起拍春天。"
    copy = red + "\n" + dou
    story = ("| 时段 | 画面与动作 | 口播 | 屏幕文字 |\n|---|---|---|---|\n"
             "|0–4 秒|打开镜头盖|看湖边！|春日摄影|\n"
             "|4–9 秒|近景对焦花蕊|—|—|\n|9–15 秒|拉远至湖面|周六见。|摄影交流会|")
    design = "## 视觉方向\n清晨的薄雾与逆光\n## 封面排版\n标题右上对齐\n## 图像提示词\n俯拍湖面，倒影间留白。"
    review = "## 审校结论\n可交人工复核。\n## 跨稿核对\n两版都明确周六到场。\n## 人工核验\n确认场地拍摄许可。"
    cases = [
        ("策划 · 三项齐全", "strategy", strategy, False),
        ("策划 · 引用及半角冒号", "strategy", strategy.replace("：", ":") + " [K2]", False),
        ("策划 · 缺开场", "strategy", strategy.split("\n", 1)[1], True),
        ("策划 · 用引用代替信息", "strategy", strategy.replace("本周举办摄影交流会。", "[K1]"), True),
        ("文案 · 双渠道", "copy", copy, False),
        ("文案 · 频道互换顺序", "copy", dou + "\n" + red, False),
        ("文案 · 提到抖音但未出稿", "copy", red + "\n抖音同发", True),
        ("文案 · 缺标题", "copy", copy.replace("标题：打开取景器", ""), True),
        ("文案 · 仅有话题标签", "copy", copy.replace("来湖边一起试镜吧！", "#周末"), True),
        ("分镜 · 连续区间", "story", story, False),
        ("分镜 · 无口播且短横分隔", "story", story.replace("–", "-").replace("看湖边！", "—"), False),
        ("分镜 · 时间重叠", "story", story.replace("4–9", "3–9"), True),
        ("分镜 · 中间缺秒", "story", story.replace("9–15", "10–15"), True),
        ("分镜 · 超出时长", "story", story.replace("9–15", "9–18"), True),
        ("分镜 · 空白画面", "story", story.replace("打开镜头盖", "—"), True),
        ("设计 · 三项齐全", "design", design, False),
        ("设计 · 提示词为空", "design", design.rsplit("\n", 1)[0], True),
        ("设计 · 占位符", "design", design.replace("俯拍湖面，倒影间留白。", "待填写"), True),
        ("审校 · 明确提出复核", "review", review, False),
        ("审校 · 明确要求修改", "review", review.replace("可交人工复核", "需修改"), False),
        ("审校 · 缺少明确结论", "review", review.replace("可交人工复核", "尚可"), True),
        ("审校 · 未列核验项", "review", review.split("## 人工核验")[0], True),
    ]
    rows = []
    counts = dict(tp=0, tn=0, fp=0, fn=0)
    for case, agent, content, expected in cases:
        flagged = bool(inspect(agent, brief, content))
        rows.append(dict(case=case, expected=expected, flagged=flagged))
        counts[("t" if flagged == expected else "f") + ("p" if flagged else "n")] += 1
    return dict(cases=len(rows), rows=rows, **counts)
