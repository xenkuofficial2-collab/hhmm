from __future__ import annotations

from pathlib import Path

from kotobridge.engines.kag import KagAdapter


class TyranoAdapter(KagAdapter):
    engine_id = "tyrano-loose-ks"
    display_name = "TyranoScript / TyranoBuilder (loose .ks scripts)"

    @classmethod
    def detect(cls, root: Path) -> bool:
        if (root / "resources" / "app.asar").is_file() or (root / "app.asar").is_file():
            return False
        if cls._has_xp3(root):
            return False
        marker = root / "tyrano" / "tyrano.js"
        scenario = root / "data" / "scenario"
        return marker.is_file() and scenario.is_dir() and any(scenario.rglob("*.ks"))
