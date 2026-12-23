#!/usr/bin/env python3
"""check_page_text.py — data reaches the page as text, never as HTML (DV.NAMEASTEXT).

A stranger names the artworks on Divoom's public gallery, and whoever is in Bluetooth
range names a panel. Both names were pasted into `innerHTML`, on a page that holds the
whole app bridge, so a name could run code. The page builds what carries data with
`uiEl` (`app_globals.js`), which puts it in as text; this gate keeps it so.

What is allowed is one shape, and everything else is refused:

    el.innerHTML = <fixed> [+ <fixed> ...];

where <fixed> is a string, a template with no `${}`, or a `DivoomTemplates` entry, whose
own assignment is held to the same shape. So the gate does not follow data: a name first
put in a variable is refused because a variable is not fixed. Also refused: every other
way to turn text into markup or code (`BANNED`), timers given text, inline handlers in
markup, and a page whose own policy (index.html's Content-Security-Policy) would run
inline script. There is no list of exceptions.

HONEST SCOPE: it reads the code as written. A property name glued together at run time
(`el["inner" + "HTML"]`) is not seen here; the page's policy is what stops that one.
It is eslint-plugin-no-unsanitized's rule (Mozilla, 4.1.x) with fewer allowed shapes;
that plugin would bring a node toolchain into a repo that has none.
"""

from __future__ import annotations

import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _empty_scope import scope_is_empty
from _tui import counted, err, info, ok

REPO = Path(__file__).resolve().parent.parent
WEB_UI = REPO / "divoom_gui" / "web_ui"

SINK = "innerHTML"
TEMPLATES = "DivoomTemplates"
#: Names with no allowed use: each turns text into markup or into code.
BANNED = frozenset(
    {
        "outerHTML",
        "insertAdjacentHTML",
        "createContextualFragment",
        "setHTMLUnsafe",
        "parseHTMLUnsafe",
        "parseFromString",
        "srcdoc",
        "eval",
        "Function",
        "execScript",
    }
)
#: Looked for inside strings too: `el["innerHTML"]`, `Object.assign(el, {"outerHTML": x})`.
MARKUP_WORDS = re.compile(r"innerHTML|outerHTML|insertAdjacentHTML|createContextualFragment|HTMLUnsafe|srcdoc")
HANDLER = re.compile(r"<[a-z][^<]*[\s\"'/]on[a-z]+\s*=", re.I)
FIX = "build it with uiEl(tag, className, content, attrs), which puts data in as text"


class Token(NamedTuple):
    kind: str  # "id", "str" (fixed text), "tpl" (a template with ${}), "re", "num", "op"
    text: str
    line: int


class Unreadable(ValueError):
    """The source did not lex: refused, because what was not read was not checked."""


_SPACE = re.compile(r"\s+|//[^\n]*|/\*.*?\*/", re.S)
_IDENT = re.compile(r"[A-Za-z_$#\\\u0080-\uffff][\w$\\\u0080-\uffff]*")
_NUMBER = re.compile(r"\.?\d[\w.]*")
_STRING = re.compile(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"", re.S)
_REGEX = re.compile(r"/(?:[^/\\\[\n]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/[a-z]*")
_OP = re.compile(
    r"\?\.(?!\d)|=>|[=!]==?|(?:\*\*|&&|\|\||\?\?|<<|>>>?|[-+*/%&|^<>])=|&&|\|\||\?\?|\+\+|--|\.\.\.|.", re.S
)
_ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|u\{([0-9a-fA-F]+)\}|(.))", re.S)
#: After one of these words a `/` opens a pattern; after any other name it divides.
_BEFORE_REGEX = frozenset(
    {
        "return",
        "typeof",
        "case",
        "in",
        "of",
        "delete",
        "void",
        "throw",
        "new",
        "else",
        "do",
        "instanceof",
        "await",
        "yield",
    }
)


def _cooked(raw: str) -> str:
    """What the string holds once its escapes are read: `\\x3cimg` is a tag as well."""

    def one(m: re.Match[str]) -> str:
        code = m[1] or m[2] or m[3]
        return chr(int(code, 16)) if code else {"n": "\n", "t": "\t", "r": "\r", "\n": ""}.get(m[4], m[4])

    return _ESCAPE.sub(one, raw)


def _opens_regex(prev: Token | None) -> bool:
    if prev is None:
        return True
    if prev.kind == "id":
        return prev.text in _BEFORE_REGEX
    return prev.kind == "op" and prev.text not in {")", "]", "}", "++", "--"}


def tokens(src: str) -> list[Token]:
    out: list[Token] = []
    _lex(src, 0, out, nested=False)
    return out


def _lex(src: str, pos: int, out: list[Token], *, nested: bool) -> int:
    """Lex from `pos`; in a template's `${}` (`nested`), stop after its closing brace."""
    depth = 0
    while pos < len(src):
        if m := _SPACE.match(src, pos):
            pos = m.end()
            continue
        line = src.count("\n", 0, pos) + 1
        char = src[pos]
        if char == "`":
            pos = _template(src, pos + 1, line, out)
            continue
        if char in "'\"":
            kind, m = "str", _STRING.match(src, pos)
        elif char == "/" and _opens_regex(out[-1] if out else None):
            kind, m = "re", _REGEX.match(src, pos)
        elif m := _IDENT.match(src, pos):
            kind = "id"
        elif m := _NUMBER.match(src, pos):
            kind = "num"
        else:
            kind, m = "op", _OP.match(src, pos)
        if m is None:
            raise Unreadable(f"line {line}: a string or pattern does not end")
        if char == "{":
            depth += 1
        elif char == "}":
            if nested and depth == 0:
                return m.end()
            depth -= 1
        text = _cooked(m[0][1:-1]) if kind == "str" else _cooked(m[0]) if kind == "id" else m[0]
        out.append(Token(kind, text, line))
        pos = m.end()
    if nested:
        raise Unreadable("a template's ${ does not end")
    return pos


def _template(src: str, pos: int, line: int, out: list[Token]) -> int:
    """One template: fixed text is a "str"; with `${}` it is a "tpl", then what each hole holds."""
    text, holes = [], []
    while pos < len(src):
        if src[pos] == "`":
            out.append(Token("tpl" if holes else "str", _cooked("".join(text)), line))
            out.extend(t for hole in holes for t in hole)
            return pos + 1
        if src[pos] == "\\":
            text.append(src[pos : pos + 2])
            pos += 2
        elif src.startswith("${", pos):
            hole: list[Token] = []
            pos = _lex(src, pos + 2, hole, nested=True)
            holes.append([Token("op", "(", line), *hole, Token("op", ")", line)])
            text.append(" ")
        else:
            text.append(src[pos])
            pos += 1
    raise Unreadable(f"line {line}: a template does not end")


def _texts(toks: list[Token], at: int, count: int) -> list[str]:
    """The next `count` tokens' text, with a string shown as its kind so that it matches no name."""
    return ["<str>" if t.kind in {"str", "tpl"} else t.text for t in toks[at : at + count]]


def _fixed_to_the_end(toks: list[Token], at: int) -> bool:
    """Is what starts at `at` a sum of fixed texts, up to the end of its statement?"""
    while True:
        if at < len(toks) and toks[at].kind == "str":
            at += 1
        else:
            if _texts(toks, at, 2) in (["window", "."], ["window", "?."]):
                at += 2
            if _texts(toks, at, 1) != [TEMPLATES] or _texts(toks, at + 1, 1) not in (["."], ["?."]):
                return False
            at += 3
        end = _texts(toks, at, 1)
        if end in ([";"], ["}"]):
            return True
        if end != ["+"]:
            return False
        at += 1


def _judge(toks: list[Token], i: int) -> str | None:
    """Why token `i` is refused, or None."""
    tok, after = toks[i], _texts(toks, i + 1, 3)
    before = _texts(toks, max(i - 1, 0), 1 if i else 0)
    if tok.kind in {"str", "tpl", "re"}:
        if MARKUP_WORDS.search(tok.text):
            return "names a way to write HTML inside a string"
        if tok.kind != "re" and HANDLER.search(tok.text):
            return "an inline handler in markup: the page's policy refuses it; use addEventListener"
        return None
    if tok.kind != "id":
        return None
    if tok.text == SINK:
        if before == ["."] and after[:1] == ["="] and _fixed_to_the_end(toks, i + 2):
            return None
        return f"{SINK} takes fixed text only, as `el.{SINK} = '...';`: {FIX}"
    page_write = tok.text in {"write", "writeln"} and _texts(toks, max(i - 2, 0), 1) == ["document"]
    if tok.text in BANNED or page_write:
        return f"{tok.text} turns text into markup or code: {FIX}"
    if tok.text == TEMPLATES:
        if after[:1] == ["||"] or after == ["=", "window", "."]:
            return None
        if after[:1] in (["."], ["?."]) and (after[2:] != ["="] or _fixed_to_the_end(toks, i + 4)):
            return None
        return f"a {TEMPLATES} entry is fixed markup, written as `window.{TEMPLATES}.name = `...`;`: {FIX}"
    if tok.text in {"setTimeout", "setInterval"} and after[:2] == ["(", "<str>"]:
        return f"{tok.text} given text runs it as code: give it a function"
    if tok.text == "setAttribute" and after[:2] == ["(", "<str>"] and toks[i + 2].text.lower().startswith("on"):
        return "an inline handler: use addEventListener"
    return None


def js_faults(source: str) -> list[tuple[int, str]]:
    """(line, why) for every place `source` could turn data into markup or code."""
    try:
        toks = tokens(source)
    except Unreadable as why:
        return [(0, f"could not be read ({why})")]
    return [(t.line, why) for i, t in enumerate(toks) if (why := _judge(toks, i))]


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.faults: list[tuple[int, str]] = []
        self.policy: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line, given = self.getpos()[0], dict(attrs)
        if tag == "meta" and (given.get("http-equiv") or "").lower() == "content-security-policy":
            self.policy = given.get("content") or ""
            words = next((d.split()[1:] for d in self.policy.split(";") if d.split()[:1] == ["script-src"]), None)
            if words is None or "'unsafe-inline'" in words or "*" in words:
                self.faults.append((line, "the page's policy must name script-src, without 'unsafe-inline' or *"))
        if tag == "script":
            if self.policy is None:
                self.faults.append((line, "a script before the page's Content-Security-Policy is outside it"))
            if "src" not in given:
                self.faults.append((line, "an inline script: the page's policy refuses it; give it a file"))
        for name, value in attrs:
            if name.startswith("on") or name == "srcdoc" or (value or "").strip().lower().startswith("javascript:"):
                self.faults.append((line, f"{name} runs code from markup: use addEventListener in a script"))

    handle_startendtag = handle_starttag


def html_faults(source: str) -> list[tuple[int, str]]:
    page = _Page()
    page.feed(source)
    if page.policy is None:
        page.faults.append((1, "the page has no Content-Security-Policy"))
    return page.faults


def census(web_ui: Path = WEB_UI) -> tuple[int, list[str]]:
    """(files read, one line per fault)."""
    scanned, found = 0, []
    for path in sorted(p for p in web_ui.rglob("*") if p.suffix in {".js", ".mjs", ".cjs", ".html"}):
        scanned += 1
        source = path.read_text(encoding="utf-8")
        faults = html_faults(source) if path.suffix == ".html" else js_faults(source)
        found += [f"{path.name}:{line}: {why}" for line, why in faults]
    return scanned, found


def main() -> int:
    scanned, found = census()
    if scope_is_empty("page-text", scanned, unit="page files"):
        return 1
    for fault in found:
        err(f"[page-text] {fault}")
    if found:
        return 1
    info(f"[page-text] {counted(scanned, 'page file')} read")
    ok("[page-text] data reaches the page as text only")
    return 0


if __name__ == "__main__":
    sys.exit(main())
