# -*- coding: utf-8 -*-
"""URL-гейт (дефект Ц1/1.2): ext_transport сверяет фактический URL вкладки с target_domain.
Отказ WRONG_TARGET_TAB с actual_url; tabs() отдаёт actual_url и target_ok.
Изолированно, без сервера и живого Chrome: только функции ext_transport с чистыми реестрами."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402
import ext_transport  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(exist_ok=True)

POLICY = ROOT / "policy.yaml"


def _clean():
    ext_transport.SEEN.clear()
    ext_transport.PENDING.clear()
    ext_transport.TASKS.clear()
    ext_transport.TAB_EVENTS.clear()
    bridge_core.STATE_PATH = FIX / "test_state_url_gate.json"
    bridge_core.POLICY_PATH = POLICY


def test_policy_target_domain_is_single_source():
    pol, src = bridge_core.load_policy()
    assert src == "loaded", src
    assert pol.get("target_domain") == "chat.deepseek.com", pol
    assert bridge_core.target_domain() == "chat.deepseek.com"


def test_wrong_target_tab_with_actual_url():
    _clean()
    ext_transport._seen("77", "mock", "https://evil.example.com/chat")
    res = ext_transport.enqueue("send", "77", {"text": "x"}, timeout=1)
    assert res.get("error") == "WRONG_TARGET_TAB", res
    assert res.get("actual_url") == "https://evil.example.com/chat", res
    # задача НЕ создана (fail-fast)
    assert "77" not in ext_transport.PENDING, ext_transport.PENDING


def test_target_tab_ok_and_tabs_report_actual_url():
    _clean()
    ext_transport._seen("78", "mock", "https://chat.deepseek.com/chat")
    assert ext_transport._target_check("78") is None
    out = ext_transport.ext_transport("tabs")
    t = [x for x in out.get("tabs") if x["tab_id"] == "78"][0]
    assert t.get("actual_url") == "https://chat.deepseek.com/chat", out
    assert t.get("target_ok") is True, out


if __name__ == "__main__":
    for fn in [test_policy_target_domain_is_single_source, test_wrong_target_tab_with_actual_url,
               test_target_tab_ok_and_tabs_report_actual_url]:
        fn()
        print("ok", fn.__name__)
