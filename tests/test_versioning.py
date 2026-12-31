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


def make_fixture():
    FIX.mkdir(exist_ok=True)
    for rel in buildgen.TRACKED:
        dst = FIX / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes((ROOT / rel).read_bytes())
    (FIX / "VERSION").write_text("2.0.0\n", encoding="utf-8")
    return FIX


def test_build_idempotent_except_timestamp():
    base = make_fixture()
    o1 = buildgen.build_object(base=base)
    o2 = buildgen.build_object(base=base)
    a = {k: v for k, v in o1.items() if k != "build"}
    b = {k: v for k, v in o2.items() if k != "build"}
    assert a == b, (a, b)
    assert o1.get("build") and o1["version"] == "2.0.0", o1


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
    assert buildgen.sync_manifest_version(base) == "2.0.0"
    raw = man.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "manifest.json без BOM"
    assert json.loads(raw.decode("utf-8")).get("version") == "2.0.0", raw
    before = raw
    assert buildgen.sync_manifest_version(base) == "2.0.0"  # идемпотентно: повторная запись не нужна
    assert man.read_bytes() == before
    obj = buildgen.build_object(base=base)
    assert obj["files"].get("extension/manifest.json") == hashlib.sha256(before).hexdigest(), obj["files"]


def test_version_command_dry():
    v = bridge_core.cmd_version()
    assert v.get("cmd") == "version" and v.get("bridge_version") == "2.0.0", v
    assert HEX12_RE.match(str(v.get("ext_build") or "")), v
    assert "version" in bridge_core.HANDLERS and "build_info" in bridge_core.HANDLERS
    assert "version" in bridge_core.COMMANDS and "build_info" in bridge_core.COMMANDS
    bi = bridge_core.cmd_build_info()
    assert bi.get("cmd") == "build_info" and bi.get("version") == "2.0.0", bi
    assert isinstance(bi.get("git_dirty"), bool), bi


if __name__ == "__main__":
    for fn in [test_build_idempotent_except_timestamp, test_build_json_sha_matches_files,
               test_build_drift_detected, test_manifest_version_synced_to_version,
               test_version_command_dry]:
        fn()
        print("ok", fn.__name__)
