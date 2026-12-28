# SPDX-License-Identifier: GPL-3.0-or-later
"""Markdown subset used by chat models, parsed into blocks with Pango markup."""

import re
from dataclasses import dataclass, field

from gi.repository import GLib, Pango

_FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([^\s`]*)[^`]*$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*$")
_RULE = re.compile(r"^ {0,3}([-*_])(\s*\1){2,}\s*$")
_ITEM = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")


@dataclass
class Block:
    kind: str  # paragraph, heading, code, item, quote, rule, table
    text: str = ""  # Pango markup, or plain text for code
    level: int = 0
    marker: str = ""
    language: str = ""
    rows: list = field(default_factory=list)
    children: list = field(default_factory=list)


def escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _attribute(text):
    return escape(text).replace('"', "&quot;").replace("'", "&apos;")


def is_valid(markup):
    """Whether GtkLabel will accept the markup."""
    try:
        # Links are an addition of GtkLabel that Pango itself does not know.
        Pango.parse_markup(re.sub(r"</?a\b[^>]*>", "", markup), -1, "\0")
    except GLib.Error:
        return False
    return True


_INLINE = re.compile(
    r"""
    (?P<escape>\\[\\`*_{}\[\]()\#+\-.!~|<>])
  | (?P<ticks>`+)(?P<code>.+?)(?<!`)(?P=ticks)(?!`)
  | !?\[(?P<label>[^\[\]]*)\]\((?P<target>[^()\s]*(?:\([^()\s]*\)[^()\s]*)*)
        (?:\s+"[^"]*")?\)
  | (?P<url>https?://[^\s<>"'`]*[^\s<>"'`.,;:!?)\]*_])
  | (?P<both>\*\*\*(?=\S)(?P<both_text>.+?)(?<=\S)\*\*\*)
  | (?P<bold>\*\*(?=\S)(?P<bold_text>.+?)(?<=\S)\*\*(?!\*)
        |(?<!\w)__(?=\S)(?P<bold_text2>.+?)(?<=\S)__(?!\w))
  | (?P<italic>\*(?=[^\s*])(?P<italic_text>.+?)(?<=[^\s*])\*(?!\*)
        |(?<!\w)_(?=[^\s_])(?P<italic_text2>.+?)(?<=[^\s_])_(?!\w))
  | (?P<strike>~~(?=\S)(?P<strike_text>.+?)(?<=\S)~~)
    """,
    re.VERBOSE | re.DOTALL,
)


def inline(text):
    result = []
    position = 0
    for match in _INLINE.finditer(text):
        result.append(escape(text[position : match.start()]))
        position = match.end()
        group = match.groupdict()
        if group["escape"]:
            result.append(escape(group["escape"][1]))
        elif group["code"] is not None:
            code = group["code"]
            if code.startswith(" ") and code.endswith(" ") and code.strip():
                code = code[1:-1]
            result.append(f"<tt>{escape(code)}</tt>")
        elif group["target"] is not None:
            label = inline(group["label"]) or escape(group["target"])
            if re.match(r"(https?://|mailto:)", group["target"]):
                # Links cannot be nested, e.g. when the label is itself an address.
                label = re.sub(r"</?a\b[^>]*>", "", label)
                target = _attribute(group["target"])
                result.append(f'<a href="{target}" title="{target}">{label}</a>')
            else:
                result.append(label)
        elif group["url"]:
            url = _attribute(group["url"])
            result.append(f'<a href="{url}">{url}</a>')
        elif group["both"]:
            result.append(f"<b><i>{inline(group['both_text'])}</i></b>")
        elif group["bold"]:
            content = inline(group["bold_text"] or group["bold_text2"])
            result.append(f"<b>{content}</b>")
        elif group["italic"]:
            content = inline(group["italic_text"] or group["italic_text2"])
            result.append(f"<i>{content}</i>")
        else:
            result.append(f"<s>{inline(group['strike_text'])}</s>")
    result.append(escape(text[position:]))
    return "".join(result)


def _cells(line):
    line = line.strip().removeprefix("|")
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    # A pipe inside `code` or after a backslash does not separate cells.
    parts = re.findall(r"(?:\\.|`[^`]*`|[^|\\`]|`|\\)+|(?<=\|)(?=\|)|^(?=\|)", line)
    return [inline(part.strip().replace("\\|", "|")) for part in parts]


def parse(text):
    lines = text.replace("\t", "    ").split("\n")
    blocks = []
    paragraph = []
    index = 0

    def flush():
        if paragraph:
            blocks.append(Block("paragraph", inline("\n".join(paragraph).strip())))
            paragraph.clear()

    while index < len(lines):
        line = lines[index]
        index += 1
        if match := _FENCE.match(line):
            flush()
            indent, fence, language = match.groups()
            code = []
            # An unclosed fence runs to the end, as happens while streaming.
            while index < len(lines):
                line = lines[index]
                index += 1
                stripped = line.strip()
                if stripped.startswith(fence) and not stripped.strip(fence[0]):
                    break
                lead = len(line) - len(line.lstrip(" "))
                code.append(line[min(len(indent), lead) :])
            blocks.append(Block("code", "\n".join(code), language=language))
        elif not line.strip():
            flush()
        elif match := _HEADING.match(line):
            flush()
            blocks.append(Block("heading", inline(match[2]), level=len(match[1])))
        elif _RULE.match(line):
            flush()
            blocks.append(Block("rule"))
        elif match := _ITEM.match(line):
            flush()
            indent, marker, content = match.groups()
            content = [content]
            # Continuation lines belong to the item until the next block starts.
            while index < len(lines):
                line = lines[index]
                if (
                    not line.strip()
                    or _ITEM.match(line)
                    or _FENCE.match(line)
                    or _HEADING.match(line)
                    or line.lstrip().startswith(">")
                ):
                    break
                content.append(line.strip())
                index += 1
            text = "\n".join(content)
            for box, symbol in (("[ ] ", "☐"), ("[x] ", "☑"), ("[X] ", "☑")):
                if text.startswith(box):
                    text, marker = text[4:], symbol
            if marker in "-*+":
                marker = "•"
            blocks.append(
                Block("item", inline(text), level=len(indent) // 2, marker=marker)
            )
        elif line.lstrip().startswith(">"):
            flush()
            quoted = [line]
            while index < len(lines) and lines[index].lstrip().startswith(">"):
                quoted.append(lines[index])
                index += 1
            inner = "\n".join(re.sub(r"^\s*> ?", "", q) for q in quoted)
            blocks.append(Block("quote", children=parse(inner)))
        elif (
            "|" in line
            and index < len(lines)
            and "|" in lines[index]
            and _TABLE_RULE.match(lines[index])
        ):
            flush()
            index += 1
            rows = [_cells(line)]
            while index < len(lines) and "|" in lines[index]:
                rows.append(_cells(lines[index]))
                index += 1
            blocks.append(Block("table", rows=rows))
        else:
            paragraph.append(line)
    flush()
    return blocks
