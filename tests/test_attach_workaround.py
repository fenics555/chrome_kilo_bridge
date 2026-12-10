# -*- coding: utf-8 -*-
"""Guard: attach_md_workaround (.md -> tmp/<имя>.md.txt, adapted_from, sha256, удаление после отправки)."""
import hashlib
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_core  # noqa: E402

_captured = {}


def _fake_run(cmd, **kw):
    _captured["cmd"] = cmd
    _captured["paths"] = list(kw.get("paths") or [])
    _captured["exists_at_send"] = [Path(p).is_file() for p in _captured["paths"]]
    return {"ok": True}


def _with_config(enabled):
    old_load, old_run = bridge_core.load_config, bridge_core.run
    cfg = dict(bridge_core.DEFAULT_CONFIG)
    cfg["attach_md_workaround"] = enabled
    cfg["dry_run"] = True
    try:
        bridge_core.load_config = lambda: cfg
        bridge_core.run = _fake_run
        src = Path(tempfile.gettempdir()) / "attach_sample_9f3a.md"
        src.write_text("hello md", encoding="utf-8")
        res = bridge_core.cmd_send_file(str(src))
        return res, src
    finally:
        bridge_core.load_config, bridge_core.run = old_load, old_run


def test_disabled_sends_original():
    res, src = _with_config(False)
    try:
        assert res["attachments_sent"] == [str(src)], res
        assert "attach_md_workaround" not in res
        assert _captured["paths"] == [str(src)]
    finally:
        src.unlink(missing_ok=True)


def test_enabled_adapts_and_cleans_up():
    res, src = _with_config(True)
    try:
        sent = res["attachments_sent"][0]
        assert sent.endswith(".md.txt"), sent
        assert Path(sent).parent.name == "tmp", sent
        assert _captured["exists_at_send"] == [True]
        assert Path(sent).exists() is False, "временный .md.txt должен быть удалён после отправки"
        a = res["attach_md_workaround"][0]
        assert a["adapted_from"] == str(src)
        assert a["sha256"] == hashlib.sha256(b"hello md").hexdigest()
        assert res["files"] == [str(src)]
    finally:
        src.unlink(missing_ok=True)


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"ok   {t.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL {t.__name__}: {e}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())