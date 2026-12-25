"""Small, project-local Chinese BM25 retriever. Source text is untrusted data.

Never concatenate returned passages into system instructions. A K reference
identifies a passage within one version of a brief, not across edited briefs.
No mutable cache is shared between projects or worker threads.
"""
from collections import Counter
from math import log1p
import re
import unicodedata


WINDOW, OVERLAP = 280, 40
_ROLE = {
    "strategy": "定位 核心 卖点 客群 目标 受众 亮点 品牌",
    "copy": "文案 口径 活动 产品 体验 报名 价格 地址 时间 参与",
    "story": "镜头 画面 现场 视频 动作 口播 拍摄 出镜 入镜",
    "design": "色彩 色值 配色 字体 图案 包装 授权 图片 影像 标识",
    "review": "核实 规格 价格 限制 凭证 授权 隐私 同意 版权 禁用",
}
_STOP = set("一个 一次 我们 你们 他们 大家 如何 什么 需要 说明 请问 是否 可以 进行 "
            "已经 相关 资料 项目 活动 产品 品牌 的是 内容 介绍 提供 本次 的一 "
            "更多 关于 最新 具体 规则 现场 以及 的话".split())
_RUN = re.compile(r"[\u3400-\u9fff\U00020000-\U0002fa1f]+|[a-z0-9]+")
_REFERENCE = re.compile(r"\[\s*(k[0-9]+(?:\s*[,、;]\s*k[0-9]+)*)\s*\]", re.I)


def _tokens(s):
    """NFKC, English word / product-code tokens, Chinese bi- and trigrams."""
    for part in _RUN.findall(unicodedata.normalize("NFKC", s).casefold()):
        if part.isascii():
            if len(part) > 1 and not part.isdecimal():
                yield part
        else:
            for n in (2, 3):
                for i in range(len(part) - n + 1):
                    term = part[i:i+n]
                    if term not in _STOP:
                        yield term


def _chunks(raw):
    index = 0
    for line_no, line in enumerate(raw.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        fields = re.split(r"[｜|]", line, maxsplit=1)
        if len(fields) == 2 and len(fields[0]) <= 80:
            title, text = (part.strip() for part in fields)
        else:
            title, text = "", line
        for offset in range(0, len(text), WINDOW - OVERLAP):
            index += 1
            fragment = text[offset:offset+WINDOW].strip()
            if fragment:
                yield index, title, fragment, line_no
            if offset + WINDOW >= len(text):
                break


def retrieve(brief, agent, feedback=""):
    """Return up to three supported matches. A role alone cannot admit a hit."""
    raw = brief.get("knowledge") or ""
    if not raw.strip():
        return []
    query = {}
    for text, weight in ((brief.get("facts"), 1), (brief.get("brand"), 1.1),
                         (brief.get("goal"), 1.25), (brief.get("title"), 1.6),
                         (feedback, 2.5)):
        for term in _tokens(text or ""):
            query[term] = max(weight, query.get(term, 0))
    if not query:
        return []
    role = set(_tokens(_ROLE.get(agent, "")))
    docs, df = [], Counter()
    for idx, title, text, line_no in _chunks(raw):
        terms = Counter(_tokens(title + " " + text))
        if terms:
            docs.append((idx, title, text, line_no, terms, sum(terms.values())))
            df.update(terms.keys())
    if not docs:
        return []
    count = len(docs)
    mean = sum(row[-1] for row in docs) / count
    ranked = []
    for idx, title, text, line_no, terms, length in docs:
        project = terms.keys() & query.keys()
        if not project:
            continue
        matches = project | (terms.keys() & role)
        # A common isolated bigram, a number or an agent name is insufficient.
        # An exact alphanumeric identifier such as XR700 can stand alone.
        if len(matches) < 2 and not any(
            len(t) >= 4 and t.isascii() and any(c.isdigit() for c in t)
            for t in project
        ):
            continue
        norm = 1.2 * (1 - .65 + .65 * length / mean)
        score = 0.0
        for term in sorted(matches):
            idf = log1p((count - df[term] + .5) / (df[term] + .5))
            weight = query.get(term, 0) + (.9 if term in role else 0)
            score += weight * idf * (2.2 * terms[term]) / (terms[term] + norm)
        ranked.append((-score, idx, title or f"资料第 {line_no} 行", text))
    hits, seen = [], set()
    for neg, idx, title, text in sorted(ranked):
        if text.strip() in seen:
            continue
        seen.add(text.strip())
        hits.append(dict(id=f"K{idx}", title=title, text=text, score=round(-neg, 4)))
        if len(hits) == 3:
            break
    return hits


def citations(text, hits):
    """Validate references against this call's shortlist, not semantic truth."""
    available = {h["id"] for h in hits}
    result = {"used": [], "invalid": []}
    for group in _REFERENCE.findall(unicodedata.normalize("NFKC", text)):
        for key in re.findall(r"K[0-9]+", group.upper()):
            bucket = result["used" if key in available else "invalid"]
            if key not in bucket:
                bucket.append(key)
    return result


# Frozen fictional corpus. The lookup receives the question only, never the
# expected label. Each question has exactly one manually annotated target.
_LIBRARY = """摄影许可｜市集拍摄如需人物入镜，必须事先征得本人同意。
印章材质｜银杏木质印章使用榉木手柄，清洁时用干布擦拭。
场馆交通｜陶艺展的地铁出口在南门，停车场入口在东侧。
直播排期｜周五的陶艺直播推迟到晚上八点，开播前检查麦克风。
品牌手册｜海报主色用松石绿，标题采用思源黑体。
退换须知｜陶艺作品在运输途中出现破损，请提供开箱录像办理换货。
体验预约｜木质印章试印无需预约，携带手账可以直接参加。
展品保护｜陶艺展展厅禁止使用闪光灯，拍摄展品时须与展柜保持距离。
摊位安排｜湖畔市集的咖啡摊位在东侧，手账体验摊位在入口右侧。
寄递范围｜陶艺作品可通过快递寄送到指定城市，运费按重量计算。
直播授权｜直播回放使用背景音乐需要取得音乐版权许可。
报名流程｜亲子陶艺体验课需由监护人填写报名表，完成预约后再到场。"""

_QUESTIONS = (
    ("市集的人物入镜前要征得谁同意？", "摄影许可"),
    ("木质印章的手柄怎么清洁？", "印章材质"),
    ("陶艺展地铁出口在哪里？", "场馆交通"),
    ("晚上几点可以看陶艺直播？", "直播排期"),
    ("海报标题和主色怎么选？", "品牌手册"),
    ("陶艺作品运输破损如何换货？", "退换须知"),
    ("试印木质印章要提前预约吗？", "体验预约"),
    ("拍摄展品能开闪光灯吗？", "展品保护"),
    ("手账体验摊位在哪里？", "摊位安排"),
    ("陶艺作品的快递运费怎么算？", "寄递范围"),
    ("直播回放的背景音乐要授权吗？", "直播授权"),
    ("亲子陶艺体验课由谁填写报名表？", "报名流程"),
    ("能把做好的瓷器邮到外地吗？", "寄递范围"),
    ("陶艺作品拿到后发现坏了怎么办？", "退换须知"),
    ("带孩子去做陶器要先登记吗？", "报名流程"),
)


def benchmark():
    """Fixed single-gold top-k evaluation, compared to the first three chunks."""
    first = [title for _, title, _, _ in _chunks(_LIBRARY)][:3]
    rows = []
    for question, expected in _QUESTIONS:
        matches = retrieve({"title": question, "knowledge": _LIBRARY}, "search")
        names = [h["title"] for h in matches]
        rows.append(dict(query=question, expected=expected, actual=names[0] if names else "未命中",
                         rank=names.index(expected)+1 if expected in names else 0))
    return dict(cases=len(rows), hits=sum(r["rank"] > 0 for r in rows),
                top1=sum(r["rank"] == 1 for r in rows),
                baseline=sum(r["expected"] in first for r in rows), rows=rows)
