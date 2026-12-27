import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from jiang_theatre import EngineOptions, security
from jiang_theatre.storage import ProjectLibrary, ProjectStore


@pytest.fixture
def store(tmp_path: Path) -> ProjectStore:
    return ProjectStore(tmp_path / "剧场" / "library.json")


def test_create_switch_and_reopen(store: ProjectStore, tmp_path: Path) -> None:
    first = store.create("  夜班  ", script="\ufeff第一集\r\n林然：你好！\r")
    second = store.create("早班")
    assert first.title == "夜班"
    assert first.script == "第一集\n林然：你好！\n"
    assert first.options == EngineOptions()
    assert second.id != first.id and store.read().get() == second
    assert store.switch(first.id) == first
    assert ProjectStore(store.path).read().get() == first
    another = ProjectStore(tmp_path / "another.json")
    another.create("另一个库")
    assert [p.id for p in store.read().projects] == [first.id, second.id]
    assert len(another.read().projects) == 1


def test_edit_pin_search_and_noop(store: ProjectStore) -> None:
    z = store.create("Zulu", options=EngineOptions(aspect="16:9", seed="keep-me"))
    a = store.create("Alpha")
    assert store.read().search(sort="name") == [a, z]
    assert store.read().search(sort="created")[0].created_at >= z.created_at
    changed = store.update(
        z.id, title="Zulu 2", notes="Review 副线", options={"segment_seconds": 25}
    )
    pinned = store.update(z.id, pinned=True)
    assert pinned.updated_at == changed.updated_at
    assert pinned.options == EngineOptions(aspect="16:9", seed="keep-me", segment_seconds=25)
    library = store.read()
    assert library.get() == a
    assert library.search(sort="name") == [pinned, a]
    assert library.search("  REVIEW ") == [pinned]
    assert library.search("zUlu") == [pinned]
    assert library.search("没有匹配") == []
    with pytest.raises(ValueError, match="排序"):
        library.search(sort="unknown")  # type: ignore[arg-type]
    before = store.path.read_bytes()
    assert store.update(z.id, pinned=True, notes=changed.notes) == pinned
    assert store.path.read_bytes() == before
    assert not store.update(z.id, pinned=False, notes="").notes


def test_copy_is_independent_and_delete_falls_back_to_first(store: ProjectStore) -> None:
    original = store.create("回信", script="林然：收到。")
    store.update(notes="待审", pinned=True)
    copy = store.duplicate()
    assert copy.title == "回信 · 副本" and not copy.pinned
    assert copy.notes == "待审" and copy.script == original.script
    assert copy.id != original.id and store.read().active_id == original.id
    store.update(copy.id, script="新版本")
    assert store.read().get().script == original.script
    third = store.create("第三个项目")
    store.switch(original.id)
    assert store.delete(third.id) == original.id
    assert store.delete(original.id) == copy.id
    assert store.read().get().script == "新版本"
    with pytest.raises(ValueError, match="至少保留"):
        store.delete(copy.id)
    assert store.read().get().id == copy.id


def test_rejected_mutations_preserve_the_entire_snapshot(store: ProjectStore) -> None:
    store.create("原件")
    before = store.path.read_bytes()
    with pytest.raises(ValueError, match="找不到"):
        store.switch("not-here")
    with pytest.raises(ValidationError):
        store.update(title="\t ")
    with pytest.raises(ValidationError):
        store.update(options={"segment_seconds": 3})
    with pytest.raises(ValidationError):
        store.update(options={"segment_seconds": "20"})
    with pytest.raises(ValidationError):
        store.update(script="错误\x00正文")
    with pytest.raises(ValidationError):
        store.update(script="字" * (security.MAX_SCRIPT_BYTES // 3 + 1))
    with pytest.raises(ValueError, match="自身"):
        store.import_backup(store.path)
    assert store.path.read_bytes() == before
    assert list(store.path.parent.iterdir()) == [store.path]


def test_failed_replace_releases_lock_and_keeps_last_good_file(
    store: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.create("初稿")
    before = store.path.read_bytes()

    def fail_replace(*_args: object) -> None:
        raise OSError("模拟写入中断")

    with monkeypatch.context() as patch:
        patch.setattr(security.os, "replace", fail_replace)
        with pytest.raises(OSError, match="中断"):
            store.update(title="不可见")
    assert store.path.read_bytes() == before
    assert list(store.path.parent.iterdir()) == [store.path]
    assert store.update(title="恢复写入").title == "恢复写入"


def test_export_cannot_clobber_a_file_created_during_write(
    store: ProjectStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.create("初稿")
    target = tmp_path / "backup.json"
    sync = security.os.fsync

    def publish_during_flush(fd: int) -> None:
        sync(fd)
        target.write_bytes(b"existing backup")

    monkeypatch.setattr(security.os, "fsync", publish_during_flush)
    with pytest.raises(FileExistsError):
        store.export(target)
    assert target.read_bytes() == b"existing backup"


def test_busy_library_does_not_overwrite_or_unlock_another_writer(store: ProjectStore) -> None:
    original = store.create("首版")
    lock = store.path.with_name(".library.json.lock")
    lock.touch()
    with pytest.raises(ValueError, match="正在写入"):
        ProjectStore(store.path).update(title="并行改写")
    assert lock.exists()
    assert store.read().get() == original


def test_size_limit_applies_before_replacing_a_readable_library(
    store: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = store.create("保留我")
    monkeypatch.setattr(security, "MAX_JSON_BYTES", store.path.stat().st_size + 1)
    with pytest.raises(security.InputSecurityError, match="输出超过"):
        store.create("新增")
    assert store.read().get() == first


def test_invalid_existing_file_is_never_reset(store: ProjectStore) -> None:
    store.path.parent.mkdir()
    store.path.write_bytes(b'{"kind": "broken"')
    with pytest.raises(security.InputSecurityError):
        store.create("新项目")
    assert store.path.read_bytes() == b'{"kind": "broken"'


def test_native_backup_restore_and_append(store: ProjectStore, tmp_path: Path) -> None:
    first = store.create("甲", script="甲：了解。")
    second = store.create("乙")
    store.update(pinned=True)
    snapshot = store.read()
    all_path = store.export(tmp_path / "all.json")
    with pytest.raises(FileExistsError):
        store.export(all_path, project_id=first.id)
    restored = ProjectStore(tmp_path / "restored.json")
    report = restored.import_backup(all_path)
    assert not report.from_browser and report.count == 2
    assert restored.read() == snapshot
    report = restored.import_backup(all_path)
    merged = restored.read()
    assert len({p.id for p in merged.projects}) == 4
    assert merged.get().title == second.title and merged.get().pinned
    assert merged.active_id == report.active_id != second.id
    assert merged.projects[2:] == snapshot.projects
    single = store.export(tmp_path / "one.json", project_id=first.id)
    assert ProjectStore(single).read() == ProjectLibrary.of((first,), first.id)


def test_browser_single_project_fixture(store: ProjectStore, fixtures_dir: Path) -> None:
    report = store.import_backup(fixtures_dir / "legacy_project_v2.json")
    project = store.read().get()
    assert report.from_browser and report.count == 1
    assert project.id == report.active_id != "old-library-id"
    assert project.title == "站台" and project.pinned and project.notes == "复核车站场景"
    assert project.script == "第1集\n外 站台 夜\n小林：末班车还没走。"
    assert project.options == EngineOptions(
        aspect="16:9",
        pace_mode="horizontal",
        episode_target_seconds=240,
        segment_seconds=20,
        style="hk_retro",
    )
    assert "old-cache" not in store.path.read_text(encoding="utf-8")


@pytest.mark.parametrize(("active", "expected"), [("b", "下一集"), ("gone", "未命名项目")])
def test_browser_whole_library_migration_and_exclusions(
    store: ProjectStore, tmp_path: Path, active: str, expected: str
) -> None:
    original = store.create("已存在")
    legacy = {
        "__type": "aidrama-studio",
        "version": 1,
        "activeId": active,
        "cfg": {"text": {"key": "do-not-copy"}},
        "projects": [
            {"id": "a", "script": "", "opts": {"paceMode": "fast"}},
            {
                "id": "b",
                "script": "hello",
                "title": "下一集",
                "opts": {"paceMode": "normal"},
                "images": [{"url": "not-for-export"}],
                "videoTasks": [{"status": "running"}],
            },
        ],
    }
    path = tmp_path / "browser.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")
    assert store.import_backup(path).count == 2
    library = store.read()
    assert library.get().title == expected and library.get(original.id) == original
    assert [p.options.pace_mode for p in library.projects] == ["vertical", "standard", "auto"]
    saved = store.path.read_text(encoding="utf-8")
    assert all(key not in saved for key in ("cfg", "do-not-copy", "not-for-export", "videoTasks"))


@pytest.mark.parametrize(
    "bad_json",
    [
        "[]",
        '{"kind":"invalid","kind":"other"}',
        '{"api_key":"example"}',
        '{"kind":"ai-drama-project","v":3,"project":{"script":""}}',
        '{"kind":"ai-drama-project","v":2,"project":{"script":"text","opts":[]}}',
        '{"__type":"aidrama-studio","version":1,"projects":[]}',
        '{"__type":"aidrama-studio","version":1,"projects":[null]}',
        '{"__type":"aidrama-studio","version":true,"projects":[{"script":""}]}',
        '{"__type":"aidrama-studio","version":1,"projects":[{"script":"OK"},{}]}',
        '{"__type":"aidrama-studio","version":1,"projects":[{"script":"","id":"x"},{"script":"","id":"x"}]}',
        '{"kind":"ai-drama-project","v":2,"project":{"script":"","opts":{"epTarget":NaN}}}',
    ],
)
def test_invalid_backup_is_all_or_nothing(
    store: ProjectStore, tmp_path: Path, bad_json: str
) -> None:
    store.create("保留")
    before = store.path.read_bytes()
    path = tmp_path / "broken.json"
    path.write_text(bad_json, encoding="utf-8")
    with pytest.raises(ValueError):
        store.import_backup(path)
    assert store.path.read_bytes() == before


def test_native_contract_rejects_stale_pointers_duplicates_and_unknown_fields(
    store: ProjectStore,
) -> None:
    first = store.create("原项目")
    payload = store.read().model_dump(mode="json")
    for patch in (
        {"active_id": "missing"},
        {"schema_version": "2.0"},
        {"unexpected": True},
        {"projects": []},
        {"projects": [first, first]},
        {"projects": [{**payload["projects"][0], "pinned": "false"}]},
        {"projects": [{**payload["projects"][0], "created_at": 0}]},
        {"projects": [{**payload["projects"][0], "updated_at": "2020-01-01T00:00:00Z"}]},
    ):
        with pytest.raises(ValidationError):
            ProjectLibrary.model_validate({**payload, **patch})
