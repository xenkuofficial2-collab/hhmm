from __future__ import annotations

import re
from dataclasses import dataclass

PROTECTED_RE = re.compile(
    r"\[[^\]\r\n]{1,120}\]"
    r"|\{/?[A-Za-z_][^{}\r\n]{0,120}\}"
    r"|\{\d+(?::[^{}\r\n]+)?\}"
    r"|%\((?:[A-Za-z_]\w*)\)[-+#0-9.]*[a-zA-Z]"
    r"|%(?:\d+\$)?[-+#0-9.]*[a-zA-Z]"
    r"|\\[A-Za-z]+(?:\[[^\]\r\n]*\])?"
    r"|</?[A-Za-z][^>\r\n]{0,100}>"
)
PLACEHOLDER_TOKEN_RE = re.compile(r"KOTOBRIDGEPLACEHOLDER\d{4}END")


@dataclass
class MaskedText:
    text: str
    tokens: dict[str, str]

    def restore(self, translated: str) -> str:
        expected_order = list(self.tokens)
        actual_order = PLACEHOLDER_TOKEN_RE.findall(translated)
        if actual_order != expected_order:
            raise ValueError(
                "The translator changed, removed, duplicated, or reordered a protected game variable or format token. "
                "This line was rejected to protect the game script."
            )
        result = translated
        for token, original in self.tokens.items():
            result = result.replace(token, original)
        return result


def protect_placeholders(text: str) -> MaskedText:
    tokens: dict[str, str] = {}

    def replace(match: re.Match[str]) -> str:
        token = f"KOTOBRIDGEPLACEHOLDER{len(tokens):04d}END"
        tokens[token] = match.group(0)
        return token

    return MaskedText(PROTECTED_RE.sub(replace, text), tokens)


def validate_protected_tokens(source: str, target: str) -> None:
    source_tokens = PROTECTED_RE.findall(source)
    target_tokens = PROTECTED_RE.findall(target)
    if source_tokens != target_tokens:
        raise ValueError(
            "This translation changes or reorders protected game tags/variables. "
            "Restore the original tokens in the same order before exporting."
        )
