"""Both directions of tools/check_page_text.py: a line that writes data into the page
as HTML is refused however it is spelled, and fixed markup passes.

The planted lines are the shapes the page really had (81 lines in 20 files on
2026-12-23), then the ways around a check that only knows those.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

gate = pytest.importorskip("check_page_text")

POLICY = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src {}">'


@pytest.mark.parametrize(
    "line",
    [
        "item.innerHTML = `<h5>${art.name}</h5>`;",
        "toast.innerHTML = message + suffix;",
        "list.innerHTML = items.map(i => `<li>${i.name}</li>`).join('');",
        "chip.innerHTML = '<b>' + dev.name + '</b>';",
        "const html = `<b>${x.name}</b>`; el.innerHTML = html;",
    ],
)
def test_data_written_as_html_is_refused(line):
    assert [n for n, _ in gate.js_faults("let a;\n" + line)] == [2]


@pytest.mark.parametrize(
    "line",
    [
        # The fixed text is not the whole value.
        "el.innerHTML = '<b>%</b>'.replace('%', x.name);",
        "el.innerHTML = '<b>'\n  + x.name;",
        "el.innerHTML = '<b></b>', el.innerHTML = x.name;",
        "el.innerHTML = other.innerHTML = x.name;",
        "el.innerHTML = '' || x.name;",
        "el.innerHTML = '<b>'\nel.append(x)",
        # Another operator, or another way to the same property.
        "el.innerHTML += x.name;",
        "el.innerHTML ||= x.name;",
        "el['innerHTML'] = x.name;",
        "el[`innerHTML`] = x.name;",
        "el['inner\\x48TML'] = x.name;",
        "el.inner\\u0048TML = x.name;",
        "Object.assign(el, { innerHTML: x.name });",
        "Object.assign(el, { 'innerHTML': x.name });",
        "const { innerHTML } = x;",
        "el.innerHTML /* = '<b></b>'; */ = x.name;",
        # Another way to write HTML, or to run text.
        "el.outerHTML = '<b></b>';",
        "el.insertAdjacentHTML('beforeend', x.name);",
        "document.write(x.name);",
        "new DOMParser().parseFromString(x.name, 'text/html');",
        "frame.srcdoc = x.name;",
        "range.createContextualFragment(x.name);",
        "eval(x.name);",
        "new Function(x.name)();",
        "setTimeout(`show('${x.name}')`, 10);",
        "el.setAttribute('onclick', x.name);",
        # A template is written into the page whole, so it is held to the same rule.
        "window.DivoomTemplates.tools = `<p>${x.name}</p>`;",
        "window.DivoomTemplates['tools'] = x.name;",
        "const T = window.DivoomTemplates; T.tools = x.name;",
        # Fixed markup the page's policy would leave dead.
        """el.innerHTML = '<img src="a.png" onerror="fix()">';""",
        # What comes before must not hide it: a quote in a pattern, a `//` in a string.
        """s.replace(/"/g, ''); el.innerHTML = x.name; // " """,
        """s.replace(/[/"]/g, ''); el.innerHTML = x.name; // " """,
        "const u = 'http://a'; el.innerHTML = x.name;",
        "const u = `a ${b ? `c ${d}` : '}'} e`; el.innerHTML = x.name;",
        """if (a) /"/.test(b); el.innerHTML = x.name; /"/;""",
        "const f = () => `${(el.innerHTML = x.name)}`;",
    ],
)
def test_the_ways_around_it_are_refused(line):
    assert gate.js_faults(line), "passed as fixed text"


@pytest.mark.parametrize(
    "line",
    [
        "el.innerHTML = '';",
        'el.innerHTML = `<div class="empty-list">Loading…</div>`;',
        "el.innerHTML =\n  '<svg viewBox=\"0 0 1 1\">' +\n  '</svg>';",
        "if (a) { el.innerHTML = '' }",
        "window.DivoomTemplates = window.DivoomTemplates || {};",
        "window.DivoomTemplates.tools = `<p>Moved</p>`;",
        "if (window.DivoomTemplates?.tools) el.innerHTML = window.DivoomTemplates.tools;",
        "el.append(uiEl('h5', '', art.name)); el.textContent = `${x.name}`;",
        "// el.innerHTML = x.name;\n/* el.innerHTML = x.name; */",
        "setTimeout(() => show(x.name), 10); levels.write('volume', 3);",
        "const half = a / 2; const s = `${a}/${b}`; const r = (a + b) / 2 / c;",
        "el.setAttribute('aria-label', x.name); label.textContent = 'on = off';",
    ],
)
def test_fixed_markup_and_text_pass(line):
    assert gate.js_faults(line) == []


def test_a_file_that_does_not_lex_is_refused():
    assert gate.js_faults("const a = 'open;\nel.textContent = x;")
    assert gate.js_faults("const a = `open ${b")
    assert gate.js_faults("const a = `open")


@pytest.mark.parametrize(
    ("page", "why"),
    [
        ("<p>no policy</p>", "no Content-Security-Policy"),
        (POLICY.format("'self' 'unsafe-inline'"), "script-src"),
        (POLICY.format("*"), "script-src"),
        (POLICY.replace("script-src", "img-src").format("'self'"), "script-src"),
        ("<script src='a.js'></script>" + POLICY.format("'self'"), "outside it"),
        (POLICY.format("'self'") + "<script>go()</script>", "inline script"),
        (POLICY.format("'self'") + "<img src='a' onerror='go()'>", "onerror"),
        (POLICY.format("'self'") + "<a href=' JavaScript:go()'>a</a>", "href"),
    ],
)
def test_a_page_that_would_run_inline_code_is_refused(page, why):
    faults = gate.html_faults(page)
    assert len(faults) == 1 and why in faults[0][1], faults


def test_a_page_with_a_policy_and_script_files_passes():
    assert gate.html_faults(POLICY.format("'self'") + "<script src='a.js'></script>") == []


def test_the_run_reads_every_page_file_and_names_the_line(tmp_path, monkeypatch, capsys):
    (tmp_path / "index.html").write_text(POLICY.format("'self'"), encoding="utf-8")
    (tmp_path / "ok.js").write_text("el.innerHTML = '';\n", encoding="utf-8")
    assert gate.census(tmp_path) == (2, [])
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "bad.mjs").write_text("let a;\nel.innerHTML = a.name;\n", encoding="utf-8")
    scanned, found = gate.census(tmp_path)
    assert scanned == 3 and len(found) == 1 and found[0].startswith("bad.mjs:2: innerHTML")

    read = gate.census
    monkeypatch.setattr(gate, "census", lambda: read(tmp_path))
    assert gate.main() == 1
    assert "bad.mjs:2" in "".join(capsys.readouterr())
    (tmp_path / "lib" / "bad.mjs").unlink()
    assert gate.main() == 0
    monkeypatch.setattr(gate, "census", lambda: (0, []))
    assert gate.main() == 1
