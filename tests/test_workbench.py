"""5A application acceptance: the only write is a freshly reviewed journal append."""

from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from pydantic import ValidationError

from jiang_theatre import (
    DirectorBook,
    DirectorSheet,
    ProductionOptions,
    ShotEdit,
    Subject,
    apply_revision,
    build_production_plan,
    build_style_plan,
    restore_sheet,
    security,
    start_direction,
)
from jiang_theatre.director import adopt_preview
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object, write_contract_atomic
from jiang_theatre.workbench import (
    ChangePreview,
    CommitReceipt,
    ShotView,
    Workbench,
    review_markdown,
)
from jiang_theatre.workbench.service import Confirm


@pytest.fixture(scope="module")
def book() -> DirectorBook:
    return start_direction(
        build_production_plan(
            read_document(Path(__file__).parent / "fixtures/acting.md").text, strict=True
        )
    )


def listener(book: DirectorBook) -> DirectorSheet:
    return DirectorSheet(
        expected_revision=book.revision,
        expected_head=book.head,
        reason="先看林晓的反应",
        shots=(ShotEdit(shot_id=6, subject=Subject(kind="listener", name="林晓"), angle="侧面"),),
    )


def approve(review: ChangePreview) -> str:
    return review.review_id


def test_minimal_read_and_confirmation(tmp_path: Path, book: DirectorBook) -> None:
    w = Workbench(tmp_path, "letter", confirm=approve)
    w.initialize(book)
    path = tmp_path / "letter.director.json"
    raw = path.read_bytes()
    view = w.shot(6)
    assert view.revision == 1 and view.head == book.head and view.shot.focus.label == "程舟"
    assert len(view.pieces) == 1 and view.pieces[0].frame_id == 6
    assert "你来晚了" not in view.model_dump_json() and "那年冬天" not in view.model_dump_json()
    preview = w.preview(listener(book))
    assert preview == w.preview(listener(book))
    assert preview.record.impact.changed_shots == (
        6,
        7,
        8,
        9,
    ) and preview.record.impact.rebuild_groups == (2,)
    assert path.read_bytes() == raw and list(tmp_path.iterdir()) == [path]
    with pytest.raises(ValueError):
        Workbench(tmp_path, "letter").apply(preview)
    assert path.read_bytes() == raw
    receipt = w.apply(preview)
    assert receipt.revision == 2 and receipt.head == preview.record.head
    assert DirectorBook.model_validate(read_json_object(path)) == apply_revision(
        book, listener(book), strict=True
    )
    changed = w.shot(6)
    assert (
        changed.shot.focus.label == "林晓"
        and changed.pieces[0].speaker == "程舟"
        and changed.pieces[0].channel == "画外续声"
    )
    with pytest.raises(ValueError):
        w.apply(preview)
    assert w.shot(6) == changed and list(tmp_path.iterdir()) == [path]
    assert CommitReceipt.model_validate_json(receipt.model_dump_json(exclude_none=True)) == receipt
    assert _no_private_fields(receipt)
    assert changed.shot == preview.changes[0].after
    assert ShotView.model_validate_json(changed.model_dump_json(exclude_none=True)) == changed
    assert preview.record.head == receipt.head and preview.review_id == receipt.review_id
    assert preview.record.sheet.reason not in receipt.model_dump_json()
    assert (
        "其实我早就" in changed.model_dump_json() and "其实我早就" not in preview.model_dump_json()
    )
    p = build_style_plan(DirectorBook.model_validate(read_json_object(path)), strict=True)
    assert (
        p.frame(6).people == ("林晓",)
        and p.sound.frame(6).speaker == "程舟"
        and p.total_ms == 31799
    )


def _no_private_fields(receipt: CommitReceipt) -> bool:
    return not {"text", "sheet", "reason", "history", "path", "base", "metadata"}.intersection(
        receipt.model_dump()
    )


def _return_digest(value: str) -> Confirm:
    return lambda _: value


def _sheet(book: DirectorBook, **changes: Any) -> DirectorSheet:
    return DirectorSheet.model_validate(
        dict(expected_revision=book.revision, expected_head=book.head, reason="操作理由", **changes)
    )


def _saved(root: Path) -> DirectorBook:
    return DirectorBook.model_validate(read_json_object(root / "letter.director.json"))


def _desk(root: Path, book: DirectorBook, confirm: Confirm | None = approve) -> Workbench:
    w = Workbench(root, "letter", confirm=confirm)
    h = w.initialize(book)
    assert h.revision == book.revision and h.head == book.head
    return w


@pytest.mark.parametrize("name", ["acting", "grading", "visual", "sound", "blocking"])
def test_effective_slice_does_not_leak_adjacent_text(
    tmp_path: Path, fixtures_dir: Path, name: str
) -> None:
    b = start_direction(
        build_production_plan(
            read_document(fixtures_dir / (name + ".md")).text,
            options=ProductionOptions(require_audio=True),
        )
    )
    w = Workbench(tmp_path, name)
    w.initialize(b.base)
    for group in b.current.groups:
        for sid in group.shot_ids:
            v = w.shot(sid)
            pieces = tuple(p for p in group.pieces if p.shot_id == sid)
            assert v.pieces == pieces and v.shot.group_id == group.group_id
            assert [m.frame_id for m in v.shot.moments] == [p.frame_id for p in pieces]
            assert {i.number for i in v.shot.images} == {i for p in pieces for i in p.images}
            assert {i.number for i in v.shot.audios} == {
                p.audio_number for p in pieces if p.audio_number
            }
            assert all(
                set(i.frames) <= {p.frame_id for p in pieces}
                for i in (*v.shot.images, *v.shot.audios)
            )
            assert "media_index" not in v.model_dump_json() and "reasons" not in v.model_dump_json()
            assert ShotView.model_validate_json(v.model_dump_json(exclude_none=True)) == v
            for p in pieces:
                assert all(
                    (p.frame_id in i.frames) == (i.number in p.images) for i in v.shot.images
                )
    if name == "visual":
        view = w.shot(4)
        key = next(i for i in view.shot.images if i.kind == "prop")
        assert key.frames == (5,) and [p.frame_id for p in view.pieces] == [5, 6]
    if name == "acting":
        assert w.shot(7).pieces[0].speaker == "程舟" and w.shot(7).shot.focus.label == "林晓"


@pytest.mark.parametrize("sid", [0, False, True, 3.2, -1, "6", None, 999])
def test_bad_shot_id(tmp_path: Path, book: DirectorBook, sid: Any) -> None:
    w = _desk(tmp_path, book)
    with pytest.raises(ValueError):
        w.shot(sid)
    assert _saved(tmp_path) == book


@pytest.mark.parametrize(
    "project",
    [
        "",
        None,
        False,
        2,
        "A",
        "../letter",
        "./letter",
        "a/b",
        r"a\\b",
        "n:dir",
        " . ",
        "nul",
        "aux",
        "prn",
        "con",
        "com0",
        "lpt9",
        "a" * 49,
        "abc.",
        "_bad",
        "a\n",
        "中文",
        "a\0b",
    ],
)
def test_project_identifier_is_not_a_path(tmp_path: Path, project: Any) -> None:
    with pytest.raises(ValueError):
        Workbench(tmp_path, project)
    assert not list(tmp_path.iterdir())


def test_nonexistent_or_linked_workspace_is_not_created(tmp_path: Path, book: DirectorBook) -> None:
    for root in (tmp_path / "absent", tmp_path / "..", tmp_path / "link" / "child"):
        with pytest.raises((ValueError, OSError)):
            Workbench(root, "a")
    assert not list(tmp_path.iterdir())
    target = tmp_path / "real"
    target.mkdir()
    link = tmp_path / "folder"
    if sys.platform == "win32":
        import_module("_winapi").CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match="链接"):
        Workbench(link, "letter")
    w = _desk(target, book)
    leaf = target / "letter.director.json"
    (target / "copy").hardlink_to(leaf)
    with pytest.raises(ValueError, match="链接"):
        w.shot(1)
    with pytest.raises(ValueError, match="链接"):
        w.preview(listener(book))


def test_one_project_creation_and_invalid_book(tmp_path: Path, book: DirectorBook) -> None:
    w = Workbench(tmp_path, "letter")
    invalid: Any = {}
    with pytest.raises(OSError):
        w.shot(1)
    with pytest.raises(ValueError):
        w.initialize(invalid)
    with pytest.raises(ValueError):
        w.initialize(book.model_copy(update={"head": "0" * 64}))
    assert not list(tmp_path.iterdir())
    w.initialize(book.base)
    with pytest.raises(FileExistsError):
        w.initialize(book)
    with pytest.raises(ValueError):
        w.preview(invalid)
    with pytest.raises(ValueError):
        Workbench(tmp_path, "letter", confirm=approve).apply(invalid)
    assert _saved(tmp_path) == book


@pytest.mark.parametrize("reply", [None, True, False, 0, "yes", "1", "", {}, "0" * 64])
def test_nonce_and_non_answers_are_not_approval(
    tmp_path: Path, book: DirectorBook, reply: Any
) -> None:
    w = _desk(tmp_path, book, lambda _: reply)
    preview = w.preview(listener(book))
    with pytest.raises(ValueError, match="未确认"):
        w.apply(preview)
    assert _saved(tmp_path) == book and len(list(tmp_path.iterdir())) == 1


def test_another_project_even_with_identical_content_cannot_confirm(
    tmp_path: Path, book: DirectorBook
) -> None:
    p = _desk(tmp_path, book)
    second = tmp_path / "other"
    second.mkdir()
    q = _desk(second, book)
    r = Workbench(tmp_path, "other", confirm=approve)
    r.initialize(book)
    shot = listener(book)
    review = p.preview(shot)
    assert review == Workbench(tmp_path, "letter").preview(shot)
    for dest in (q, r):
        other = dest.preview(shot)
        assert review.record == other.record and review.review_id != other.review_id
        with pytest.raises(ValueError, match="工作区"):
            dest.apply(review)
        with pytest.raises(ValueError):
            Workbench(tmp_path, "letter", confirm=_return_digest(other.review_id)).apply(review)
    assert _saved(tmp_path) == _saved(second) == book


def test_previews_from_same_version_are_bound_to_one_decision(
    tmp_path: Path, book: DirectorBook
) -> None:
    w = _desk(tmp_path, book)
    first = w.preview(listener(book))
    second = w.preview(_sheet(book, lock=[8]))
    assert first.review_id != second.review_id
    with pytest.raises(ValueError, match="未确认"):
        Workbench(tmp_path, "letter", confirm=lambda _: first.review_id).apply(second)
    w.apply(second)
    saved = _saved(tmp_path)
    assert saved.current.locks == (8,)
    with pytest.raises(ValueError, match="过期"):
        w.apply(first)
    conflict = w.preview(listener(saved))
    assert not conflict.applicable and "C8 已锁定" in review_markdown(conflict)
    with pytest.raises(ValueError, match="锁冲突"):
        w.apply(conflict)
    assert _saved(tmp_path) == saved
    unlock_preview = w.preview(_sheet(saved, unlock=[8]))
    assert "解锁 C8" in review_markdown(unlock_preview)
    unlock = w.apply(unlock_preview)
    assert unlock.unlocked == (8,) and unlock.revision == 3
    assert w.apply(w.preview(listener(_saved(tmp_path)))).revision == 4


def test_concurrent_revision_while_approver_is_reading(tmp_path: Path, book: DirectorBook) -> None:
    first = _desk(tmp_path, book)
    asked = []

    def delayed(review: ChangePreview) -> str:
        asked.append(review)
        assert not (tmp_path / ".letter.director.json.lock").exists()
        first.apply(first.preview(_sheet(book, lock=[12])))
        return review.review_id

    waiting = Workbench(tmp_path, "letter", confirm=delayed)
    request = waiting.preview(listener(book))
    with pytest.raises(ValueError, match="过期"):
        waiting.apply(request)
    assert (
        asked == [request]
        and _saved(tmp_path).current.locks == (12,)
        and _saved(tmp_path).revision == 2
    )
    with pytest.raises(ValueError, match="过期"):
        waiting.apply(request)
    assert asked == [request]


def test_two_simultaneous_confirmations_publish_once(tmp_path: Path, book: DirectorBook) -> None:
    w = _desk(tmp_path, book)
    gate = Barrier(2, timeout=20)

    def wait(review: ChangePreview) -> str:
        gate.wait()
        return review.review_id

    def commit(request: ChangePreview) -> CommitReceipt | str:
        try:
            return Workbench(tmp_path, "letter", confirm=wait).apply(request)
        except ValueError as exc:
            return str(exc)

    pair = (w.preview(listener(book)), w.preview(_sheet(book, lock=[12])))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(commit, pair))
    done = [r for r in results if isinstance(r, CommitReceipt)]
    errors = [r for r in results if isinstance(r, str)]
    assert len(done) == len(errors) == 1 and ("过期" in errors[0] or "正在写入" in errors[0])
    saved = _saved(tmp_path)
    assert saved.revision == 2 and saved.head == done[0].head and len(list(tmp_path.iterdir())) == 1


def test_locked_writer_does_not_delete_another_lock(tmp_path: Path, book: DirectorBook) -> None:
    w = _desk(tmp_path, book)
    lock = tmp_path / ".letter.director.json.lock"
    lock.write_bytes(b"other")
    request = w.preview(listener(book))
    with pytest.raises(ValueError, match="正在写入"):
        w.apply(request)
    assert _saved(tmp_path) == book and lock.read_bytes() == b"other"


@pytest.mark.parametrize("fault", ["replace", "fsync", "limit"])
def test_failed_publication_never_changes_the_authoritative_copy(
    tmp_path: Path, book: DirectorBook, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    w = _desk(tmp_path, book)
    preview = w.preview(listener(book))
    path = tmp_path / "letter.director.json"
    snap = path.read_bytes()

    def fail(*_: object) -> None:
        raise OSError("模拟磁盘异常")

    with monkeypatch.context() as patch:
        if fault == "limit":
            patch.setattr(security, "MAX_JSON_BYTES", len(snap) + 1)
        else:
            patch.setattr(os, fault, fail)
        with pytest.raises((OSError, ValueError)):
            w.apply(preview)
    assert (
        not (tmp_path / ".letter.director.json.lock").exists()
        and path.read_bytes() == snap
        and list(tmp_path.iterdir()) == [path]
    )
    assert w.apply(preview).revision == 2


def test_callback_error_cannot_take_a_lock_or_write(tmp_path: Path, book: DirectorBook) -> None:
    def abort(_: ChangePreview) -> str:
        raise RuntimeError("用户中断")

    w = _desk(tmp_path, book, abort)
    with pytest.raises(RuntimeError):
        w.apply(w.preview(listener(book)))
    assert _saved(tmp_path) == book and len(list(tmp_path.iterdir())) == 1


def test_time_and_restore_are_append_only(tmp_path: Path, book: DirectorBook) -> None:
    w = _desk(tmp_path, book)
    p = w.preview(_sheet(book, shots=[dict(shot_id=6, duration_ms=2500)]))
    assert p.record.impact.shifted_groups == (3, 4) and "-487 ms" in review_markdown(p)
    after = w.apply(p)
    assert after.changed_shots == (6,) and after.review_groups == (3,)
    assert w.shot(7).shot.start_ms == book.current.shots[6].start_ms - 487
    q = w.preview(_sheet(_saved(tmp_path), lock=[12]))
    assert "锁定 C12" in review_markdown(q)
    w.apply(q)
    old = _saved(tmp_path)
    rollback = w.preview(restore_sheet(old, 1, "还原初稿"))
    assert "恢复 V1" in review_markdown(rollback)
    receipt = w.apply(rollback)
    assert receipt.revision == 4 and receipt.restored_from == 1 and receipt.head != book.head
    saved = _saved(tmp_path)
    assert (
        saved.current.shots == book.current.shots
        and saved.current.locks == (12,)
        and saved.history[:2] == old.history
    )
    assert w.shot(12).shot.locked
    with pytest.raises(ValueError):
        w.preview(restore_sheet(saved, 1, "没有实际变化"))


@pytest.mark.parametrize(
    "key",
    [
        "approved",
        "confirm",
        "root",
        "target",
        "upload",
        "path",
        "reviewed_by",
        "owner",
        "__extra__",
    ],
)
def test_review_cannot_embed_approval_or_paths(
    tmp_path: Path, book: DirectorBook, key: str
) -> None:
    w = _desk(tmp_path, book)
    preview = w.preview(listener(book))
    raw = preview.model_dump(mode="json")
    raw[key] = True
    with pytest.raises(ValidationError):
        ChangePreview.model_validate(raw)
    assert _saved(tmp_path) == book


@pytest.mark.parametrize(
    "target",
    [
        "review_id",
        "scope",
        "project",
        "changes",
        "sheet",
        "head",
        "shifted",
        "frame",
        "reference",
        "focus",
        "reason",
    ],
)
def test_mutated_wire_data_never_reaches_approver(
    tmp_path: Path, book: DirectorBook, target: str
) -> None:
    called = []

    def check(p: ChangePreview) -> str:
        called.append(p.review_id)
        return p.review_id

    w = _desk(tmp_path, book, check)
    raw = w.preview(listener(book)).model_dump(mode="json", exclude_none=True)
    rec = raw["record"]
    change = raw["changes"][0]["after"]
    if target in ("review_id", "scope"):
        raw[target] = "0" * 64
    elif target == "project":
        raw[target] = "other"
    elif target == "changes":
        raw["changes"].pop()
    elif target == "reason":
        rec["sheet"]["reason"] = "替代注释"
    elif target == "head":
        rec["head"] = "0" * 64
    elif target == "sheet":
        rec["sheet"]["expected_revision"] = 33
    elif target == "shifted":
        rec["impact"]["shifted_shots"] = [12]
    elif target == "frame":
        change["moments"][0]["end_ms"] += 1
    elif target == "focus":
        change["focus"]["label"] = "第三人"
    else:
        change["images"][0]["label"] = "错误场地"
    with pytest.raises(ValueError):
        w.apply(ChangePreview.model_validate(raw))
    assert not called and _saved(tmp_path) == book


def test_recomputed_checksum_cannot_replace_the_authoritative_preview(
    tmp_path: Path, book: DirectorBook
) -> None:
    w = _desk(tmp_path, book)
    p = w.preview(listener(book))
    first = p.changes[0]
    false_change = first.model_copy(update={"after": first.before})
    bad = p.model_copy(update={"changes": (false_change, *p.changes[1:])})
    forged = bad.model_copy(update={"review_id": bad.fingerprint()})
    with pytest.raises(ValueError, match="有效方案"):
        w.apply(forged)
    with pytest.raises(ValueError):
        adopt_preview(book, p.record.model_copy(update={"result_digest": "0" * 64}))
    assert _saved(tmp_path) == book


def test_project_changed_while_in_review(tmp_path: Path, book: DirectorBook) -> None:
    original = _desk(tmp_path, book)
    v = original.preview(listener(book))
    replaced = apply_revision(book, _sheet(book, lock=[7]))

    def change(p: ChangePreview) -> str:
        write_contract_atomic(tmp_path / "letter.director.json", replaced, overwrite=True)
        return p.review_id

    with pytest.raises(ValueError, match="过期"):
        Workbench(tmp_path, "letter", confirm=change).apply(v)
    assert _saved(tmp_path) == replaced


def test_only_single_edits_and_no_media_or_layout(tmp_path: Path, book: DirectorBook) -> None:
    w = _desk(tmp_path, book)
    tests: list[dict[str, Any]] = [
        dict(lock=[1, 2]),
        dict(lock=[2], shots=[dict(shot_id=6, duration_ms=2500)]),
        dict(shots=[dict(shot_id=i, size="特写") for i in (1, 2)]),
        dict(actors=[dict(scene=1, name="程舟", point=dict(x=340, y=100))]),
        dict(media=[dict(group_id=1, kind="image", card_id="character.c1.2")]),
        dict(cameras=[dict(shot_id=7, start=dict(x=410, y=329))]),
    ]
    for change in tests:
        sheet = _sheet(book, **change)
        with pytest.raises(ValueError, match="一次"):
            w.preview(sheet)
    assert _saved(tmp_path) == book


def test_head_divergence_at_same_revision_is_stale(tmp_path: Path, book: DirectorBook) -> None:
    left = apply_revision(book, _sheet(book, lock=[12]))
    right = apply_revision(book, _sheet(book, lock=[13]))
    assert left.head != right.head and left.revision == right.revision
    w = _desk(tmp_path, left)
    review = w.preview(listener(left))
    write_contract_atomic(tmp_path / "letter.director.json", right, overwrite=True)
    with pytest.raises(ValueError, match="过期"):
        w.apply(review)
    assert _saved(tmp_path) == right


def test_source_is_revalidated_even_after_a_copy(tmp_path: Path, book: DirectorBook) -> None:
    w = _desk(tmp_path, book)
    unchecked = listener(book).model_copy(update={"expected_revision": True})
    with pytest.raises(ValueError):
        w.preview(unchecked)
    unchecked_book = book.base.model_copy(update={"blocking_digest": "0" * 64})
    with pytest.raises(ValueError):
        Workbench(tmp_path, "other").initialize(unchecked_book)
    assert _saved(tmp_path) == book and not (tmp_path / "other.director.json").exists()


def test_locked_restore_cannot_undo_protection(tmp_path: Path, book: DirectorBook) -> None:
    changed = apply_revision(book, listener(book))
    locked = apply_revision(changed, _sheet(changed, lock=[8]))
    w = _desk(tmp_path, locked)
    refused = w.preview(restore_sheet(locked, 1, "回切发言者"))
    assert not refused.applicable and "C8 已锁定" in review_markdown(refused)
    with pytest.raises(ValueError):
        w.apply(refused)
    assert _saved(tmp_path) == locked


def test_layout_restore_is_not_a_silent_expansion(tmp_path: Path, book: DirectorBook) -> None:
    sheet = _sheet(book, cameras=[dict(shot_id=6, start=dict(x=366, y=401))])
    moved = apply_revision(book, sheet, strict=True)
    w = _desk(tmp_path, moved)
    with pytest.raises(ValueError, match="布局"):
        w.preview(restore_sheet(moved, 1, "还原布局"))
    assert _saved(tmp_path) == moved


def test_workbench_is_bound_to_the_selected_directory(
    tmp_path: Path, book: DirectorBook, monkeypatch: pytest.MonkeyPatch
) -> None:
    invalid: Any = True
    with pytest.raises(ValueError, match="回调"):
        Workbench(tmp_path, "letter", confirm=invalid)
    w = _desk(tmp_path, book)
    preview = w.preview(listener(book))
    with monkeypatch.context() as patch:
        patch.setattr(os.path, "samestat", lambda *_: False)
        with pytest.raises(ValueError, match="已被替换"):
            w.apply(preview)
    assert _saved(tmp_path) == book


@pytest.mark.parametrize(
    "key",
    ["status", "revision", "timing", "duration", "extra", "parts", "speaker", "slot", "actor"],
)
def test_scoped_views_refuse_misaligned_imports(
    tmp_path: Path, book: DirectorBook, key: str
) -> None:
    w = _desk(tmp_path, book)
    data = w.shot(6).model_dump(mode="json", exclude_none=True)
    piece = data["pieces"][0]
    shot = data["shot"]
    ref = shot["images"][0]
    if key == "status":
        ref["status"] = "listed"
    elif key == "revision":
        ref.pop("revision")
    elif key == "timing":
        shot["moments"][0]["start_ms"] += 1
    elif key == "duration":
        shot["end_ms"] += 1
    elif key == "extra":
        ref["frames"].append(300)
    elif key == "parts":
        data["pieces"].append(piece.copy())
    elif key == "speaker":
        piece["speaker"] = "其他人"
    elif key == "slot":
        piece["images"].pop()
    else:
        piece["shot_id"] = 8
    with pytest.raises(ValidationError):
        ShotView.model_validate(data)


def test_unresolved_upstream_is_visible_but_never_adopted(tmp_path: Path, rain_script: str) -> None:
    w = _desk(tmp_path, start_direction(build_production_plan(rain_script)))
    q = w.preview(_sheet(_saved(tmp_path), lock=[1]))
    assert not q.applicable and q.record.impact.blocked_groups == tuple(range(1, 8))
    assert "生产阻断" in review_markdown(q)
    with pytest.raises(ValueError):
        w.apply(q)
    assert _saved(tmp_path).revision == 1
