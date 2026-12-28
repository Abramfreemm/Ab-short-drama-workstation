"""Literal visual directions, independent of style choices and scene state."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Literal, Self, cast

from pydantic import Field, model_validator

from jiang_theatre.asset_pack.details import _COLOR, _MATERIAL
from jiang_theatre.beats.signals import _END, mask_quotes
from jiang_theatre.camera.visibility import asserted, is_remote
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Positive
from jiang_theatre.soundscape.plan import SoundPlan
from jiang_theatre.timing.contracts import Offset

VisualKind = Literal[
    "era", "region", "color", "material", "monochrome", "full_color", "live", "cel", "cg"
]
_Field = Literal["header", "text", "emotion"]


class StyleCue(ContractModel):
    scene: Positive
    frame_id: Positive | None = None
    line_id: Positive | None = None
    source_line: Positive
    field: _Field
    span: tuple[Offset, Positive]
    excerpt: str = Field(strict=True, min_length=1, pattern=r"\S")
    kind: VisualKind

    @model_validator(mode="after")
    def check_source(self) -> Self:
        header = self.field == "header"
        if (self.frame_id is None) != header or (self.line_id is None) != header:
            raise ValueError("仅场头不带原文片号与正文编号")
        if self.span[1] - self.span[0] != len(self.excerpt):
            raise ValueError("视觉摘录与原文区间长度不符")
        word = _WORD.fullmatch(self.excerpt)
        if not word or word.lastgroup != self.kind:
            raise ValueError("视觉原词与类别不符")
        return self


def _mode(zh: str, en: str) -> str:
    # Require a frame-level subject or a complete mode label. In particular,
    # 画面为黑白相间的衣物 is an object description, not a change of mode.
    return (
        rf"(?:画面|镜头|全片|全场)(?:逐渐|渐渐|重新|突然)?(?:为|是|采用|变为|变成|转为|转成|切为|切换为|恢复为|[：:])"
        rf"[ \t]{{0,3}}(?:{zh})(?:画面)?(?=\s*(?:$|[，,、：:）)】\]]|随后|然后|并|再|又|日|夜|晨))|"
        rf"(?:{zh})画面|"
        rf"\b(?:the )?(?:frame|scene|shot|image|picture) (?:is|turns|becomes|switches to|changes to|returns to|fades to) "
        rf"(?:in )?(?:{en})(?=$|[,):\]]| (?:and|then)\b)|\b(?:{en}) (?:frame|scene|shot)\b(?=$|[,):\]])"
    )


_GARMENT = (
    r"衬衫|衬衣|工作服|外套|风衣|大衣|西装|西服|制服|校服|旗袍|长袍|礼服|连衣裙|长裙|短裙|裙子?|"
    r"毛衣|上衣|夹克|卫衣|围巾|领带|长裤|裤子|皮鞋|高跟鞋|帽子|手套"
)
_EN_COLOR = r"(?:dark |light |deep |pale )?(?:black|white|gr[ae]y|red|blue|green|yellow|purple|pink|brown|orange|golden|silver)"
_EN_GARMENT = r"shirt|blouse|coat|jacket|dress|skirt|suit|uniform|overalls|scarf|tie|gown|sweater|trousers|shoes|hat|gloves"
_RULES: dict[VisualKind, str] = {
    "monochrome": _mode(r"黑白(?:色调)?", r"monochrome|black[- ]and[- ]white|b&w"),
    "full_color": _mode(r"彩色|全彩", r"(?:full[- ])?colou?r"),
    "live": _mode(r"真人实拍", r"live[- ]action"),
    "cel": _mode(r"(?:二维|2D|手绘)动画", r"(?:2D|cel|hand-drawn) animation"),
    "cg": _mode(r"(?:三维|3D|CG)动画", r"(?:3D|CG|CGI) animation|CGI"),
    "era": (
        r"民国(?:时期|初年|末年)?|清末|晚清|(?:唐|宋|明|清)朝(?:时期)?|"
        r"(?<!\d)(?:1\d{3}|20\d{2})年代?|\b(?:1\d{3}|20\d{2})s?\b|"
        r"\b(?:Republican era|(?:Tang|Song|Ming|Qing) dynasty)\b"
    ),
    "region": (
        r"上海(?!报|鲜|边|堤|岸|面|滩边)|广州|江南|香港|北京|南京|杭州|深圳|重庆|成都|澳门|台北|"
        r"\b(?:Shanghai|Guangzhou|Jiangnan|Hong Kong|Beijing|Nanjing|Hangzhou|Shenzhen|Chongqing|Chengdu|Macau|Taipei)\b"
    ),
    "material": (
        rf"{_MATERIAL}|丝绸|真丝|棉布|亚麻|绒布|青石|瓷砖|"
        r"\b(?:brass|bronze|copper|steel|metal|wooden|wood|silk|cotton|linen|leather|marble|ceramic|plastic)\b"
    ),
    "color": (
        rf"(?:{_COLOR}|[黑白灰红蓝绿黄紫粉棕橙青金银褐])的?(?:{_GARMENT})|{_COLOR}|"
        rf"\b{_EN_COLOR}(?: (?:{_EN_GARMENT}))?\b"
    ),
}
_WORD = re.compile("|".join(f"(?P<{k}>{pattern})" for k, pattern in _RULES.items()), re.I)

# Look at the whole sentence before assigning hits to pieces. Neither a reported
# description nor instructions for emphasis establish the visual facts of a shot.
_NOT_HERE = re.compile(
    r"若|或许|即将|将要|将会|曾经|记得|传闻|听闻|非(?!常)|说(?!完|罢|着|话)|讲述|告诉|声称|描述|复述|"
    r"写着|写下|写道|印着|念道|字幕|台词|建议|强调|重音|旁白|画外音|内心|远端|听筒|对讲机|"
    r"电话(?:里|中|(?:那|另一)[头边端]|对面|[，,])|广播[里中]|(?<![a-z])(?:v\.?o|o\.?s)(?![a-z])|"
    r"\b(?:says?|said|tells?|told|recalls?|reports?|reads?|may|could|should|perhaps|maybe|will|"
    r"wants? to|intends? to|emphasi[sz]es?|voice[- ]?over|narrator|(?:on|over) (?:the )?phone)\b",
    re.I,
)
_INSET = re.compile(
    r"电视(?!柜|台)|投影|银幕|荧幕|屏幕|显示[屏器]|监视器|手机(?:上|里|中|屏)|照片|相片|海报|视频|录像|录影|电影(?!院)|影片|片中|放映|播放|"
    r"\b(?:tv|television|screen|monitor|display|projected|projection|photo(?:graph)?s?|poster|video|movie|film|footage)\b",
    re.I,
)
_NOT_SETTING = re.compile(
    r"的?(?:风格|风情|风味|风(?:$|[的，,])|式|范儿|感|地图|旧?报纸|日历|海报|老?照片|车票|机票|口音|话)|"
    r"[- ](?:style|map|newspaper|accent|ticket)\b",
    re.I,
)
_LIGHT_BEFORE = re.compile(
    r"(?:灯光?|光线?|霓虹|照明|光束|光芒)(?:变为|转为|转成|变成|变得|呈现?|是|为|发出|透出|泛着)?$|"
    r"(?:照|映|染)成$|\b(?:lights?|lighting|lamp|glow) (?:is|turns?|becomes?|glows?) $",
    re.I,
)
_LIGHT_AFTER = re.compile(
    r"的?(?:灯|光|霓虹|照明|月光|阳光|烛光|调|滤镜|(?:[台路车顶射吊壁街床]|探照|手电|聚光|LED)灯)",
    re.I,
)
_EN_OBJECT = re.compile(
    r" (?:brass|wooden|silk|cotton|linen|leather|marble|fabric|cloth|paper|wall|floor|door|table|"
    r"chair|sofa|curtains?|carpet|car|bag|suitcase|box|umbrella|envelope|key|book|flowers?|roses?)\b",
    re.I,
)


def _matches(raw: str, clean: str, field: _Field) -> Iterator[tuple[int, int, VisualKind]]:
    start = 0
    for stop in _END.finditer(clean):
        base, start = start, stop.end()
        sentence = clean[base : stop.start()]
        if _NOT_HERE.search(sentence):
            continue
        inset = _INSET.search(sentence)
        for word in _WORD.finditer(sentence):
            a, b = word.span()
            kind = cast(VisualKind, word.lastgroup)
            if raw[base + a : base + b] != word[0]:
                continue  # Spaces blanked by mask_quotes cannot connect two source fragments.
            if inset and (a >= inset.start() or kind not in ("color", "material", "region", "era")):
                continue
            before = sentence[max(0, a - 24) : a]
            if kind in ("era", "region"):
                if _NOT_SETTING.match(sentence, b):
                    continue
                if (
                    word[0].isdigit()
                    and field != "header"
                    and not re.search(r"\b(?:in|year(?: is)?) $", before, re.I)
                ):
                    continue
            if kind == "color":
                # Never extract the final colour of a two-tone fabric as its sole hue.
                if (before.endswith("黑") and word[0].startswith("白")) or before.lower().endswith(
                    ("black-and-", "black and ")
                ):
                    continue
                if _LIGHT_AFTER.match(sentence, b) or _LIGHT_BEFORE.search(before):
                    continue
                if re.fullmatch(_EN_COLOR, word[0], re.I) and not _EN_OBJECT.match(sentence, b):
                    continue
            yield base + a, base + b, kind


def extract_visual_cues(sound: SoundPlan) -> tuple[StyleCue, ...]:
    """Read each retained field once. Only the final character determines the piece."""
    beats = sound.acting.grade.lighting.book.base.blocking.camera.timing.beats
    # Episode grouping can reorder timing pieces relative to the retained script.
    rows = {r.line_id: r for unit in beats.units for r in unit.lines}
    first = {f.line_id: f for f in sound.frames if f.part == 1}
    result: list[StyleCue] = []

    def collect(
        scene: int,
        source_line: int,
        line_id: int | None,
        fid: int | None,
        field: _Field,
        raw: str,
        quotes: list[str],
    ) -> None:
        clean = asserted(raw, quotes, direction=True)
        for a, b, kind in _matches(raw, clean, field):
            if len(result) >= 20_000:
                raise ValueError("视觉原词超过 20000 项，请按集处理")
            if field == "text" and fid is not None:
                while b > sound.frame(fid).span[1]:
                    fid += 1
            result.append(
                StyleCue(
                    scene=scene,
                    frame_id=fid,
                    line_id=line_id,
                    source_line=source_line,
                    field=field,
                    span=(a, b),
                    excerpt=raw[a:b],
                    kind=kind,
                )
            )

    for scene in beats.scenes:
        collect(scene.scene, scene.source_line, None, None, "header", scene.header, [])
        quotes: list[str] = []
        for lid in scene.line_ids:
            row, frame = rows[lid], first[lid]
            if row.kind == "dialogue":
                if not quotes and row.emotion and frame.route == "onsite" and not is_remote(row):
                    collect(
                        scene.scene,
                        row.source_line,
                        lid,
                        frame.frame_id,
                        "emotion",
                        row.emotion,
                        [],
                    )
                mask_quotes(row.text, quotes)
            else:
                collect(scene.scene, row.source_line, lid, frame.frame_id, "text", row.text, quotes)
    return tuple(result)
