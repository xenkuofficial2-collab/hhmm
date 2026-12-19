from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from kotobridge.models import TranslationEntry


class EngineAdapter(ABC):
    engine_id: str = "unknown"
    display_name: str = "Unknown"

    @classmethod
    @abstractmethod
    def detect(cls, root: Path) -> bool:
        raise NotImplementedError

    @abstractmethod
    def extract(self, root: Path) -> list[TranslationEntry]:
        raise NotImplementedError

    @abstractmethod
    def export(self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str) -> None:
        raise NotImplementedError

    def export_patch_files(
        self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str
    ) -> list[str]:
        """Write only changed game files into output and return their relative paths.

        Adapters should override this to avoid copying and hashing large unchanged
        assets when building a distributable patch.
        """
        raise NotImplementedError(
            f"The {self.display_name} adapter does not yet implement patch-only export."
        )
