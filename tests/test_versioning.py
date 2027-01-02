# -*- coding: utf-8 -*-
"""Мини-тесты V1 версионности (ТЗ 31.12.2026): идемпотентность build.py (кроме timestamp),
сверка sha256 с build.json, детект BUILD_DRIFT, version-команда (dry, без сети).
Реальный build.json не трогается —fixture tests/_tmp_versioning."""
import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402
import build as buildgen  # noqa: E402

FIX = ROOT / "tests" / "_tmp_versioning"
HEX12_RE = re.compile(r"^[0-9a-f]{12}$")
# версия берётся из файла VERSION (не хардкод): бамп VERSION не должен ломать тест
EXPECTED_VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def make_fixture():
    FIX.mkdir(exist_ok=True)
    for rel in buildgen.TRACKED:
        dst = FIX / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes((ROOT / rel).read_bytes())
    (FIX / "VERSION").write_text(EXPECTED_VERSION + "\n", encoding="utf-8")
    return FIX


def test_build_idempotent_except_timestamp():
    base = make_fixture()
    o1 = buildgen.build_object(base=base)
    o2 = buildgen.build_object(base=base)
    a = {k: v for k, v in o1.items() if k != "build"}
    b = {k: v for k, v in o2.items() if k != "build"}
    assert a == b, (a, b)
    assert o1.get("build") and o1["version"] == EXPECTED_VERSION, o1


def test_build_json_sha_matches_files():
    base = make_fixture()
    path = buildgen.write_build(buildgen.build_object(base=base), base)
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "build.json без BOM"
    obj = json.loads(raw.decode("utf-8"))
    for rel, digest in obj["files"].items():
        assert hashlib.sha256((base / rel).read_bytes()).hexdigest() == digest, rel
    assert HEX12_RE.match(obj["ext_build"]), obj["ext_build"]


def test_build_drift_detected():
    base = make_fixture()
    obj = buildgen.build_object(base=base)
    buildgen.write_build(obj, base)
    (base / "bridge_core.py").write_bytes(b"# tampered for drift test\n")
    findings = bridge_core.check_build_drift(base)
    hit = [f for f in findings if f["file"] == "bridge_core.py"]
    assert hit, findings
    assert hit[0]["expected"] == obj["files"]["bridge_core.py"], hit
    assert hit[0]["actual"] == hashlib.sha256((base / "bridge_core.py").read_bytes()).hexdigest(), hit
    for f in findings:
        assert f["expected"] != f["actual"], f


def test_manifest_version_synced_to_version():
    """V2: build.py синхронизирует manifest.json version с VERSION; файл остаётся хэшируемым."""
    base = make_fixture()
    man = base / "extension" / "manifest.json"
    man.write_text('{\n  "manifest_version": 3,\n  "version": "0.0.0-drift"\n}\n', encoding="utf-8")
    assert buildgen.sync_manifest_version(base) == EXPECTED_VERSION
    raw = man.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "manifest.json без BOM"
    assert json.loads(raw.decode("utf-8")).get("version") == EXPECTED_VERSION, raw
    before = raw
    assert buildgen.sync_manifest_version(base) == EXPECTED_VERSION  # идемпотентно: повторная запись не нужна
    assert man.read_bytes() == before
    obj = buildgen.build_object(base=base)
    assert obj["files"].get("extension/manifest.json") == hashlib.sha256(before).hexdigest(), obj["files"]


def test_version_command_dry():
    v = bridge_core.cmd_version()
    assert v.get("cmd") == "version" and v.get("bridge_version") == EXPECTED_VERSION, v
    assert HEX12_RE.match(str(v.get("ext_build") or "")), v
    assert "version" in bridge_core.HANDLERS and "build_info" in bridge_core.HANDLERS
    assert "version" in bridge_core.COMMANDS and "build_info" in bridge_core.COMMANDS
    bi = bridge_core.cmd_build_info()
    # build_info читает записанный build.json (его пересобирает главное окно) — сверяем с ним,
    # а не с VERSION: фактический build.json не пересобирается исполнителем.
    recorded = json.loads((ROOT / "build.json").read_text(encoding="utf-8")).get("version")
    assert bi.get("cmd") == "build_info" and bi.get("version") == recorded, bi
    assert isinstance(bi.get("git_dirty"), bool), bi


def test_version_stale_and_version_full():
    """V2.1.0: VERSION_STALE (VERSION не изменён, sha файлов изменились) в fixture-песочнице
    и version_full = semver build metadata '<VERSION>+ext.<ext_build>.git.<git_commit>'."""
    base = make_fixture()
    (base / "build.json").unlink(missing_ok=True)  # чистая песочница: прошлого build.json нет
    first = buildgen.build_object(base=base)
    assert "VERSION_STALE" not in first, first       # первый build — эталон, не stale
    buildgen.write_build(first, base)
    (base / "bridge_core.py").write_bytes(b"# tampered for VERSION_STALE test\n")
    second = buildgen.build_object(base=base)
    stale = second.get("VERSION_STALE")
    assert stale and stale.get("marker") == "VERSION_STALE", second
    assert stale.get("version") == EXPECTED_VERSION, stale
    assert stale.get("changed") == ["bridge_core.py"], stale
    line = buildgen.stale_warn_line(stale)
    assert "VERSION_STALE" in line, line
    # warn-поле не ломает существующую схему build.json
    for key in ("version", "files", "ext_build", "git_commit", "git_branch", "git_dirty", "build"):
        assert key in second, second
    path = buildgen.write_build(second, base)
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "build.json без BOM"
    assert json.loads(raw.decode("utf-8")).get("VERSION_STALE") == stale, raw
    # version_full: существующие поля cmd_version сохранены
    v = bridge_core.cmd_version()
    for key in ("cmd", "tool", "bridge_version", "ext_version", "ext_build",
                "build", "git_commit", "git_dirty"):
        assert key in v, v
    full = str(v.get("version_full") or "")
    assert full == "%s+ext.%s.git.%s" % (v["bridge_version"],
                                         v["ext_build"] or "unknown",
                                         v["git_commit"] or "unknown"), v
    assert full.startswith(EXPECTED_VERSION + "+ext."), full
    assert ".git." in full, full
    assert re.match(r"^[0-9A-Za-z.-]+\+[0-9A-Za-z.-]+$", full), full


def test_version_get_alias():
    """Fix 3 GET-алиас: GET /api/version -> тот же payload, что POST (тот же handler
    safe_run("version")); 404 остаётся только для unknown endpoint (acceptance.py:143)."""
    src = (ROOT / "bridge_http.py").read_text(encoding="utf-8")
    get_block = src[src.index("def _handle_get"):src.index("def do_POST")]
    assert 'elif path == "/api/version"' in get_block, get_block
    assert 'self._res(safe_run("version"))' in get_block, get_block
    # POST-путь ведёт к тому же handler: mapping cmd "version" в POST_ROUTES
    assert '"version": "version"' in src.replace("\n", " "), src
    # payload GET == payload POST == результат того же safe_run("version")
    payload = bridge_core.cmd_version()
    assert payload.get("cmd") == "version" and payload.get("bridge_version") == EXPECTED_VERSION, payload


if __name__ == "__main__":
    for fn in [test_build_idempotent_except_timestamp, test_build_json_sha_matches_files,
               test_build_drift_detected, test_manifest_version_synced_to_version,
               test_version_command_dry, test_version_stale_and_version_full,
               test_version_get_alias]:
        fn()
        print("ok", fn.__name__)
