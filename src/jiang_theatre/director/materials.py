"""Pure, layered media overrides for locked production cuts. No filesystem access."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from itertools import chain
from typing import Self
from unicodedata import normalize

from pydantic import ConfigDict, model_validator

from jiang_theatre.asset_pack.contracts import CardId
from jiang_theatre.models import ContractModel
from jiang_theatre.production.contracts import Problem, ProductionGroup, Requirement
from jiang_theatre.production.grouping import ProductionOptions
from jiang_theatre.production.media import MediaEntry, MediaKind, verify_manifest
from jiang_theatre.production.plan import ProductionPlan
from jiang_theatre.provenance import Positive


class MediaEdit(ContractModel):
    """Omit shot_id to target G; omit entry to remove just this explicit binding."""

    model_config = ConfigDict(strict=True, hide_input_in_errors=True, revalidate_instances="always")

    group_id: Positive
    shot_id: Positive | None = None
    kind: MediaKind
    card_id: CardId
    entry: MediaEntry | None = None

    @model_validator(mode="after")
    def check_target(self) -> Self:
        if self.kind == "audio" and not self.card_id.startswith("character."):
            raise ValueError("参考音频只能替换人物身份卡的已有音位")
        if self.shot_id is not None and self.card_id.startswith("scene."):
            raise ValueError("场景底图只能整组替换，不能单镜修改")
        if self.entry and (self.entry.kind != self.kind or self.entry.card_id != self.card_id):
            raise ValueError("替换条目不能改变媒体类型或资产卡号")
        return self


def _check_files(entries: Iterable[MediaEntry]) -> None:
    paths: dict[str, MediaEntry] = {}
    names: dict[str, str] = {}
    digests: dict[str, str] = {}
    for entry in entries:
        path = normalize("NFC", entry.path.casefold())
        name = path.rsplit("/", 1)[-1]
        if paths.setdefault(path, entry) != entry:
            raise ValueError("同一媒体路径的卡片或文件信息冲突")
        if names.setdefault(name, entry.card_id) != entry.card_id:
            raise ValueError("不同资产卡不能共用同一文件名")
        if digests.setdefault(entry.sha256, entry.card_id) != entry.card_id:
            raise ValueError("不同资产卡不能共用同一内容摘要")


def merge_media(
    base: ProductionPlan, active: tuple[MediaEdit, ...], edits: tuple[MediaEdit, ...]
) -> tuple[MediaEdit, ...]:
    """Merge explicit layers, not their inherited values. Visibility is checked after reframing."""
    if not active and not edits:
        return ()
    pack = base.blocking.pack
    if not pack:
        raise ValueError("替换媒体需要基线关联的资产包")
    if base.manifest:
        verify_manifest(pack, base.manifest)
        fingerprint = base.manifest.pack_digest
    else:
        fingerprint = pack.fingerprint()
    if fingerprint != base.blocking.camera.timing.beats.pack_digest:
        raise ValueError("基线资产包版本与排时不符")
    revisions = {c.id: c.revision for c in pack.cards}
    layers: dict[tuple[int, int, MediaKind, str], MediaEdit] = {}
    for existing, batch in ((True, active), (False, edits)):
        seen: set[tuple[int, int, MediaKind, str]] = set()
        for edit in batch:
            if MediaEdit.model_validate(edit) != edit:
                raise ValueError("媒体修改含未校验字段")
            group = base.trace_group(edit.group_id)
            if edit.shot_id is not None and edit.shot_id not in group.shot_ids:
                raise ValueError("摄影镜不属于指定生成组")
            if edit.card_id not in revisions:
                raise ValueError("替换媒体引用了未知资产卡")
            if edit.entry and edit.entry.revision != revisions[edit.card_id]:
                raise ValueError("替换媒体与基线资产卡修订号不符")
            key = (edit.group_id, edit.shot_id or 0, edit.kind, edit.card_id)
            if key in seen:
                raise ValueError("同一层的媒体修改重复")
            seen.add(key)
            if edit.entry is None:
                if existing or layers.pop(key, None) is None:
                    raise ValueError("不能撤销不存在的显式媒体替换")
            elif layers.get(key) == edit:
                raise ValueError("该层媒体替换与原值相同")
            else:
                layers[key] = edit

    # A hidden group fallback is still an explicit file declaration, not a free path.
    prefix = base.manifest.entries if base.manifest else ()
    _check_files(chain(prefix, (e.entry for e in chain(active, edits) if e.entry is not None)))
    return tuple(layers[k] for k in sorted(layers))


# Keys here are local to the *current* group. A slot splits by actual file index,
# never by the edit's scope; unrelated unresolved requests retain separate slots.
_Target = tuple[int | None, MediaKind, str]
_Slot = tuple[int, int | None]
_RANK = {"scene": 0, "person": 1, "prop": 2, "layout": 3, "audio": 0}


def _numbered(
    refs: tuple[Requirement, ...], uses: dict[_Slot, list[int]]
) -> tuple[tuple[Requirement, ...], dict[_Slot, int]]:
    # Stable within each category: first use by a piece, including the new variants.
    ordered = sorted(uses, key=lambda key: _RANK[refs[key[0] - 1].kind])
    numbers = {key: i for i, key in enumerate(ordered, 1)}
    result = []
    for key, number in numbers.items():
        old, index = key
        ref = refs[old - 1]
        result.append(
            ref.model_copy(
                update={
                    "number": number,
                    "frames": tuple(uses[key]),
                    "media_index": index,
                    "status": "listed" if index else ref.status,
                }
            )
        )
    return tuple(result), numbers


def _project(
    group: ProductionGroup,
    changes: dict[_Target, MediaEntry],
    indices: dict[MediaEntry, int],
    prefix: tuple[MediaEntry, ...],
    options: ProductionOptions,
) -> ProductionGroup:
    pending = set(changes)
    pictures: dict[_Slot, list[int]] = defaultdict(list)
    voices: dict[_Slot, list[int]] = defaultdict(list)

    def slot(shot: int, kind: MediaKind, number: int, frame: int) -> _Slot:
        refs = group.images if kind == "image" else group.audios
        if not 1 <= number <= len(refs):
            raise ValueError("当前片段引用的媒体编号越界")
        ref = refs[number - 1]
        index = ref.media_index
        if index is not None:
            if not 1 <= index <= len(prefix):
                raise ValueError("当前媒体索引超出原清单")
            original = prefix[index - 1]
            if (original.kind, original.card_id, original.revision) != (
                kind,
                ref.card_id,
                ref.revision,
            ):
                raise ValueError("当前素材与原清单的卡号、类型或修订号不符")
        if ref.card_id:
            local = (shot, kind, ref.card_id)
            fallback = (None, kind, ref.card_id)
            # Both layers have a real target even if all uses shadow the fallback.
            pending.discard(local)
            pending.discard(fallback)
            chosen = changes.get(local) or changes.get(fallback)
            if chosen:
                if ref.status not in ("listed", "unlisted"):
                    raise ValueError("未解析占位和派生站位不能替换媒体")
                if chosen.revision != ref.revision:
                    raise ValueError("当前引用与替换媒体的修订号不符")
                index = indices.setdefault(chosen, len(indices) + 1)
        key = (number, index)
        uses = pictures if kind == "image" else voices
        uses[key].append(frame)
        return key

    links = []
    for piece in group.pieces:
        images = tuple(slot(piece.shot_id, "image", n, piece.frame_id) for n in piece.images)
        audio = None
        if piece.audio_number is not None:
            audio = slot(piece.shot_id, "audio", piece.audio_number, piece.frame_id)
            if group.audios[piece.audio_number - 1].card_id != piece.speaker_id:
                raise ValueError("参考音频与当前片段的原发言人不符")
        links.append((images, audio))
    if pending:
        raise ValueError(f"G{group.group_id} 的指定范围未引用该卡、占位未解析或没有对应音位")
    if len(pictures) > options.max_images or len(voices) > options.max_audios:
        raise ValueError(f"G{group.group_id} 替换后的图片或音频数量超出上限，不能改变分组")

    image_refs, image_numbers = _numbered(group.images, pictures)
    audio_refs, audio_numbers = _numbered(group.audios, voices)
    if image_refs == group.images and audio_refs == group.audios:
        return group
    pieces = []
    for piece, (images, audio) in zip(group.pieces, links, strict=True):
        numbers = tuple(sorted(image_numbers[s] for s in images))
        voice = audio_numbers[audio] if audio else None
        if (numbers, voice) != (piece.images, piece.audio_number):
            piece = piece.model_copy(update={"images": numbers, "audio_number": voice})
        pieces.append(piece)
    problems = [p for p in group.problems if p.code not in ("missing_image", "missing_audio")]
    for ref in (*image_refs, *audio_refs):
        if ref.status == "unlisted":
            problems.append(
                Problem(
                    code="missing_audio" if ref.kind == "audio" else "missing_image",
                    level="media",
                    frame_id=ref.frames[0],
                    subject=ref.card_id,
                )
            )
    return ProductionGroup.model_validate(
        dict(group)
        | {"images": image_refs, "audios": audio_refs, "pieces": pieces, "problems": problems}
    )


def apply_media(
    base: ProductionPlan, groups: tuple[ProductionGroup, ...], active: tuple[MediaEdit, ...]
) -> tuple[tuple[ProductionGroup, ...], tuple[MediaEntry, ...]]:
    """Project onto freshly rebuilt, original-manifest groups. Layout rendering stays upstream."""
    prefix = base.manifest.entries if base.manifest else ()
    if not active:
        return groups, prefix
    by_group: dict[int, dict[_Target, MediaEntry]] = defaultdict(dict)
    for edit in merge_media(base, active, ()):
        if edit.entry is not None:
            by_group[edit.group_id][edit.shot_id, edit.kind, edit.card_id] = edit.entry
    if len(groups) != len(base.groups) or any(
        (g.group_id, g.shot_ids) != (old.group_id, old.shot_ids)
        for g, old in zip(groups, base.groups, strict=True)
    ):
        raise ValueError("当前分组与锁定的生成组、摄影镜归属不一致")
    # Preserve all original indices. Append only winners in G, frame, image/audio order.
    indices = {entry: i for i, entry in enumerate(prefix, 1)}
    result = list(groups)
    for gid, changes in by_group.items():
        result[gid - 1] = _project(groups[gid - 1], changes, indices, prefix, base.options)
    return tuple(result), tuple(indices) if len(indices) > len(prefix) else prefix
