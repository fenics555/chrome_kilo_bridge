# tests/probe_qwen_state.py — состояние Qwen-вкладки: value, кнопка, диалог.
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_core
import cdp_chrome

TAB = "A239CA0274E56FEA85FF9F2CDBC93EA6"
JS = ("(function(){var out={};"
      "var ta=document.querySelector('textarea');"
      "out.ta_value=ta?ta.value.slice(0,60):null;"
      "var b=document.querySelector('.message-input-right-button-send');"
      "out.btn=b?{tag:b.tagName,disabled:!!b.disabled,aria:b.getAttribute('aria-disabled'),cls:b.className}:null;"
      "out.conversation=!!document.querySelector('[class*=\"conversation\"],[class*=\"chat-content\"],[class*=\"chat-content\"]');"
      "out.body_head=document.body.textContent.replace(/\\s+/g,' ').slice(0,150);return out;})()")


def main():
    cfg = bridge_core.load_config()
    cdp = cdp_chrome.Cdp(cfg.get("cdp_port"), cfg)
    try:
        cdp.attach(TAB)
        print("STATE:", json.dumps(cdp.evaluate(JS), ensure_ascii=False))
    finally:
        cdp.ws.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
