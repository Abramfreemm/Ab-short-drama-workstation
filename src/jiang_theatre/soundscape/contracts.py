"""Sound direction is annotated text and time, never a replacement dialogue track."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import ConfigDict, Field, StrictBool, model_validator

from jiang_theatre.asset_pack.contracts import CardId
from jiang_theatre.camera.contracts import Audio
from jiang_theatre.models import ContractModel
from jiang_theatre.production.contracts import Label
from jiang_theatre.provenance import Digest, Millis, Positive
from jiang_theatre.soundscape.evidence import SoundCue
from jiang_theatre.soundscape.rhythm import Pause, Stress
from jiang_theatre.timing.contracts import Offset

Tone = Literal[
    "neutral", "restrained", "angry", "choked", "quiet", "tense", "warm", "question", "firm"
]
Route = Literal[
    "onsite", "os", "vo", "offscreen", "phone", "radio", "broadcast", "remote", "anonymous", "none"
]
Basis = Literal["explicit", "acting", "dialogue", "plain", "manual"]


class SoundEdit(ContractModel):
    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    source_line: Positive | None = None
    frame_id: Positive | None = None
    reason: Label
    tone: Tone | None = None
    stress: tuple[Offset, Positive] | None = None
    no_stress: StrictBool = False
    extra_ms: Positive | None = Field(default=None, le=1200)
    disable: StrictBool = False

    @model_validator(mode="after")
    def scoped(self) -> Self:
        if (self.source_line is None) == (self.frame_id is None):
            raise ValueError("请指定规范原行或原文片中的一项")
        if self.stress and (self.no_stress or not 1 <= self.stress[1] - self.stress[0] <= 24):
            raise ValueError("重音区间不合规或与禁止重音冲突")
        if self.source_line and (self.extra_ms or self.stress):
            raise ValueError("定位重音和增加停顿只能指定单片")
        if self.disable == bool(self.tone or self.stress or self.no_stress or self.extra_ms):
            raise ValueError("请指定声音调节，或仅关闭补充建议")
        return self


class SoundOptions(ContractModel):
    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    kind: Literal["jiang-theatre-sound-options"] = "jiang-theatre-sound-options"
    schema_version: Literal["1.0"] = "1.0"
    expected_context: Digest | None = None
    enabled: StrictBool = True
    edits: tuple[SoundEdit, ...] = Field(default=(), max_length=512)

    @model_validator(mode="after")
    def bound(self) -> Self:
        if self.edits and not self.expected_context:
            raise ValueError("调节表缺少声音输入版本")
        if len({(e.source_line, e.frame_id) for e in self.edits}) != len(self.edits):
            raise ValueError("重复的声音调节范围")
        return self


class VoiceMark(ContractModel):
    """Only a source-verified suffix lost by the legacy parser. Never store the whole original."""

    source_line: Positive
    marker: str = Field(
        pattern=r"^(?:[Oo]\.?[Ss]\.?|[Vv]\.?[Oo]\.?|内心[Oo][Ss]|内心独白|心声|旁白|画外音)$"
    )


class VoiceWindow(ContractModel):
    reaction_ms: Millis
    pauses: tuple[Pause, ...]
    gap_ms: Millis
    speech_ms: Millis
    minimum_speech_ms: Millis
    natural_speech_ms: Millis
    other_ms: Millis
    extra_ms: Millis
    rate_percent: Offset

    @property
    def total_ms(self) -> int:
        return (
            self.reaction_ms
            + self.speech_ms
            + sum(p.ms for p in self.pauses)
            + self.gap_ms
            + self.other_ms
        )

    @model_validator(mode="after")
    def playable(self) -> Self:
        if not self.minimum_speech_ms <= self.speech_ms <= self.natural_speech_ms:
            raise ValueError("发声时长违反原可播下限或自然上限")
        if self.rate_percent != rate(self.natural_speech_ms, self.speech_ms):
            raise ValueError("相对语速与发声时长不符")
        if self.extra_ms and (
            not self.speech_ms or self.extra_ms >= sum(p.ms for p in self.pauses)
        ):
            raise ValueError("延长停顿需要有可用的语音与标点位置")
        return self


def rate(natural: int, actual: int) -> int:
    return (100 * natural + actual // 2) // actual if actual else 0


class DeliveryNote(ContractModel):
    tone: Tone
    basis: Basis
    stress: Stress | None = None
    instruction: Label
    breath: Literal["as_written", "continuous", "at_pause", "none"]


class SoundFrame(ContractModel):
    frame_id: Positive
    shot_id: Positive
    timing_id: Positive
    group_id: Positive
    episode: Positive
    scene: Positive
    source_line: Positive
    line_id: Positive
    part: Positive
    span: tuple[Offset, Positive]
    start_ms: Millis
    end_ms: Positive
    text: str = Field(min_length=1, max_length=100000)
    content: Literal["speech", "hold", "action"]
    speaker: Label | None = None
    speaker_id: CardId | None = None
    audio_number: Positive | None = None
    channel: Audio
    route: Route
    marker: str | None = None
    direction: str | None = None
    continued_from: Positive | None = None
    continues: StrictBool
    locked: StrictBool
    manual: StrictBool
    window: VoiceWindow
    cues: tuple[SoundCue, ...]
    delivery: DeliveryNote | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        lo, hi = self.span
        if hi - lo != len(self.text) or self.end_ms - self.start_ms != self.window.total_ms:
            raise ValueError("声片正文或时长不符")
        if (self.content == "speech") != bool(self.window.speech_ms):
            raise ValueError("发声预算与内容不匹配")
        if self.delivery and (self.content != "speech" or self.locked or not self.speaker_id):
            raise ValueError("受保护片不应增加表达建议")
        if self.channel == "无对白" and (
            self.speaker or self.audio_number or self.route != "none" or self.delivery
        ):
            raise ValueError("动作行不能带入对白声源")
        if not self.speaker and (self.speaker_id or self.audio_number):
            raise ValueError("不得给未署名对白分配声音身份")
        if self.continued_from and (
            self.continued_from != self.frame_id - 1 or self.direction or self.window.reaction_ms
        ):
            raise ValueError("跨片对白不能重复起手")
        if self.continues and self.window.gap_ms:
            raise ValueError("非末片不能插入行尾间隔")
        if any(
            (c.frame_id, c.line_id, c.source_line)
            != (self.frame_id, self.line_id, self.source_line)
            for c in self.cues
        ):
            raise ValueError("现场声音证据越界")
        end = lo
        for p in self.window.pauses:
            a, b = p.span
            if not end <= a < b <= hi or self.text[a - lo : b - lo] != p.excerpt:
                raise ValueError("停顿位置与原文不符")
            end = b
        if self.delivery and self.delivery.stress:
            s = self.delivery.stress
            a, b = s.span
            if not lo <= a < b <= hi or self.text[a - lo : b - lo] != s.excerpt:
                raise ValueError("重音不能跨片或替换原话")
        return self


class SoundIssue(ContractModel):
    frame_id: Positive
    code: Literal["protected", "conflict", "budget", "no_pause"]
    detail: Label


class SoundTrack(ContractModel):
    frames: tuple[SoundFrame, ...] = Field(min_length=1)
    issues: tuple[SoundIssue, ...] = ()
