from __future__ import annotations

import html
import time
from dataclasses import dataclass, field
from typing import Protocol

import requests


class QuotaExceededError(RuntimeError):
    """The provider refused the request because the character allowance is used up."""


class TranslationCancelled(RuntimeError):
    """Raised inside a worker when the person pressed Stop."""


RETRY_STATUS = {429, 500, 502, 503, 504}


class Translator(Protocol):
    def translate(self, texts: list[str], source_language: str, target_language: str) -> list[str]: ...


@dataclass
class DeepLTranslator:
    api_key: str
    timeout: int = 45
    developer_free_limit: int = 1_000_000
    developer_report_limit_ceiling: int = 1_250_000
    max_retries: int = 4
    # DeepL accepts up to 50 texts per request. The old default of 12 meant four times
    # as many HTTP round-trips for the same game.
    max_batch_size: int = 50
    max_request_chars: int = 60_000
    uses_xml_tags: bool = True

    def __post_init__(self):
        self.billed_characters = 0  # what DeepL reports it billed during this session
        self._developer_chars_used = 0
        self._developer_usage_checked = False
        self._developer_limit = self.developer_free_limit
        self._session = requests.Session()
        self.cancel_check = None  # optional callable -> bool, polled between retries

    # ---- plumbing ----------------------------------------------------------
    @property
    def _is_free_key(self) -> bool:
        return self.api_key.strip().endswith(":fx")

    @property
    def base_url(self) -> str:
        return "https://api-free.deepl.com" if self._is_free_key else "https://api.deepl.com"

    def _headers(self, key: str) -> dict[str, str]:
        return {"Authorization": f"DeepL-Auth-Key {key}"}

    def _sleep(self, seconds: float) -> None:
        # Sleep in short slices so Stop stays responsive.
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.cancel_check and self.cancel_check():
                raise TranslationCancelled("Translation stopped.")
            time.sleep(min(0.25, max(0.0, end - time.monotonic())))

    def _request(self, method: str, url: str, key: str, **kwargs):
        """HTTP call with connection reuse and polite retries on 429/5xx/network errors."""
        delay = 1.0
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            if self.cancel_check and self.cancel_check():
                raise TranslationCancelled("Translation stopped.")
            try:
                response = self._session.request(
                    method, url, headers=self._headers(key), timeout=self.timeout, **kwargs)
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_error = exc
                if attempt == self.max_retries:
                    raise RuntimeError(
                        "Could not reach DeepL. Check your internet connection or proxy and try again."
                    ) from exc
                self._sleep(delay)
                delay = min(delay * 2, 20)
                continue
            if response.status_code in RETRY_STATUS and attempt < self.max_retries:
                try:
                    wait = float(response.headers.get("Retry-After", delay))
                except (TypeError, ValueError, AttributeError):
                    wait = delay
                self._sleep(min(max(wait, 0.5), 30))
                delay = min(delay * 2, 20)
                continue
            return response
        raise RuntimeError(f"DeepL request failed: {last_error}")

    @staticmethod
    def _explain_http_error(response) -> str | None:
        code = response.status_code
        if code == 456:
            return "quota"
        if code == 403:
            return "DeepL rejected the key (403). Check that the key is correct and was copied completely."
        if code == 401:
            return "DeepL rejected the key (401). Check that the key is correct."
        if code == 400:
            detail = ""
            try:
                detail = str(response.json().get("message", ""))
            except Exception:
                pass
            return f"DeepL could not process this batch (400){': ' + detail if detail else ''}."
        if code == 429:
            return "DeepL says you are sending requests too quickly (429). Wait a minute and try again."
        if code >= 500:
            return f"DeepL is having problems right now ({code}). Try again in a few minutes."
        return None

    # ---- usage -------------------------------------------------------------
    def usage(self) -> tuple[int, int]:
        """Return (characters_used, character_limit). Reading usage never consumes quota."""
        key = self.api_key.strip()
        if not key:
            raise ValueError("Add a DeepL API key first.")
        response = self._request("GET", f"{self.base_url}/v2/usage", key)
        explained = self._explain_http_error(response)
        if explained and explained != "quota":
            raise RuntimeError(explained)
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise RuntimeError("DeepL returned an unexpected usage response.")
        used, limit = body.get("character_count"), body.get("character_limit")
        if (
            isinstance(used, bool) or not isinstance(used, int) or used < 0
            or isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0
        ):
            raise RuntimeError("DeepL did not return a verifiable character usage limit.")
        return used, limit

    def remaining_characters(self) -> int:
        used, limit = self.usage()
        if not self._is_free_key:
            limit = min(limit, self.developer_free_limit)
        return max(0, limit - used)

    def _developer_usage(self, url: str, key: str) -> tuple[int, int]:
        """Fail closed unless /v2/usage reports a capped free Developer limit."""
        response = self._request("GET", f"{url}/v2/usage", key)
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise RuntimeError("DeepL returned an unexpected usage response. KotoBridge will not send this key.")
        used = body.get("character_count")
        limit = body.get("character_limit")
        if (
            isinstance(used, bool) or not isinstance(used, int) or used < 0
            or isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0
        ):
            raise RuntimeError(
                "DeepL did not return a verifiable character usage limit. "
                "KotoBridge will not send this key to the standard API endpoint."
            )
        if limit > self.developer_report_limit_ceiling:
            raise ValueError(
                "This DeepL key does not report a capped Developer/free-tier usage limit. "
                "It may belong to a paid plan, so KotoBridge blocked it to avoid unexpected charges."
            )
        return used, min(limit, self.developer_free_limit)

    # ---- translate ---------------------------------------------------------
    def translate(self, texts: list[str], source_language: str, target_language: str) -> list[str]:
        if not texts:
            return []
        key = self.api_key.strip()
        if not key:
            raise ValueError("Add a DeepL API key first.")

        url = self.base_url
        remaining = None
        if not self._is_free_key:
            # Ask DeepL for usage once, then keep our own running total. Checking before every
            # batch doubled the number of requests for no benefit.
            if not self._developer_usage_checked:
                used, limit = self._developer_usage(url, key)
                self._developer_chars_used = max(used, self._developer_chars_used)
                self._developer_limit = limit
                self._developer_usage_checked = True
            used, limit = self._developer_chars_used, self._developer_limit
            requested = sum(len(text) for text in texts)
            if used + requested > limit:
                raise QuotaExceededError(
                    f"The DeepL free Developer allowance would be exceeded by this batch "
                    f"({used:,} used + {requested:,} requested, {limit:,} total). "
                    "KotoBridge stopped before sending it. Switch to the offline Argos provider if you have the required language pair installed."
                )
            remaining = (used, requested)

        # tag_handling=xml: DeepL does not bill for tags, so game codes travel as <x i="N"/>
        # (see placeholders.protect_placeholders) and the caller escapes & < > in real text.
        payload: dict[str, object] = {
            "text": texts,
            "target_lang": target_language.upper(),
            "preserve_formatting": "1",
            "tag_handling": "xml",
            "ignore_tags": "x",
            "non_splitting_tags": "x",
            "show_billed_characters": "1",
        }
        if source_language.lower() not in ("auto", "detect"):
            payload["source_lang"] = source_language.upper()
        response = self._request("POST", f"{url}/v2/translate", key, data=payload)
        explained = self._explain_http_error(response)
        if explained == "quota":
            raise QuotaExceededError(
                "DeepL's character allowance was reached. KotoBridge stopped; use the offline Argos provider if you have the required language pair installed."
            )
        if explained:
            raise RuntimeError(explained)
        response.raise_for_status()
        body = response.json()
        translations = body.get("translations", [])
        if not isinstance(translations, list) or len(translations) != len(texts):
            raise RuntimeError("DeepL returned an unexpected number of translations.")
        output = [str(item.get("text", "")) for item in translations]
        billed = body.get("billed_characters")
        if not isinstance(billed, int):
            billed = sum(item.get("billed_characters", 0) for item in translations if isinstance(item.get("billed_characters"), int))
        self.billed_characters += billed
        if remaining is not None:
            used, requested = remaining
            self._developer_chars_used = used + requested
        return output


@dataclass
class ArgosTranslator:
    max_batch_size: int = 32
    _models: dict = field(default_factory=dict, repr=False)

    def _model(self, source_language: str, target_language: str):
        key = (source_language.upper(), target_language.upper())
        cached = self._models.get(key)
        if cached is not None:
            return cached
        try:
            import argostranslate.translate
        except ImportError as exc:
            raise RuntimeError("Argos Translate is not installed. Run: pip install 'kotobridge[local-argos]'") from exc
        installed = argostranslate.translate.get_installed_languages()
        code_aliases = {
            "JA": "ja", "ZH": "zh", "ZH-CN": "zh", "KO": "ko",
            "EN": "en", "EN-US": "en", "EN-GB": "en", "ES": "es", "FR": "fr", "DE": "de",
        }
        source_code = code_aliases.get(source_language.upper(), source_language.lower())
        target_code = code_aliases.get(target_language.upper(), target_language.lower())
        source = next((lang for lang in installed if lang.code == source_code), None)
        target = next((lang for lang in installed if lang.code == target_code), None)
        if source is None or target is None:
            raise RuntimeError("The required Argos language pair is not installed on this PC.")
        translator = source.get_translation(target)
        if translator is None:
            raise RuntimeError("No installed Argos model supports this language pair.")
        self._models[key] = translator
        return translator

    def translate(self, texts: list[str], source_language: str, target_language: str) -> list[str]:
        translator = self._model(source_language, target_language)
        return [translator.translate(text) for text in texts]
