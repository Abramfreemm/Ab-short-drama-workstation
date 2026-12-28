"""Literal, local sound directions on the effective cut, independent of recommendations."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Literal, Self

from pydantic import Field, model_validator

from jiang_theatre.acting.plan import ActingPlan
from jiang_theatre.beats.signals import _END, mask_quotes
from jiang_theatre.camera.visibility import asserted, is_remote
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Positive
from jiang_theatre.timing.contracts import Offset

SoundKind = Literal["ambience", "effect", "silence", "breath", "pause"]


class SoundCue(ContractModel):
    frame_id: Positive
    line_id: Positive
    source_line: Positive
    field: Literal["text", "emotion"]
    span: tuple[Offset, Positive]
    excerpt: str = Field(strict=True, min_length=1, pattern=r"\S")
    kind: SoundKind
    label: str = Field(strict=True, min_length=1, max_length=8, pattern=r"^[\u4e00-\u9fff]+$")

    @model_validator(mode="after")
    def check_span(self) -> Self:
        if self.span[1] - self.span[0] != len(self.excerpt):
            raise ValueError("声音摘录与原文区间长度不符")
        return self


# Consume a whole phrase once. Weather, movement and switches alone are not sounds.
_RULES: tuple[tuple[SoundKind, str, str], ...] = (
    (
        "ambience",
        "雨声",
        r"(?:暴|大|骤|急|细)?雨(?:点|滴)?(?:敲打?|拍打?|打)(?:着)?(?:玻璃窗?|窗户?)|雨声|"
        r"\b(?:sound of rain|rain (?:sounds?|patters?|pounds?|beats?|taps?|drums?))\b",
    ),
    ("ambience", "风声", r"风声|风呼啸|\b(?:sound of wind|wind howls?)\b"),
    ("ambience", "雷声", r"雷声|雷鸣|\bthunder(?: rumbles?| rolls?)?\b"),
    ("ambience", "环境声", r"海浪声|流水声|水滴声|虫鸣|鸟鸣|蝉鸣|车流声|嘈杂声|\btraffic noise\b"),
    (
        "effect",
        "脚步声",
        r"脚步声|皮鞋声|高跟鞋声|鞋跟声|脚步(?:响起|回响)|(?<=听[见到])脚步|(?<=传来)脚步|\bfootsteps?\b",
    ),
    (
        "effect",
        "铃声",
        r"(?:手机|来电|电话|门|闹)?铃声(?!设置)|(?:手机|电话|门铃|闹钟|铃)(?:突然)?响(?:起|了)?|"
        r"\b(?:ringtones?|(?:phone|telephone|doorbell|bell|alarm) (?:rings?|is ringing|chimes?|buzzes?))\b",
    ),
    (
        "effect",
        "门响",
        r"敲门声|[开关摔]门声|门响(?:了)?|\b(?:knocks? (?:at|on) the door|door (?:creaks?|slams?))\b",
    ),
    ("effect", "提示音", r"提示音|提示声|蜂鸣声|\bbeeps?\b"),
    ("effect", "撞击声", r"撞击声|拍桌声|破碎声|碎裂声|砰(?:的?一声)?|\b(?:crash|bang)\b"),
    ("effect", "汽笛声", r"汽笛声|汽笛(?:鸣响|长鸣)|\btrain whistle\b"),
    ("effect", "响声", r"开关声|枪声|喇叭声|刹车声|咔嚓|咔哒|啪嗒|吱呀|叮咚|\bgunshots?\b"),
    (
        "silence",
        "静默",
        r"鸦雀无声|悄无声息|(?:一片)?(?:寂静|死寂)|无声(?!片|电影|模式)|静默|沉默|无言|一言不发|"
        r"\b(?:silence|silent(?! film| mode))\b",
    ),
    ("breath", "屏息", r"屏住了?呼吸|屏息|\bhold(?:s|ing)? (?:her|his|their) breath\b"),
    (
        "breath",
        "呼吸",
        r"(?:深|倒)吸了?一口[凉冷]?气|深呼吸|呼吸(?:声|急促|一滞|粗重)|喘息声?|喘气|喘着粗气|吸气|呼气|"
        r"\b(?:takes? a deep breath|breathes?(?: in| out)?|breathing|inhales?|exhales?|gasps?)\b",
    ),
    ("breath", "叹息", r"叹了?(?:一口)?气|叹息声?|\bsighs?\b"),
    ("pause", "停顿", r"停顿|顿了顿|停了停|停一拍|\b(?:pauses?|a beat)\b|^beat(?=$|[,，])"),
)
_WORD = re.compile("|".join(f"({pattern})" for _, _, pattern in _RULES), re.I)

# A noise outside the door is audible here (门外传来皮鞋声), unlike a caller's
# performance. The camera's visibility test applies to dialogue labels, not noise.
_NOT_HERE = re.compile(
    r"若|或许|即将|将要|将会|昨天|昨日|当年|曾经|记得|闪回|预报|传闻|据称|听闻|"
    r"说(?!完|罢|着|话)|讲述|告诉|声称|表示|描述|复述|写着|念道|台词|字幕|建议|后期|拟音|"
    r"收到风声|走漏风声|来电显示|(?:手机屏幕?|屏幕|手机|投影|电视|视频|照片|录音|录像)(?:里|中|上|显示|展示|播放|传来|[：:])|"
    r"电话(?:里|中|(?:那|另一)[头边端]|对面|传来|[，,])|通话中|听筒|远端|对讲机|扬声器|广播[里中]|"
    r"旁白|内心|心声|画外音|配乐|音乐|伴奏|(?<![a-z])(?:v\.?o|o\.?s|bgm)(?![a-z])|"
    r"\b(?:says?|said|tells?|told|recalls?|reports?|reads?|may|could|perhaps|maybe|will|yesterday|"
    r"screen|displays?|video|recording|radio|on (?:the )?phone|over (?:the )?phone|"
    r"voice[- ]?over|narrat(?:or|ion)|music|soundtrack|score|follows? in|skips? a beat)\b",
    re.I,
)


def _matches(clean: str) -> Iterator[tuple[int, int, SoundKind, str]]:
    start = 0
    for stop in _END.finditer(clean):
        end = stop.start()
        if not _NOT_HERE.search(clean, start, end):
            for word in _WORD.finditer(clean, start, end):
                if word.lastindex is None:
                    raise ValueError("缺少声音词分类")
                kind, label, _ = _RULES[word.lastindex - 1]
                yield word.start(), word.end(), kind, label
        start = stop.end()


def extract_sound_cues(acting: ActingPlan) -> tuple[SoundCue, ...]:
    """Read whole fields once. A split phrase belongs only to its final fragment."""
    book = acting.grade.lighting.book
    rows = {r.line_id: r for u in book.base.blocking.camera.timing.beats.units for r in u.lines}
    result: list[SoundCue] = []
    scene = 0
    quotes: list[str] = []
    cut = book.current.frames
    for frame in acting.frames:
        if frame.part != 1:
            continue
        if frame.scene != scene:
            scene = frame.scene
            quotes.clear()
        fid = frame.frame_id
        row = rows[frame.line_id]
        field: Literal["text", "emotion"]
        if row.kind == "dialogue":
            onsite = not quotes and not is_remote(row)
            mask_quotes(row.text, quotes)
            if not onsite or not row.emotion:
                continue
            field, raw = "emotion", row.emotion
            clean = asserted(raw, [], direction=True)
        else:
            field, raw = "text", row.text
            clean = asserted(raw, quotes, direction=True)
        for a, b, kind, label in _matches(clean):
            if len(result) >= 20_000:
                raise ValueError("声音原词超过 20000 项，请按集处理")
            while field == "text" and b > cut[fid - 1].span[1]:
                fid += 1
            result.append(
                SoundCue(
                    frame_id=fid,
                    line_id=row.line_id,
                    source_line=row.source_line,
                    field=field,
                    span=(a, b),
                    excerpt=raw[a:b],
                    kind=kind,
                    label=label,
                )
            )
    return tuple(result)
