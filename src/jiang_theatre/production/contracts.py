"""Portable handoff records. Numbers belong to one group and one media channel only."""

from __future__ import annotations

from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from jiang_theatre.asset_pack.contracts import CardId
from jiang_theatre.blocking.contracts import Degrees, Pose, PropMark
from jiang_theatre.blocking.geometry import Point
from jiang_theatre.camera.contracts import Audio
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Digest, Millis, Positive
from jiang_theatre.timing.contracts import Offset

Label = Annotated[str, Field(min_length=1, max_length=240, pattern=r"\S")]
ImageKind = Literal["scene", "person", "prop", "layout"]
Basis = Literal[
    "scene", "primary", "partner", "action", "contact", "prop", "gaze", "detail", "layout", "voice"
]


class Position(ContractModel):
    name: Label
    character_id: CardId | None = None
    point: Point
    pose: Pose
    facing: Degrees | None = None
    gaze: Label | None = None


class Boundary(ContractModel):
    actors: tuple[Position, ...]
    props: tuple[PropMark, ...]
    camera: Point
    aim: Point

    @model_validator(mode="after")
    def coherent(self) -> Self:
        names = {x.name for x in self.actors}
        if len(names) != len(self.actors) or any(
            p.holder and p.holder not in names for p in self.props
        ):
            raise ValueError("边界人物不唯一或持有者不在场")
        return self


class Requirement(ContractModel):
    """A card-level request with absolute source-frame evidence. No filesystem claim."""

    number: Positive
    kind: Literal["scene", "person", "prop", "layout", "audio"]
    label: Label
    character_id: CardId | None = None
    card_id: CardId | None = None
    revision: Positive | None = None
    frames: tuple[Positive, ...] = Field(min_length=1)
    reasons: tuple[Basis, ...] = Field(min_length=1)
    status: Literal["unresolved", "unlisted", "listed", "derived"]
    # One-based index into this plan's checked manifest; never a path to load directly.
    media_index: Positive | None = None
    layout_digest: Digest | None = None

    @model_validator(mode="after")
    def resolved(self) -> Self:
        if tuple(sorted(set(self.frames))) != self.frames or len(set(self.reasons)) != len(
            self.reasons
        ):
            raise ValueError("素材依据重复或乱序")
        if (self.card_id is None) != (self.revision is None):
            raise ValueError("卡号和版本须成对出现")
        if (self.media_index is not None) != (self.status == "listed"):
            raise ValueError("媒体引用与清单状态不一致")
        if self.kind == "layout":
            if (
                self.card_id
                or self.character_id
                or self.status != "derived"
                or not self.layout_digest
                or self.reasons != ("layout",)
            ):
                raise ValueError("站位只能从本组开场状态派生")
            return self
        if (
            self.layout_digest
            or self.status == "derived"
            or (self.card_id is None) != (self.status == "unresolved")
        ):
            raise ValueError("图位、卡号与解析状态不一致")
        if self.character_id and (
            self.kind not in ("person", "audio") or not self.character_id.startswith("character.")
        ):
            raise ValueError("身份卡只能用于人物或原发言人")
        if self.card_id:
            if self.kind in ("person", "audio"):
                if not self.character_id:
                    raise ValueError("人物缺少身份依据")
                look = "look." + self.character_id.removeprefix("character.") + ".v"
                if self.card_id != self.character_id and (
                    self.kind == "audio" or not self.card_id.startswith(look)
                ):
                    raise ValueError("妆造或参考音频归属错误")
            elif not self.card_id.startswith(self.kind + "."):
                raise ValueError("卡片类型与图位不匹配")
        return self


class ProductionPiece(ContractModel):
    frame_id: Positive
    shot_id: Positive
    timing_id: Positive
    source_line: Positive
    line_id: Positive
    part: Positive
    span: tuple[Offset, Positive]
    start_ms: Millis
    end_ms: Positive
    local_start_ms: Millis
    local_end_ms: Positive
    kind: Literal["dialogue", "action"]
    text: str = Field(min_length=1, max_length=100000)
    emotion: str | None = None
    speaker: Label | None = None
    voice: Literal["say", "vo"]
    channel: Audio
    speaker_id: CardId | None = None
    images: tuple[Positive, ...]
    audio_number: Positive | None = None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if (
            self.span[1] - self.span[0] != len(self.text)
            or self.end_ms <= self.start_ms
            or self.end_ms - self.start_ms != self.local_end_ms - self.local_start_ms
        ):
            raise ValueError("片段字符范围或局部时钟有误")
        if self.part > 1 and self.emotion:
            raise ValueError("表演括注不能重复执行")
        if self.kind == "action" and (
            self.channel != "无对白" or self.speaker or self.audio_number or self.speaker_id
        ):
            raise ValueError("动作行不能新增声音")
        if (self.audio_number or self.speaker_id) and not self.speaker:
            raise ValueError("参考声源缺少原发言人")
        if tuple(sorted(set(self.images))) != self.images or self.images[:1] != (1,):
            raise ValueError("图位不完整或重复")
        return self


class Problem(ContractModel):
    code: Literal[
        "too_long",
        "too_short",
        "too_many_images",
        "too_many_audios",
        "version_conflict",
        "no_pack",
        "no_card",
        "no_voice",
        "anonymous",
        "missing_image",
        "missing_audio",
        "pending_identity",
        "continuity",
        "spatial",
        "budget",
        "ambiguous",
        "missing_performer",
        "unknown_prop",
    ]
    level: Literal["error", "warning", "media"]
    frame_id: Positive | None = None
    subject: Label | None = None


class ProductionGroup(ContractModel):
    group_id: Positive
    episode: Positive
    scene: Positive
    segments: tuple[Positive, ...] = Field(min_length=1)
    shot_ids: tuple[Positive, ...] = Field(min_length=1)
    previous_group: Positive | None = None
    start_ms: Millis
    end_ms: Positive
    opening: Boundary
    closing: Boundary
    pieces: tuple[ProductionPiece, ...] = Field(min_length=1)
    images: tuple[Requirement, ...] = Field(min_length=1)
    audios: tuple[Requirement, ...] = ()
    problems: tuple[Problem, ...] = ()

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.previous_group is not None and self.previous_group != self.group_id - 1:
            raise ValueError("前组编号不连续")
        if self.duration_ms <= 0 or any(a + 1 != b for a, b in pairwise(self.shot_ids)):
            raise ValueError("组内摄影镜或时间不连续")
        if (
            self.images[0].kind != "scene"
            or any(ref.kind in ("scene", "audio") for ref in self.images[1:])
            or any(r.kind == "layout" for r in self.images[:-1])
        ):
            raise ValueError("每组场景必须在首位，站位必须在末位")
        if any(r.kind != "audio" for r in self.audios):
            raise ValueError("声音编号与图片编号必须分开")
        if any(r.number != i for seq in (self.images, self.audios) for i, r in enumerate(seq, 1)):
            raise ValueError("组内参考编号不连续")
        cursor = self.start_ms
        for piece in self.pieces:
            if piece.start_ms != cursor or piece.local_start_ms != cursor - self.start_ms:
                raise ValueError("组内片段时码断开")
            cursor = piece.end_ms
            if any(i > len(self.images) for i in piece.images) or (piece.audio_number or 0) > len(
                self.audios
            ):
                raise ValueError("片段引用的媒体序号越界")
        if (
            cursor != self.end_ms
            or tuple(dict.fromkeys(p.shot_id for p in self.pieces)) != self.shot_ids
        ):
            raise ValueError("组内摄影镜覆盖不完整")
        if len(set(self.problems)) != len(self.problems):
            raise ValueError("组内重复诊断")
        return self
