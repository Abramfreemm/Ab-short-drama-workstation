"""Portable project inputs. Generated results have their own, separate contract."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, Self
from uuid import uuid4

from pydantic import AwareDatetime, Field, StrictBool, field_validator, model_validator

from jiang_theatre.models import ContractModel, EngineOptions
from jiang_theatre.provenance import SourceMap, digest
from jiang_theatre.text import validate_script_text

ProjectOrder = Literal["updated", "created", "name"]
MAX_TITLE_LENGTH = 200


class Project(ContractModel):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    created_at: AwareDatetime
    updated_at: AwareDatetime
    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    script: str = Field(repr=False)
    source_map: SourceMap | None = Field(default=None, repr=False)
    notes: str = Field(default="", max_length=20_000, repr=False)
    pinned: StrictBool = False
    options: EngineOptions

    @field_validator("created_at", "updated_at", mode="before")
    @classmethod
    def check_timestamp(cls, value: object) -> datetime:
        if isinstance(value, datetime):
            return value
        if not isinstance(value, str):
            raise ValueError("项目时间必须是带时区的 ISO 8601 字符串")
        return datetime.fromisoformat(value)

    @field_validator("title")
    @classmethod
    def check_title(cls, value: str) -> str:
        title = value.strip()
        if not title or not title.replace("\u3000", " ").isprintable():
            raise ValueError("项目名称必须是非空的单行可打印文本")
        return title

    @field_validator("script", "notes")
    @classmethod
    def check_text(cls, value: str) -> str:
        return validate_script_text(value)

    @field_validator("options", mode="before")
    @classmethod
    def check_options(cls, value: object) -> EngineOptions:
        return EngineOptions.model_validate(value, strict=True)

    @model_validator(mode="after")
    def check_dates(self) -> Self:
        if self.source_map:
            self.source_map.verify(digest(self.script), self.script.count("\n") + 1)
        if self.updated_at < self.created_at:
            raise ValueError("项目更新时间不能早于创建时间")
        return self

    @classmethod
    def new(
        cls,
        title: str,
        *,
        script: str = "",
        source_map: SourceMap | None = None,
        notes: str = "",
        pinned: bool = False,
        options: EngineOptions | None = None,
    ) -> Self:
        now = datetime.now(UTC)
        return cls(
            id=uuid4().hex,
            created_at=now,
            updated_at=now,
            title=title,
            script=script,
            source_map=source_map,
            notes=notes,
            pinned=pinned,
            options=options or EngineOptions(),
        )

    def clone(self, *, duplicate: bool = False) -> Project:
        suffix = " · 副本" if duplicate else ""
        return Project.new(
            self.title[: MAX_TITLE_LENGTH - len(suffix)] + suffix,
            script=self.script,
            source_map=self.source_map,
            notes=self.notes,
            pinned=False if duplicate else self.pinned,
            options=self.options,
        )


class ProjectLibrary(ContractModel):
    """A nonempty local library, also used for single- and multi-project backups."""

    kind: Literal["jiang-theatre-projects"]
    schema_version: Literal["1.0", "1.1"]
    active_id: str
    projects: tuple[Project, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_references(self) -> Self:
        if (self.schema_version == "1.1") != any(p.source_map is not None for p in self.projects):
            raise ValueError("项目库版本与来源映射不符")
        ids = {project.id for project in self.projects}
        if len(ids) != len(self.projects):
            raise ValueError("项目 ID 重复")
        if self.active_id not in ids:
            raise ValueError("当前项目不存在")
        return self

    @classmethod
    def of(cls, projects: tuple[Project, ...], active_id: str) -> Self:
        return cls(
            kind="jiang-theatre-projects",
            schema_version="1.1" if any(p.source_map is not None for p in projects) else "1.0",
            projects=projects,
            active_id=active_id,
        )

    def get(self, project_id: str | None = None) -> Project:
        target = self.active_id if project_id is None else project_id
        for project in self.projects:
            if project.id == target:
                return project
        raise ValueError("找不到指定的项目 ID")

    def search(self, query: str = "", *, sort: ProjectOrder = "updated") -> list[Project]:
        term = query.strip().casefold()
        matches = [
            project
            for project in self.projects
            if term in project.title.casefold() or term in project.notes.casefold()
        ]
        if sort == "name":
            matches.sort(key=lambda p: p.title.casefold())
        elif sort == "created":
            matches.sort(key=lambda p: p.created_at, reverse=True)
        elif sort == "updated":
            matches.sort(key=lambda p: p.updated_at, reverse=True)
        else:
            raise ValueError("不支持的项目排序方式")
        # Stable sort keeps the selected ordering within each group.
        matches.sort(key=lambda p: not p.pinned)
        return matches
