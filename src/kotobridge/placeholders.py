from __future__ import annotations

import html
import re
from dataclasses import dataclass

PROTECTED_RE = re.compile(
    # Malie-style control codes such as \a\6 or \0 form one code. The digit forms were not
    # protected before, so a translator could silently drop the "6" of a page-wait code.
    r"(?:\\[abfnrt0-9])+(?![A-Za-z]+\[)"
    r"|\[[^\]\r\n]{1,120}\]"
    r"|\{/?[A-Za-z_][^{}\r\n]{0,120}\}"
    r"|\{\d+(?::[^{}\r\n]+)?\}"
    r"|%\((?:[A-Za-z_]\w*)\)[-+#0-9.]*[a-zA-Z]"
    r"|%(?:\d+\$)?[-+#0-9.]*[a-zA-Z]"
    r"|\\[A-Za-z]+(?:\[[^\]\r\n]*\])?"
    r"|</?[A-Za-z][^>\r\n]{0,100}>"
)
PLACEHOLDER_TOKEN_RE = re.compile(r"KOTOBRIDGEPLACEHOLDER\d{4}END")


XML_TOKEN_RE = re.compile(r'<x\s+i="(\d+)"\s*/>|<x\s+i="(\d+)"\s*>\s*</x>')


@dataclass
class MaskedText:
    text: str
    tokens: dict[str, str]
    xml: bool = False

    def restore(self, translated: str) -> str:
        if self.xml:
            return self._restore_xml(translated)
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

    def _restore_xml(self, translated: str) -> str:
        originals = list(self.tokens.values())
        seen: list[int] = []
        for match in XML_TOKEN_RE.finditer(translated):
            seen.append(int(match.group(1) or match.group(2)))
        # Tags may legitimately move with the words they belong to, but every code must
        # still appear exactly once.
        if sorted(seen) != list(range(len(originals))):
            raise ValueError(
                "The translator removed, duplicated, or invented a protected game code. "
                "This line was rejected to protect the game script."
            )
        pieces: list[str] = []
        position = 0
        for match in XML_TOKEN_RE.finditer(translated):
            pieces.append(html.unescape(translated[position:match.start()]))
            pieces.append(originals[int(match.group(1) or match.group(2))])
            position = match.end()
        pieces.append(html.unescape(translated[position:]))
        return "".join(pieces)


def protect_placeholders(text: str, xml: bool = False) -> MaskedText:
    """Hide game codes from a translator.

    ``xml=True`` writes each code as ``<x i="N"/>`` for DeepL's XML mode. DeepL does not bill
    for tags, while the plain-text token below costs 28 billed characters per code.
    """
    tokens: dict[str, str] = {}
    if xml:
        pieces: list[str] = []
        position = 0
        for match in PROTECTED_RE.finditer(text):
            pieces.append(html.escape(text[position:match.start()], quote=False))
            index = len(tokens)
            token = f'<x i="{index}"/>'
            tokens[token] = match.group(0)
            pieces.append(token)
            position = match.end()
        pieces.append(html.escape(text[position:], quote=False))
        return MaskedText("".join(pieces), tokens, xml=True)

    def replace(match: re.Match[str]) -> str:
        token = f"KOTOBRIDGEPLACEHOLDER{len(tokens):04d}END"
        tokens[token] = match.group(0)
        return token

    return MaskedText(PROTECTED_RE.sub(replace, text), tokens)


def validate_protected_tokens(source: str, target: str) -> None:
    from kotobridge.cleaning import comparable_source

    source = comparable_source(source, target)
    source_tokens = PROTECTED_RE.findall(source)
    target_tokens = PROTECTED_RE.findall(target)
    if source_tokens != target_tokens:
        raise ValueError(
            "This translation changes or reorders protected game tags/variables. "
            "Restore the original tokens in the same order before exporting."
        )
