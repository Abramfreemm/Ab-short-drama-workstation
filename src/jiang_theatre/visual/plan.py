"""4E is a replayable interpretation of the approved sound/camera cut, not a new cut."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal, Self

from pydantic import Field, model_validator

from jiang_theatre.acting import ActingPlan
from jiang_theatre.director import DirectorBook
from jiang_theatre.grading import GradePlan
from jiang_theatre.illumination import LightingPlan
from jiang_theatre.models import ContractModel
from jiang_theatre.production import ProductionPlan
from jiang_theatre.provenance import digest
from jiang_theatre.soundscape import SoundPlan, build_sound_plan
from jiang_theatre.visual.constraints import Context, contexts
from jiang_theatre.visual.contracts import (
    Basis,
    Code,
    Scope,
    StyleFrame,
    StyleIssue,
    StyleNote,
    StyleOptions,
    StyleRevision,
    StyleTrack,
)
from jiang_theatre.visual.evidence import extract_visual_cues
from jiang_theatre.visual.profiles import StyleProfile, expression, from_asset_style, preset

_ERRORS: dict[Code, str] = {
    "protected": "该范围没有可安全调整的画面，或目标镜中含受保护片。",
    "medium": "所选媒介与原稿的全画面要求冲突。",
    "treatment": "所选彩色或黑白处理与原稿不符。",
    "asset_lock": "所选风格与本片已锁资产不一致，保留原资产。",
    "unmapped": "资产风格未映射，请明确选择视觉方案。",
}


def _check_options(sound: SoundPlan, opt: StyleOptions) -> None:
    if opt.expected_context and opt.expected_context != sound.context_digest:
        raise ValueError("风格表与原声音计划或导演版本不一致")
    if not opt.edits:
        return
    cut = sound.acting.grade.lighting.book.current
    scenes = {s.scene for s in cut.shots}
    for e in opt.edits:
        if (e.scene and e.scene not in scenes) or (e.shot_id and e.shot_id > len(cut.shots)):
            raise ValueError("目标场次为空或摄影镜不存在")


def _conflict(
    c: Context, profile: StyleProfile, locks: dict[str, StyleProfile | None]
) -> Code | None:
    if c.medium and profile.medium != c.medium:
        return "medium"
    if c.treatment and profile.treatment != c.treatment:
        return "treatment"
    if any(locks[k] != profile for b in c.bindings for k in b.locked):
        return "asset_lock"
    return None


def _natural(c: Context, base: StyleProfile | None) -> tuple[Basis, StyleProfile | None]:
    if not base:
        return "unknown", None
    style = base
    if c.medium and c.medium != style.medium:
        style = preset("realism" if c.medium == "live" else c.medium)
    if c.treatment and c.treatment != style.treatment:
        palette = preset("mono" if c.treatment == "monochrome" else "urban").palette
        style = StyleProfile.model_validate(
            {
                **style.model_dump(),
                "treatment": c.treatment,
                "palette": palette,
                "name": "原稿黑白" if c.treatment == "monochrome" else "原稿彩色",
            }
        )
    return ("script" if c.medium or c.treatment else "asset"), style


def _choices(
    sound: SoundPlan,
    opt: StyleOptions,
    context: tuple[Context, ...],
    locks: dict[str, StyleProfile | None],
) -> tuple[dict[int, tuple[Scope, StyleProfile | None]], list[StyleIssue]]:
    # Resolve from the smallest scope outwards. A rejected request reserves nothing;
    # a broader one never vetoes a more specific valid decision.
    by_shot: dict[int, list[Context]] = defaultdict(list)
    by_scene: dict[int, list[Context]] = defaultdict(list)
    for c in context:
        by_shot[c.piece.shot_id].append(c)
        by_scene[sound.frame(c.piece.frame_id).scene].append(c)
    selected: dict[int, tuple[Scope, StyleProfile | None]] = {}
    issues = []

    def put(
        scope: Scope, target: int | None, parts: list[Context], profile: StyleProfile | None
    ) -> None:
        available = []
        for c in parts:
            fid = c.piece.frame_id
            if fid in selected:
                continue
            if profile:
                if c.guards and scope != "shot":
                    continue
                problem: Code | None = "protected" if c.guards else _conflict(c, profile, locks)
                if problem:
                    issues.append(
                        StyleIssue(
                            scope=scope,
                            target=target,
                            frame_id=fid,
                            code=problem,
                            detail=_ERRORS[problem],
                        )
                    )
                    if scope == "shot":
                        return
                    continue
            available.append(fid)
        if not available and profile and all(c.guards for c in parts):
            issues.append(
                StyleIssue(
                    scope=scope,
                    target=target,
                    frame_id=parts[0].piece.frame_id,
                    code="protected",
                    detail=_ERRORS["protected"],
                )
            )
        for fid in available:
            selected[fid] = (scope, profile)

    for edit in opt.edits:
        if edit.shot_id:
            put("shot", edit.shot_id, by_shot[edit.shot_id], edit.profile)
    for edit in opt.edits:
        if edit.scene:
            put("scene", edit.scene, by_scene[edit.scene], edit.profile)
    if opt.profile:
        put("global", None, list(context), opt.profile)
    return selected, issues


def _palette_use(c: Context, style: StyleProfile) -> str:
    """Assign reference roles only to uncommitted areas; no RGB target for an asset."""
    if style.treatment == "monochrome":
        return "三档灰阶用于层次分离，不将物件固有色改写为灰色。"
    if c.role == "prop":
        return "主色压住外围，辅色衬托物件轮廓；不在道具上另加色。"
    if c.people:
        return "主色留给环境，辅色分开人物与背景；强调色避开肤色和服装。"
    return "主辅色区分空间层次，强调色只用于未指定颜色的局部。"


def _note(sound: SoundPlan, c: Context, style: StyleProfile, profile_id: str) -> StyleNote:
    grade = sound.acting.grade.frame(c.piece.frame_id)
    if grade.protected or grade.manual:
        contrast = "保留人工光影，反差仅靠纹理疏密区分。"
    elif grade.steps:
        contrast = "依原有灯态顺序过渡，不另做明暗跳变。"
    elif style.contrast == "bold":
        contrast = "强化已有明暗边界，暗部保留物件轮廓。"
    elif style.contrast == "soft":
        contrast = "柔化材质间的边界，保留主体轮廓。"
    else:
        contrast = "中间调保留层次，明暗服从现有主光。"
    if grade.accent:
        contrast += "沿用原强调，不再叠加。"
    keep = (
        "按图位保留原有款式、材质和固有色。"
        if style.treatment == "color"
        else "仅以明度区别固有色，保留原材质与识别标记。"
    )
    if c.people:
        keep += "保持人物身份与本片妆造。"
        if any(a.suggestions for a in sound.acting.frame(c.piece.frame_id).actors):
            keep += "人物表演细节优先于画面纹理。"
    if c.role == "listener" and c.piece.channel == "画外续声":
        keep += "声音在画外，构图仍以听者为准。"
    if c.role == "prop":
        keep += "强调色不得替换道具固有色。"
    if any(b.locked for b in c.bindings):
        keep += "锁定资产沿用原设定。"
    return StyleNote(
        profile_id=profile_id,
        surface=expression(style, size=sound.acting.frame(c.piece.frame_id).size, role=c.role),
        separation=contrast,
        palette_use=_palette_use(c, style),
        continuity=keep,
    )


def _compile(sound: SoundPlan, opt: StyleOptions) -> StyleTrack:
    _check_options(sound, opt)
    book = sound.acting.grade.lighting.book
    base = book.base.blocking
    pack = base.pack
    default = from_asset_style(pack.style if pack else base.camera.timing.beats.options.style)
    locks = (
        {card.id: from_asset_style(card.style) for card in pack.cards if card.manual.locked}
        if pack
        else {}
    )
    cues = extract_visual_cues(sound)
    context = tuple(contexts(sound, cues))
    selected, issues = _choices(sound, opt, context, locks)
    rejected = {i.frame_id for i in issues}
    profiles: dict[str, StyleProfile] = {}
    frames = []
    for c in context:
        p = c.piece
        f = sound.frame(p.frame_id)
        shot = book.current.shots[p.shot_id - 1]
        note = None
        choice = selected.get(f.frame_id)
        basis: Basis = "protected"
        guards = c.guards
        if not opt.enabled or (choice and choice[1] is None):
            basis = "disabled"
            guards = (*guards, "disabled")
        elif not guards:
            if choice:
                basis, profile = choice
            else:
                basis, profile = _natural(c, default)
            if profile is None:
                guards = ("unmapped",)
                issues.append(
                    StyleIssue(
                        scope="global",
                        frame_id=f.frame_id,
                        code="unmapped",
                        detail=_ERRORS["unmapped"],
                    )
                )
            elif _conflict(c, profile, locks):
                basis = "protected"
                guards = ("conflict",)
                if f.frame_id not in rejected:
                    issues.append(
                        StyleIssue(
                            scope="global",
                            frame_id=f.frame_id,
                            code="asset_lock",
                            detail=_ERRORS["asset_lock"],
                        )
                    )
            else:
                pid = profile.fingerprint
                profiles.setdefault(pid, profile)
                note = _note(sound, c, profile, pid)
        frames.append(
            StyleFrame(
                frame_id=f.frame_id,
                episode=f.episode,
                scene=f.scene,
                group_id=f.group_id,
                shot_id=f.shot_id,
                timing_id=f.timing_id,
                source_line=f.source_line,
                line_id=f.line_id,
                part=f.part,
                start_ms=f.start_ms,
                end_ms=f.end_ms,
                size=shot.size,
                angle=shot.angle,
                movement=shot.movement,
                role=c.role,
                people=c.people,
                bindings=c.bindings,
                state_ids=c.states,
                evidence=c.evidence,
                basis=basis,
                guards=guards,
                note=note,
            )
        )
    return StyleTrack(
        cues=cues, profiles=tuple(profiles.values()), frames=tuple(frames), issues=tuple(issues)
    )


def _revision(
    parent: str, number: int, reason: str, opt: StyleOptions, restored: int | None = None
) -> StyleRevision:
    row = StyleRevision(
        version=number, options=opt, reason=reason, restored_from=restored, head="0" * 64
    )
    payload = row.model_dump_json(exclude={"head"}, exclude_none=True)
    return row.model_copy(update={"head": digest("style/1.0\n" + parent + "\n" + payload)})


class StylePlan(ContractModel):
    kind: Literal["jiang-theatre-style-plan"]
    schema_version: Literal["1.0"]
    rules_version: Literal["1.0"]
    sound: SoundPlan
    history: tuple[StyleRevision, ...] = Field(min_length=1, max_length=64)
    track: StyleTrack

    @property
    def revision(self) -> int:
        return len(self.history)

    @property
    def context_digest(self) -> str:
        return self.history[-1].head

    @property
    def options(self) -> StyleOptions:
        return self.history[-1].options

    @property
    def frames(self) -> tuple[StyleFrame, ...]:
        return self.track.frames

    @property
    def total_ms(self) -> int:
        return self.sound.total_ms

    def frame(self, frame_id: int) -> StyleFrame:
        if type(frame_id) is not int or not 1 <= frame_id <= len(self.frames):
            raise ValueError("视觉原文片 F 不存在")
        return self.frames[frame_id - 1]

    def require_clear(self) -> None:
        if self.track.issues:
            issue = self.track.issues[0]
            raise ValueError(f"F{issue.frame_id} 风格请求未采用：{issue.detail}")
        self.sound.require_clear()

    def verify_sound(self, parent: SoundPlan) -> None:
        if self.sound != parent:
            raise ValueError("声音父版本与视觉方案不一致")

    def revise(self, options: StyleOptions, *, reason: str, strict: bool = False) -> StylePlan:
        return self._append(options, reason, None, strict)

    def restore(self, version: int, *, reason: str, strict: bool = False) -> StylePlan:
        if type(version) is not int or not 1 <= version < self.revision:
            raise ValueError("只能恢复已有的较早风格版本")
        return self._append(self.history[version - 1].options, reason, version, strict)

    def _append(
        self, opt: StyleOptions, reason: str, restored: int | None, strict: bool
    ) -> StylePlan:
        if not isinstance(opt, StyleOptions) or type(strict) is not bool:
            raise ValueError("风格设置或严格模式类型错误")
        parent = StylePlan.model_validate(self.model_dump(mode="python"))
        row = _revision(
            parent.context_digest,
            parent.revision + 1,
            reason,
            StyleOptions.model_validate(opt),
            restored,
        )
        return _assemble(parent.sound, (*parent.history, row), strict)

    @model_validator(mode="after")
    def replay(self) -> Self:
        head = self.sound.context_digest
        for n, r in enumerate(self.history, 1):
            if r.restored_from and (
                r.restored_from >= n or self.history[r.restored_from - 1].options != r.options
            ):
                raise ValueError("风格恢复来源无效")
            if n > 1 and self.history[n - 2].options == r.options:
                raise ValueError("未改变风格设置，拒绝重复修订")
            _check_options(self.sound, r.options)
            if r != _revision(head, n, r.reason, r.options, r.restored_from):
                raise ValueError("风格版本链校验失败")
            head = r.head
        if self.track != _compile(self.sound, self.options):
            raise ValueError("风格、图位、原稿依据、灯态或时钟无法重放")
        return self


def _assemble(sound: SoundPlan, history: tuple[StyleRevision, ...], strict: bool) -> StylePlan:
    plan = StylePlan(
        kind="jiang-theatre-style-plan",
        schema_version="1.0",
        rules_version="1.0",
        sound=sound,
        history=history,
        track=_compile(sound, history[-1].options),
    )
    if strict:
        plan.require_clear()
    return plan


def build_style_plan(
    source: SoundPlan | ActingPlan | GradePlan | LightingPlan | DirectorBook | ProductionPlan | str,
    *,
    options: StyleOptions | None = None,
    strict: bool = False,
) -> StylePlan:
    if type(strict) is not bool or (options is not None and not isinstance(options, StyleOptions)):
        raise ValueError("风格设置或严格模式类型错误")
    sound = (
        SoundPlan.model_validate(source.model_dump(mode="python"))
        if isinstance(source, SoundPlan)
        else build_sound_plan(source)
    )
    opt = StyleOptions.model_validate(options) if options is not None else StyleOptions()
    return _assemble(sound, (_revision(sound.context_digest, 1, "初始风格方案", opt),), strict)
