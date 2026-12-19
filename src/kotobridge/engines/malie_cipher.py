from __future__ import annotations

from kotobridge.engines.malie_camellia import MalieCamelliaProfile, decrypt_block as decrypt_camellia, encrypt_block as encrypt_camellia
from kotobridge.engines.malie_cfi import MalieCfiProfile, decrypt_block as decrypt_cfi, encrypt_block as encrypt_cfi


MalieProfile = MalieCamelliaProfile | MalieCfiProfile


def decrypt_malie_block(block: bytes | bytearray, offset: int, profile: MalieProfile) -> bytes:
    if isinstance(profile, MalieCamelliaProfile):
        return decrypt_camellia(block, offset, profile)
    if isinstance(profile, MalieCfiProfile):
        return decrypt_cfi(block, offset, profile)
    raise TypeError(f"Unsupported Malie cipher profile type: {type(profile).__name__}")


def encrypt_malie_block(block: bytes | bytearray, offset: int, profile: MalieProfile) -> bytes:
    if isinstance(profile, MalieCamelliaProfile):
        return encrypt_camellia(block, offset, profile)
    if isinstance(profile, MalieCfiProfile):
        return encrypt_cfi(block, offset, profile)
    raise TypeError(f"Unsupported Malie cipher profile type: {type(profile).__name__}")


def validate_malie_profile(profile: MalieProfile) -> None:
    if isinstance(profile, MalieCamelliaProfile):
        if len(profile.key) != 52 or any(
            isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 0xFFFFFFFF
            for value in profile.key
        ):
            raise ValueError("The selected Malie Camellia profile has an invalid expanded key.")
        return
    if isinstance(profile, MalieCfiProfile):
        if len(profile.key) != 32:
            raise ValueError("The selected Malie CFI profile must contain a 32-byte key.")
        if len(profile.rotate_key) != 4 or any(
            isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 0xFFFFFFFF
            for value in profile.rotate_key
        ):
            raise ValueError("The selected Malie CFI profile must contain four unsigned 32-bit rotation-key values.")
        return
    raise ValueError(f"Unsupported Malie cipher profile type: {type(profile).__name__}")


def detect_profile(path, profiles) -> "MalieProfile | None":
    """Return the first profile whose decrypted first block is a Malie LIBP/LIBU signature.

    Reads exactly one 16-byte block.  A hit is only a candidate: callers must still open
    the archive, which validates the full directory and payload ranges.
    """
    try:
        with open(path, "rb") as stream:
            header = stream.read(16)
    except OSError:
        return None
    if len(header) != 16:
        return None
    for profile in profiles:
        try:
            clear = decrypt_malie_block(header, 0, profile)
        except Exception:
            continue
        if clear[:4] in (b"LIBP", b"LIBU"):
            return profile
    return None
