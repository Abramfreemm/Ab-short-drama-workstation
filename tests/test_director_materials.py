"""Media layering against a tiny, in-memory production cut. No media root or CLI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from jiang_theatre.blocking import build_blocking_plan
from jiang_theatre.director.materials import MediaEdit, apply_media, merge_media
from jiang_theatre.production import (
    MediaEntry,
    MediaManifest,
    ProductionGroup,
    ProductionOptions,
    ProductionPlan,
    build_production_plan,
)
from jiang_theatre.production.media import MediaKind
from jiang_theatre.provenance import digest

_SCRIPT = """内 渡口 日
人物：甲、乙
（甲站在窗边，乙坐在门口。）
甲：船靠岸了。
乙：那我去开门。
甲：我去接他们。
外 山路 夜
丙：还有多远？"""
_A = "character.c1.1"
_B = "character.c1.2"
_SCENE = "scene.s1.v1"


def _file(path: str, card: str = _A) -> MediaEntry:
    return MediaEntry(
        card_id=card,
        kind="audio" if path.endswith(".wav") else "image",
        revision=1,
        path=path,
        sha256=digest(path),
        size=32,
    )


def _edit(entry: MediaEntry, shot: int | None = None, group: int = 1) -> MediaEdit:
    return MediaEdit(
        group_id=group, shot_id=shot, kind=entry.kind, card_id=entry.card_id, entry=entry
    )


def _clear(edit: MediaEdit) -> MediaEdit:
    return edit.model_copy(update={"entry": None})


@pytest.fixture(scope="module")
def base() -> ProductionPlan:
    return build_production_plan(
        _SCRIPT,
        options=ProductionOptions(max_ms=30_000, preserve_segments=False, require_audio=True),
        strict=True,
    )


def _listed(base: ProductionPlan, *entries: MediaEntry) -> ProductionPlan:
    pack = base.blocking.pack
    assert pack is not None
    manifest = MediaManifest(
        kind="jiang-theatre-production-media",
        schema_version="1.0",
        pack_digest=pack.fingerprint(),
        entries=entries,
    )
    return build_production_plan(base.blocking, options=base.options, manifest=manifest)


def _check(group: ProductionGroup, entries: tuple[MediaEntry, ...]) -> None:
    assert group == ProductionGroup.model_validate_json(group.model_dump_json())
    for ref in (*group.images, *group.audios):
        if ref.kind == "audio":
            frames = tuple(p.frame_id for p in group.pieces if p.audio_number == ref.number)
        else:
            frames = tuple(p.frame_id for p in group.pieces if ref.number in p.images)
        assert ref.frames == frames
        if ref.status == "listed":
            assert ref.media_index
            entry = entries[ref.media_index - 1]
            assert (entry.card_id, entry.revision) == (ref.card_id, ref.revision)
            assert entry.kind == ("audio" if ref.kind == "audio" else "image")
    assert [(p.code, p.subject, p.frame_id) for p in group.problems if p.level == "media"] == [
        ("missing_audio" if r.kind == "audio" else "missing_image", r.card_id, r.frames[0])
        for r in (*group.images, *group.audios)
        if r.status == "unlisted"
    ]


def test_piece_local_precedence_independent_numbering_and_undo(base: ProductionPlan) -> None:
    snapshot = base.model_dump_json()
    original = base.groups[0]
    assert [p.shot_id for p in original.pieces] == [1, 2, 3, 4]
    first = original.pieces[1].shot_id
    picture = _edit(_file("甲.png"))
    close = _edit(_file("甲近景.png"), first)
    voice = _edit(_file("甲.wav"))
    whisper = _edit(_file("甲低声.wav"), first)
    updates = (whisper, picture, close, voice)
    active = merge_media(base, (), updates)
    assert active == merge_media(base, (), updates[::-1])
    groups, entries = apply_media(base, base.groups, active)
    assert (groups, entries) == apply_media(base, base.groups, active[::-1])
    group = groups[0]
    _check(group, entries)
    assert entries == (picture.entry, close.entry, whisper.entry, voice.entry)
    assert groups[1] is base.groups[1]
    assert [r.kind for r in group.images] == ["scene", "person", "person", "person", "layout"]
    assert group.images[-1].layout_digest == original.images[-1].layout_digest
    assert [p.audio_number for p in group.pieces] == [None, 1, 2, 3]
    assert [r.media_index for r in group.audios] == [3, None, 4]
    for old, new in zip(original.pieces, group.pieces, strict=True):
        assert old == new.model_copy(
            update={"images": old.images, "audio_number": old.audio_number}
        )
        for i in new.images:
            ref = group.images[i - 1]
            if ref.card_id == _A:
                assert ref.media_index == (2 if new.shot_id == first else 1)
    assert base.model_dump_json() == snapshot
    inherited = merge_media(base, active, (_clear(close), _clear(whisper)))
    merged, files = apply_media(base, base.groups, inherited)
    assert files == (picture.entry, voice.entry)
    assert merged[0].pieces == original.pieces
    _check(merged[0], files)
    restored = merge_media(base, inherited, (_clear(voice), _clear(picture)))
    assert restored == () and apply_media(base, base.groups, restored)[0] is base.groups


def test_manifest_prefix_and_only_used_entries(
    base: ProductionPlan, monkeypatch: pytest.MonkeyPatch
) -> None:
    voice, image = _file("甲原声.wav"), _file("甲原图.png")
    original = _listed(base, voice, image)
    assert original.manifest
    prefix = original.manifest.entries
    override = _file("新图.jpg")
    fallback = _edit(_file("临时.png"))
    scene = _file("新场景.webp", _SCENE)
    edits = (fallback, _edit(voice), _edit(scene), *(_edit(override, s) for s in (4, 2, 1)))

    def fail(*args: object, **kwargs: object) -> None:
        pytest.fail("media projection attempted file access")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", fail)
        patch.setattr(Path, "stat", fail)
        groups, entries = apply_media(original, original.groups, edits)
    assert entries == (*prefix, scene, override)
    assert entries[0] is prefix[0] and entries[1] is prefix[1]
    assert groups[0].images[0].media_index == 3
    assert groups[0].images[1].media_index == 4 and groups[0].images[1].frames == (1, 2, 4)
    assert groups[0].audios[0].media_index == 1
    _check(groups[0], entries)
    active = merge_media(original, edits, (_clear(edits[-1]),))
    assert apply_media(original, original.groups, active)[1] == (
        *prefix,
        scene,
        fallback.entry,
        override,
    )
    untouched, files = apply_media(original, original.groups, ())
    assert untouched is original.groups and files is prefix
    reused, files = apply_media(original, original.groups, (_edit(image, 2),))
    assert reused[0] is original.groups[0] and files is prefix


def test_partial_replacement_moves_missing_to_first_unsatisfied_piece(base: ProductionPlan) -> None:
    image, voice = _file("甲近景.jpg"), _file("甲同期.wav")
    current = (_edit(image, 1), _edit(voice, 2))
    groups, files = apply_media(base, base.groups, current)
    _check(groups[0], files)
    assert [(p.code, p.frame_id) for p in groups[0].problems if p.subject == _A] == [
        ("missing_image", 2),
        ("missing_audio", 4),
    ]
    assert groups[0].images[-1].frames == (1,) and groups[0].pieces[0].images == (1, 2, 3, 5)
    assert groups[0].pieces[1].images == (1, 4)
    assert merge_media(base, (_edit(image),), (_edit(_file("甲新图.png")),)) == (
        _edit(_file("甲新图.png")),
    )


def test_positions_are_current_piece_references_not_original_numbers(base: ProductionPlan) -> None:
    # C2 is now a reaction on 乙; the voice still belongs to 甲.
    first, other = base.groups
    scene, a, b, layout = first.images
    pieces = list(first.pieces)
    pieces[1] = pieces[1].model_copy(update={"images": (1, 3), "channel": "画外续声"})
    current = ProductionGroup.model_validate(
        dict(first)
        | {
            "pieces": pieces,
            "images": (
                scene,
                a.model_copy(update={"frames": (1, 4)}),
                b.model_copy(update={"frames": (1, 2, 3)}),
                layout,
            ),
        }
    )
    picture, voice = _edit(_file("乙.png", _B), 2), _edit(_file("甲.wav"), 2)
    groups, files = apply_media(base, (current, other), (picture, voice))
    _check(groups[0], files)
    assert files == (picture.entry, voice.entry)
    assert groups[0].pieces[1].images == (1, 4)
    assert groups[0].images[3].card_id == _B and groups[0].audios[0].card_id == _A
    for edit in (_edit(_file("甲.png"), 2), _edit(_file("乙.wav", _B), 2)):
        with pytest.raises(ValueError, match="未引用"):
            apply_media(base, (current, other), (edit,))
    with pytest.raises(ValueError, match="未引用"):
        apply_media(base, base.groups, (picture,))
    with pytest.raises(ValueError, match="未引用"):
        apply_media(base, base.groups, (_edit(_file("甲.png"), group=2),))


def test_two_pieces_in_one_shot_and_reuse_across_groups() -> None:
    script = "内 屋里 日\n人物：甲、乙\n甲：谁来了？\n（乙抬头。）\n（甲坐下。）\n乙：是他。\n甲：进来吧。"
    plan = build_production_plan(script, options=ProductionOptions(max_shots=1))
    group = plan.trace_group(2)
    assert len(group.pieces) == 2
    image = _file("甲.png")
    edits = tuple(
        _edit(image, g.shot_ids[0], g.group_id)
        for g in plan.groups
        if any(r.card_id == _A for r in g.images)
    )
    groups, entries = apply_media(plan, plan.groups, edits[::-1])
    assert len(edits) >= 3 and entries == (image,)
    assert next(r for r in groups[1].images if r.card_id == _A).frames == (3,)
    for g in groups:
        _check(g, entries)


@pytest.mark.parametrize("kind,limit", [("image", 4), ("audio", 2)])
def test_no_recut_or_silent_overflow(base: ProductionPlan, kind: MediaKind, limit: int) -> None:
    options = base.options.model_copy(update={f"max_{kind}s": limit})
    plan = build_production_plan(base.blocking, options=options, strict=True)
    entry = _file("a.wav" if kind == "audio" else "a.png")
    with pytest.raises(ValueError, match="上限"):
        apply_media(plan, plan.groups, (_edit(entry, 2),))
    same = (_edit(entry), _edit(entry, 2))
    groups, files = apply_media(plan, plan.groups, same)
    assert files == (entry,) and groups[0].pieces == base.groups[0].pieces


@pytest.mark.parametrize(
    "change",
    [
        {"group_id": False},
        {"shot_id": 0},
        {"shot_id": "1"},
        {"kind": "video"},
        {"card_id": "layout"},
        {"card_id": _B},
        {"kind": "audio"},
        {"unknown": 123},
        {"kind": "audio", "card_id": "look.c1.1.v1", "entry": None},
        {"shot_id": 1, "card_id": _SCENE, "entry": None},
    ],
)
def test_edit_is_strict_and_cannot_reassign_cards(change: dict[str, Any]) -> None:
    original = _edit(_file("私人目录/a.jpg"))
    assert MediaEdit.model_validate_json(original.model_dump_json()) == original
    with pytest.raises(ValidationError) as error:
        MediaEdit.model_validate(original.model_dump() | change)
    assert "私人目录" not in str(error.value)


def test_only_explicit_layers_can_be_cleared_once(base: ProductionPlan) -> None:
    image = _edit(_file("a.png"))
    clear = MediaEdit(group_id=1, kind="image", card_id=_A)
    assert clear == _clear(image)
    for active, edits in (
        ((), (image, image)),
        ((image, image), ()),
        ((image,), (image,)),
        ((image,), (clear, clear)),
        ((clear,), ()),
        ((), (clear,)),
        ((image,), (clear.model_copy(update={"shot_id": 1}),)),
    ):
        with pytest.raises(ValueError):
            merge_media(base, active, edits)
    with pytest.raises(ValueError):
        apply_media(base, base.groups, (clear,))


def test_bounds_pack_and_revision_guards(base: ProductionPlan) -> None:
    file = _file("a.jpg")
    image = _edit(file)
    for edit in (
        _edit(file, group=3),
        _edit(file, 5),
        _edit(file, 99),
        _edit(_file("b.png", "character.c99.8")),
        _edit(file.model_copy(update={"revision": 2})),
        image.model_copy(update={"shot_id": False}),
        image.model_copy(update={"entry": file.model_copy(update={"path": "../b.png"})}),
        image.model_copy(update={"entry": file.model_dump()}),
    ):
        with pytest.raises(ValueError):
            merge_media(base, (), (edit,))
    unlinked = build_production_plan(build_blocking_plan(_SCRIPT))
    with pytest.raises(ValueError, match="资产包"):
        merge_media(unlinked, (), (image,))
    listed = _listed(base, file)
    assert listed.manifest
    wrong = listed.manifest.model_copy(update={"pack_digest": "1" * 64})
    with pytest.raises(ValueError, match="资产包"):
        merge_media(listed.model_copy(update={"manifest": wrong}), (), (image,))
    pack = base.blocking.pack
    assert pack
    different = base.blocking.model_copy(update={"pack": pack.model_copy(update={"version": 99})})
    with pytest.raises(ValueError, match="资产包"):
        merge_media(base.model_copy(update={"blocking": different}), (), (image,))


def test_media_identity_covers_prefix_edits_and_hidden_fallback(base: ProductionPlan) -> None:
    entry = _file("室内/Café.png")
    for other in (
        _file("室内/Cafe\u0301.PNG"),
        _file("室外/café.PNG", _B),
        _file("乙.wav", _B).model_copy(update={"sha256": entry.sha256}),
        entry.model_copy(update={"size": 100}),
    ):
        change = _edit(other, 1)
        with pytest.raises(ValueError):
            merge_media(_listed(base, entry), (), (change,))
        with pytest.raises(ValueError):
            merge_media(base, (_edit(entry),), (change,))
    with pytest.raises(ValueError, match="路径"):
        merge_media(base, (_edit(entry),), (_edit(entry.model_copy(update={"sha256": "0" * 64})),))


def test_optional_audio_and_unresolved_slots_are_not_new_targets(base: ProductionPlan) -> None:
    no_audio = build_production_plan(base.blocking, options=ProductionOptions())
    with pytest.raises(ValueError, match="音位"):
        apply_media(no_audio, no_audio.groups, (_edit(_file("a.wav")),))
    first, other = base.groups
    scene, a, b, layout = first.images
    image = _edit(_file("a.png"))
    missing = a.model_copy(update={"card_id": None, "revision": None, "status": "unresolved"})
    for changed in (
        missing,
        a.model_copy(update={"status": "unresolved"}),
        a.model_copy(update={"revision": 2}),
        a.model_copy(update={"media_index": 3, "status": "listed"}),
    ):
        current = first.model_copy(update={"images": (scene, changed, b, layout)})
        with pytest.raises(ValueError):
            apply_media(base, (current, other), (image,))
    with pytest.raises(ValueError, match="归属"):
        apply_media(base, (other, first), (image,))
    with pytest.raises(ValueError, match="归属"):
        apply_media(base, (first,), (image,))


def test_costume_not_identity_picture_and_prop_order() -> None:
    plan = build_production_plan(
        "内 码头 日\n人物：甲\n（甲身穿灰色大衣。）\n甲：找到了。\n（甲拿起手机。）\n甲：走吧。",
        options=ProductionOptions(require_audio=True, max_ms=30_000, preserve_segments=False),
    )
    group = plan.trace_group(1)
    look = next(r for r in group.images if r.kind == "person")
    prop = next(r for r in group.images if r.kind == "prop")
    assert look.card_id and look.card_id.startswith("look.") and look.character_id == _A
    assert prop.card_id
    edits = (
        _edit(_file("衣服.png", look.card_id), group.pieces[-1].shot_id),
        _edit(_file("手机.png", prop.card_id)),
        _edit(_file("甲原声.wav")),
    )
    groups, files = apply_media(plan, plan.groups, edits)
    _check(groups[0], files)
    assert [r.kind for r in groups[0].images] == ["scene", "person", "person", "prop"]
    assert groups[0].images[2].character_id == _A and groups[0].audios[0].card_id == _A
    with pytest.raises(ValueError, match="未引用"):
        apply_media(plan, plan.groups, (_edit(_file("身份照.png")),))


def test_keeps_other_diagnostics_and_validates_original_indices(base: ProductionPlan) -> None:
    plan = build_production_plan("甲：收好。\n（甲撕碎协议。）")
    group = plan.groups[0]
    assert any(p.code == "unknown_prop" for p in group.problems)
    groups, files = apply_media(plan, plan.groups, (_edit(_file("甲.png")),))
    assert [p for p in groups[0].problems if p.level != "media"] == [
        p for p in group.problems if p.level != "media"
    ]
    _check(groups[0], files)

    current = _listed(base, _file("乙.png", _B), _file("甲.png"))
    first, other = current.groups
    scene, a, b, layout = first.images
    edit = _edit(_file("新图.png"))
    bad = first.model_copy(
        update={"images": (scene, a.model_copy(update={"media_index": 1}), b, layout)}
    )
    with pytest.raises(ValueError, match="原清单"):
        apply_media(current, (bad, other), (edit,))
    for update in ({"images": (1, 99)}, {"audio_number": 99}, {"speaker_id": _B}):
        rows = list(first.pieces)
        rows[1] = rows[1].model_copy(update=update)
        with pytest.raises(ValueError, match="越界|发言人"):
            apply_media(current, (first.model_copy(update={"pieces": tuple(rows)}), other), (edit,))
