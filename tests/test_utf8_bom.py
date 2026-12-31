# -*- coding: utf-8 -*-
"""UTF-8 асимметрия (дефект Ц2 отчёта): вход терпит BOM (utf-8-sig), выход — UTF-8 без BOM.
CLI читает --text-file как utf-8-sig, stdout reconfigure utf-8; JSON in адаптера — utf-8-sig."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_cli  # noqa: E402
import bridge_api_adapter  # noqa: E402

TMP = ROOT / "tests" / "_tmp_bom"


def test_cli_text_file_bom_input():
    TMP.mkdir(exist_ok=True)
    p = TMP / "bom_input.txt"
    p.write_bytes(b"\xef\xbb\xbf" + "привет BOM-вход\n".encode("utf-8"))
    cmd, kw, _ = bridge_cli.parse(["send", "--text-file", str(p)])
    assert cmd == "send"
    text = kw.get("text") or ""
    assert not text.startswith("\ufeff"), repr(text[:40])
    assert "привет" in text, repr(text[:40])


def test_cli_stdout_clean_utf8_no_bom():
    p = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "bridge_cli.py"), "status", "--json"],
                       capture_output=True, timeout=40)
    raw = p.stdout
    assert not raw.startswith(b"\xef\xbb\xbf"), "выход CLI имеет BOM"
    raw.decode("utf-8")  # строгое декодирование — без ошибок
    assert p.returncode in (0, 1)
    assert b'"tool": "chrome_kilo_bridge"' in raw, raw[:120]


def test_adapter_json_in_reads_bom():
    TMP.mkdir(exist_ok=True)
    import json
    api = bridge_api_adapter.build_api(base_dir=str(TMP / "bom_api"))
    inpath = Path(api.in_dir) / "ping.json"
    inpath.write_bytes(b"\xef\xbb\xbf" + json.dumps({"cmd": "ping"}).encode("utf-8"))
    n = api.poll_once()
    assert n == 1
    out = json.loads((Path(api.out_dir) / "ping.json").read_bytes().decode("utf-8"))
    assert out.get("ok") is True
    ob = (Path(api.out_dir) / "ping.json").read_bytes()
    assert not ob.startswith(b"\xef\xbb\xbf"), "api/out имеет BOM"


def test_no_double_encoding_in_changed_py():
    """Целостность: строка, перекодированная cp1251->utf-8, должна оставаться собой
    (двойная кодировка cp1251->utf-8 обнаруживается как r != line). Строгий strict:
    строки, где cp1251-перекодировка невозможна, просто пропускаются (только обнаружение)."""
    files = ["bridge_core.py", "bridge_api_adapter.py", "bridge_cli.py", "bridge_client.py",
             "ext_transport.py", "bridge_http.py", "tests/test_utf8_bom.py",
             "tests/test_parity.py", "tests/test_health.py", "tests/test_attach_status.py",
             "tests/test_wrong_target_tab.py", "tests/acceptance.py", "smoke_bridge.py"]
    flags = []
    for f in files:
        for i, line in enumerate((ROOT / f).read_text(encoding="utf-8-sig").splitlines(), 1):
            try:
                r = line.encode("cp1251", errors="strict").decode("utf-8", errors="strict")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue  # перекодировка невозможна — чистая UTF-8 строка
            if r != line:
                flags.append((f, i, line))
    assert not flags, "double-encoding (cp1251->utf-8): %s" % flags[:5]


if __name__ == "__main__":
    for fn in [test_cli_text_file_bom_input, test_cli_stdout_clean_utf8_no_bom,
               test_adapter_json_in_reads_bom, test_no_double_encoding_in_changed_py]:
        fn()
        print("ok", fn.__name__)
