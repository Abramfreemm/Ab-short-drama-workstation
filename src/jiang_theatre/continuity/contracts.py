"""Contracts for local observations, identity review and evidence-backed continuity."""

from __future__ import annotations

from itertools import groupby
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from jiang_theatre.assets import Reference
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Digest, Origin, Positive, SourceMap, digest

NodeId = Annotated[str, Field(pattern=r"^[cp][1-9][0-9]*\.[1-9][0-9]*$")]
Name = Annotated[str, Field(min_length=1, max_length=80, pattern=r"\S")]
Category = Literal["character", "prop"]
Attribute = Literal["age", "look", "makeup", "hair", "injury", "holder", "condition"]
Reason = Literal["explicit_alias", "same_name", "surname_title", "bilingual", "same_prop"]


class Pair(ContractModel):
    left: NodeId
    right: NodeId

    @model_validator(mode="after")
    def same_category(self) -> Self:
        if self.left == self.right or self.left[0] != self.right[0]:
            raise ValueError("只能关联两个不同且同类的观察 ID")
        return self

    @property
    def key(self) -> tuple[str, str]:
        return min(self.left, self.right), max(self.left, self.right)


class Decision(Pair):
    decision: Literal["pending", "same", "different"]
    note: str = Field(default="", max_length=300)


class ReviewSheet(ContractModel):
    kind: Literal["jiang-theatre-identity-review"]
    schema_version: Literal["1.0"]
    engine_version: str = Field(min_length=1)
    source_sha256: Digest
    mapping_sha256: Digest | None = None
    decisions: tuple[Decision, ...]

    @model_validator(mode="after")
    def unique_pairs(self) -> Self:
        if len({d.key for d in self.decisions}) != len(self.decisions):
            raise ValueError("同一对观察不能重复确认，包括反向重复")
        return self


class Suggestion(Pair):
    reason: Reason
    evidence: tuple[Positive, ...] = Field(min_length=1)


class Fact(ContractModel):
    """Holder and sender are character identity IDs, not display names."""

    field: Attribute
    value: Name
    source_line: Positive
    sender: NodeId | None = None

    @model_validator(mode="after")
    def check_value(self) -> Self:
        if self.sender is not None and (self.field != "holder" or not self.sender.startswith("c")):
            raise ValueError("只有道具交接允许指定转出人物")
        if self.field == "condition" and self.value not in {"damaged", "consumed", "restored"}:
            raise ValueError("道具状态不受支持")
        return self


class Observation(ContractModel):
    id: NodeId
    name: Name
    references: tuple[Reference, ...] = Field(min_length=1)
    # One prop word per observation. Offsets are within the parsed text or direction.
    span: tuple[Annotated[int, Field(strict=True, ge=0)], Positive] | None = None
    incoming: tuple[Fact, ...]
    changes: tuple[Fact, ...]
    outgoing: tuple[Fact, ...]

    @model_validator(mode="after")
    def check_evidence(self) -> Self:
        first = self.references[0]
        if any((r.episode, r.scene) != (first.episode, first.scene) for r in self.references):
            raise ValueError("同一观察不能跨场")
        if len(set(self.references)) != len(self.references):
            raise ValueError("观察依据重复")
        character = self.id.startswith("c")
        expected = f"c{first.scene}." if character else f"p{first.source_line}."
        if not self.id.startswith(expected):
            raise ValueError("观察编号与来源不匹配")
        if character:
            if self.span is not None or any(
                r.basis not in {"cast", "speaker", "action", "direction"} for r in self.references
            ):
                raise ValueError("人物观察依据无效")
        elif (
            len(self.references) != 1
            or first.basis not in {"action", "direction", "dialogue"}
            or self.span is None
            or self.span[0] >= self.span[1]
        ):
            raise ValueError("每条道具观察必须有明确词位和依据")
        if first.basis == "dialogue" and self.changes:
            raise ValueError("对白提及不能改变实物状态")
        lines = {ref.source_line for ref in self.references if ref.basis in {"action", "direction"}}
        if any(f.source_line not in lines for f in self.changes):
            raise ValueError("状态变化必须有本场动作或括注依据")
        for fact in (*self.incoming, *self.changes, *self.outgoing):
            if character != (fact.field in {"age", "look", "makeup", "hair", "injury"}):
                raise ValueError("状态类别与观察类型不符")
        return self


class Identity(ContractModel):
    id: NodeId
    category: Category
    names: tuple[Name, ...] = Field(min_length=1)
    observations: tuple[Observation, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_identity(self) -> Self:
        if self.id != self.observations[0].id or self.names != tuple(
            dict.fromkeys(o.name for o in self.observations)
        ):
            raise ValueError("身份 ID 或原称谓列表不一致")
        if any(
            o.id[0] != ("c" if self.category == "character" else "p") for o in self.observations
        ):
            raise ValueError("不能混合人物和道具")
        # Aliases confirmed within one scene share the same entry/exit snapshot.
        # Distinct prop mentions are chronological even on the same line.
        previous: tuple[Fact, ...] = ()
        for _, group in groupby(
            self.observations,
            key=lambda o: str(o.references[0].scene) if self.category == "character" else o.id,
        ):
            rows = list(group)
            if any(obs.incoming != previous for obs in rows):
                raise ValueError("状态传递不连续")
            state = {f.field: f for f in previous}
            for change in sorted(
                (f for row in rows for f in row.changes), key=lambda f: f.source_line
            ):
                apply_fact(state, change)
            previous = tuple(state.values())
            if any(obs.outgoing != previous for obs in rows):
                raise ValueError("离场状态与证据不一致")
        return self


def apply_fact(state: dict[Attribute, Fact], fact: Fact) -> None:
    state[fact.field] = fact
    if fact.field == "condition" and fact.value == "consumed":
        state.pop("holder", None)


class SceneUse(ContractModel):
    scene: Positive
    episode: Positive
    source_line: Positive
    space_id: str = Field(pattern=r"^s[1-9][0-9]*$")
    variant_id: str = Field(pattern=r"^s[1-9][0-9]*\.v[1-9][0-9]*$")
    location: str = Field(min_length=1, max_length=120)
    interior: StrictBool | None = None
    time_of_day: Literal["晨", "日", "黄昏", "夜"]
    weather: Name | None = None
    weather_line: Positive | None = None

    @model_validator(mode="after")
    def check_variant(self) -> Self:
        if not self.variant_id.startswith(self.space_id + ".") or (self.weather is None) != (
            self.weather_line is None
        ):
            raise ValueError("场景版本或天气依据不完整")
        return self


class Conflict(ContractModel):
    code: Literal["holder_mismatch", "use_after_consumption", "self_transfer"]
    observation: NodeId
    source_line: Positive
    previous_line: Positive


class ContinuityReport(ContractModel):
    kind: Literal["jiang-theatre-continuity"]
    schema_version: Literal["1.0"]
    source_lines: Positive
    source_map: SourceMap | None = None
    review: ReviewSheet
    identities: tuple[Identity, ...]
    scenes: tuple[SceneUse, ...]
    pending: tuple[Suggestion, ...]
    conflicts: tuple[Conflict, ...]

    def template(self) -> ReviewSheet:
        labels = {
            obs.id: f"第{obs.references[0].episode}集/场{obs.references[0].scene} {obs.name}"
            for identity in self.identities
            for obs in identity.observations
        }
        decisions = self.review.decisions + tuple(
            Decision(
                left=p.left,
                right=p.right,
                decision="pending",
                note=(
                    f"候选 {p.reason}：{labels[p.left]} ↔ {labels[p.right]}；依据行 "
                    + ",".join(map(str, p.evidence))
                ),
            )
            for p in self.pending
        )
        return self.review.model_copy(update={"decisions": decisions})

    def locate(self, source_line: int) -> Origin:
        if not 1 <= source_line <= self.source_lines:
            raise ValueError("来源行号越界")
        if self.source_map:
            return self.source_map.locate(source_line)
        return Origin(start=source_line, end=source_line)

    @model_validator(mode="after")
    def validate_links(self) -> Self:
        bound = (
            digest(self.source_map.model_dump_json(exclude_none=True)) if self.source_map else None
        )
        if bound != self.review.mapping_sha256:
            raise ValueError("身份确认表与来源坐标不匹配")
        if self.source_map:
            self.source_map.verify(self.review.source_sha256, self.source_lines)
        scenes: dict[int, tuple[int, int, int]] = {}
        spaces: dict[str, tuple[str, bool | None]] = {}
        variants: dict[str, tuple[str, str | None]] = {}
        end = self.source_lines + 1
        for scene in reversed(self.scenes):
            if (
                scene.scene in scenes
                or scene.source_line >= end
                or not scene.source_line <= (scene.weather_line or scene.source_line) < end
            ):
                raise ValueError("场景编号或来源范围错误")
            place = (scene.location.casefold(), scene.interior)
            environment = (scene.time_of_day, scene.weather)
            if (
                spaces.setdefault(scene.space_id, place) != place
                or variants.setdefault(scene.variant_id, environment) != environment
            ):
                raise ValueError("同一个空间或环境版本不能对应两种定义")
            scenes[scene.scene] = scene.episode, scene.source_line, end
            end = scene.source_line
        owners: dict[str, str] = {}
        characters = {i.id for i in self.identities if i.category == "character"}
        for identity in self.identities:
            for obs in identity.observations:
                if obs.id in owners:
                    raise ValueError("观察重复分配")
                owners[obs.id] = identity.id
                for ref in obs.references:
                    episode, start, end = scenes.get(ref.scene, (0, 0, 0))
                    if ref.episode != episode or not start <= ref.source_line < end:
                        raise ValueError("观察引用跨集场或越界")
                for fact in obs.changes:
                    if fact.field == "holder" and (
                        fact.value not in characters
                        or (fact.sender and fact.sender not in characters)
                    ):
                        raise ValueError("道具交接引用了未知人物")
        # Recompute the equivalence classes; removing an approval from an edited
        # report must not turn an unsupported merge into a valid identity.
        from jiang_theatre.continuity.links import Links

        resolved = Links(owners, self.review.decisions)
        if resolved.owner != owners or any(d.decision == "pending" for d in self.review.decisions):
            raise ValueError("人工决定不足以支持当前身份分组")
        pairs = set(resolved.separate)
        for pair in self.pending:
            if pair.left not in owners or pair.right not in owners:
                raise ValueError("候选引用了未知观察")
            key = resolved.key(pair.left, pair.right)
            if key[0] == key[1] or key in pairs or max(pair.evidence) > self.source_lines:
                raise ValueError("候选重复、已确认或依据越界")
            pairs.add(key)
        if any(
            c.observation not in owners or not c.previous_line <= c.source_line <= self.source_lines
            for c in self.conflicts
        ):
            raise ValueError("连续性警告依据无效")
        return self
