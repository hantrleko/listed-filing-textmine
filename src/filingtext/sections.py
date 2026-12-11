"""年报 / 10-K / 10-Q 章节切分。

硬边界是「第X节」和 Item 标题。目录行（点线或行末页码）不作为正文起点。
软标题（如「(四)可能面对的风险」）在下一个同级或更高级标题处结束，不把「(五)其他」收进去。
同一章节多次出现时，保留优先级更高、正文跨度更长的那一次。
章节正文会补上标题之前最近的 [[PAGE:n]]，避免小节从页中切开后丢失页码。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

CN_TITLES: list[tuple[str, int, str]] = [
    ("mda", 0, "管理层讨论与分析"),
    ("mda", 1, "经营情况讨论与分析"),
    ("mda", 1, "讨论与分析"),
    ("mda", 2, "董事会报告"),
    ("governance", 0, "公司治理结构"),
    ("governance", 1, "公司治理"),
    ("esg", 0, "环境和社会责任"),
    ("esg", 1, "环境与社会责任"),
    ("esg", 2, "社会责任"),
    ("material", 0, "重要事项"),
    ("shares", 0, "股份变动及股东情况"),
    ("shares", 1, "股份变动和股东情况"),
    ("financials", 0, "财务报告"),
    ("financials", 1, "财务会计报告"),
    ("profile", 0, "公司简介和主要财务指标"),
    ("notice", 0, "重要提示、目录和释义"),
    ("notice", 1, "重要提示、目录及释义"),
    ("risk", 0, "公司面临的风险和应对措施"),
    ("risk", 1, "可能面对的风险"),
    ("risk", 2, "可能面临的风险"),
    ("risk", 3, "面临的主要风险"),
    ("risk", 3, "主要风险及应对"),
    ("risk", 4, "风险管理"),
    ("risk", 4, "风险因素"),
    ("risk", 2, "公司面临的风险"),
    ("risk", 2, "未来潜在的风险和挑战"),
    ("risk", 1, "可能面对的风险及应对措施"),
    ("risk", 1, "公司可能面对的风险及应对措施"),
    ("risk", 1, "公司可能面对的风险"),
    ("risk", 1, "公司可能面临的风险和应对措施"),
    ("risk", 1, "公司可能面临的风险"),
]

US_10K_ITEMS = {
    "1": "business",
    "1A": "risk",
    "1B": "unresolved",
    "1C": "cyber",
    "2": "properties",
    "3": "legal",
    "4": "mine",
    "5": "equity",
    "6": "reserved",
    "7": "mda",
    "7A": "market_risk",
    "8": "financials",
    "9": "accountants",
    "9A": "controls",
    "9B": "other",
    "9C": "disclosure",
    "10": "directors",
    "11": "compensation",
    "12": "ownership",
    "13": "related",
    "14": "fees",
    "15": "exhibits",
}

# 10-Q Part I 的 Item 2 才是 MD&A；Item 1A 仍是风险因素（通常在 Part II）。
US_10Q_ITEMS = {
    "1": "financials",
    "1A": "risk",
    "2": "mda",
    "3": "market_risk",
    "4": "controls",
}

_CN_TITLE_MAP = {title: (section, priority) for section, priority, title in CN_TITLES}
CN_BARE_TITLES = set(_CN_TITLE_MAP)

_CN_TOC = re.compile(
    r"^(?P<head>.*?)(?:[ \t]*[\.·．…]{2,}[ \t]*(?P<page>\d{1,4})|[ \t]{2,}(?P<page2>\d{1,4}))\s*$"
)
_CN_TOC_LEADING = re.compile(r"^(?P<page>\d{1,4})\s+(?P<head>.+)$")
_RISK_POINTER = re.compile(r"敬请投资者|详见本报告|请参阅|详见第[一二三四五六七八九十\d]+节")
_CN_ENUM = re.compile(
    r"^(?:第[一二三四五六七八九十百零〇0-9]{1,3}[章节]|[（(][一二三四五六七八九十]+[)）][、.．]?|[一二三四五六七八九十]+、|\d{1,2}(?:\.\d+)+\s*|\d{1,2}[、.．]|\d{1,2}\s+)\s*"
)
_CN_HARD = re.compile(r"第[一二三四五六七八九十百零〇0-9]{1,3}[章节]")
_CN_NUMBERED = re.compile(r"^\d{1,2}\s+")


def _is_hard(head: str) -> bool:
    return bool(_CN_HARD.search(head) or _CN_NUMBERED.match(head.strip()))


def _outline_rank(raw: str) -> int | None:
    """标题层级。数字越小越高。目录行和数字堆不是标题。"""
    s = raw.replace("\u3000", " ").strip()
    if not s or s.startswith("[[PAGE:") or s.startswith("[[TABLE]]"):
        return None
    toc = _CN_TOC.match(s)
    if toc and (toc.group("page") or toc.group("page2")):
        return None
    if _CN_HARD.match(s):
        return 0
    if re.match(r"^[一二三四五六七八九十]+、", s):
        return 1 if _titleish(s) else None
    if re.match(r"^[（(][一二三四五六七八九十]+[)）]", s):
        return 2 if _titleish(s) else None
    decimal = re.match(r"^(\d{1,2}(?:\.\d+)+)\s*\S", s)
    if decimal:
        return 3 + decimal.group(1).count(".") if _titleish(s) else None
    if re.match(r"^\d{1,2}[、.．]\s*\S", s) or re.match(r"^\d{1,2}\s+\S", s):
        return 3 if _titleish(s) else None
    return None


def _titleish(line: str) -> bool:
    tail = _CN_ENUM.sub("", line).strip(" ：:.")
    if not tail:
        return True
    cjk = len(re.findall(r"[\u4e00-\u9fff]", tail))
    digits = sum(ch.isdigit() for ch in tail)
    if cjk < 2 and digits > 0:
        return False
    if digits > cjk and cjk < 4:
        return False
    return True


def _anchor_rank(line: str, hard: bool) -> int:
    rank = _outline_rank(line.strip())
    if rank is not None:
        return rank
    return 0 if hard else 9


def _outline_points(text: str) -> list[tuple[int, int]]:
    points: list[tuple[int, int]] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        rank = _outline_rank(line)
        if rank is not None:
            points.append((offset, rank))
        offset += len(line)
    return points


def _section_end(anchor: Anchor, text: str, boundaries: list[int], outline: list[tuple[int, int]]) -> int:
    text_len = len(text)
    hard_end = next((pos for pos in boundaries if pos > anchor.start), text_len)
    header = anchor.header.replace("[[TABLE]]", "").strip()
    decimal = re.match(r"^(\d{1,2})\.\d+", header)
    if decimal and not anchor.hard and anchor.section == "mda":
        chapter_end = _decimal_chapter_end(text, anchor.start, decimal.group(1))
        return min(chapter_end, hard_end, _foreign_chapter_cut(text, anchor.start))
    if anchor.hard:
        return min(hard_end, _foreign_chapter_cut(text, anchor.start))
    sibling = next(
        (pos for pos, rank in outline
         if pos > anchor.start and rank <= anchor.rank and not _risk_item_line(anchor, text, pos)),
        None,
    )
    end = hard_end if sibling is None else min(sibling, hard_end)
    return min(end, _foreign_chapter_cut(text, anchor.start))


def _risk_item_line(anchor: Anchor, text: str, pos: int) -> bool:
    """「(四)可能面对的风险」下面的各项风险常用同级甚至更高级编号（「（一）政策风险」「一、行业风险」），不是下一小节。"""
    if anchor.section != "risk":
        return False
    line_end = text.find("\n", pos)
    line = text[pos: line_end if line_end >= 0 else len(text)]
    return "风险" in line and _outline_rank(line.strip()) != 0


def _foreign_chapter_cut(text: str, start: int) -> int:
    offset = start
    first = True
    for line in text[start:].splitlines(keepends=True):
        if first:
            first = False
            offset += len(line)
            continue
        stripped = line.strip()
        rank = _outline_rank(stripped) if stripped and len(stripped) <= 48 else None
        # 只认章级标题（第X节、一、、银行年报的「6 公司治理报告」）且以章名开头；
        # 「4、公司治理计划」这类经营计划小标题不是新章。
        if rank is not None and _foreign_chapter_heading(stripped, rank):
            return offset
        offset += len(line)
    return len(text)


def _foreign_chapter_heading(stripped: str, rank: int) -> bool:
    if not (rank <= 1 or _BARE_NUMBER_CHAPTER.match(stripped)):
        return False
    title = _BARE_NUMBER_CHAPTER.sub("", _CN_ENUM.sub("", stripped)).strip(" ：:.")
    return any(title.startswith(name) for name in _FOREIGN_CHAPTER)


def _decimal_chapter_end(text: str, start: int, chapter: str) -> int:
    """8.1 开头且没有章标题时，收到下一章（9. 或「一、」）为止，不在 8.2 截断。"""
    offset = start
    first = True
    for line in text[start:].splitlines(keepends=True):
        if first:
            first = False
            offset += len(line)
            continue
        stripped = line.replace("[[TABLE]]", "").strip()
        rank = _outline_rank(stripped)
        if rank is not None and rank <= 1:
            return offset
        numbered = re.match(r"^(\d{1,2})(?:\.\d+)?(?:[、.．\s]|$)", stripped)
        if numbered and numbered.group(1) != chapter and rank is not None:
            return offset
        offset += len(line)
    return len(text)


def _page_before(text: str, pos: int) -> int | None:
    last = None
    for matched in re.finditer(r"\[\[PAGE:(\d+)\]\]", text):
        if matched.start() <= pos:
            last = int(matched.group(1))
        else:
            break
    return last


def _cjk_len(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fff]", text))


def _slice_pdf_pages(text: str, start_page: int, end_page: int | None) -> tuple[str, int]:
    marker = f"[[PAGE:{start_page}]]"
    pos = text.find(marker)
    if pos < 0:
        return "", 0
    if end_page and end_page > start_page:
        end_pos = text.find(f"[[PAGE:{end_page}]]", pos + len(marker))
        if end_pos > pos:
            return text[pos:end_pos].strip(), pos
    return text[pos:].strip(), pos


def _toc_slice(text: str, anchors: list[Anchor], section: str) -> tuple[str, int, Anchor] | None:
    """目录页码和 PDF 物理页经常差 1–2 页。试几个偏移，取汉字最多且不像审计责任段的那一截。"""
    tocs = [a for a in anchors if a.toc and a.section == section and a.toc_page]
    if not tocs:
        return None
    tocs.sort(key=lambda a: (a.priority, 0 if a.hard else 1, a.toc_page or 10**9))
    anchor = tocs[0]
    later = sorted(a.toc_page for a in anchors if a.toc and a.toc_page and a.toc_page > (anchor.toc_page or 0))
    next_printed = later[0] if later else None
    best_text = ""
    best_pos = 0
    best_score = -1
    for offset in range(-1, 5):
        start_pdf = (anchor.toc_page or 0) + offset
        if start_pdf < 1:
            continue
        end_pdf = next_printed + offset if next_printed else None
        chunk, pos = _slice_pdf_pages(text, start_pdf, end_pdf)
        score = _cjk_len(chunk[:12000])
        if anchor.title and anchor.title in chunk[:2500]:
            score += 4000
        if "财务报表的责任" in chunk[:800]:
            score -= 10000
        if score > best_score:
            best_score = score
            best_text = chunk
            best_pos = pos
    if best_score < 200:
        return None
    anchor.match_method = "toc"
    return best_text, best_pos, anchor


_BARE_NUMBER_CHAPTER = re.compile(r"^\d{1,2}[ \t\u3000]+(?=[\u4e00-\u9fff])")

_FOREIGN_CHAPTER = (
    "公司治理",
    "环境、社会和公司治理",
    "环境、社会及公司治理",
    "重大事件",
    "监事会报告",
    "财务报告",
    "财务会计报告",
    "重要事项",
    "股份变动",
    "环境和社会责任",
    "环境与社会责任",
    "公司简介和主要财务指标",
)


def leaks_sibling_heading(body: str, rank: int) -> bool:
    """混入其他章的硬标题才算边界可疑。章内的「一、」「（一）」不算。"""
    del rank
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("[[PAGE:") or stripped.startswith("[[TABLE]]"):
            continue
        if len(stripped) > 48:
            continue
        found = _outline_rank(stripped)
        if found is None:
            continue
        if _foreign_chapter_heading(stripped, found):
            return True
        if found == 0 and _CN_HARD.search(stripped) and not any(
            key in stripped for key in ("管理层讨论", "讨论与分析", "风险")
        ):
            return True
    return False

_US_ITEM = re.compile(
    r"^[ \t]*item[ \t]+(?P<num>1a|1b|1c|7a|9a|9b|9c|1|2|3|4|5|6|7|8|9|10|11|12|13|14|15)\b"
    r"[ \t]*[\.\:\-–—]*[ \t]*(?P<rest>.*)$",
    re.I,
)


@dataclass
class Anchor:
    section: str
    priority: int
    title: str
    start: int
    content_start: int
    header: str
    toc: bool
    hard: bool
    rank: int = 9
    toc_page: int | None = None
    match_method: str = "body"

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class Section:
    key: str
    title: str
    header: str
    text: str
    start: int
    end: int
    rank: int = 9
    match_method: str = "body"

    def as_dict(self) -> dict:
        data = asdict(self)
        data["n_chars"] = len(self.text)
        return data


def split_sections(text: str, market: str, form: str | None = None) -> dict[str, Section]:
    market = market.upper()
    anchors = find_anchors(text, market, form=form)
    chosen, boundaries = _choose(anchors)
    chosen.sort(key=lambda a: a.start)
    outline = _outline_points(text)
    out: dict[str, Section] = {}
    for anchor in chosen:
        end = _section_end(anchor, text, boundaries, outline)
        if anchor.toc and anchor.toc_page:
            rescued = _toc_slice(text, anchors, anchor.section)
            if rescued is None:
                body, content_start, content_end = "", anchor.start, anchor.start
            else:
                body, content_start, anchor = rescued
                content_end = _text_span_end(text, content_start, body)
        else:
            content_start = anchor.content_start
            body = text[content_start:end].strip()
            content_end = end
        if anchor.section == "mda" and not (anchor.hard and not anchor.toc and _cjk_len(body) >= 800):
            rescued = _toc_slice(text, anchors, "mda")
            if rescued is not None and _cjk_len(rescued[0]) > max(800, _cjk_len(body) * 2):
                body, content_start, anchor = rescued
                content_end = _text_span_end(text, content_start, body)
        page = anchor.toc_page or _page_before(text, anchor.start)
        if page and body and not body.startswith("[[PAGE:"):
            body = f"[[PAGE:{page}]]\n{body}"
        out[anchor.section] = Section(
            key=anchor.section,
            title=anchor.title,
            header=anchor.header,
            text=body,
            start=content_start,
            end=content_end,
            rank=anchor.rank,
            match_method=anchor.match_method,
        )
    _drop_chapter_risk_after_mda(out)
    return out


def _text_span_end(text: str, start: int, body: str) -> int:
    if not body:
        return start
    pos = text.find(body, max(0, start - 80))
    if pos < 0:
        return start + len(body)
    return pos + len(body)


def _drop_chapter_risk_after_mda(sections: dict[str, Section]) -> None:
    """讨论正文结束之后的「风险管理」「风险因素」是专章，不写入风险节。"""
    mda = sections.get("mda")
    risk = sections.get("risk")
    if mda is None or risk is None:
        return
    if risk.title not in {"风险管理", "风险因素"}:
        return
    if risk.start >= mda.end:
        del sections["risk"]


def diagnose_anchors(text: str, market: str, form: str | None = None) -> list[dict]:
    return [a.as_dict() for a in find_anchors(text, market, form=form)]


def find_anchors(text: str, market: str, form: str | None = None) -> list[Anchor]:
    market = market.upper()
    if market == "CN":
        return _anchors_cn(text)
    if market == "US":
        return _anchors_us(text, form=form)
    raise ValueError(f"未知市场 {market}")


def _body_from_toc_page(text: str, page: int, end: int) -> tuple[str, int]:
    marker = f"[[PAGE:{page}]]"
    pos = text.find(marker)
    if pos < 0:
        return text[:0].strip(), 0
    slice_end = min(end, len(text))
    return text[pos:slice_end].strip(), pos


def _anchor_span(anchor: Anchor, points: list[int]) -> int:
    end = next((pos for pos in points if pos > anchor.start), 10**12)
    return end - anchor.start


def _best_anchor(group: list[Anchor], points: list[int], section: str = "") -> Anchor:
    filtered = [anchor for anchor in group if not _is_weak_risk_anchor(anchor, section)]
    pool = filtered or group
    if section == "mda":
        deep = [a for a in pool if a.rank >= 3 and not a.hard and not a.toc]
        shallow = [a for a in pool if a not in deep]
        if shallow:
            pool = shallow

    def key(anchor: Anchor) -> tuple:
        return (
            anchor.priority,
            anchor.rank,
            0 if anchor.hard else 1,
            0 if not anchor.toc else 2,
            -_anchor_span(anchor, points),
        )

    best = sorted(pool, key=key)[0]
    if section == "mda" and not best.hard and not best.toc:
        # 旧版年报「第四节董事会报告」下第一条就是「一、管理层讨论与分析」，未来展望和风险在「二、」里；
        # 取整章，否则只剩第一小节，还会被目录推页覆盖。
        chapter = [a for a in pool if a.hard and not a.toc and 0 <= best.start - a.content_start <= 400]
        if chapter:
            return chapter[0]
    return best


def _is_weak_risk_anchor(anchor: Anchor, section: str) -> bool:
    if section != "risk":
        return False
    if anchor.priority <= 2 and not anchor.toc:
        return False
    if anchor.start > 12000:
        return False
    if anchor.priority >= 4 and anchor.start < 10000:
        return True
    return False


def _section_pool(body: list[Anchor], toc: list[Anchor], section: str) -> list[Anchor]:
    body_hits = [a for a in body if a.section == section]
    if body_hits:
        return body_hits
    toc_hits = [a for a in toc if a.section == section]
    for anchor in toc_hits:
        anchor.match_method = "toc"
    return toc_hits


def _choose(anchors: list[Anchor]) -> tuple[list[Anchor], list[int]]:
    body = [a for a in anchors if not a.toc]
    toc = [a for a in anchors if a.toc]
    for anchor in body:
        anchor.match_method = "body"
    hard = [a for a in body if a.hard]
    selection_points = sorted(a.start for a in (hard or body or toc))
    sections = sorted({a.section for a in anchors} - {"chapter"})
    grouped = {section: _section_pool(body, toc, section) for section in sections}
    chosen = [_best_anchor(group, selection_points, section=section) for section, group in grouped.items() if section != "risk"]
    slice_points = sorted(a.start for a in hard) if hard else sorted(a.start for a in chosen)
    mda = next((anchor for anchor in chosen if anchor.section == "mda"), None)
    mda_end = next((pos for pos in slice_points if mda and pos > mda.start), 10**12)
    if "risk" in grouped:
        group = grouped["risk"]
        strong = [a for a in group if a.priority <= 2 and not _risk_pointer_anchor(a)]
        inside = [anchor for anchor in (strong or group) if mda and mda.content_start <= anchor.start < mda_end]
        dedicated = [anchor for anchor in inside if anchor.priority <= 2]
        outside_dedicated = [anchor for anchor in (strong or group) if anchor.priority <= 2 and anchor not in inside]
        picked = _best_anchor(dedicated or inside or outside_dedicated or strong or group, selection_points, section="risk")
        if _weak_risk_outside_mda(picked, mda, mda_end):
            inside_only = [anchor for anchor in group if mda and mda.content_start <= anchor.start < mda_end]
            picked = _best_anchor(inside_only, selection_points, section="risk") if inside_only else None
        if picked is not None:
            chosen.append(picked)
            embedded = bool(mda and mda.content_start <= picked.start < mda_end and not picked.hard)
            if not embedded and not hard:
                slice_points = sorted([*slice_points, picked.start])
    return chosen, slice_points


def _weak_risk_outside_mda(anchor: Anchor, mda: Anchor | None, mda_end: int) -> bool:
    """讨论章节结束之后的「风险管理」「风险因素」是专章，不是风险小节。"""
    if mda is None or anchor.priority < 4:
        return False
    return not (mda.content_start <= anchor.start < mda_end)


def _risk_pointer_anchor(anchor: Anchor) -> bool:
    if anchor.priority <= 1:
        return False
    header = anchor.header or ""
    return bool(_RISK_POINTER.search(header)) and len(header) < 120


_CN_CHAPTER_LINE = re.compile(r"^第[一二三四五六七八九十]{1,3}节\s*[\u4e00-\u9fff][^。；;，,]{1,28}$")


def _anchors_cn(text: str) -> list[Anchor]:
    anchors: list[Anchor] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        parsed = _parse_cn_line(line)
        if parsed is None:
            raw = line.replace("\u3000", " ").strip()
            toc = _CN_TOC.match(raw)
            if _CN_CHAPTER_LINE.match(raw) and not (toc and (toc.group("page") or toc.group("page2"))):
                # 章名表以外的「第X节」（如北交所「重大事件」、旧版「监事会报告」）只当硬边界，不作为章节输出。
                anchors.append(Anchor(section="chapter", priority=9, title=raw, start=offset,
                                      content_start=offset + len(line), header=raw[:80], toc=False, hard=True, rank=0))
        if parsed is not None:
            section, priority, title, toc, hard, consumed, toc_page = parsed
            anchors.append(
                Anchor(
                    section=section,
                    priority=priority,
                    title=title,
                    start=offset,
                    content_start=_content_start(line, offset, consumed),
                    header=line.strip()[:80],
                    toc=toc,
                    hard=hard,
                    rank=_anchor_rank(line, hard),
                    toc_page=toc_page,
                )
            )
        offset += len(line)
    return anchors


def _content_start(line: str, offset: int, consumed: int) -> int:
    stripped = line.strip()
    if consumed >= len(stripped):
        return offset + len(line)
    leading = len(line) - len(line.lstrip(" \t"))
    return offset + leading + consumed


def _parse_cn_line(line: str) -> tuple[str, int, str, bool, bool, int, int | None] | None:
    raw = line.replace("\u3000", " ").strip()
    if not raw:
        return None
    leading = _CN_TOC_LEADING.match(raw)
    if leading:
        head = leading.group("head").strip()
        looks_like_toc = ".." in raw or re.search(r"[\.·…]{2,}", raw) or _CN_HARD.search(head) or re.search(r"[章节]", head)
        if looks_like_toc:
            title = _CN_ENUM.sub("", head).strip(" ：:.")
            hit = _CN_TITLE_MAP.get(title)
            if hit is not None:
                section, priority = hit
                return section, priority, title, True, _is_hard(head), len(raw), int(leading.group("page"))
    matched = _CN_TOC.match(raw)
    if matched and (matched.group("page") or matched.group("page2")):
        head = matched.group("head").strip()
        title = _CN_ENUM.sub("", head).strip(" ：:.")
        hit = _CN_TITLE_MAP.get(title)
        if hit is not None:
            section, priority = hit
            page_raw = matched.group("page") or matched.group("page2")
            page = int(page_raw) if page_raw else None
            return section, priority, title, True, _is_hard(head), len(raw), page
    if len(raw) <= 80:
        title = _CN_ENUM.sub("", raw).strip(" ：:.")
        hit = _CN_TITLE_MAP.get(title)
        if hit is not None:
            section, priority = hit
            return section, priority, title, False, _is_hard(raw), len(raw), None
    parsed = _cn_prefix(raw)
    if parsed is None:
        return _cn_risk_heading(raw)
    section, priority, title, toc, hard, consumed = parsed
    return section, priority, title, toc, hard, consumed, None


_RISK_HEADING = re.compile(
    r"风险因素|不利影响的.{0,4}风险"
    r"|^(?:(?:公司|本公司|未来|今后|可能|生产经营中?|\d{4}\s*年度?|主要|当前)[^，。；;]{0,8})?面[临对]的.{0,8}风险"
    r"|^(?:主要)?风险(?:分析)?(?:及(?:其)?(?:应对|对策)(?:措施)?)?$"
    r"|^公司(?:的)?优势与风险"
)


def _cn_risk_heading(raw: str) -> tuple[str, int, str, bool, bool, int, None] | None:
    """旧版和中小板年报的风险小节标题五花八门（「对公司未来发展战略…产生不利影响的风险因素」「2015年面临的风险」），
    不在固定标题表里；只认带编号的短标题，「1、原材料价格波动的风险」这类单项风险不算。"""
    if len(raw) > 60 or _outline_rank(raw) not in (1, 2, 3):
        return None
    title = _CN_ENUM.sub("", raw).strip(" ：:.。")
    if title == "重大风险提示":
        # 2013–2014 年创业板把风险放在会计数据一章的「四、重大风险提示」；讨论章节里另有风险小节时让位。
        return "risk", 3, title, False, False, len(raw), None
    if not _RISK_HEADING.search(title):
        return None
    return "risk", 2, title, False, False, len(raw), None


def _cn_prefix(head: str) -> tuple[str, int, str, bool, bool, int] | None:
    """标题和正文挤在同一行时，从标题之后开始算正文。短标题必须有边界，避免「社会责任」切进「社会责任感」。"""
    enum = _CN_ENUM.match(head)
    base = enum.end() if enum else 0
    tail = head[base:]
    for title in sorted(_CN_TITLE_MAP, key=len, reverse=True):
        if not tail.startswith(title):
            continue
        after = base + len(title)
        if after < len(head) and head[after] in "”\"」』。":
            # 「…详见…“公司面临的风险和应对措施”。」折行后的引用，不是标题。
            return None
        boundary = after >= len(head) or head[after] in " \t：:。，,；;、"
        if not boundary and len(title) < 6:
            continue
        while after < len(head) and head[after] in " \t：:":
            after += 1
        section, priority = _CN_TITLE_MAP[title]
        if section == "mda" and len(title) < 8 and not _is_hard(head[:after]):
            continue
        return section, priority, title, False, _is_hard(head[:after]), after
    return None


def _anchors_us(text: str, form: str | None) -> list[Anchor]:
    item_map = _us_map(form)
    anchors: list[Anchor] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        parsed = _parse_us_line(line, item_map)
        if parsed is not None:
            section, num, toc, consumed = parsed
            anchors.append(
                Anchor(
                    section=section,
                    priority=0,
                    title=num,
                    start=offset,
                    content_start=_content_start(line, offset, consumed),
                    header=line.strip()[:120],
                    toc=toc,
                    hard=True,
                    rank=0,
                )
            )
        offset += len(line)
    return anchors


def _us_map(form: str | None) -> dict[str, str]:
    key = (form or "10-K").upper().replace("_", "-")
    if key in {"10Q", "10-Q"}:
        return dict(US_10Q_ITEMS)
    return dict(US_10K_ITEMS)


def _parse_us_line(line: str, item_map: dict[str, str]) -> tuple[str, str, bool, int] | None:
    raw = line.strip()
    if not raw:
        return None
    matched = _US_ITEM.match(raw)
    if not matched:
        return None
    num = matched.group("num").upper()
    if num not in item_map:
        return None
    rest = matched.group("rest")
    toc = bool(re.search(r"[\.·…]{3,}", rest) or (re.search(r"\s\d{1,4}\s*$", rest) and len(raw) < 140))
    if toc:
        return item_map[num], num, True, len(raw)
    words = list(re.finditer(r"[A-Za-z']+", rest))
    if len(words) <= 16:
        return item_map[num], num, False, len(raw)
    small = {"of", "and", "the", "a", "to", "for", "in", "on", "or"}
    cut = len(rest)
    for index, word in enumerate(words):
        letters = word.group(0).replace("'", "")
        if letters.lower() in small:
            continue
        heading = letters.isupper() or (letters[:1].isupper() and letters[1:].islower() and index < 14)
        if heading:
            continue
        cut = word.start()
        break
    consumed = matched.start("rest") + cut
    return item_map[num], num, False, consumed
