"""Pure text, date, and duration matching for Telegram search."""
import difflib
import math
import re


def parse_keywords(raw):
    """关键词串 → (包含词, 排除词)。逗号分隔；词首 - 表示排除。

    例：'4K,预告片,-广告' → (['4k','预告片'], ['广告'])
    """
    includes, excludes = [], []
    for tok in re.split(r"[,，]", (raw or "").strip()):
        tok = tok.strip()
        if not tok:
            continue
        if tok.startswith("-"):
            w = tok[1:].strip()
            if w:
                excludes.append(w.lower())
        else:
            includes.append(tok.lower())
    return includes, excludes


def kw_match(text, includes, excludes):
    """大小写不敏感子串匹配：包含词命中任一即可，排除词命中任一即否决"""
    t = (text or "").lower()
    if includes and not any(w in t for w in includes):
        return False
    if excludes and any(w in t for w in excludes):
        return False
    return True


SEARCH_MODES = {
    "phrase": "精确短语",
    "all": "包含全部词",
    "any": "包含任一词",
    "fuzzy": "模糊匹配",
    "regex": "正则表达式",
}


def fuzzy_term_hit(t, term):
    """模糊判断 term 是否近似出现在文本 t（均已小写）。
    短词直接子串；长词用滑窗相似度，避免全量两两比较。"""
    if not term:
        return True
    if term in t:
        return True
    if len(term) <= 2 or len(t) < 2:
        return False
    sm = difflib.SequenceMatcher(None, term, autojunk=False)
    if len(term) >= len(t):
        sm.set_seq2(t)
        return sm.ratio() >= 0.72
    L = len(term)
    step = max(1, L // 3)
    best = 0.0
    for i in range(0, len(t) - L + 1, step):
        sm.set_seq2(t[i:i + L])
        r = sm.ratio()
        if r >= 0.72:
            return True
        if r > best:
            best = r
    return best >= 0.72


def advanced_match(text, terms, mode, excludes, raw=""):
    """高级文本匹配。terms 为包含词（小写），excludes 为排除词。"""
    t = (text or "").lower()
    if excludes and any(w in t for w in excludes):
        return False
    if not terms:
        return True
    if mode == "phrase":
        return (raw or "").strip().lower() in t
    if mode == "all":
        return all(w in t for w in terms)
    if mode == "any":
        return any(w in t for w in terms)
    if mode == "regex":
        try:
            return re.search(raw, text or "", re.IGNORECASE) is not None
        except re.error:
            return False
    if mode == "fuzzy":
        return any(fuzzy_term_hit(t, w) for w in terms)
    return any(w in t for w in terms)


def _parse_date(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        import datetime as _dt
        return _dt.datetime.combine(
            _dt.date.fromisoformat(s), _dt.time(), tzinfo=_dt.timezone.utc
        )
    except Exception:
        return None


def _date_in_range(dt, dfrom, dto):
    if dt is None:
        return True   # 无日期的不因其被滤掉
    if dfrom and dt < dfrom:
        return False
    if dto and dt > dto:
        return False
    return True


def _document_duration(document):
    """Keep fractional Telegram durations for accurate comparisons."""
    for attribute in getattr(document, "attributes", None) or ():
        if type(attribute).__name__ == "DocumentAttributeVideo":
            try:
                raw = getattr(attribute, "duration", None)
                if isinstance(raw, bool):
                    return None
                seconds = float(raw)
            except (TypeError, ValueError, OverflowError):
                return None
            return seconds if math.isfinite(seconds) and seconds >= 0 else None
    return None


def _duration_in_range(seconds, minimum, maximum):
    """Check an inclusive duration range expressed in seconds.

    Unknown duration is rejected only when a bound is requested, because the
    caller cannot prove that the video satisfies that constraint.
    """
    try:
        minimum = float(minimum or 0)
        maximum = float(maximum or 0)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(minimum) or not math.isfinite(maximum):
        return False
    if minimum < 0 or maximum < 0:
        return False
    if minimum and maximum and minimum > maximum:
        return False
    if seconds is None:
        return not minimum and not maximum
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(seconds):
        return False
    if seconds < 0:
        return False
    if minimum and seconds < minimum:
        return False
    if maximum and seconds > maximum:
        return False
    return True
