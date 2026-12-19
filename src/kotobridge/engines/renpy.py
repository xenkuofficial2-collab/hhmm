from __future__ import annotations

import ast
import re
import shutil
from pathlib import Path, PureWindowsPath

from kotobridge.engines.base import EngineAdapter
from kotobridge.models import TranslationEntry
from kotobridge.placeholders import validate_protected_tokens

_BLOCK_RE = re.compile(r'^\s*translate\s+(\S+)\s+strings\s*:\s*(?:#.*)?$')
_OLD_RE = re.compile(r'^\s*old\s+(.+?)\s*(?:#.*)?$')
_NEW_RE = re.compile(r'^\s*new\s+(.+?)\s*(?:#.*)?$')
_RESERVED = {
    "define", "default", "image", "transform", "style", "label", "jump", "call",
    "return", "pass", "if", "elif", "else", "while", "for", "init", "python",
    "translate", "screen", "layeredimage", "scene", "show", "hide", "play",
    "queue", "stop", "pause", "with", "window", "voice", "camera", "key",
    "on", "timer", "use", "add", "contains", "has", "drag", "draggroup",
}
_UI_PREFIXES = {"text", "textbutton", "button", "tooltip", "input"}


def _read_quoted(text: str, start: int) -> tuple[int, str] | None:
    """Read one single-line Python/Ren'Py string literal without evaluating code."""
    if start >= len(text) or text[start] not in ("'", '"'):
        return None
    quote = text[start]
    i = start + 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == quote:
            token = text[start:i + 1]
            try:
                value = ast.literal_eval(token)
            except (SyntaxError, ValueError):
                return None
            if isinstance(value, str):
                return i + 1, value
            return None
        i += 1
    return None


def _extract_dialogue_literal(line: str) -> tuple[int, int, str, str] | None:
    leading = len(line) - len(line.lstrip())
    body = line[leading:]
    if not body or body.startswith(("#", "$")):
        return None

    # Narration and menu choices begin directly with a quoted string.
    if body[0] in ("'", '"'):
        read = _read_quoted(body, 0)
        if not read:
            return None
        end, value = read
        tail = body[end:].lstrip()
        conditional_menu = bool(re.match(r"if\s+.+:\s*(?:#.*)?$", tail))
        if not value.strip() or (tail and not tail.startswith((":", "#", "with ")) and not conditional_menu):
            return None
        is_menu = tail.startswith(":") or conditional_menu
        return leading, leading + end, body[:end], "Menu choice" if is_menu else "Narration"

    # These screen-language statements have a literal text argument.
    ui_match = re.match(r"([A-Za-z_]\w*)\s+", body)
    if ui_match and ui_match.group(1) in _UI_PREFIXES:
        quote_pos = next((p for p in (body.find('"'), body.find("'")) if p >= 0), -1)
        if quote_pos < 0:
            return None
        read = _read_quoted(body, quote_pos)
        if not read:
            return None
        end, value = read
        if not value.strip():
            return None
        return leading + quote_pos, leading + end, body[quote_pos:end], "UI text"

    # Character say statement: e "Hello" or e happy "Hello".
    quote_pos = next((p for p in (body.find('"'), body.find("'")) if p >= 0), -1)
    if quote_pos < 0:
        return None
    prefix = body[:quote_pos].strip()
    if not prefix or "=" in prefix or any(ch in prefix for ch in "(){}[]"):
        return None
    words = prefix.split()
    if not words or words[0] in _RESERVED:
        return None
    if not all(re.fullmatch(r"[@A-Za-z_]\w*[.@-]*", word) for word in words):
        return None
    read = _read_quoted(body, quote_pos)
    if not read:
        return None
    end, value = read
    if not value.strip():
        return None
    return leading + quote_pos, leading + end, body[quote_pos:end], f"Dialogue · {prefix}"


def _quote(value: str) -> str:
    return repr(value)


class RenPyAdapter(EngineAdapter):
    engine_id = "renpy"
    display_name = "Ren'Py (source scripts and strings)"

    @classmethod
    def detect(cls, root: Path) -> bool:
        game = root / "game"
        if not game.is_dir():
            return False
        return any(game.rglob("*.rpy")) or any(game.rglob("*.rpyc"))

    def extract(self, root: Path) -> list[TranslationEntry]:
        game = root / "game"
        entries: list[TranslationEntry] = []

        # Loose source scripts: dialogue, narration, menu choices and known UI text.
        script_files = [
            p for p in sorted(game.rglob("*.rpy"))
            if "tl" not in p.relative_to(game).parts
        ]
        for path in script_files:
            try:
                lines = path.read_text(encoding="utf-8-sig").splitlines()
            except UnicodeDecodeError as exc:
                raise ValueError(f"{path.relative_to(root)} is not UTF-8 Ren'Py source.") from exc
            rel = path.relative_to(root).as_posix()
            python_indent: int | None = None
            for line_no, line in enumerate(lines):
                stripped = line.lstrip()
                indent = len(line) - len(stripped)
                if python_indent is not None:
                    if stripped and indent <= python_indent:
                        python_indent = None
                    else:
                        continue
                if re.match(r"^(?:init\s+)?python(?:\s+.*)?:\s*(?:#.*)?$", stripped):
                    python_indent = indent
                    continue
                if stripped.startswith(("translate ", "old ", "new ")):
                    continue
                found = _extract_dialogue_literal(line)
                if found is None:
                    continue
                start, end, token, context = found
                value = ast.literal_eval(token)
                entries.append(TranslationEntry.build(
                    value, rel, ["rpy-script", line_no, start, end, token], context
                ))

        # Also import Ren'Py's generated source string table, where available.
        tl_root = game / "tl"
        roots = [p for p in sorted(tl_root.glob("*")) if p.is_dir()] if tl_root.is_dir() else []
        source_dir = next((p for p in roots if p.name.lower() == "none"), None)
        if source_dir is None:
            populated = [p for p in roots if any(p.rglob("*.rpy"))]
            if len(populated) == 1:
                source_dir = populated[0]
        if source_dir is not None:
            for path in sorted(source_dir.rglob("*.rpy")):
                lines = path.read_text(encoding="utf-8-sig").splitlines()
                in_strings = False
                old_value: str | None = None
                old_line = 0
                for line_no, line in enumerate(lines):
                    block = _BLOCK_RE.match(line)
                    if block:
                        in_strings = True
                        old_value = None
                        continue
                    if in_strings and line and not line[0].isspace() and line.lstrip().startswith("translate "):
                        in_strings = False
                        old_value = None
                        continue
                    if not in_strings:
                        continue
                    old_match = _OLD_RE.match(line)
                    new_match = _NEW_RE.match(line)
                    try:
                        if old_match:
                            old_value = ast.literal_eval(old_match.group(1))
                            old_line = line_no
                        elif new_match and old_value is not None:
                            new_value = ast.literal_eval(new_match.group(1))
                            rel = path.relative_to(root).as_posix()
                            entries.append(TranslationEntry.build(
                                old_value, rel, ["renpy-string", source_dir.name, old_line, old_value],
                                f"Ren'Py strings · {source_dir.name}", new_value
                            ))
                            old_value = None
                    except (SyntaxError, ValueError):
                        old_value = None

        if not entries:
            if any(game.rglob("*.rpyc")):
                raise ValueError(
                    "This game has compiled .rpyc scripts but no loose .rpy source or source strings. "
                    "Compiled-script decompilation is not included in this build yet."
                )
            raise ValueError("No Ren'Py dialogue, menu choices, UI text, or source strings were found.")
        return list({entry.entry_id: entry for entry in entries}.values())

    def _write_translation_files(
        self, source: Path, destination: Path, entries: list[TranslationEntry], target_language: str
    ) -> list[str]:
        script_updates: dict[str, list[TranslationEntry]] = {}
        string_entries: list[TranslationEntry] = []
        for entry in entries:
            if not entry.target.strip():
                continue
            if entry.locator and entry.locator[0] == "rpy-script":
                script_updates.setdefault(entry.file, []).append(entry)
            elif entry.locator and entry.locator[0] == "renpy-string":
                string_entries.append(entry)

        written: list[str] = []
        for rel_file, updates in script_updates.items():
            rel_path = Path(rel_file)
            windows_path = PureWindowsPath(rel_file)
            if (
                rel_path.is_absolute() or windows_path.is_absolute() or windows_path.drive
                or ".." in rel_path.parts or ".." in windows_path.parts
                or "\\" in rel_file
            ):
                raise ValueError(f"Unsafe Ren'Py source path: {rel_file}.")
            src = source
            for component in rel_path.parts:
                src = src / component
                if src.is_symlink():
                    raise ValueError(f"Ren'Py source path contains a symbolic link: {rel_file}.")
            dst = destination / rel_path
            if not src.is_file():
                raise ValueError(f"Ren'Py source file disappeared: {rel_file}")
            has_utf8_bom = src.read_bytes().startswith(b"\xef\xbb\xbf")
            raw = src.read_text(encoding="utf-8-sig")
            lines = raw.splitlines(keepends=True)
            grouped: dict[int, list[TranslationEntry]] = {}
            for entry in updates:
                if not entry.locator or len(entry.locator) < 5:
                    raise ValueError(f"Invalid Ren'Py source locator in {rel_file}.")
                grouped.setdefault(int(entry.locator[1]), []).append(entry)
            for line_no, line_updates in grouped.items():
                if line_no < 0 or line_no >= len(lines):
                    raise ValueError(f"Source changed since extraction: {rel_file}:{line_no + 1}")
                line = lines[line_no]
                for entry in sorted(line_updates, key=lambda e: int(e.locator[2]), reverse=True):
                    _kind, saved_line, start, end, original_token = entry.locator
                    if line[int(start):int(end)] != original_token or ast.literal_eval(original_token) != entry.source:
                        raise ValueError(f"Source text changed since extraction: {rel_file}:{int(saved_line) + 1}")
                    validate_protected_tokens(entry.source, entry.target)
                    line = line[:int(start)] + _quote(entry.target) + line[int(end):]
                lines[line_no] = line
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text("".join(lines), encoding="utf-8-sig" if has_utf8_bom else "utf-8")
            written.append(rel_path.as_posix())

        if string_entries:
            names = {
                "EN": "english", "EN-US": "english", "EN-GB": "english",
                "JA": "japanese", "ZH": "chinese_simplified", "KO": "korean",
                "ES": "spanish", "FR": "french", "DE": "german",
            }
            lang = names.get(target_language.upper(), target_language.lower().replace("-", "_"))
            rel_file = Path("game") / "tl" / lang / "kotobridge_strings.rpy"
            target_file = destination / rel_file
            target_file.parent.mkdir(parents=True, exist_ok=True)
            output_lines = ["# Generated by KotoBridge.", f"translate {lang} strings:"]
            for entry in string_entries:
                validate_protected_tokens(entry.source, entry.target)
                output_lines.extend((f"    old {_quote(entry.source)}", f"    new {_quote(entry.target)}"))
            target_file.write_text("\n".join(output_lines) + "\n", encoding="utf-8")
            written.append(rel_file.as_posix())

        if not written:
            raise ValueError("There are no translated Ren'Py entries to export.")
        return written

    def export(self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str) -> None:
        source = root.resolve()
        destination = output.resolve()
        if destination == source or source in destination.parents or destination in source.parents:
            raise ValueError("Choose an output folder separate from (and not above) the original game folder.")
        if destination.exists():
            raise FileExistsError(f"Output folder already exists: {destination}")
        shutil.copytree(source, destination)
        self._write_translation_files(source, destination, entries, target_language)

    def export_patch_files(
        self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str
    ) -> list[str]:
        source = root.resolve()
        destination = output.resolve()
        if destination == source or source in destination.parents or destination in source.parents:
            raise ValueError("Choose a patch staging folder separate from the original game folder.")
        if destination.exists():
            raise FileExistsError(f"Patch staging folder already exists: {destination}")
        destination.mkdir(parents=True)
        return self._write_translation_files(source, destination, entries, target_language)
