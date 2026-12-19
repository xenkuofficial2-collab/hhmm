from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any


@dataclass
class TranslationEntry:
    entry_id: str
    source: str
    target: str = ""
    file: str = ""
    locator: list[Any] | None = None
    context: str = ""
    status: str = "untranslated"

    @classmethod
    def build(
        cls,
        source: str,
        file: str,
        locator: list[Any] | None = None,
        context: str = "",
        target: str = "",
    ) -> "TranslationEntry":
        stable = f"{file}\0{locator!r}\0{source}".encode("utf-8", "surrogatepass")
        return cls(
            entry_id=sha256(stable).hexdigest()[:20],
            source=source,
            target=target,
            file=file,
            locator=locator or [],
            context=context,
            status="translated" if target.strip() else "untranslated",
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "TranslationEntry":
        return cls(**value)
