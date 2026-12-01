"""Executable specification for the browser-free visualization consumer demo.

The demo is a read-only viewer; these tests never start a server or a browser.
They guard three regressions: assets lose verifiable provenance, the page starts
issuing writes or reaching the network, and the launcher becomes a process that
writes to disk or needs third parties.  A missing artifact fails with its path
and expectation, never a ``KeyError`` or an unhandled ``FileNotFoundError``.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "examples" / "visualization_consumer"
ASSETS = ROOT / "assets"

REQUIRED_ARTIFACTS = (
    "demo.html", "demo.js", "launch.py", "demo.cmd", "README.md",
    "panels.json", "verify_panels.py",
    "assets/pico.min.css", "assets/theme.css", "assets/icons.svg", "assets/LICENSES.md",
)
#: The static skeleton.  Panel bodies are created by ``mountPanels()`` from the
#: manifest, so listing them here would re-introduce the hardcoding this
#: manifest exists to remove.
REQUIRED_IDS = (
    "app-bar-status", "fleet-groups", "detail", "run-title", "error-region",
    "panel-rack", "live-region",
)
PANEL_NAMES = frozenset({"provenance", "topology", "trace", "outputs", "parameters", "review", "summary", "change"})
PANEL_NEEDS = frozenset({"trace", "topology", "outputs", "parameters", "review", "summary", "pair"})
PANELS_MARKER = "demo-panels-v1"
PROVENANCE_EXEMPT = frozenset({"LICENSES.md", "README.md"})
#: ``__future__`` is a compiler directive, not a runtime dependency.
LAUNCHER_IMPORT_ROOTS = frozenset({
    "argparse", "asyncio", "contextlib", "functools", "http", "json", "os",
    "pathlib", "socket", "subprocess", "sys", "threading", "typing", "webbrowser",
    "__future__",
})
#: Writes only.  ``subprocess`` is deliberately **not** a marker: R1 supervises a
#: child process, and the supervision itself is asserted separately below.
LAUNCHER_WRITE_MARKERS = ("os.remove", "os.rename", "os.replace", "shutil")
FORBIDDEN_JS_MARKERS = (
    "Math.random", "Date.now", "new Date(", "http://", "https://",
    "localStorage", "sessionStorage", "document.cookie",
)

WRITE_METHOD_RE = re.compile(r"""(["'])(POST|PUT|DELETE)\1""")
ATTRIBUTE_TEMPLATE = r"""(?<![\w-]){}\s*=\s*["']([^"']+)["']"""
ID_ATTRIBUTE_RE = re.compile(ATTRIBUTE_TEMPLATE.format("id"), re.IGNORECASE)


def _read_text(path: Path) -> str:
    assert path.is_file(), f"expected artifact at {path}; finish or create it first"
    return path.read_text(encoding="utf-8")


def _attribute(tag: str, name: str) -> str | None:
    pattern = ATTRIBUTE_TEMPLATE.format(re.escape(name))
    match = re.search(pattern, tag, re.IGNORECASE)
    return match.group(1) if match else None


def _tags(text: str, name: str) -> list[str]:
    return re.findall(rf"<{name}\b[^>]*>", text, re.IGNORECASE)


# --- A. the file family exists -------------------------------------------------

@pytest.mark.parametrize("relative", REQUIRED_ARTIFACTS)
def test_required_artifact_exists_and_is_not_empty(relative: str) -> None:
    path = ROOT / relative
    assert path.is_file(), f"missing demo artifact {relative!r}; expected a file at {path}"
    assert path.stat().st_size > 0, f"demo artifact {relative!r} is empty; expected bytes at {path}"


# --- B. the HTML skeleton is static and self-contained -------------------------


def test_head_loads_local_stylesheets_in_contract_order() -> None:
    html = _read_text(ROOT / "demo.html")
    head = re.search(r"<head\b[^>]*>(.*?)</head>", html, re.IGNORECASE | re.DOTALL)
    assert head, f"demo.html must contain <head>...</head>; prefix={html[:120]!r}"
    hrefs = [href for tag in _tags(head.group(1), "link") if (href := _attribute(tag, "href"))]
    expected = ("assets/pico.min.css", "assets/theme.css")
    for href in expected:
        assert href in hrefs, f"<head> must link {href!r}; found {hrefs}"
    assert hrefs.index(expected[0]) < hrefs.index(expected[1]), f"expected order {expected}; got {hrefs}"


@pytest.mark.parametrize("element_id", REQUIRED_IDS)
def test_required_html_id_is_present(element_id: str) -> None:
    ids = ID_ATTRIBUTE_RE.findall(_read_text(ROOT / "demo.html"))
    assert element_id in ids, f"expected id={element_id!r}; demo.html defines {sorted(set(ids))}"


def test_html_has_one_mount_point_and_no_hardcoded_panels() -> None:
    """Replaces ``test_exactly_six_sections_declare_the_six_panels``.

    The old assertion counted six ``<section data-panel=…>`` in the HTML, which
    a copy-pasted skeleton satisfied without the page being an extension point
    at all.  The replacement forbids hardcoded panels outright and requires the
    single mount point the manifest-driven host mounts into.
    """

    html = _read_text(ROOT / "demo.html")
    ids = ID_ATTRIBUTE_RE.findall(html)
    assert ids.count("panel-rack") == 1, f"expected exactly one id=panel-rack; got {sorted(ids)}"
    assert not [i for i in ids if i.startswith("panel-") and i != "panel-rack"], (
        "panel bodies exist only after mountPanels(); demo.html must not declare them"
    )
    static = [tag for tag in _tags(html, "section") if _attribute(tag, "data-panel") is not None]
    assert not static, f"panels must come from panels.json, not demo.html; found {static}"


def test_panels_manifest_is_the_single_source_of_the_builtins() -> None:
    data = json.loads(_read_text(ROOT / "panels.json"))
    assert data.get("marker") == PANELS_MARKER, (
        f"marker must be {PANELS_MARKER!r} (no pe-sim. prefix, it is not a kernel envelope); "
        f"got {data.get('marker')!r}"
    )
    panels = data.get("panels")
    assert isinstance(panels, list) and panels, f"panels must be a non-empty list; got {panels!r}"
    ids = [panel.get("id") for panel in panels]
    assert len(ids) == len(set(ids)), f"panel ids must be unique; got {ids}"
    assert set(ids) == PANEL_NAMES, f"expected the builtins {sorted(PANEL_NAMES)}; got {sorted(map(str, ids))}"
    for panel in panels:
        needs = panel.get("needs")
        assert isinstance(needs, list) and needs, f"{panel.get('id')}: needs must be non-empty; got {needs!r}"
        assert set(needs) <= PANEL_NEEDS, f"{panel.get('id')}: unknown needs {sorted(set(needs) - PANEL_NEEDS)}"
        assert isinstance(panel.get("title"), str) and panel["title"].strip(), f"{panel.get('id')}: title required"
        assert "entry" not in panel, f"{panel.get('id')}: builtins render in demo.js; 'entry' is for custom panels"


def test_demo_js_mounts_from_manifest_with_fallback_and_import() -> None:
    js = _read_text(ROOT / "demo.js")
    for needle in ('"panels.json"', '"demo-panels-v1"', "function mountPanels(", "import(`./", "DEFAULT_PANELS"):
        assert needle in js, f"demo.js must contain {needle!r} so panels.json stays the extension point"
    assert "PANEL_NAMES" not in js, "demo.js must not keep a hardcoded PANEL_NAMES list"
    body = re.search(r"async function renderPanel\(.*?\n}\n", js, re.DOTALL)
    assert body, "renderPanel must be a top-level async function"
    assert "try {" in body.group(0) and "catch (error)" in body.group(0), (
        "each panel render needs its own try/catch so one broken panel cannot blank the page"
    )


def test_verify_panels_accepts_the_shipped_manifest() -> None:
    completed = subprocess.run(
        [sys.executable, str(ROOT / "verify_panels.py")],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert completed.returncode == 0, (
        f"verify_panels.py rejected panels.json: rc={completed.returncode}; "
        f"out={completed.stdout!r}; err={completed.stderr!r}"
    )


@pytest.mark.parametrize("mutation", ["duplicate-id", "unknown-need", "prefixed-marker", "escaping-entry"])
def test_verify_panels_rejects_broken_manifest(tmp_path: Path, mutation: str) -> None:
    data = json.loads(_read_text(ROOT / "panels.json"))
    if mutation == "duplicate-id":
        data["panels"].append(dict(data["panels"][0]))
    elif mutation == "unknown-need":
        data["panels"][0]["needs"] = ["bogus"]
    elif mutation == "prefixed-marker":
        data["marker"] = "pe-sim.panels-v1"
    else:
        data["panels"].append({"id": "extra", "title": "x", "needs": ["trace"], "entry": "../demo.js"})
    target = tmp_path / "panels.json"
    target.write_text(json.dumps(data), encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, str(ROOT / "verify_panels.py"), str(target)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert completed.returncode == 1, f"expected exit 1 for {mutation}; got {completed.returncode}: {completed.stdout!r}"


def test_verify_panels_accepts_a_custom_entry_and_scans_it_for_network_tokens(tmp_path: Path) -> None:
    data = json.loads(_read_text(ROOT / "panels.json"))
    data["panels"].append({"id": "extra", "title": "自定义", "needs": ["trace"], "entry": "extra.js"})
    target = tmp_path / "panels.json"
    target.write_text(json.dumps(data), encoding="utf-8")
    entry = tmp_path / "extra.js"
    entry.write_text("export default () => '<p>ok</p>';\n", encoding="utf-8")
    ok = subprocess.run(
        [sys.executable, str(ROOT / "verify_panels.py"), str(target)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert ok.returncode == 0 and f"{len(data['panels'])} panels" in ok.stdout, (
        f"a valid custom entry must be accepted; rc={ok.returncode}; out={ok.stdout!r}"
    )
    entry.write_text("export default () => fetch('/x');\n", encoding="utf-8")
    bad = subprocess.run(
        [sys.executable, str(ROOT / "verify_panels.py"), str(target)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert bad.returncode == 1 and "fetch(" in bad.stdout, f"network token must be rejected; out={bad.stdout!r}"


def test_the_only_external_script_is_demo_js() -> None:
    html = _read_text(ROOT / "demo.html")
    sources = [src for tag in _tags(html, "script") if (src := _attribute(tag, "src")) is not None]
    assert sources == ["demo.js"], f"expected exactly ['demo.js']; got {sources}"


def test_html_is_offline_and_has_no_inline_style_block() -> None:
    html = _read_text(ROOT / "demo.html")
    urls = re.findall(r"https?://", html, re.IGNORECASE)
    assert not urls, f"demo.html must not contain http(s):// literals; got {urls}"
    assert "<style" not in html.lower(), "demo.html must not embed an inline <style> block"


# --- C. demo.js only reads and is deterministic --------------------------------


def test_js_never_selects_an_http_method() -> None:
    assert "method:" not in _read_text(ROOT / "demo.js"), "demo.js must not pass 'method:' to fetch"


def test_js_credentials_match_every_fetch() -> None:
    js = _read_text(ROOT / "demo.js")
    fetches, credentials = js.count("fetch("), js.count("credentials")
    assert credentials >= fetches and credentials >= 1, (
        f"expected credentials >= fetch( and >= 1; got credentials={credentials}, fetch(={fetches}"
    )


def test_js_has_no_write_method_literals() -> None:
    found = [match.group(0) for match in WRITE_METHOD_RE.finditer(_read_text(ROOT / "demo.js"))]
    assert not found, f"demo.js must not contain 'POST'/'PUT'/'DELETE' literals; got {found}"


@pytest.mark.parametrize("marker", sorted(FORBIDDEN_JS_MARKERS))
def test_js_avoids_forbidden_marker(marker: str) -> None:
    js = _read_text(ROOT / "demo.js")
    assert marker not in js, f"demo.js must not contain {marker!r}"


# --- D. assets have verifiable provenance --------------------------------------


def test_every_asset_has_a_line_with_its_real_sha256() -> None:
    assert ASSETS.is_dir(), f"expected assets directory at {ASSETS}"
    names = sorted(p.name for p in ASSETS.iterdir() if p.is_file() and p.name not in PROVENANCE_EXEMPT)
    assert names, f"expected localized assets under {ASSETS}; found none"
    lines = _read_text(ASSETS / "LICENSES.md").splitlines()
    problems: list[str] = []
    for name in names:
        digest = hashlib.sha256((ASSETS / name).read_bytes()).hexdigest()
        mentioning = [line for line in lines if name in line]
        if not mentioning:
            problems.append(f"{name}: no line mentions it; expected SHA-256 {digest}")
        elif not any(digest in line.lower() for line in mentioning):
            problems.append(f"{name}: expected SHA-256 {digest}; lines={mentioning}")
    assert not problems, "asset provenance is incomplete:\n" + "\n".join(problems)


@pytest.mark.parametrize("license_id", ("MIT", "ISC"))
def test_licenses_md_names_both_licenses(license_id: str) -> None:
    assert license_id in _read_text(ASSETS / "LICENSES.md"), f"LICENSES.md must name {license_id}"


def test_icons_svg_declares_at_least_ten_prefixed_symbols() -> None:
    symbols = _tags(_read_text(ASSETS / "icons.svg"), "symbol")
    assert len(symbols) >= 10, f"expected >= 10 <symbol> elements; got {len(symbols)}"
    identifiers: list[str] = []
    for tag in symbols:
        identifier = _attribute(tag, "id")
        assert identifier is not None, f"every <symbol> needs an id; got {tag!r}"
        identifiers.append(identifier)
    offenders = [identifier for identifier in identifiers if not identifier.startswith("i-")]
    assert not offenders, f"every symbol id must start with 'i-'; offenders={offenders}"


# --- E. the launcher is a read-only standard-library process -------------------


def _launcher() -> tuple[str, ast.Module]:
    path = ROOT / "launch.py"
    source = _read_text(path)
    try:
        return source, ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        pytest.fail(f"launch.py at {path} must parse as Python; SyntaxError: {exc}")


def _imported_roots(tree: ast.Module) -> list[tuple[str, int]]:
    roots: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots += [(alias.name.split(".")[0], node.lineno) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            roots.append((module.split(".")[0], node.lineno))
    return roots


def _literal_mode(call: ast.Call) -> str | None:
    mode = call.args[1] if len(call.args) > 1 else next(
        (keyword.value for keyword in call.keywords if keyword.arg == "mode"), None
    )
    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        return mode.value
    return None


def test_launcher_parses_and_imports_only_whitelisted_modules() -> None:
    _source, tree = _launcher()
    assert isinstance(tree, ast.Module), f"expected ast.Module; got {type(tree).__name__}"
    offenders = [
        f"{name!r} at line {line}" for name, line in _imported_roots(tree)
        if name not in LAUNCHER_IMPORT_ROOTS and not name.startswith("pe_sim")
    ]
    assert not offenders, f"launch.py may import only {sorted(LAUNCHER_IMPORT_ROOTS)} or pe_sim*; got {offenders}"


def test_launcher_never_opens_a_file_for_writing() -> None:
    _source, tree = _launcher()
    # Builtin open only; webbrowser.open is a browser action, not file I/O.
    calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open"
    ]
    offenders = [
        f"line {call.lineno}: open(..., mode={_literal_mode(call)!r})"
        for call in calls if _literal_mode(call) not in {"r", "rb"}
    ]
    assert not offenders, f"launch.py may open() only with mode 'r'/'rb'; got {offenders}"


def test_launcher_has_no_write_or_process_markers() -> None:
    source, _tree = _launcher()
    found = [marker for marker in LAUNCHER_WRITE_MARKERS if marker in source]
    assert not found, f"launch.py must not contain write markers; got {found}"


def test_launcher_supervises_a_child_without_a_shell() -> None:
    """R1 supervises ``pe-sim run --progress`` as a separate process only.

    ``shell=False`` keeps a config path from being re-parsed as shell syntax,
    and the command must be a literal argv list rather than an interpolated
    string.  ``docs/70`` section 4.1 forbids holding a Runner in-process; a
    supervised child is the documented alternative.
    """

    _source, tree = _launcher()
    popens = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "Popen"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "subprocess"
    ]
    assert len(popens) == 1, f"expected exactly one subprocess.Popen; got {len(popens)}"
    keywords = {keyword.arg: keyword.value for keyword in popens[0].keywords}
    shell = keywords.get("shell")
    assert isinstance(shell, ast.Constant) and shell.value is False, (
        "the supervised child must be started with shell=False"
    )
    stdin = keywords.get("stdin")
    assert isinstance(stdin, ast.Attribute) and stdin.attr == "DEVNULL", (
        "the child must not inherit a terminal on stdin"
    )
    first = popens[0].args[0]
    assert isinstance(first, ast.Name) and first.id == "command", (
        "Popen must receive the literal argv list built earlier, not a string"
    )


def test_live_document_is_demo_local_and_never_called_evidence() -> None:
    source, _tree = _launcher()
    assert 'LIVE_SCHEMA = "demo-live-v1"' in source, "the live document must carry the demo-local marker"
    assert '"is_evidence": False' in source, "the live document must declare is_evidence: false"
    assert "pe-sim." not in source, "the demo live document must not borrow the kernel schema prefix"


def test_launcher_help_exits_cleanly_with_output() -> None:
    launch_py = ROOT / "launch.py"
    assert launch_py.is_file(), f"missing launcher at {launch_py}"
    command = [sys.executable, str(launch_py), "--help"]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=30)
    except subprocess.TimeoutExpired:
        pytest.fail(f"{' '.join(command)} did not finish within 30 seconds")
    assert completed.returncode == 0, f"expected exit code 0; got {completed.returncode}; stderr={completed.stderr!r}"
    assert completed.stdout.strip(), f"expected non-empty --help output; stdout={completed.stdout!r}"


def _live_module():
    path = ROOT / "launch.py"
    spec = importlib.util.spec_from_file_location("demo_launcher_under_test", path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _event(sequence: int, name: str, data: dict | None = None) -> str:
    return json.dumps(
        {"schema": "pe-sim.run-event.v1", "sequence": sequence, "event": name, "run_id": "r1", "data": data or {}},
        ensure_ascii=True,
    )


def test_live_fold_takes_its_terminal_state_from_the_event() -> None:
    live = _live_module()
    document = live.parse_live_lines(
        [
            _event(1, "run.started", {"steps_total": 4}),
            _event(2, "run.progress", {"step_index": 2, "fraction": 0.5}),
            _event(3, "run.finished", {"status": "INCOMPLETE"}),
        ]
    )
    assert document["schema"] == "demo-live-v1", "the live document is the demo's own, not a kernel envelope"
    assert document["is_evidence"] is False
    assert document["active"] is False
    assert document["status"] == "INCOMPLETE", "the terminal status must be copied from run.finished"
    assert document["terminal"] == "event"
    assert document["step_index"] == 2


def test_live_fold_ignores_stale_and_malformed_lines() -> None:
    live = _live_module()
    document = live.parse_live_lines(
        [
            _event(2, "run.progress", {"step_index": 2, "fraction": 0.5}),
            _event(1, "run.progress", {"step_index": 1, "fraction": 0.1}),  # stale: cannot drag back
            "not json at all",
            "{}",
            _event(3, "run.finished", {"status": "RUN_OK"}),
        ]
    )
    assert document["step_index"] == 2, "a late stale record must not move progress backwards"
    assert document["fraction"] == 0.5
    assert document["skipped_lines"] == 2
    assert document["status"] == "RUN_OK"


def test_live_fold_never_invents_a_status() -> None:
    live = _live_module()
    document = live.parse_live_lines([_event(1, "run.started"), _event(2, "run.finished")])
    assert document["status"] == "finished_without_status", (
        "an event without a status must not be replaced by an inferred one"
    )
    assert document["active"] is False


# --- F. the double-click entry point stays trivial -----------------------------

@pytest.mark.parametrize("needle", (".venv\\Scripts\\python.exe", "if errorlevel 1 pause", "%~dp0"))
def test_demo_cmd_contains_the_double_click_contract(needle: str) -> None:
    text = _read_text(ROOT / "demo.cmd")
    assert needle in text, f"demo.cmd must contain {needle!r}; got:\n{text}"


# --- G. the summary plane renders a conclusion plus its exceptions --------------
#
# The renderer is pure JavaScript and this suite may not start a browser, add a
# Node build step, or take a JS engine dependency (``docs/70`` section 12.1:
# rendering is verified as a deterministic artifact, not by running a page).
# The checks below therefore assert on the renderer's source: the exact
# templates it emits for each exception kind, and the fields it must never
# touch.  A ``vm``/``eval`` route was rejected because it needs Node.


def _js_function(js: str, name: str) -> str:
    """Return the source of one top-level ``function name(...)`` in demo.js."""

    match = re.search(rf"function {re.escape(name)}\(.*?\n\}}\n", js, re.DOTALL)
    assert match, f"demo.js must define a top-level function {name}()"
    return match.group(0)


def _summary_sources() -> tuple[str, str]:
    js = _read_text(ROOT / "demo.js")
    return _js_function(js, "summaryPanel"), _js_function(js, "summaryExceptions")


def _verify_panels_module():
    path = ROOT / "verify_panels.py"
    spec = importlib.util.spec_from_file_location("verify_panels_under_test", path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_summary_plane_is_declared_and_the_manifest_ships_the_panel() -> None:
    """A plane missing from ``PANEL_NEEDS`` is dropped by ``normalizePanels``."""

    declared = re.search(r"const PANEL_NEEDS = \[(.*?)\];", _read_text(ROOT / "demo.js"), re.DOTALL)
    assert declared, "demo.js must declare the closed plane vocabulary in PANEL_NEEDS"
    planes = re.findall(r'"([a-z]+)"', declared.group(1))
    assert "summary" in planes, f"PANEL_NEEDS must list the summary plane; got {planes}"

    data = json.loads(_read_text(ROOT / "panels.json"))
    panels = {panel.get("id"): panel for panel in data["panels"]}
    assert "summary" in panels, f"panels.json must ship the summary panel; got {sorted(map(str, panels))}"
    assert panels["summary"].get("needs") == ["summary"], "the panel reads exactly one plane"
    assert panels["summary"].get("title") == "结论与例外", "the title states the panel's two halves"
    assert "entry" not in panels["summary"], "the built-in summary panel renders in demo.js, not an entry module"


def test_verify_panels_accepts_the_manifest_now_that_summary_is_a_plane() -> None:
    module = _verify_panels_module()
    problems = module.check(ROOT / "panels.json")
    assert problems == [], "panels.json must stay valid: " + "; ".join(problems)
    assert "summary" in module.NEEDS, (
        "verify_panels.py holds the closed vocabulary; a plane PANEL_NEEDS accepts must be accepted there too"
    )


def test_demo_js_fetches_the_summary_plane_when_a_run_is_selected() -> None:
    js = _read_text(ROOT / "demo.js")
    assert "summary: [`${base}/summary`, true]" in js, (
        "selectRun must request /v1/runs/<runId>/summary through the same PLANS table as review/parameters"
    )
    assert "summary: summaryPanel" in js, "the built-in renderer must be reachable from RENDERERS"


def test_summary_panel_states_the_clean_case_instead_of_an_empty_list() -> None:
    """With no exception the panel prints one sentence, never an empty ``<ul>``."""

    body, _exceptions = _summary_sources()
    assert "无例外项（其余检查均通过）" in body, "the clean case is a sentence, not a silently empty list"
    assert "exceptions.length" in body, "the clean case must branch on the exception count"
    assert "<ul>" in body and "<li>" in body, "each exception is one list item"


@pytest.mark.parametrize(
    ("label", "template", "reason_key"),
    (
        ("gate", 'gate ${dash(gate.gate_id)}：${gloss("gate", gate.status)}', None),
        ("analysis", 'analysis ${dash(match.kind)}：${gloss("acceptance", match.verdict)}（', "match.reason"),
        ("metric", "metric ${name}: 无法计算（", "entry.reason"),
        ("consistency", "不一致 ${dash(issue.field)}：manifest 与 ${dash(issue.source)} 不同", None),
        ("controller", "controller ${dash(controller.id)}: ", "controller.reason"),
        ("narrowed", "限制：", None),
    ),
    ids=["gate", "analysis", "metric", "consistency", "controller", "narrowed"],
)
def test_summary_panel_lists_each_exception_kind_with_its_reason(
    label: str, template: str, reason_key: str | None
) -> None:
    _body, exceptions = _summary_sources()
    assert template in exceptions, f"the {label} exception line is missing its template {template!r}"
    if reason_key is not None:
        assert reason_key in exceptions, f"the {label} exception line must carry {reason_key}, not just a verdict"


def test_summary_exceptions_flag_only_the_non_passing_rows() -> None:
    """Every filter here is the difference between "reading" and "conclusion"."""

    _body, exceptions = _summary_sources()
    assert 'gate.status === "pass"' in exceptions, "passing gates are not exceptions"
    assert 'gate.status === "not_applicable"' in exceptions, (
        "a gate that does not apply to this run mode is a recorded fact, not a defect to fix"
    )
    assert 'match.declared === true && match.verdict !== "pass"' in exceptions, (
        "analysis_match is an exception only when it was declared and is not pass"
    )
    assert "entry.value !== null && entry.value !== undefined" in exceptions, (
        "only a null metric value is an exception; a computed 0 is a result"
    )
    assert "controller.reviewed !== true" in exceptions, "an unreviewed controller is always an exception"
    assert "Array.isArray(claim.narrowed_by)" in exceptions, "every narrowing reason is listed verbatim"


def test_parameters_panel_keeps_the_claim_block_when_no_groups_are_recorded() -> None:
    """Regression: ``if (!groups.length) return`` also hid the claim block."""

    body = _js_function(_read_text(ROOT / "demo.js"), "parametersPanel")
    assert "未记录参数组" in body, "an empty group list must still be reported in place"
    assert "if (!groups.length) return" not in body, (
        "the empty-group case must not return early; it used to drop the claim with it"
    )
    guards = [line for line in body.splitlines() if "return errorBox" in line]
    assert len(guards) == 1, f"the failure guard is the only early return; got {guards}"
    assert "const claimBlock = claimKeys.length ?" in body, "the claim block is built independently of the groups"
    tail = [line.strip() for line in body.splitlines() if line.strip()][-2]
    assert tail.startswith("return head + groupBlock + claimBlock"), (
        f"the final render must always include the claim block; got {tail[:80]!r}"
    )


def test_summary_panel_never_becomes_a_field_dump() -> None:
    body, exceptions = _summary_sources()
    combined = body + exceptions
    for raw in ("package_sha256", "sources", "samples", "is_evidence", "metrics_source", "lineage", "sampling", "window"):
        assert raw not in combined, f"the summary panel must not surface the raw field {raw!r}"
    assert "<dl" not in combined and 'class="kv"' not in combined, (
        "the whole envelope must not be flattened into a key/value list"
    )
    assert "JSON.stringify" not in combined, "no serialized envelope may be printed"


# --- H. the change plane states what differs from the previous run ------------
#
# Same constraint as G: no browser and no JS engine, so the renderer is checked
# as source text.  The plane is the service's ``pair`` envelope: it nests the
# unchanged ``pe-sim.change-set.v1`` document under ``change`` and adds a
# verbatim projection of both runs' conclusions under ``sides``.  The panel must
# read those documented keys, never request anything itself, and it must state
# "from X to Y" without judging which side is better.


def _change_source() -> str:
    """Return the source of the change-plane renderer."""

    return _js_function(_read_text(ROOT / "demo.js"), "changePanel")


def test_the_change_plane_is_declared_and_the_manifest_ships_the_panel() -> None:
    declared = re.search(
        r"const PANEL_NEEDS = \[(.*?)\];", _read_text(ROOT / "demo.js"), re.DOTALL
    )
    assert declared, "demo.js must declare the closed plane vocabulary in PANEL_NEEDS"
    planes = re.findall(r'"([a-z]+)"', declared.group(1))
    assert "pair" in planes, f"PANEL_NEEDS must list the pair plane; got {planes}"
    assert "change" not in planes, (
        "the panel reads the pair plane now; a stale 'change' plane would fetch nothing"
    )

    data = json.loads(_read_text(ROOT / "panels.json"))
    panels = {panel.get("id"): panel for panel in data["panels"]}
    assert "change" in panels, (
        f"panels.json must ship the change panel; got {sorted(map(str, panels))}"
    )
    assert panels["change"].get("needs") == ["pair"], (
        "the panel reads exactly one plane: pair"
    )
    assert panels["change"].get("title") == "与上一次的差异", (
        "the title states what is compared"
    )
    assert "entry" not in panels["change"], (
        "the built-in change panel renders in demo.js, not an entry module"
    )
    order = [panel.get("id") for panel in data["panels"]]
    assert order.index("change") == order.index("summary") + 1, (
        f"the change panel sits right after the summary panel; got {order}"
    )


def test_verify_panels_accepts_the_pair_plane() -> None:
    module = _verify_panels_module()
    problems = module.check(ROOT / "panels.json")
    assert problems == [], "panels.json must stay valid: " + "; ".join(problems)
    assert "pair" in module.NEEDS, (
        "verify_panels.py mirrors PANEL_NEEDS; a plane accepted there must be accepted here"
    )


def test_the_change_renderer_reads_the_pair_envelope_keys() -> None:
    body = _change_source()
    assert "function changePanel(result)" in body, (
        "the renderer takes the settled plane result, like every other panel"
    )
    for key in ("envelope.change", "sides", "pairing", "unclassified", "unsupported"):
        assert key in body, (
            f"the change panel must read the contract key {key!r}, not a self-invented one"
        )
    assert 'result.status !== "fulfilled"' in body, (
        "a rejected plane must not be rendered as an empty diff"
    )
    assert "errorBox(failText(result.reason))" in body, (
        "a rejected plane is shown as its reason, like the other panels"
    )


def test_the_change_renderer_names_the_run_it_compares_against() -> None:
    body = _change_source()
    assert "changeFrom.run_id" in body and "changeTo.run_id" in body, (
        "the first line must name the two runs by the ids recorded in the change set"
    )
    assert "pairing.rule" in body, (
        "the first line must say which pairing rule produced the from side"
    )
    assert " → " in body, "the two ids are shown in the reading direction, from to"


def test_the_change_renderer_compares_both_sides_side_by_side() -> None:
    body = _change_source()
    for label in ("claim", "evidence", "qualification", "acceptance"):
        assert f'"{label}"' in body, f"the two-sides table must have a {label} row"
    assert "sides.from" in body and "sides.to" in body, (
        "both projections are read from the pair envelope"
    )
    assert "sides.from_reason" in body, (
        "an unknown previous conclusion is stated, not omitted"
    )
    assert "已变化" in body, "a differing row is marked; an equal row is not"
    assert "<table>" in body, "the two sides are a table, one row per conclusion field"


def test_the_change_renderer_never_judges_the_two_sides() -> None:
    body = _change_source()
    for word in ("更好", "更差", "改善", "退步"):
        assert word not in body, (
            "the panel states what changed; it must not judge which side is better "
            f"(found {word!r})"
        )


def test_the_change_renderer_only_renders() -> None:
    body = _change_source()
    for token in ("fetch(", "http", "POST", "PUT", "DELETE"):
        assert token not in body, f"the change renderer must only render; found {token!r}"


def test_the_change_renderer_caps_the_rows() -> None:
    body = _change_source()
    assert re.search(r"MAX_ROWS\s*=\s*8", body), "the parameter-row cap must be one named constant"
    assert "slice(0, MAX_ROWS)" in body, "the cap must truncate the rows, not merely be declared"
    assert "还有" in body and "条" in body, (
        "the truncated case must state how many rows are not shown"
    )
    assert re.search(r"MAX_SIDE_ROWS\s*=\s*4", body), (
        "the two-sides table is capped at its four conclusion rows"
    )
    assert "slice(0, MAX_SIDE_ROWS)" in body, (
        "the side-row cap must truncate, not merely be declared"
    )


def test_the_change_renderer_states_the_clean_case() -> None:
    body = _change_source()
    assert "参数与结构无差异" in body, (
        "the clean case is a sentence about the change set, not a blank panel"
    )
    assert 'class="empty-state"' in body, (
        "the clean case uses the page's existing empty-state style"
    )


def test_demo_js_fetches_the_pair_plane_and_routes_it_to_the_renderer() -> None:
    js = _read_text(ROOT / "demo.js")
    assert "pair: [`${base}/pair`, true]" in js, (
        "selectRun must request /v1/runs/<runId>/pair through the same PLANS table"
    )
    assert "change: changePanel" in js, "the built-in renderer must be reachable from RENDERERS"


def test_the_change_panel_survives_a_missing_manifest() -> None:
    """Both read paths must carry the panel, or a missing panels.json drops it."""

    js = _read_text(ROOT / "demo.js")
    defaults = re.search(r"const DEFAULT_PANELS = \[(.*?)\];", js, re.DOTALL)
    assert defaults, "demo.js must keep DEFAULT_PANELS as the fallback"
    assert '{ id: "change", title: "与上一次的差异", needs: ["pair"] }' in defaults.group(1), (
        "the fallback must mount the change panel with the same plane name"
    )


# --- I. reading speed: one glossary and an identifying rail -------------------
#
# Two failures this section prevents.  First, a bilingual page that shows raw
# contract tokens (`functional`, `QUALIFIED`, `exploratory`) is slower to read
# than one that shows the Chinese name with the token kept beside it, and a
# glossary that silently misses a new rung of a ladder is worse than none: it
# looks complete.  Second, a rail whose second line repeats the same three
# tokens for every run distinguishes nothing, so the reader has to open each run
# to find out which one it is.


def _js_object_body(source: str, header: str) -> str:
    """Return the text between ``header`` and its closing brace."""

    start = source.find(header)
    assert start != -1, f"demo.js no longer declares {header!r}"
    start += len(header)
    depth = 1
    for index in range(start, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start:index]
    raise AssertionError(f"{header!r} is never closed")


def _vocab_kind(kind: str) -> set[str]:
    body = _js_object_body(_read_text(ROOT / "demo.js"), "const VOCAB = {")
    inner = _js_object_body(body, f"{kind}: {{")
    return set(re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\s*:\s*\"", inner))


@pytest.mark.parametrize(
    ("kind", "constant"),
    [
        ("claim", None),
        ("evidence", None),
        ("qualification", None),
    ],
)
def test_every_closed_ladder_value_has_a_gloss(kind: str, constant: object) -> None:
    from pe_sim.checks import CHECK_LEVELS
    from pe_sim.claim import CLAIM_CONCLUSIONS
    from pe_sim.time_model import RUNTIME_EVIDENCE_LEVELS

    expected = {
        "claim": set(CLAIM_CONCLUSIONS),
        "evidence": set(RUNTIME_EVIDENCE_LEVELS),
        "qualification": set(CHECK_LEVELS),
    }[kind]

    missing = expected - _vocab_kind(kind)
    assert not missing, (
        f"the glossary has no Chinese name for {sorted(missing)} under {kind!r}; "
        "a reader would meet a bare token exactly where the page promises a "
        "translation"
    )
    extra = _vocab_kind(kind) - expected
    assert not extra, (
        f"the glossary names {sorted(extra)} under {kind!r}, which the kernel "
        "ladder does not contain; a translation for a word the kernel cannot "
        "emit is a promise the page cannot keep"
    )


def test_an_unknown_token_is_shown_verbatim() -> None:
    body = _js_function(_read_text(ROOT / "demo.js"), "gloss")

    assert "String(token)" in body, (
        "a token the glossary does not cover must be shown as itself; inventing "
        "a Chinese name for an unknown token is how a page starts lying"
    )
    assert "hasOwnProperty" in body, (
        "the lookup must not fall through to Object.prototype names"
    )


def test_the_recorded_time_is_shown_as_recorded() -> None:
    body = _js_function(_read_text(ROOT / "demo.js"), "recordedTime")

    assert "Z$" in body, "the timestamp is read as the recorded ISO-8601 UTC form"
    assert "Date" not in body, (
        "converting to local time would turn a recorded fact into a rendering-time "
        "guess, and the page forbids Date for exactly that reason"
    )


def test_the_rail_distinguishes_runs_by_experiment_plant_and_time() -> None:
    body = _js_function(_read_text(ROOT / "demo.js"), "runLink")

    assert "entry.experiment_id" in body, "the rail must name the experiment"
    assert "entry.plant_id" in body, "the rail must name the plant"
    assert "recordedTime(entry.created_at)" in body, (
        "the rail must show when the run was recorded, or two runs of one "
        "experiment are indistinguishable"
    )
    assert "evidence ${" not in body and "qual ${" not in body, (
        "the second line must not repeat the evidence and qualification tokens: "
        "the left-hand group is already computed from them"
    )


def test_the_rail_flags_only_blocking_exceptions() -> None:
    body = _js_function(_read_text(ROOT / "demo.js"), "runLink")

    assert 'entry.status !== "QUALIFIED"' in body, (
        "a run that did not qualify must say so on its own row"
    )
    assert "problems" in body, "recorded catalog problems must be visible"
    assert '"failed"' in body, (
        "a failed qualification is blocking; it must be flagged while a merely "
        "partial one is not, or every row carries a warning"
    )


def test_the_rail_is_sorted_newest_first() -> None:
    js = _read_text(ROOT / "demo.js")

    assert "created_at" in js and "runs.sort(" in js, (
        "the rail must be ordered by the recorded time, not by directory name"
    )

