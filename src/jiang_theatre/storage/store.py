"""Local project library. Read fresh state for every command and publish one snapshot."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from jiang_theatre.models import EngineOptions
from jiang_theatre.provenance import ScriptDocument
from jiang_theatre.security import read_json_object, write_contract_atomic
from jiang_theatre.storage.legacy import migrate_browser_backup
from jiang_theatre.storage.models import Project, ProjectLibrary


@dataclass(frozen=True)
class ImportReport:
    count: int
    active_id: str
    from_browser: bool


class ProjectStore:
    """One explicit path per library. No ambient user, profile or network state."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def read(self) -> ProjectLibrary:
        return ProjectLibrary.model_validate(read_json_object(self.path))

    @contextmanager
    def _writing(self) -> Iterator[None]:
        # Atomic replace protects readers; exclusive creation also serializes writers.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = self.path.with_name(f".{self.path.name}.lock")
        try:
            handle = lock.open("x")
        except FileExistsError as exc:
            raise ValueError("项目库正在写入或有残留锁，请检查后重试") from exc
        try:
            yield
        finally:
            handle.close()
            lock.unlink()

    def _save(
        self, projects: tuple[Project, ...], active_id: str, *, overwrite: bool = True
    ) -> None:
        library = ProjectLibrary.of(projects, active_id)
        write_contract_atomic(self.path, library, overwrite=overwrite)

    def create(
        self, title: str, *, script: str | ScriptDocument = "", options: EngineOptions | None = None
    ) -> Project:
        project = Project.new(
            title,
            script=script.text if isinstance(script, ScriptDocument) else script,
            source_map=script.mapping if isinstance(script, ScriptDocument) else None,
            options=options,
        )
        with self._writing():
            existing = self.read().projects if self.path.exists() else ()
            self._save((*existing, project), project.id, overwrite=bool(existing))
        return project

    def switch(self, project_id: str) -> Project:
        with self._writing():
            library = self.read()
            project = library.get(project_id)
            if project.id != library.active_id:
                self._save(library.projects, project.id)
        return project

    def update(
        self,
        project_id: str | None = None,
        *,
        title: str | None = None,
        script: str | ScriptDocument | None = None,
        notes: str | None = None,
        pinned: bool | None = None,
        options: EngineOptions | Mapping[str, object] | None = None,
    ) -> Project:
        with self._writing():
            library = self.read()
            current = library.get(project_id)
            if isinstance(options, Mapping):
                options = EngineOptions.model_validate(
                    {**current.options.model_dump(), **options}, strict=True
                )
            data = current.model_dump()
            if script is not None:
                data["source_map"] = script.mapping if isinstance(script, ScriptDocument) else None
                data["script"] = script.text if isinstance(script, ScriptDocument) else script
            changes = dict(title=title, notes=notes, pinned=pinned, options=options)
            data.update({key: value for key, value in changes.items() if value is not None})
            # Validate before publishing. Unlike model_copy(update=...), this checks every field.
            updated = Project.model_validate(data)
            if updated == current:
                return current
            if updated != current.model_copy(update={"pinned": updated.pinned}):
                # Pinning changes list order, not the last content edit time.
                updated = updated.model_copy(
                    update={"updated_at": max(datetime.now(UTC), current.updated_at)}
                )
            projects = tuple(updated if p.id == current.id else p for p in library.projects)
            self._save(projects, library.active_id)
        return updated

    def duplicate(self, project_id: str | None = None) -> Project:
        with self._writing():
            library = self.read()
            copy = library.get(project_id).clone(duplicate=True)
            self._save((copy, *library.projects), library.active_id)
        return copy

    def delete(self, project_id: str) -> str:
        with self._writing():
            library = self.read()
            library.get(project_id)
            if len(library.projects) == 1:
                raise ValueError("至少保留一个项目")
            remaining = tuple(p for p in library.projects if p.id != project_id)
            active = remaining[0].id if library.active_id == project_id else library.active_id
            self._save(remaining, active)
        return active

    def export(self, destination: str | Path, *, project_id: str | None = None) -> Path:
        library = self.read()
        if project_id is not None:
            library = ProjectLibrary.of((library.get(project_id),), project_id)
        return write_contract_atomic(destination, library)

    def import_backup(self, source: str | Path) -> ImportReport:
        """Restore into a new library, or append independent copies to an existing one."""
        if Path(source).resolve() == self.path.resolve():
            raise ValueError("不能将项目库导入自身")
        payload = read_json_object(source)
        browser = payload.get("kind") != "jiang-theatre-projects"
        incoming = (
            migrate_browser_backup(payload) if browser else ProjectLibrary.model_validate(payload)
        )
        with self._writing():
            existing = self.read().projects if self.path.exists() else ()
            active = incoming.active_id
            additions = incoming.projects
            if existing and not browser:
                copies = {p.id: p.clone() for p in incoming.projects}
                active = copies[incoming.active_id].id
                additions = tuple(copies.values())
            self._save((*additions, *existing), active, overwrite=bool(existing))
        return ImportReport(count=len(additions), active_id=active, from_browser=browser)
