from __future__ import annotations

from typing import Protocol

from core.domain.actions import Notice


class Notification(Protocol):
    def notify(self, notice: Notice) -> None:
        ...
