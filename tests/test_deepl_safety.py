import pytest

from kotobridge.providers import DeepLTranslator


class FakeResponse:
    def __init__(self, body=None, status_code=200):
        self.body = body or {}
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400 and self.status_code != 456:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.body


def test_deepl_blocks_paid_or_unverified_key_before_translation(monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(("get", url))
        return FakeResponse({"character_count": 100, "character_limit": 10_000_000})

    def unexpected_post(*_args, **_kwargs):
        raise AssertionError("Translation must be blocked for an account above the free cap")

    monkeypatch.setattr("kotobridge.providers.requests.get", fake_get)
    monkeypatch.setattr("kotobridge.providers.requests.post", unexpected_post)
    with pytest.raises(ValueError, match="paid plan"):
        DeepLTranslator("paid-or-unverified-key").translate(["hello"], "EN", "JA")
    assert calls == [("get", "https://api.deepl.com/v2/usage")]


def test_deepl_requires_a_key():
    with pytest.raises(ValueError, match="Add a DeepL API key"):
        DeepLTranslator("").translate(["hello"], "EN", "JA")


def test_deepl_legacy_free_key_uses_free_host(monkeypatch):
    captured = {}

    def fake_post(url, **kwargs):
        captured.update(url=url, kwargs=kwargs)
        return FakeResponse({"translations": [{"text": "こんにちは"}]})

    monkeypatch.setattr("kotobridge.providers.requests.post", fake_post)
    output = DeepLTranslator("legacy-key:fx").translate(["hello"], "EN", "JA")

    assert output == ["こんにちは"]
    assert captured["url"] == "https://api-free.deepl.com/v2/translate"


def test_deepl_developer_key_checks_free_limit_and_tracks_usage(monkeypatch):
    calls = {"usage": 0, "translations": []}

    def fake_get(url, **kwargs):
        calls["usage"] += 1
        return FakeResponse({"character_count": 123, "character_limit": 1_000_000})

    def fake_post(url, **kwargs):
        calls["translations"].append((url, kwargs["data"]["text"]))
        return FakeResponse({"translations": [{"text": "Hello"}]})

    monkeypatch.setattr("kotobridge.providers.requests.get", fake_get)
    monkeypatch.setattr("kotobridge.providers.requests.post", fake_post)
    translator = DeepLTranslator("developer-key-without-suffix")

    assert translator.translate(["こんにちは"], "JA", "EN-US") == ["Hello"]
    assert calls["usage"] == 1
    assert calls["translations"] == [("https://api.deepl.com/v2/translate", ["こんにちは"])]
    assert translator._developer_chars_used == 128


def test_deepl_developer_key_blocks_batch_that_would_exceed_free_limit(monkeypatch):
    def fake_get(url, **kwargs):
        return FakeResponse({"character_count": 999_995, "character_limit": 1_000_000})

    def unexpected_post(*_args, **_kwargs):
        raise AssertionError("A batch over the Developer free cap must not be sent")

    monkeypatch.setattr("kotobridge.providers.requests.get", fake_get)
    monkeypatch.setattr("kotobridge.providers.requests.post", unexpected_post)
    with pytest.raises(RuntimeError, match="stopped before sending"):
        DeepLTranslator("developer-key-without-suffix").translate(["123456"], "EN", "JA")


def test_deepl_developer_key_fails_closed_if_usage_endpoint_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        "kotobridge.providers.requests.get",
        lambda *_args, **_kwargs: FakeResponse({"character_count": 12}),
    )
    with pytest.raises(RuntimeError, match="verifiable character usage limit"):
        DeepLTranslator("developer-key-without-suffix").translate(["hello"], "EN", "JA")


def test_deepl_developer_usage_response_with_legacy_125m_example_still_uses_strict_1m_cap(monkeypatch):
    captured = {}

    def fake_get(url, **kwargs):
        return FakeResponse({"character_count": 999_999, "character_limit": 1_250_000})

    def unexpected_post(*_args, **_kwargs):
        captured["sent"] = True
        raise AssertionError("KotoBridge must stop at its stricter one-million free cap")

    monkeypatch.setattr("kotobridge.providers.requests.get", fake_get)
    monkeypatch.setattr("kotobridge.providers.requests.post", unexpected_post)
    with pytest.raises(RuntimeError, match="1,000,000 total"):
        DeepLTranslator("developer-key-without-suffix").translate(["AB"], "EN", "JA")
    assert "sent" not in captured
