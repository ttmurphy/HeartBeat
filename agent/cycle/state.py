"""Per-task state for the independent cycle-stamina workflow."""

from __future__ import annotations

import json
from dataclasses import dataclass
from threading import Lock
from typing import Any


MAX_SERVER_COUNT = 50
_SEPARATORS = "|;；"


@dataclass
class CycleState:
    """Mutable execution state that exists only for one Maa task context."""

    servers: tuple[str, ...]
    current_index: int = 0
    retry_count: int = 0
    phase: str = "parse"
    reward_low_seen: bool = False

    @property
    def current_server(self) -> str | None:
        if 0 <= self.current_index < len(self.servers):
            return self.servers[self.current_index]
        return None

    @property
    def complete(self) -> bool:
        return self.current_index >= len(self.servers)


_active_state: CycleState | None = None
_state_lock = Lock()


def parse_server_list(raw_value: Any) -> tuple[tuple[str, ...], list[str]]:
    """Normalize user input while preserving the first occurrence order."""

    # Maa CustomAction passes a string parameter as its JSON representation.
    # Decode only valid JSON strings so direct unit calls remain supported.
    if isinstance(raw_value, str):
        try:
            decoded = json.loads(raw_value)
        except json.JSONDecodeError:
            decoded = raw_value
        if isinstance(decoded, str):
            raw_value = decoded

    if not isinstance(raw_value, str):
        raise ValueError("server list must be a string")

    normalized = raw_value.replace("；", "|").replace(";", "|")
    values = [part.strip() for part in normalized.split("|")]
    servers: list[str] = []
    duplicates: list[str] = []
    seen: set[str] = set()

    for value in values:
        if not value:
            continue
        if any(ord(char) < 32 or char == "|" for char in value):
            raise ValueError("server name contains an invalid control character")
        key = value.casefold()
        if key in seen:
            duplicates.append(value)
            continue
        seen.add(key)
        servers.append(value)

    if not servers:
        raise ValueError("server list is empty")
    if len(servers) > MAX_SERVER_COUNT:
        raise ValueError(f"server list exceeds the limit of {MAX_SERVER_COUNT}")
    return tuple(servers), duplicates


def initialize(context: object, raw_value: Any) -> tuple[CycleState, list[str]]:
    """Start a fresh Agent-process run at index zero."""

    del context
    servers, duplicates = parse_server_list(raw_value)
    state = CycleState(servers=servers)
    global _active_state
    with _state_lock:
        _active_state = state
    return state, duplicates


def get(context: object) -> CycleState:
    """Return the state shared by Maa's callback-specific Context wrappers."""

    del context
    with _state_lock:
        current = _active_state
    if current is None:
        raise RuntimeError("cycle state is not initialized")
    return current


def clear(context: object) -> None:
    """Release the Agent-process state after normal completion or a stop."""

    del context
    global _active_state
    with _state_lock:
        _active_state = None
