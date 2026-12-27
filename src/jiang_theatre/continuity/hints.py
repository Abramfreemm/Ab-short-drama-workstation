"""Conservative, source-local hints. None of these rules establish identity."""

from __future__ import annotations

import re
from collections.abc import Iterator

from jiang_theatre.models import Scene

_WEATHER = {
    spelling: label
    for label, spellings in (
        (
            "雨",
            "雨 雨天 雨夜 雨中 小雨 中雨 大雨 暴雨 阵雨 雷雨 细雨 毛毛雨 rain rainy raining drizzle downpour",
        ),
        ("雪", "雪 雪天 雪夜 雪中 小雪 中雪 大雪 暴雪 风雪 飘雪 snow snowy snowing blizzard"),
        ("雨夹雪", "雨夹雪 sleet"),
        ("晴", "晴 晴天 晴朗 晴空 晴空万里 sunny clear"),
        ("雾", "雾 雾天 雾中 薄雾 浓雾 大雾 fog foggy mist misty"),
        ("阴", "阴 阴天 阴沉 多云 cloudy overcast"),
        ("风", "大风 狂风 强风 windy"),
    )
    for spelling in spellings.split()
}
_MARKER = re.compile(
    r"内|外|内景|外景|内外|日夜|[日夜晨晚][内外]?|[内外][日夜晨晚]|清晨|早上|早晨|黎明|破晓|拂晓|"
    r"正午|中午|下午|午后|深夜|午夜|白天|凌晨|黄昏|傍晚|日落|晚上|"
    r"day|night|dawn|dusk|morning|afternoon|evening|noon|midnight"
)
_NUMBER = re.compile(
    r"^(?:\d{1,3}\s*[-—–.．]\s*\d{1,3}|第\s*[\d一二三四五六七八九十百零]+\s*[场幕]|场\s*\d+)"
)
_PREFIX = re.compile(r"^(?:INT\.?/EXT\.?|EXT\.?|INT\.?)\s+|^(?:场景|内景|外景)", re.I)
_PARENS = re.compile(r"[（(【\[]\s*(?:天气\s*[:：]\s*)?([^()（）【】\[\]]+?)[）)】\]]")
_FIELD = re.compile(r"(?:(?:heavy|light)\s+(?=(?:rain|snow)\b))?([^\s:：/、,，·|｜—–-]+)", re.I)


def _decoration(value: str) -> bool:
    return value in _WEATHER or _MARKER.fullmatch(value) is not None


def _unpack_marker(match: re.Match[str]) -> str:
    values = [field[1].casefold() for field in _FIELD.finditer(match[1])]
    if values and all(map(_decoration, values)):
        return " " + " ".join(values) + " "
    return match[0]


def _heading(scene: Scene) -> tuple[str, str | None]:
    # Older parser results can lose an initial 日/夜 in 日月潭 or 夜市. Use whole
    # fields of the actual heading, preserving punctuation within the location.
    text = scene.header.strip()
    if not text or text == "开篇（无场次标头）":
        return scene.location, None
    text = _NUMBER.sub("", text).lstrip(" \t:：、,，·")
    if _PREFIX.match(text):
        text = _PREFIX.sub("", text)
    elif text.startswith(("内", "外")) and (
        text == scene.header or text[1:].startswith(scene.location)
    ):
        text = text[1:]  # compact 外站台 夜, including legacy 外夜市 夜
    text = _PARENS.sub(_unpack_marker, text)
    fields = list(_FIELD.finditer(text))
    values = [field[1].casefold() for field in fields]
    start, end = 0, len(fields)
    # Leading English words can be part of a place (NIGHT MARKET, RAIN FOREST).
    while start < end and not values[start].isascii() and _decoration(values[start]):
        start += 1
    while start < end and _decoration(values[end - 1]):
        end -= 1
        if (
            end
            and values[end].isascii()
            and re.search(r"[-—–]", text[fields[end - 1].end() : fields[end].start()])
        ):
            break  # MOUNT SNOW - NIGHT
    place = text[fields[start].start() : fields[end - 1].end()] if start < end else "未标注场景"
    weather = next((_WEATHER[v] for v in values[:start] + values[end:] if v in _WEATHER), None)
    return " ".join(place.split())[:100], weather


# Actions are prose, not fields: require a weather expression rather than a
# substring such as 雨 in 雨伞, 小雨 in a character name, or rain in train.
_QUOTED = re.compile(r'“[^“”]*”|「[^「」]*」|"[^"]*"')
_ACTION = re.compile(
    r"(?P<雨夹雪>雨夹雪|\bsleet\b)"
    r"|(?P<雨>暴雨|骤雨|雷雨|大雨|细雨|阵雨|雨(?:声|点|滴|势|幕|丝|中|落|淅|夜|天|越下|下得|打在|水敲)|"
    r"(?:下|落)(?:起|着)?了?[小大]?雨|\b(?:raining|downpour|rain (?:falls|pours))\b)"
    r"|(?P<雪>暴雪|大雪|风雪|飘雪|雪花(?:飘|飞|纷|落)|雪(?:中|夜|天|越下|下得|纷飞)|"
    r"(?:下|飘)(?:起|着)?了?[小大]?雪|\b(?:snowing|blizzard|snow falls)\b)"
    r"|(?P<晴>放晴|天晴|晴天|晴空万里|天气晴朗|阳光明媚|\bsunny\b)"
    r"|(?P<雾>浓雾|大雾|薄雾|雾气弥漫|起雾|\bfog(?:gy)?\b)"
    r"|(?P<阴>阴天|阴云密布|乌云密布|天气阴沉|\bovercast\b)"
    r"|(?P<风>狂风|大风呼啸|刮起大风|\bwindy\b)",
    re.I,
)
_UNCERTAIN_WEATHER = re.compile(
    r"未|没有?|不|无|要|将|会|可能|预报|明天|昨天|如果|假如|希望|想起|\b(?:not|no|if|will)\b", re.I
)


def space_variant(scene: Scene) -> tuple[str, str | None, int | None]:
    """Return a stable place and first explicit weather evidence, preferring the slugline."""
    place, weather = _heading(scene)
    if weather:
        return place, weather, scene.source_line
    for line in scene.lines:
        if line.kind != "action":
            continue
        text = _QUOTED.sub(" ", line.text).strip(" \t（()）【】[]。.!！")
        if weather := _WEATHER.get(text.casefold()):
            return place, weather, line.source_line
        for match in _ACTION.finditer(text):
            before = text[max(0, match.start() - 10) : match.start()]
            after = text[match.end() : match.end() + 3]
            if _UNCERTAIN_WEATHER.search(re.split(r"[。；，,！!]", before)[-1]) or after.startswith(
                ("伞", "衣", "鞋", "山", "停", "已停", "已经停", "吗", "?", "？")
            ):
                continue
            return place, match.lastgroup, line.source_line
    return place, None, None


_NAME = r"(?:[\u3400-\u9fff]{2,5}|[A-Za-z](?:['’\-]?[A-Za-z]){0,19})"
_ALIAS = re.compile(
    rf"(?<!\w)({_NAME})\s*(?:[（(【\[，,]\s*|[：:](?!\s*就是)\s*)?"
    r"(?:又名|别名|化名|真名|本名|原名|曾用名|就是)\s*(?:[:：]\s*)?"
    rf"[“‘「\"']?({_NAME})(?!\w)(?![”’」\"']?\s*[?？])"
)


def explicit_pairs(text: str) -> Iterator[tuple[str, str]]:
    """Yield local alias candidates in reading order, never spanning two lines."""
    for line in text.splitlines():
        for match in _ALIAS.finditer(line):
            left, right = match.groups()
            if left == right or left.endswith(("不", "没", "未", "并非", "可能", "或许", "是不是")):
                continue
            if left.startswith(("如果", "假如", "难道", "也许", "不是", "听说")):
                continue
            if right.startswith(("不", "没", "要", "想", "在", "那个", "一个")) or "的" in right:
                continue
            if not right.endswith(("吗", "么", "吧", "呢", "了")):
                yield left, right


_COMPOUND = re.compile(
    r"欧阳|司马|上官|诸葛|夏侯|皇甫|尉迟|公孙|令狐|慕容|司徒|东方|南宫|西门|北堂|端木|独孤|"
    r"宇文|长孙|司空|轩辕|钟离|百里|闻人|赫连|澹台|拓跋|呼延|濮阳|贺兰|申屠|左丘|南郭|东郭"
)
_TITLE = re.compile(
    r"小姐|先生|女士|太太|夫人|少爷|老爷|总|总裁|总监|总经理|经理|董|董事|董事长|老板|主任|主管|"
    r"秘书|助理|医生|护士|律师|警官|老师|教授|师傅|导演|校长|院长|局长|部长|队长"
)


def title_surname(name: str) -> str | None:
    """Recognize a surname plus an explicit title, not a prefix of an ordinary name."""
    name = name.strip()
    if _TITLE.fullmatch(name) or not re.fullmatch(r"[\u3400-\u9fff]{2,5}", name):
        return None
    surname = name[:2] if _COMPOUND.match(name) else name[0]
    if surname in "副总老小大男女前新这那一二三四五六七八九" or not _TITLE.fullmatch(
        name[len(surname) :]
    ):
        return None
    return surname
