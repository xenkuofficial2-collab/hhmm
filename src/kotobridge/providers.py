from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import requests


class Translator(Protocol):
    def translate(self, texts: list[str], source_language: str, target_language: str) -> list[str]: ...


@dataclass
class DeepLTranslator:
    api_key: str
    timeout: int = 45
    developer_free_limit: int = 1_000_000
    developer_report_limit_ceiling: int = 1_250_000

    def __post_init__(self):
        self._developer_chars_used = 0

    def _developer_usage(self, url: str, key: str) -> tuple[int, int]:
        """Fail closed unless /v2/usage reports a capped free Developer limit."""
        response = requests.get(
            f"{url}/v2/usage",
            headers={"Authorization": f"DeepL-Auth-Key {key}"},
            timeout=self.timeout,
        )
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

    def translate(self, texts: list[str], source_language: str, target_language: str) -> list[str]:
        if not texts:
            return []
        key = self.api_key.strip()
        if not key:
            raise ValueError("Add a DeepL API key first.")

        if key.endswith(":fx"):
            url = "https://api-free.deepl.com"
            remaining = None
        else:
            url = "https://api.deepl.com"
            used, limit = self._developer_usage(url, key)
            used = max(used, self._developer_chars_used)
            requested = sum(len(text) for text in texts)
            if used + requested > limit:
                raise RuntimeError(
                    f"The DeepL free Developer allowance would be exceeded by this batch "
                    f"({used:,} used + {requested:,} requested, {limit:,} total). "
                    "KotoBridge stopped before sending it. Switch to the offline Argos provider if you have the required language pair installed."
                )
            remaining = (used, requested)

        payload: dict[str, object] = {
            "text": texts,
            "target_lang": target_language.upper(),
            "preserve_formatting": "1",
            "tag_handling": "xml",
            "ignore_tags": "ignore",
        }
        if source_language.lower() not in ("auto", "detect"):
            payload["source_lang"] = source_language.upper()
        response = requests.post(
            f"{url}/v2/translate",
            data=payload,
            headers={"Authorization": f"DeepL-Auth-Key {key}"},
            timeout=self.timeout,
        )
        if response.status_code == 456:
            raise RuntimeError(
                "DeepL's character allowance was reached. KotoBridge stopped; use the offline Argos provider if you have the required language pair installed."
            )
        response.raise_for_status()
        body = response.json()
        translations = body.get("translations", [])
        if not isinstance(translations, list) or len(translations) != len(texts):
            raise RuntimeError("DeepL returned an unexpected number of translations.")
        output = [str(item.get("text", "")) for item in translations]
        if remaining is not None:
            used, requested = remaining
            self._developer_chars_used = used + requested
        return output


@dataclass
class ArgosTranslator:
    def translate(self, texts: list[str], source_language: str, target_language: str) -> list[str]:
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
        return [translator.translate(text) for text in texts]
