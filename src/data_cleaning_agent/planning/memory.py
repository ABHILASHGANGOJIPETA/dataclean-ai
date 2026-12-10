"""Ephemeral memory for planning history. Approval authority lives outside memory."""
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class MemoryEntry:
    kind: str
    key: str
    status: str


class AgentMemory(Protocol):
    def record(self, entry: MemoryEntry) -> None: ...
    def history(self) -> tuple[MemoryEntry, ...]: ...


@dataclass
class InMemoryAgentMemory:
    entries: list[MemoryEntry] = field(default_factory=list)

    def record(self, entry: MemoryEntry) -> None:
        self.entries.append(entry)

    def history(self) -> tuple[MemoryEntry, ...]:
        return tuple(self.entries)
