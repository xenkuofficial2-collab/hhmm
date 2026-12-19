from pathlib import Path

from kotobridge.engines.kag import KagAdapter
from kotobridge.engines.malie import MalieAdapter
from kotobridge.engines.native_engine import (
    AmbiguousEngineError,
    find_native_engine_candidates,
    get_native_engine,
)
from kotobridge.engines.renpy import RenPyAdapter
from kotobridge.engines.rpgmaker import RpgMakerAdapter
from kotobridge.engines.tyrano import TyranoAdapter


_LEGACY_ADAPTERS = (
    MalieAdapter,
    RpgMakerAdapter,
    RenPyAdapter,
    TyranoAdapter,
    KagAdapter,
)


def detect_engine(root: Path, engine_id: str | None = None):
    root = root.expanduser().resolve()

    if engine_id:
        try:
            return get_native_engine(root, engine_id)
        except ValueError:
            pass
        for adapter_type in _LEGACY_ADAPTERS:
            adapter = adapter_type()
            if adapter.engine_id == engine_id and adapter_type.detect(root):
                return adapter
        return None

    # Malie is identified from executable metadata rather than extension hints.
    if MalieAdapter.detect(root):
        return MalieAdapter()

    # Prefer engines with distinctive project layouts over loose script suffixes.
    for adapter_type in (RpgMakerAdapter, RenPyAdapter, TyranoAdapter):
        if adapter_type.detect(root):
            return adapter_type()

    # XP3 archives can contain KAG scripts without any loose .ks files.
    # Route those games to the archive-aware adapter before generic extension
    # detection claims only a subset of the game resources.
    if KagAdapter.has_packed_scripts(root):
        return KagAdapter()

    candidates = find_native_engine_candidates(root)
    if len(candidates) > 1 or any(item.ambiguous for item in candidates):
        raise AmbiguousEngineError(candidates)
    if len(candidates) == 1:
        return get_native_engine(root, candidates[0].engine_id)

    if KagAdapter.detect(root):
        return KagAdapter()
    return None
