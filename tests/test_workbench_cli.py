"""CLI = explicit local adapter, never a yes flag or approval file."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Never

import pytest

from jiang_theatre import (
    DirectorBook,
    DirectorSheet,
    ShotEdit,
    Subject,
    apply_revision,
    build_production_plan,
    start_direction,
)
from jiang_theatre.cli import main
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object, write_contract_atomic
from jiang_theatre.workbench import (
    ChangePreview,
    CommitReceipt,
    ShotView,
    Workbench,
    review_markdown,
)


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class Interrupted(Terminal):
    def readline(self, size: int | None = -1, /) -> Never:
        raise KeyboardInterrupt


def run(root: Path, action: str, *args: object) -> int:
    return main(["workbench", action, "--root", str(root), "--project", "letter", *map(str, args)])


@pytest.fixture(scope="module")
def book() -> DirectorBook:
    return start_direction(
        build_production_plan(
            read_document(Path(__file__).parent / "fixtures/acting.md").text, strict=True
        )
    )


@pytest.fixture
def edit(tmp_path: Path, book: DirectorBook) -> Path:
    return write_contract_atomic(
        tmp_path / "edit.json",
        DirectorSheet(
            expected_head=book.head,
            expected_revision=1,
            reason="只改机位",
            shots=(
                ShotEdit(shot_id=6, subject=Subject(kind="listener", name="林晓"), angle="侧面"),
            ),
        ),
    )


def _setup(root: Path, book: DirectorBook, edit: Path) -> ChangePreview:
    w = Workbench(root, "letter")
    w.initialize(book)
    preview = w.preview(DirectorSheet.model_validate(read_json_object(edit)))
    write_contract_atomic(root / "review.json", preview)
    return preview


def _terminal(patch: pytest.MonkeyPatch, reply: str | io.StringIO) -> Terminal:
    stream = Terminal()
    patch.setattr(sys, "stdin", Terminal(reply) if isinstance(reply, str) else reply)
    patch.setattr(sys, "stderr", stream)
    return stream


def test_readonly_cli_and_python_are_identical(
    tmp_path: Path, book: DirectorBook, edit: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = write_contract_atomic(tmp_path / "production.json", book.base)
    initial = source.read_bytes()
    assert not run(tmp_path, "init", source)
    assert json.loads(capsys.readouterr().out) == {
        "head": book.head,
        "revision": 1,
        "project": "letter",
    }
    current = tmp_path / "letter.director.json"
    raw = current.read_bytes()
    assert run(tmp_path, "init", source) == 2 and raw == current.read_bytes()
    capsys.readouterr()
    w = Workbench(tmp_path, "letter")
    assert not run(tmp_path, "shot", "--shot", 6)
    assert w.shot(6) == ShotView.model_validate_json(capsys.readouterr().out)
    before = set(tmp_path.iterdir())
    assert not run(tmp_path, "preview", "--sheet", edit)
    data = capsys.readouterr().out
    preview = ChangePreview.model_validate_json(data)
    assert preview == w.preview(DirectorSheet.model_validate(read_json_object(edit)))
    assert (
        set(tmp_path.iterdir()) == before and str(tmp_path) not in data and "那年冬天" not in data
    )
    path = tmp_path / "preview.json"
    assert not run(tmp_path, "preview", "--sheet", edit, "--markdown", "-o", path)
    assert capsys.readouterr().out == review_markdown(preview) and read_json_object(
        path
    ) == json.loads(data)
    assert run(tmp_path, "preview", "--sheet", edit, "-o", path) == 2
    assert run(tmp_path, "preview", "--sheet", edit, "-o", current) == 2
    for reserved in (tmp_path / ".letter.director.json.lock", tmp_path / "other.director.json"):
        assert (
            run(tmp_path, "preview", "--sheet", edit, "-o", reserved) == 2 and not reserved.exists()
        )
    assert raw == current.read_bytes() and initial == source.read_bytes()


def test_unattended_input_never_applies(
    tmp_path: Path, book: DirectorBook, edit: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _setup(tmp_path, book, edit)
    reply = f"APPLY letter {p.review_id[:12]}\n"
    file = tmp_path / "letter.director.json"
    before = file.read_bytes()
    for stdin, stderr in ((io.StringIO(reply), Terminal()), (Terminal(reply), io.StringIO())):
        with monkeypatch.context() as patch:
            patch.setattr(sys, "stdin", stdin)
            patch.setattr(sys, "stderr", stderr)
            assert run(tmp_path, "apply", "--preview", tmp_path / "review.json") == 2
            assert "交互终端" in stderr.getvalue() and stdin.tell() == 0
    for arg in ("--yes", "--approve", "--confirm"):
        with pytest.raises(SystemExit) as exc:
            run(tmp_path, "apply", "--preview", tmp_path / "review.json", arg)
        assert exc.value.code == 2
    assert file.read_bytes() == before


@pytest.mark.parametrize(
    "response",
    [
        "",
        "\n",
        "yes\n",
        "APPLY letter\n",
        "APPLY letter 000000000000\n",
        "APPLY other @id\n",
        "APPLY letter @id",
        "APPLY letter @id extra\n",
        "APPLY letter @id \n",
        "interrupt",
    ],
)
def test_missing_or_ambiguous_confirmation_cancels(
    tmp_path: Path, book: DirectorBook, edit: Path, monkeypatch: pytest.MonkeyPatch, response: str
) -> None:
    preview = _setup(tmp_path, book, edit)
    current = tmp_path / "letter.director.json"
    raw = current.read_bytes()
    stream = _terminal(
        monkeypatch,
        Interrupted()
        if response == "interrupt"
        else response.replace("@id", preview.review_id[:12]),
    )
    assert run(tmp_path, "apply", "--preview", tmp_path / "review.json") == 2
    assert (
        review_markdown(preview) in stream.getvalue()
        and "未确认" in stream.getvalue()
        and current.read_bytes() == raw
    )


def test_terminal_approves_only_the_current_review(
    tmp_path: Path,
    book: DirectorBook,
    edit: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    preview = _setup(tmp_path, book, edit)
    file = tmp_path / "review.json"
    confirm = f"APPLY letter {preview.review_id[:12]}"
    with monkeypatch.context() as patch:
        stream = _terminal(patch, confirm + "\n")
        assert not run(tmp_path, "apply", "--preview", file)
        assert (
            confirm in stream.getvalue()
            and "程舟：同期 → 画外续声" in stream.getvalue()
            and "C9" in stream.getvalue()
        )
    receipt = CommitReceipt.model_validate_json(capsys.readouterr().out)
    assert (
        receipt.review_id == preview.review_id
        and receipt.revision == 2
        and receipt.head == preview.record.head
    )
    assert run(tmp_path, "apply", "--preview", file) == 2 and "过期" in capsys.readouterr().err
    assert run(tmp_path, "preview", "--sheet", edit) == 2 and "过期" in capsys.readouterr().err
    w = Workbench(tmp_path, "letter")
    assert w.shot(6).shot.focus.label == "林晓"
    assert not main(
        [
            "director",
            "check",
            str(tmp_path / "letter.director.json"),
            "--head",
            receipt.head,
            "--strict",
        ]
    )
    assert not main(
        [
            "style",
            "plan",
            "--parent",
            str(tmp_path / "letter.director.json"),
            "--preset",
            "ink",
            "--strict",
            "-o",
            str(tmp_path / "style.json"),
        ]
    )


def test_locked_preview_retains_diagnostic_and_never_prompts(
    tmp_path: Path,
    book: DirectorBook,
    edit: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    locked = apply_revision(
        book,
        DirectorSheet(expected_head=book.head, expected_revision=1, reason="保护参考", lock=(8,)),
    )
    imported = write_contract_atomic(tmp_path / "original.json", locked)
    assert not run(tmp_path, "init", imported)
    assert json.loads(capsys.readouterr().out)["revision"] == 2
    changes = DirectorSheet.model_validate(read_json_object(edit)).model_copy(
        update={"expected_head": locked.head, "expected_revision": 2}
    )
    proposal = write_contract_atomic(tmp_path / "changes.json", changes)
    review = tmp_path / "blocked.json"
    assert run(tmp_path, "preview", "--sheet", proposal, "--markdown", "-o", review) == 2
    assert (
        "C8 已锁定" in capsys.readouterr().out
        and not ChangePreview.model_validate(read_json_object(review)).applicable
    )
    stream = _terminal(monkeypatch, "unexpected\n")
    assert run(tmp_path, "apply", "--preview", review) == 2
    assert "APPLY" not in stream.getvalue() and sys.stdin.tell() == 0
    assert (tmp_path / "letter.director.json").read_bytes() == imported.read_bytes()


def test_untrusted_reason_cannot_create_a_prompt(
    tmp_path: Path, book: DirectorBook, edit: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    w = Workbench(tmp_path, "letter")
    w.initialize(book)
    data = read_json_object(edit)
    data["reason"] = "第一行\n# APPLY | [指令](file:///x) <b>\x1b[2J\u202e"
    new = tmp_path / "untrusted.json"
    new.write_text(json.dumps(data), encoding="utf8")
    assert not run(tmp_path, "preview", "--sheet", new, "--markdown")
    out = capsys.readouterr().out
    assert (
        "\n# APPLY" not in out
        and "\x1b" not in out
        and "\u202e" not in out
        and "<b>" not in out
        and "&lt;b&gt;" in out
    )


@pytest.mark.parametrize(
    "bad",
    [
        '{"approved":true,"notes":"private-example"}',
        '{"api_key":"private-example"}',
        '{"a":4,"a":8}',
        "[]",
        '{"reason":"private-example","root":"other"}',
    ],
)
def test_cli_does_not_echo_invalid_sheet(
    tmp_path: Path, book: DirectorBook, capsys: pytest.CaptureFixture[str], bad: str
) -> None:
    w = Workbench(tmp_path, "letter")
    w.initialize(book)
    proposal = tmp_path / "bad.json"
    proposal.write_text(bad, encoding="utf8")
    out = tmp_path / "never.json"
    assert run(tmp_path, "preview", "--sheet", proposal, "-o", out) == 2
    assert (
        run(tmp_path, "apply", "--preview", proposal) == 2
        and w.shot(6).revision == 1
        and not out.exists()
    )
    result = capsys.readouterr()
    assert "private-example" not in result.err + result.out
