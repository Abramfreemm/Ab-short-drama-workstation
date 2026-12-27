"""Literal, field-relative illumination cues, independent of shots and inferred state."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Annotated, Literal, NamedTuple, Self, cast, get_args

from pydantic import Field, model_validator

from jiang_theatre.beats.contracts import BeatPlan
from jiang_theatre.beats.signals import mask_quotes
from jiang_theatre.camera.visibility import asserted, is_remote
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Positive

SourceKind = Literal[
    "sun",
    "sky",
    "window",
    "moon",
    "ceiling",
    "lamp",
    "street",
    "headlights",
    "neon",
    "screen",
    "fire",
    "candle",
    "flashlight",
    "practical",
]
TimeOfDay = Literal["晨", "日", "黄昏", "夜"]
Weather = Literal["晴", "阴", "雨", "雪", "雾", "雷雨"]
Space = Literal["内", "外"]
_Field = Literal["header", "text", "emotion"]
_Kind = Literal[
    "place", "time", "weather", "source", "side", "switch", "color", "blackout", "power"
]
_VALUES: dict[_Kind, tuple[str, ...]] = {
    "place": get_args(Space),
    "time": get_args(TimeOfDay),
    "weather": get_args(Weather),
    "source": get_args(SourceKind),
    "side": ("左", "右", "前", "后", "顶"),
    "switch": ("on", "off", "flicker"),
    "color": ("冷", "暖", "中性"),
    "blackout": ("on",),
    "power": ("on", "off"),
}


class Evidence(ContractModel):
    """One explicit cue. The half-open span indexes the original BeatPlan field."""

    scene: Positive
    source_line: Positive
    line_id: Positive | None = None
    field: _Field
    span: tuple[Annotated[int, Field(strict=True, ge=0)], Positive]
    excerpt: str = Field(strict=True, min_length=1)
    kind: _Kind
    value: str = Field(strict=True)
    source: SourceKind | None = None

    @model_validator(mode="after")
    def _check_evidence(self) -> Self:
        if (self.field == "header") != (self.line_id is None):
            raise ValueError("场头不带正文编号，正文证据必须有正文编号")
        if self.span[1] - self.span[0] != len(self.excerpt):
            raise ValueError("证据词位与摘录长度不一致")
        if self.value not in _VALUES[self.kind]:
            raise ValueError("灯光证据值与类别不符")
        if self.kind == "source" and self.value != self.source:
            raise ValueError("光源证据必须标明相同的光源类型")
        if self.kind == "switch" and not self.source:
            raise ValueError("开关必须指向具体光源")
        if self.source and self.kind not in ("source", "switch", "side", "color"):
            raise ValueError("此类证据不指向光源")
        return self


class _Hit(NamedTuple):
    start: int
    end: int
    kind: _Kind
    value: str
    source: SourceKind | None = None


# Scene headings are tokens, not substring searches (夜市, 日月潭, 外滩, Rainier).
_LABELS: dict[str, tuple[_Kind, str]] = {}
for _kind, _value, _words in (
    ("place", "内", "内 内景 室内 int interior"),
    ("place", "外", "外 外景 室外 ext exterior"),
    ("time", "晨", "晨 清晨 早上 早晨 黎明 拂晓 破晓 日出 dawn sunrise morning"),
    ("time", "日", "日 白天 日间 上午 中午 正午 午后 下午 day daytime noon afternoon"),
    ("time", "黄昏", "黄昏 傍晚 日落 暮色 dusk sunset twilight"),
    ("time", "夜", "夜 晚 深夜 半夜 午夜 凌晨 晚上 夜晚 夜间 night evening midnight"),
    ("weather", "晴", "晴 晴天 晴朗 晴空 sunny clear"),
    ("weather", "阴", "阴 阴天 阴沉 多云 overcast cloudy"),
    ("weather", "雨", "雨 雨天 暴雨 大雨 中雨 小雨 细雨 阵雨 rain rainy raining downpour drizzle"),
    ("weather", "雪", "雪 雪天 大雪 小雪 暴雪 snow snowy snowing blizzard"),
    ("weather", "雾", "雾 雾天 薄雾 晨雾 大雾 浓雾 fog foggy mist misty"),
    ("weather", "雷雨", "雷雨 雷阵雨 雷暴 雷暴雨 thunderstorm thunderstorms"),
):
    for _word in _words.split():
        _LABELS[_word] = cast(_Kind, _kind), _value
_LABEL = re.compile(r"[\w]+")
_COMPACT = re.compile(
    r"内景|外景|室内|室外|[内外]|清晨|黄昏|傍晚|深夜|[晨日夜晚]|雷雨|暴雨|[雨雪雾晴阴]"
)
_MIXED = re.compile(r"\b(?:int\.?\s*/\s*ext|ext\.?\s*/\s*int)\b|内\s*/\s*外", re.I)


def _heading(text: str) -> Iterator[_Hit]:
    # Both numbered headings and compact time/place labels such as 夜外 and 雨夜.
    mixed = _MIXED.search(text)
    for token in _LABEL.finditer(text):
        label = token[0].lower()
        a, b = token.span()
        if prefix := re.match(r"第[零一二三四五六七八九十百\d]+[场幕]|\d+", label):
            a += prefix.end()
            label = label[prefix.end() :]
        parts = list(_COMPACT.finditer(label))
        if label in _LABELS:
            kind, value = _LABELS[label]
            if not (kind == "place" and mixed):
                yield _Hit(a, b, kind, value)
        elif 2 <= len(parts) <= 3 and sum(len(p[0]) for p in parts) == len(label):
            if len({_LABELS[p[0]][0] for p in parts}) == len(parts):
                for p in parts:
                    yield _Hit(a + p.start(), a + p.end(), *_LABELS[p[0]])
        elif label.startswith(("内景", "外景")):
            yield _Hit(a, a + 2, *_LABELS[label[:2]])


# Descriptions require a present phenomenon, not an umbrella, wet clothes or a forecast.
_WEATHER: dict[Weather, str] = {
    "雷雨": r"雷(?:阵|暴)?雨(?:交加)?|电闪雷鸣|\bthunderstorms?\b",
    "雨": r"下(?:起了?|着|了)?(?:暴|大|中|小|细|阵)?雨(?!衣|伞|鞋|靴)|"
    r"(?:倾盆大|暴|大|细|骤|急|阵|瓢泼大)雨(?!衣|伞|鞋|靴|后|前|季)(?:敲窗|倾盆|如注)?|小雨(?=淅沥|绵绵|落下|纷飞)|"
    r"雨(?:点|滴|丝|幕|声)?(?:敲|打|拍|砸|淋|落|洒|滴|飘|倾泻|倾盆|淅沥|滂沱|越下|下着|下得|纷飞|如注)|雨中|"
    r"\b(?:raining|downpour|drizzles?|drizzling|(?:heavy )?rain (?:falls?|pours?|lashes|hits?|pounds?|beats?|starts?|is falling))\b",
    "雪": r"下(?:起了?|着|了)?(?:大|小|暴)?雪|(?:大|暴|小)雪(?:纷飞|飘落|弥漫|漫天|落下)|雪花(?:从|飘|落|纷飞)|飘雪|雪中|"
    r"\b(?:snowing|blizzard|snow (?:falls?|drifts?|is falling))\b",
    "雾": r"(?:浓|大|薄|晨)雾(?!霾|后)|雾(?:气?弥漫|气?笼罩|从|升起|漫起|蒙蒙)|起雾|\b(?:foggy|misty|(?:thick |dense )?fog (?:rolls?|covers?|hangs?))\b",
    "晴": r"天气晴朗|晴空万里|天(?:气)?放晴|雨过天晴|\b(?:sunny|clear skies)\b",
    "阴": r"阴天|天色阴沉|乌云密布|阴云密布|\b(?:overcast|cloudy skies)\b",
}
_WEATHER_RE = re.compile(
    "|".join(f"(?P<{key}>{pattern})" for key, pattern in _WEATHER.items()), re.I
)
_TIME_NOW: dict[TimeOfDay, str] = {
    "晨": r"天(?:刚|渐渐)?破晓|黎明到来|清晨时分|\bdawn breaks\b",
    "日": r"已是白天|正午时分|此时正午|\bit is noon\b",
    "黄昏": r"黄昏降临|已是黄昏|傍晚时分|\bdusk falls\b",
    "夜": r"夜幕降临|已是深夜|夜色降临|入夜了|\bnight falls\b",
}
_TIME_RE = re.compile("|".join(f"(?P<{key}>{pattern})" for key, pattern in _TIME_NOW.items()), re.I)
_POWER_OFF = re.compile(
    r"(?:停电|断电|跳闸|供电中断|电力中断)(?:了)?(?!话|通知|公告|演习|演练|预案|警告|计划|前|的消息)|"
    r"\b(?:power (?:goes out|cuts out|fails|outage|is cut)|power cut)\b",
    re.I,
)
_POWER_ON = re.compile(
    r"恢复(?:了)?(?:供电|电力|照明|灯光)|(?:电力|供电|照明|灯光)(?:又|重新)?恢复了?|"
    r"(?:又|重新)?来电(?:了|(?=[，。；,、;！!）)\s]|$))|"
    r"\b(?:power (?:comes back(?: on)?|returns|is restored)|lights come back on)\b",
    re.I,
)
_BLACK = re.compile(
    r"黑场|一片漆黑|一片黑暗|(?:伸手)?不见五指|(?:全场|全屋|四周|房间|屋内|室内|画面|舞台)?(?:全暗|陷入黑暗)|"
    r"\b(?:blackout|pitch[- ]black|total darkness|fade to black)\b",
    re.I,
)
_PHONE = re.compile(r"手机|电话|来电显示|接到|接听|收到|铃声|响起|联系人|陌生|未接|屏幕|号码")


def _environment(text: str) -> Iterator[_Hit]:
    for m in _TIME_RE.finditer(text):
        yield _Hit(*m.span(), "time", cast(str, m.lastgroup))
    for m in _WEATHER_RE.finditer(text):
        yield _Hit(*m.span(), "weather", cast(str, m.lastgroup))
    for m in _POWER_OFF.finditer(text):
        yield _Hit(*m.span(), "power", "off")
    for m in _POWER_ON.finditer(text):
        if "来电" in m[0] and _PHONE.search(text, max(0, m.start() - 12), m.end() + 8):
            continue
        yield _Hit(*m.span(), "power", "on")
    for m in _BLACK.finditer(text):
        yield _Hit(*m.span(), "blackout", "on")


# A noun alone is not an assertion that the fixture is lit. Consume the longest
# name once; in particular a single 车灯 is not also a separate generic 灯.
_NAMES: dict[SourceKind, str] = {
    "sun": r"太阳光?|阳光|日光(?!灯)|晨光|夕阳|\b(?:sunlight|sunshine|sunbeams?|sun)\b",
    "sky": r"天空光|天光|自然光|\b(?:skylight|daylight)\b",
    "window": r"窗(?:外|内|户)?(?:的)?光线?|落地窗|窗户|窗(?:外|内)?|\bwindow(?: light)?\b",
    "moon": r"月光|月色|\bmoonlight\b",
    "ceiling": r"天花板灯|吸顶灯|顶灯|吊灯|日光灯|荧光灯|顶光|\b(?:ceiling|overhead|fluorescent) lights?\b",
    "lamp": r"落地灯|床头灯|台灯|桌灯|壁灯|油灯|\b(?:(?:desk|bedside|table|floor|wall) )?lamps?\b",
    "street": r"路灯|街灯|\bstreet ?(?:lights?|lamps?)\b",
    "headlights": r"汽车大灯|汽车前灯|汽车灯|车大灯|车头灯|车灯|前大灯|远光灯|近光灯|\bheadlights?\b",
    "neon": r"霓虹灯?|\bneon(?: signs?| lights?)?\b",
    "flashlight": r"(?:手机)?手电筒?|手持电筒|\b(?:flashlights?|torch(?:es)?)\b",
    "screen": r"手机屏幕?|电脑屏幕?|电视屏幕?|显示屏|显示器|屏幕|投影(?:仪|机|幕布|屏幕?)?|电视机?|手机|"
    r"\b(?:(?:phone|tv|monitor|computer|laptop) )?(?:screens?|displays?)\b|\b(?:tv|projector|monitor|projection)\b",
    "fire": r"火光|篝火|炉火|火焰|壁炉|\b(?:firelight|campfire|fireplace|flames?)\b",
    "candle": r"烛光|烛火|蜡烛|\b(?:candlelight|candles?)\b",
    "practical": r"应急灯|走廊灯|灯笼|灯泡|电灯|灯光|灯|\b(?:practical )?lights?\b",
}
_NAME = re.compile("|".join(f"(?P<{key}>{pattern})" for key, pattern in _NAMES.items()), re.I)
_SIDE = r"[左右](?:侧|方|边)|正?[前后](?:方|侧|面)|身后|背后|头顶|上方|正上方|顶上|(?<=[从自])[左右前后]|\b(?:left|right|front|back|behind|above|overhead)\b"
_COLOR = (
    r"冷(?:白|蓝)?色?|暖(?:白|黄|橙)?色?|中性(?:白|色)?|\b(?:cool|cold|warm|neutral)(?: white)?\b"
)
_MOD = rf"(?:{_SIDE}|{_COLOR}|[那这一两]盏|桌上|床头|墙上|门口|屋里|房间里|唯一|最后一盏|所有|全部|一排|一束|一缕|远处|画面|从|\b(?:all|the|a|his|her)\b)"
_BEFORE = re.compile(
    rf"(?:(?P<on>打开|开启|点亮|点燃|开亮|按亮|(?<![离挪推走拉避闪躲移分拨转睁])开(?!关)|\b(?:turns?|switches?) on\b|\blights?\b)|"
    rf"(?P<off>关掉|关闭|关上|熄灭|吹灭|关(?!开)|\b(?:turns?|switches?) off\b|\bblows? out)|"
    rf"(?P<front>把|将|\b(?:turns?|switches?)\b))?了?\s{{0,3}}(?:{_MOD}(?:的)?\s{{0,3}}){{0,5}}\Z",
    re.I,
)
_AFTER = re.compile(
    rf"(?:突然|忽然|骤然|瞬间|缓缓|慢慢|一下子|重新|亮了又|全部|同时|依次|一齐|全都|一下|全|都|又|被|正|还|已|再|一直|仍|\s+(?:suddenly|slowly|is|are|was|were|now)\b){{0,3}}\s{{0,3}}"
    rf"(?:(?P<off>熄灭|熄了|熄掉|关掉|关闭|吹灭|关上|灭掉|灭了?|暗下去|暗了下来|关了|\b(?:go(?:es)? (?:out|dark)|turns? off|switch(?:es)? off|off|went out)\b)|"
    rf"(?P<flicker>闪烁|闪动|忽明忽暗|明灭|一闪一闪|闪了几下|闪了闪|闪了一下|闪亮|\b(?:flickers?|flashes|blinks?)\b)|"
    rf"(?P<on>亮了起来|亮起来|亮起|亮了|打开|点亮|点燃|开启|开了|\b(?:comes? on|turns? on|switch(?:es)? on|lights? up|on)\b)|"
    rf"(?P<lit>(?:发出|泛着|散发出|透出|透进|射出|投下|投射出|洒下|亮着|映出|的)(?:一[道束缕片点])?(?:微弱的|柔和的)?(?:{_COLOR})?的?光(?:线|芒)?|"
    rf"亮着|开着|长明|通明|发亮|燃烧|摇曳|跳动|照亮|映亮|照在|照着|照出|照进来?|照来|照射|射入|射进来?|透进来?|洒下|洒在|打在|扫过|划过|"
    rf"\b(?:shines?|glows?|burns?|streams?|spills?|illuminates?|lights? up|casts? (?:a )?(?:warm |cool )?light)\b))了?",
    re.I,
)
_DISPLAY = re.compile(
    r"(?:上(?:是|显示着?|出现了?|放映着?|播放着?)|显示着?|播放着?|投出|\s+(?:shows?|displays?)\b)[^。；，,;！？!?（）()]{1,24}",
    re.I,
)
_DEPICTED = re.compile(
    r"(?:投影|屏幕|电视|视频|照片|海报|画面)(?:里|中|上是|上播放|上显示|上出现)|\b(?:screen|projection|tv) (?:shows?|displays?)\b",
    re.I,
)
_DIRECTION = re.compile(
    rf"(?:从|自|来自)(?:画面)?(?:{_SIDE})(?:的)?(?:窗户?|门缝|上方)?(?:斜斜地|直直地|斜)?(?:照|射|洒|透|打|投)(?:进来|下来|射|入|出|进|来|在|下|向)?|"
    rf"\s+from (?:the )?(?:{_SIDE})\b",
    re.I,
)
_INTRINSIC = re.compile(
    r"(?:光线?|月色|烛火|火焰|sunlight|sunshine|sunbeams?|daylight|moonlight|window light|firelight|candlelight)$",
    re.I,
)
_FRAME = re.compile(
    r"画面|镜头|屏幕(?:左|右)|银幕|\b(?:screen|camera|frame)[- ](?:left|right)\b", re.I
)
_NO_FIXTURE = re.compile(
    r"的开关|开关|罩|芯|座|壳|架|旁|边|箱|店|牌|城|浴|花园|街|酒店|小区|大厦|恢复|又恢复|重新恢复"
)
_ALL = re.compile(r"所有|全部|全都|全|都|\ball\b", re.I)
_SIDE_WORD = re.compile(_SIDE, re.I)
_COLOR_WORD = re.compile(_COLOR, re.I)


def _side(word: str) -> str:
    for value, pattern in (
        ("左", "左|left"),
        ("右", "右|right"),
        ("前", "前|front"),
        ("后", "后|behind|back"),
    ):
        if re.search(pattern, word, re.I):
            return value
    return "顶"


def _lights(text: str, *, header: bool) -> Iterator[_Hit]:
    end = 0
    for noun in _NAME.finditer(text):
        if noun.start() < end:
            continue
        name = noun[0]
        source = cast(SourceKind, noun.lastgroup)
        # Attach only a closed vocabulary of immediate modifiers, never a free
        # gap back to a person's left hand, the preceding fixture or a quote.
        base = max(end, noun.start() - 48)
        before = _BEFORE.search(text[base : noun.start()])
        if before is None:
            continue
        a, b = base + before.start(), noun.end()
        a += len(before[0]) - len(before[0].lstrip())
        prefix = before.lastgroup
        suffix = _AFTER.match(text, b)
        if suffix and suffix[0].strip().lower() in ("on", "off") and prefix != "front":
            suffix = None  # a lamp on the table, not a switch
        switch = prefix if prefix in ("on", "off") else None
        if suffix:
            b = suffix.end()
            if suffix.lastgroup in ("on", "off", "flicker"):
                switch = suffix.lastgroup
        elif source == "screen" and (display := _DISPLAY.match(text, b)):
            # The projected image proves the display is on, not that its
            # depicted weather, color, direction or lamps are on the set.
            end = display.end()
            yield _Hit(a, end, "source", source, source)
            continue
        elif (
            not switch and not _DIRECTION.match(text, b) and (header or not _INTRINSIC.search(name))
        ):
            continue
        if (
            source == "window"
            and not _INTRINSIC.search(name)
            and not (suffix and suffix.lastgroup == "lit")
        ):
            continue
        if name == "手机" and (not suffix or suffix[0] in ("打开", "开启", "关掉", "关闭")):
            continue
        if not suffix and (_NO_FIXTURE.match(text, b) or text[max(0, a - 2) : a] == "恢复"):
            continue
        if direction := _DIRECTION.match(text, b):
            b = direction.end()
        phrase = text[a:b]
        end = b
        if switch == "off":
            if name.lower() in ("灯", "灯光", "电灯", "lights") and _ALL.search(phrase):
                yield _Hit(a, b, "blackout", "on")
            else:
                yield _Hit(a, b, "switch", "off", source)
            continue
        yield _Hit(a, b, "source", source, source)
        if switch:
            yield _Hit(a, b, "switch", switch, source)
        if side := _SIDE_WORD.search(phrase):
            if not _FRAME.search(text, max(0, a - 8), b):
                yield _Hit(a, b, "side", _side(side[0]), source)
        elif name in ("顶灯", "顶光", "吸顶灯", "天花板灯"):
            yield _Hit(a, b, "side", "顶", source)
        if color := _COLOR_WORD.search(phrase):
            tone = color[0].lower()
            value = (
                "暖"
                if tone.startswith(("暖", "warm"))
                else "中性"
                if tone.startswith(("中性", "neutral"))
                else "冷"
            )
            yield _Hit(a, b, "color", value, source)


_SENTENCE = re.compile(r"[。！？?!；;\r\n]+|\.(?=\s|$)|\Z")
_NOT_HERE = re.compile(
    r"即将|将要|快要|正打算|决定|希望|预计|预报|预告|预警|预演|演练|明天|昨日|昨天|当年|曾经|回想|记得|记忆|闪回|梦境|幻象|"
    r"(?:打算|正要|将会|将|要|会)(?:突然|再次)?(?:开灯|关灯|打开|关闭|关掉|停电|断电|来电|下雨|下雪|亮起|熄灭)|"
    r"听说|据说|说起|说道|写着|传言|传闻|台词|念道|电话里|电话那头|远端|视频中|电视里|画外音|旁白|"
    r"\b(?:will|would|could|should|may|tomorrow|yesterday|intends? to|about to|going to|wants? to|recalls?|flashback|forecast|says?|said|off[- ]screen)\b",
    re.I,
)


def _asserted(text: str, quotes: list[str]) -> str:
    # 不见五指 is affirmative darkness, not a negated stage direction. Hide
    # just that negator from the shared filter, leaving every offset untouched.
    if "不见五指" not in text:
        return asserted(text, quotes, direction=True)
    clean = asserted(text.replace("不见五指", "暗见五指"), quotes, direction=True)
    return "".join(c if c == " " else raw for raw, c in zip(text, clean, strict=True))


def _collect(
    scene: int, number: int, line_id: int | None, field: _Field, raw: str, clean: str
) -> Iterator[Evidence]:
    start = 0
    for stop in _SENTENCE.finditer(clean):
        body = clean[start : stop.start()]
        if body.strip() and not _NOT_HERE.search(body):
            depicted = _DEPICTED.search(body)
            live = body[: depicted.start()] if depicted else body
            hits = list(_heading(live)) if field == "header" else list(_environment(live))
            hits.extend(h for h in _lights(body, header=field == "header") if h.start <= len(live))
            for hit in sorted(hits, key=lambda h: h.start):
                a, b = start + hit.start, start + hit.end
                if raw[a:b] != clean[a:b]:
                    continue
                yield Evidence(
                    scene=scene,
                    source_line=number,
                    line_id=line_id,
                    field=field,
                    span=(a, b),
                    excerpt=raw[a:b],
                    kind=hit.kind,
                    value=hit.value,
                    source=hit.source,
                )
        start = stop.end()


def extract_evidence(beats: BeatPlan) -> tuple[Evidence, ...]:
    """Read scene headers, action lines and local parentheticals in script order."""
    result: list[Evidence] = []
    rows = (line for unit in beats.units for line in unit.lines)
    for scene in beats.scenes:
        quotes: list[str] = []
        header = scene.header
        result.extend(
            _collect(
                scene.scene, scene.source_line, None, "header", header, mask_quotes(header, [])
            )
        )
        for _ in scene.line_ids:
            row = next(rows)
            if row.voice == "vo" or is_remote(row):
                mask_quotes(row.text, quotes)
                continue
            if row.emotion and not quotes:
                clean = _asserted(row.emotion, [])
                result.extend(
                    _collect(
                        scene.scene, row.source_line, row.line_id, "emotion", row.emotion, clean
                    )
                )
            if row.kind == "action":
                clean = _asserted(row.text, quotes)
                result.extend(
                    _collect(scene.scene, row.source_line, row.line_id, "text", row.text, clean)
                )
            else:
                mask_quotes(row.text, quotes)
    return tuple(result)
