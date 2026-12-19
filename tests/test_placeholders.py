from kotobridge.placeholders import protect_placeholders


def test_game_tokens_are_restored_exactly():
    original = r"Hello [player_name], {i}, \C[3] and %1!"
    masked = protect_placeholders(original)
    translated = "こんにちは " + masked.text
    restored = masked.restore(translated)
    assert "[player_name]" in restored
    assert "{i}" in restored
    assert r"\C[3]" in restored
    assert "%1" in restored


def test_rejects_translation_that_drops_protected_token():
    import pytest

    masked = protect_placeholders("Hello [player_name]")
    with pytest.raises(ValueError, match="protected game variable"):
        masked.restore("こんにちは")


def test_rejects_reordered_tags():
    import pytest

    masked = protect_placeholders("{b}Hello{/b} [name]")
    reordered = masked.text.replace("KOTOBRIDGEPLACEHOLDER0000END", "TEMP").replace(
        "KOTOBRIDGEPLACEHOLDER0001END", "KOTOBRIDGEPLACEHOLDER0000END"
    ).replace("TEMP", "KOTOBRIDGEPLACEHOLDER0001END")
    with pytest.raises(ValueError, match="reordered"):
        masked.restore(reordered)
