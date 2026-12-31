# -*- coding: utf-8 -*-
"""Паритет tool.json.commands == build_api().schema() по именам (Эталон V3 §2, bridge_check parity).
Plus класс «Р»/active и JSON-Schema форма commands. Без живого Chrome: импорт адаптера не трогает транспорт."""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402
import bridge_api_adapter  # noqa: E402


def names(cmds):
    return {c.get("name") if isinstance(c, dict) else str(c) for c in cmds}


def test_tool_json_class_and_flags():
    tool = json.loads((ROOT / "tool.json").read_text(encoding="utf-8-sig"))
    assert tool.get("class") == "Р", tool.get("class")
    assert tool.get("active") is True
    for c in tool.get("commands") or []:
        assert isinstance(c, dict) and c.get("name") and "summary" in c and "params" in c, c


def test_parity_commands_equal_schema():
    tool = json.loads((ROOT / "tool.json").read_text(encoding="utf-8-sig"))
    declared = names(tool.get("commands") or [])
    api = bridge_api_adapter.build_api(base_dir=str(ROOT))
    got = names(api.schema())
    assert declared == got, f"declared-got={sorted(declared - got)}, got-declared={sorted(got - declared)}"
    # движок обязан иметь хендлеры для declared (кроме чисто transport-ных)
    for n in declared:
        assert n in bridge_core.HANDLERS or n in bridge_core.COMMANDS, n


def test_cmd_schema_channel_equals_tool_json():
    tool = json.loads((ROOT / "tool.json").read_text(encoding="utf-8-sig"))
    res = bridge_core.cmd_schema()
    assert [c.get("name") for c in res.get("commands") or []] == [c.get("name") for c in tool.get("commands") or []]
    assert bridge_core.cmd_ping().get("cmd") == "ping"


def test_lazy_import_under_2s_no_chrome():
    # ленивый импорт адаптера < 0.2 с, без Chrome-соединений ( subprocess, детерминированно)
    import subprocess
    lines = [
        "import time, sys",
        "t0=time.time()",
        "sys.path.insert(0, " + repr(str(ROOT)) + ")",
        "import bridge_api_adapter as m",
        "api = m.build_api(base_dir=" + repr(str(ROOT)) + ")",
        "print('@@SCHEMA@@' + str(sorted({c['cmd'] for c in api.schema()})))",
        "print('%.3f' % (time.time()-t0))",
    ]
    code = "\n".join(lines)
    p = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, timeout=10)
    out = p.stdout.decode("utf-8").splitlines()
    assert any(l.startswith("@@SCHEMA@@") for l in out), p.stderr.decode("utf-8")[:200]
    dt = float(out[-1])
    assert dt < 0.2, f"import+build too slow: {dt}s"


if __name__ == "__main__":
    for fn in [test_tool_json_class_and_flags, test_parity_commands_equal_schema,
               test_cmd_schema_channel_equals_tool_json, test_lazy_import_under_2s_no_chrome]:
        fn()
        print("ok", fn.__name__)
