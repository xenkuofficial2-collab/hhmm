import pytest

from kotobridge.providers import DeepLTranslator, QuotaExceededError


class FakeResponse:
    def __init__(self, body=None, status_code=200, headers=None):
        self.body = body or {}
        self.status_code = status_code
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.body


class FakeSession:
    """Stands in for requests.Session so no test touches the network."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.handler(method, url, kwargs)


def make(key, handler, **kwargs):
    translator = DeepLTranslator(key, **kwargs)
    translator._session = FakeSession(handler)
    return translator


def test_deepl_blocks_paid_or_unverified_key_before_translation():
    def handler(method, url, kwargs):
        assert method == "GET", "Translation must be blocked for an account above the free cap"
        return FakeResponse({"character_count": 100, "character_limit": 10_000_000})

    translator = make("paid-or-unverified-key", handler)
    with pytest.raises(ValueError, match="paid plan"):
        translator.translate(["hello"], "EN", "JA")
    assert [(m, u) for m, u, _ in translator._session.calls] == [("GET", "https://api.deepl.com/v2/usage")]


def test_deepl_requires_a_key():
    with pytest.raises(ValueError, match="Add a DeepL API key"):
        DeepLTranslator("").translate(["hello"], "EN", "JA")


def test_deepl_legacy_free_key_uses_free_host():
    translator = make("legacy-key:fx", lambda *_: FakeResponse({"translations": [{"text": "こんにちは"}]}))
    assert translator.translate(["hello"], "EN", "JA") == ["こんにちは"]
    assert translator._session.calls[0][1] == "https://api-free.deepl.com/v2/translate"


def test_deepl_developer_key_checks_usage_once_and_tracks_it_locally():
    def handler(method, url, kwargs):
        if method == "GET":
            return FakeResponse({"character_count": 123, "character_limit": 1_000_000})
        return FakeResponse({"translations": [{"text": "Hello"}]})

    translator = make("developer-key-without-suffix", handler)
    assert translator.translate(["こんにちは"], "JA", "EN-US") == ["Hello"]
    assert translator.translate(["こんにちは"], "JA", "EN-US") == ["Hello"]
    gets = [call for call in translator._session.calls if call[0] == "GET"]
    assert len(gets) == 1  # not one extra request per batch any more
    assert translator._developer_chars_used == 133


def test_deepl_developer_key_blocks_batch_that_would_exceed_free_limit():
    def handler(method, url, kwargs):
        assert method == "GET", "A batch over the Developer free cap must not be sent"
        return FakeResponse({"character_count": 999_995, "character_limit": 1_000_000})

    with pytest.raises(QuotaExceededError, match="stopped before sending"):
        make("developer-key-without-suffix", handler).translate(["123456"], "EN", "JA")


def test_deepl_developer_key_fails_closed_if_usage_endpoint_is_unavailable():
    translator = make("developer-key-without-suffix", lambda *_: FakeResponse({"character_count": 12}))
    with pytest.raises(RuntimeError, match="verifiable character usage limit"):
        translator.translate(["hello"], "EN", "JA")


def test_deepl_developer_usage_with_legacy_125m_example_still_uses_strict_1m_cap():
    def handler(method, url, kwargs):
        assert method == "GET", "KotoBridge must stop at its stricter one-million free cap"
        return FakeResponse({"character_count": 999_999, "character_limit": 1_250_000})

    with pytest.raises(QuotaExceededError, match="1,000,000 total"):
        make("developer-key-without-suffix", handler).translate(["AB"], "EN", "JA")


def test_456_becomes_a_quota_error_not_a_generic_failure():
    translator = make("k:fx", lambda *_: FakeResponse(status_code=456))
    with pytest.raises(QuotaExceededError, match="allowance was reached"):
        translator.translate(["hello"], "JA", "EN-US")


def test_usage_reports_free_key_allowance_without_translating():
    translator = make("k:fx", lambda *_: FakeResponse({"character_count": 500_000, "character_limit": 500_000}))
    assert translator.usage() == (500_000, 500_000)
    assert translator.remaining_characters() == 0
    assert [call[0] for call in translator._session.calls] == ["GET", "GET"]


def test_transient_errors_are_retried(monkeypatch):
    responses = iter([FakeResponse(status_code=429, headers={"Retry-After": "0"}),
                      FakeResponse(status_code=503, headers={"Retry-After": "0"}),
                      FakeResponse({"translations": [{"text": "Hi"}]})])
    translator = make("k:fx", lambda *_: next(responses))
    monkeypatch.setattr(translator, "_sleep", lambda seconds: None)
    assert translator.translate(["やあ"], "JA", "EN-US") == ["Hi"]
    assert len(translator._session.calls) == 3


def test_deepl_sends_text_untouched_and_asks_for_xml_tag_handling():
    seen = {}

    def handler(method, url, kwargs):
        seen.update(kwargs["data"])
        return FakeResponse({"translations": [{"text": "x"}]})

    translator = make("k:fx", handler)
    translator.translate(['Hi <x i="0"/>'], "JA", "EN-US")
    assert seen["text"] == ['Hi <x i="0"/>']
    assert seen["tag_handling"] == "xml" and seen["non_splitting_tags"] == "x"
    assert translator.uses_xml_tags is True


def test_deepl_uses_large_batches():
    assert DeepLTranslator("k:fx").max_batch_size == 50


def test_billed_characters_reported_by_deepl_are_tracked():
    translator = make("k:fx", lambda *_: FakeResponse(
        {"translations": [{"text": "a", "billed_characters": 5}, {"text": "b", "billed_characters": 7}]}))
    translator.translate(["あ", "い"], "JA", "EN-US")
    translator.translate(["あ", "い"], "JA", "EN-US")
    assert translator.billed_characters == 24
