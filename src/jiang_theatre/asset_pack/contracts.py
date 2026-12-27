"""Portable asset packs. Source facts, generated text and manual edits never share a field."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from jiang_theatre.continuity.contracts import Conflict, ReviewSheet, Suggestion
from jiang_theatre.models import ContractModel, EngineOptions, ExportEnvelope
from jiang_theatre.provenance import Digest, Origin, Positive, SourceMap, digest

CardKind = Literal["character", "look", "scene", "prop"]
Track = Literal["tags", "natural", "negative", "design"]
CardId = Annotated[
    str,
    Field(
        pattern=r"^(character\.c\d+\.\d+|look\.c\d+\.\d+\.v\d+|scene\.s\d+\.v\d+|prop\.p\d+\.\d+\.v\d+)$"
    ),
]
Label = Annotated[str, Field(min_length=1, max_length=160, pattern=r"\S")]
Prompt = Annotated[str, Field(min_length=1, max_length=8000, pattern=r"\S")]
Design = Annotated[str, Field(min_length=1, max_length=700, pattern=r"\S")]
TraitKey = Literal[
    "face",
    "build",
    "distinctive",
    "age",
    "look",
    "makeup",
    "hair",
    "injury",
    "location",
    "time",
    "interior",
    "weather",
    "layout",
    "furniture",
    "material",
    "color",
    "size",
    "shape",
    "condition",
    "detail",
]
_FIELDS = {
    "character": {"face", "build", "distinctive"},
    "look": {"age", "look", "makeup", "hair", "injury"},
    "scene": {"location", "time", "interior", "weather", "layout", "furniture"},
    "prop": {"material", "color", "size", "shape", "condition", "detail"},
}


class Trait(ContractModel):
    field: TraitKey
    value: Label
    basis: Literal["literal", "rule"]
    source_line: Positive


class Usage(ContractModel):
    episode: Positive
    scene: Positive
    source_line: Positive
    line_id: Positive | None = None
    basis: Literal["scene", "cast", "speaker", "action", "direction", "voice"]

    @model_validator(mode="after")
    def check_line(self) -> Self:
        if (self.line_id is None) != (self.basis in {"scene", "cast"}):
            raise ValueError("资产引用的正文行 ID 与依据类型不符")
        return self


class Prompts(ContractModel):
    tags: Prompt
    natural: Prompt
    negative: Prompt


class Manual(ContractModel):
    design: Design | None = None
    tags: Prompt | None = None
    natural: Prompt | None = None
    negative: Prompt | None = None
    locked: StrictBool = False


class Edit(ContractModel):
    card_id: CardId
    name: Label | None = None
    design: Design | None = None
    tags: Prompt | None = None
    natural: Prompt | None = None
    negative: Prompt | None = None
    locked: StrictBool | None = None
    clear: tuple[Track, ...] = ()

    @model_validator(mode="after")
    def check_edit(self) -> Self:
        if len(set(self.clear)) != len(self.clear) or any(
            getattr(self, k) is not None for k in self.clear
        ):
            raise ValueError("同一字段不能重复清除或同时清除与设置")
        return self


class EditSheet(ContractModel):
    kind: Literal["jiang-theatre-card-edits"]
    schema_version: Literal["1.0"]
    base_digest: Digest
    edits: tuple[Edit, ...]

    @model_validator(mode="after")
    def unique_edits(self) -> Self:
        if len({e.card_id for e in self.edits}) != len(self.edits):
            raise ValueError("一张卡只能提交一项修改")
        return self


class AssetCard(ContractModel):
    id: CardId
    kind: CardKind
    name: Label
    aliases: tuple[Label, ...] = ()
    parent_id: CardId | None = None
    inherited_design: Design | None = None
    traits: tuple[Trait, ...]
    uses: tuple[Usage, ...] = Field(min_length=1)
    style: Label
    manual: Manual
    generated: Prompts
    prompts: Prompts
    revision: Positive

    @model_validator(mode="after")
    def check_card(self) -> Self:
        if not self.id.startswith(self.kind + "."):
            raise ValueError("资产卡类型与编号不符")
        expected = (
            "character." + self.id.split(".", 1)[1].rsplit(".v", 1)[0]
            if self.kind == "look"
            else None
        )
        if self.parent_id != expected or (self.inherited_design and not self.parent_id):
            raise ValueError("妆造必须绑定本人的身份卡")
        if any(t.field not in _FIELDS[self.kind] for t in self.traits):
            raise ValueError("卡片属性类型不符")
        if len(set(self.uses)) != len(self.uses) or len(set(self.traits)) != len(self.traits):
            raise ValueError("卡片依据重复")
        if self.kind == "prop" and any(u.basis not in {"action", "direction"} for u in self.uses):
            raise ValueError("道具卡只能按动作与括注建卡")
        if self.kind == "look" and any(u.basis in {"cast", "voice"} for u in self.uses):
            raise ValueError("妆造卡需要非画外音的正文依据")
        for key in ("tags", "natural", "negative"):
            if getattr(self.prompts, key) != (
                getattr(self.manual, key) or getattr(self.generated, key)
            ):
                raise ValueError("成品与生成稿、人工修订不一致")
        return self


class ShotAssets(ContractModel):
    episode: Positive
    scene: Positive
    shot_id: Positive
    line_ids: tuple[Positive, ...] = Field(min_length=1)
    card_ids: tuple[CardId, ...] = Field(min_length=1)


class AssetPack(ContractModel):
    kind: Literal["jiang-theatre-asset-pack"]
    schema_version: Literal["1.0"]
    version: Positive
    previous_digest: Digest | None = None
    renderer_version: Literal["1.0"] = "1.0"
    source_lines: Positive
    source_map: SourceMap | None = None
    review: ReviewSheet
    pending: tuple[Suggestion, ...]
    conflicts: tuple[Conflict, ...]
    style: Label
    cards: tuple[AssetCard, ...] = Field(min_length=1)
    shots: tuple[ShotAssets, ...]
    storyboard_digest: Digest
    options: EngineOptions
    warnings: tuple[str, ...] = ()

    def fingerprint(self) -> str:
        return digest(self.model_dump_json(exclude_none=True))

    def for_shot(self, shot_id: int) -> tuple[AssetCard, ...]:
        shot = next((s for s in self.shots if s.shot_id == shot_id), None)
        if not shot:
            raise ValueError("找不到镜头 ID")
        index = {c.id: c for c in self.cards}
        return tuple(index[key] for key in shot.card_ids)

    def verify_result(self, envelope: ExportEnvelope) -> None:
        board = envelope.result.storyboard
        actual = [
            (seg.episode, seg.scene, s.shot_id, s.line_ids)
            for seg in board.segments
            for s in seg.shots
        ]
        stored = [(shot.episode, shot.scene, shot.shot_id, shot.line_ids) for shot in self.shots]
        if (
            self.source_map != envelope.source_map
            or self.review.source_sha256 != envelope.result.parse.source_sha256
            or self.storyboard_digest != digest(board.model_dump_json(exclude_none=True))
            or actual != stored
            or board.options != self.options
        ):
            raise ValueError("分镜与资产包不匹配，请核对来源、镜头和生成参数")
        sources = {
            line.line_id: line.source_line
            for scene in envelope.result.parse.scenes
            for line in scene.lines
        }
        if any(
            sources.get(u.line_id) != u.source_line
            for card in self.cards
            for u in card.uses
            if u.line_id is not None
        ):
            raise ValueError("资产包引用的正文行号与分镜不一致")

    def template(self) -> EditSheet:
        return EditSheet(
            kind="jiang-theatre-card-edits",
            schema_version="1.0",
            base_digest=self.fingerprint(),
            edits=tuple(
                Edit(card_id=c.id, name=c.name, **c.manual.model_dump(exclude_none=True))
                for c in self.cards
            ),
        )

    def locate(self, number: int) -> Origin:
        if not 1 <= number <= self.source_lines:
            raise ValueError("行号超出剧本范围")
        return (
            self.source_map.locate(number) if self.source_map else Origin(start=number, end=number)
        )

    @model_validator(mode="after")
    def check_pack(self) -> Self:
        if not any(c.kind == "scene" for c in self.cards):
            raise ValueError("资产包缺少场景卡")
        if self.style != self.options.style:
            raise ValueError("资产包风格与生成参数不一致")
        if any(d.decision == "pending" for d in self.review.decisions):
            raise ValueError("待核对项不能写入已采用的决定")
        if any(max(p.evidence) > self.source_lines for p in self.pending) or any(
            not c.previous_line <= c.source_line <= self.source_lines for c in self.conflicts
        ):
            raise ValueError("待核对项或冲突依据越界")
        if (self.version == 1) != (self.previous_digest is None):
            raise ValueError("资产包版本与父版不符")
        if self.source_map:
            self.source_map.verify(self.review.source_sha256, self.source_lines)
        mapping = (
            digest(self.source_map.model_dump_json(exclude_none=True)) if self.source_map else None
        )
        if self.review.mapping_sha256 != mapping:
            raise ValueError("资产包的来源与确认表不一致")
        index = {card.id: card for card in self.cards}
        if len(index) != len(self.cards):
            raise ValueError("资产 ID 重复")
        scenes: dict[int, tuple[int, str]] = {}
        links: dict[int, tuple[int, int, set[str]]] = {}
        for card in self.cards:
            if card.revision > self.version or (card.parent_id and card.parent_id not in index):
                raise ValueError("卡片版本或身份引用无效")
            if any(t.source_line > self.source_lines for t in card.traits):
                raise ValueError("属性依据行越界")
            for use in card.uses:
                if use.source_line > self.source_lines:
                    raise ValueError("资产使用行越界")
                if card.kind == "scene":
                    if use.basis != "scene" or use.scene in scenes:
                        raise ValueError("场景引用重复或无效")
                    scenes[use.scene] = (use.episode, card.id)
                elif use.basis == "scene":
                    raise ValueError("非场景资产不能引用场头")
                if use.line_id is not None and use.basis != "voice":
                    episode, scene, ids = links.setdefault(
                        use.line_id, (use.episode, use.scene, set())
                    )
                    if (episode, scene) != (use.episode, use.scene):
                        raise ValueError("一个正文 ID 不能跨场次")
                    ids.add(card.id)
        if any(
            use.scene not in scenes or scenes[use.scene][0] != use.episode
            for card in self.cards
            for use in card.uses
        ):
            raise ValueError("资产引用的集场不存在")
        if set(links) - {i for shot in self.shots for i in shot.line_ids}:
            raise ValueError("资产引用了未覆盖的镜头正文行")
        for card in self.cards:
            if not card.manual.locked and card.style != self.style:
                raise ValueError("未锁定卡片应跟随全局风格")
            if (
                card.parent_id
                and not card.manual.locked
                and card.inherited_design != index[card.parent_id].manual.design
            ):
                raise ValueError("妆造卡继承的人物设计不一致")
            if card.parent_id and not set(card.uses).issubset(index[card.parent_id].uses):
                raise ValueError("妆造与身份卡的出现依据不一致")
        if len({shot.shot_id for shot in self.shots}) != len(self.shots):
            raise ValueError("镜头编号重复")
        for shot in self.shots:
            if shot.scene not in scenes or scenes[shot.scene][0] != shot.episode:
                raise ValueError("镜头引用了错误的集场")
            expected = {scenes[shot.scene][1]}
            for line_id in shot.line_ids:
                if line_id in links:
                    episode, scene, ids = links[line_id]
                    if (episode, scene) != (shot.episode, shot.scene):
                        raise ValueError("镜头与资产引用跨场")
                    expected.update(ids)
            if len(shot.card_ids) != len(expected) or set(shot.card_ids) != expected:
                raise ValueError("镜头资产不符合场次与正文引用")
        return self
