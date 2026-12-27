"""Propose links conservatively. Only reviewed edges enter the identity graph."""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from jiang_theatre.assets import Reference
from jiang_theatre.continuity.contracts import Decision, Fact, Reason, Suggestion
from jiang_theatre.continuity.hints import title_surname


@dataclass
class Entry:
    id: str
    name: str
    refs: list[Reference] = field(default_factory=list)
    span: tuple[int, int] | None = None
    changes: list[Fact] = field(default_factory=list)

    @property
    def first(self) -> int:
        return self.refs[0].source_line


class Links:
    """Stable representatives: the earliest observation wins, regardless of review order."""

    def __init__(self, ids: Iterable[str], decisions: tuple[Decision, ...]) -> None:
        parent = {node: node for node in ids}
        rank = {node: i for i, node in enumerate(parent)}

        def find(node: str) -> str:
            while parent[node] != node:
                parent[node] = parent[parent[node]]
                node = parent[node]
            return node

        for edge in decisions:
            if edge.left not in parent or edge.right not in parent:
                raise ValueError("确认表引用了不存在的观察 ID")
            if edge.decision == "same":
                left, right = find(edge.left), find(edge.right)
                if rank[left] > rank[right]:
                    left, right = right, left
                parent[right] = left
        self.owner = {node: find(node) for node in parent}
        self.separate = {
            self.key(edge.left, edge.right) for edge in decisions if edge.decision == "different"
        }
        if any(left == right for left, right in self.separate):
            raise ValueError("确认表存在冲突：同一身份又被标记为不同，包括间接关联")

    def key(self, left: str, right: str) -> tuple[str, str]:
        a, b = self.owner[left], self.owner[right]
        return min(a, b), max(a, b)


def suggestions(
    entries: list[Entry],
    aliases: list[tuple[str, str, int]],
    bilingual: list[tuple[str, str, int, int]],
    links: Links,
) -> tuple[Suggestion, ...]:
    found: dict[tuple[str, str], Suggestion] = {}
    by_name: dict[str, list[Entry]] = defaultdict(list)
    by_surname: dict[str, dict[str, None]] = defaultdict(dict)
    for entry in entries:
        if not entry.id.startswith("c"):
            continue
        by_name[entry.name].append(entry)
        if (
            2 <= len(entry.name) <= 4
            and not title_surname(entry.name)
            and all("\u3400" <= c <= "\u9fff" for c in entry.name)
        ):
            for prefix in (entry.name[:1], entry.name[:2]):
                by_surname[prefix][entry.name] = None

    def nearest_to(name: str, line: int) -> Entry:
        options = by_name[name]
        index = bisect_left(options, line, key=lambda item: item.first)
        candidates = options[max(0, index - 1) : index + 1]
        return min(candidates, key=lambda item: abs(item.first - line))

    def propose(left: Entry, right: Entry, reason: Reason, *evidence: int) -> None:
        key = links.key(left.id, right.id)
        if key[0] == key[1] or key in links.separate or key in found:
            return
        lines = tuple(sorted({left.first, right.first, *evidence}))
        found[key] = Suggestion(left=left.id, right=right.id, reason=reason, evidence=lines)

    # Explicit statements are stronger than co-occurrence or similarity. Still not facts.
    for a, b, line in aliases:
        if a in by_name and b in by_name:
            left, right = nearest_to(a, line), nearest_to(b, line)
            propose(left, right, "explicit_alias", line)
    votes: dict[tuple[str, str], list[int]] = defaultdict(list)
    for zh, en, a_line, b_line in bilingual:
        votes[zh, en].extend((a_line, b_line))
    for (a, b), evidence in votes.items():
        if len(evidence) >= 4 and a in by_name and b in by_name:
            propose(
                nearest_to(a, evidence[0]), nearest_to(b, evidence[1]), "bilingual", *evidence[:4]
            )

    last: dict[tuple[str, str], Entry] = {}
    for entry in entries:
        is_person = entry.id[0] == "c"
        if not is_person and entry.refs[0].basis == "dialogue":
            continue
        pair = entry.id[0], entry.name.casefold()
        if pair in last:
            propose(last[pair], entry, "same_name" if is_person else "same_prop")
        last[pair] = entry
        if is_person and (surname := title_surname(entry.name)):
            # Bound the shortlist, never compare every name with every other name.
            pool = by_surname.get(surname, {})
            if len(pool) <= 8:
                for name in pool:
                    nearest = nearest_to(name, entry.first)
                    propose(nearest, entry, "surname_title")
    return tuple(found.values())
