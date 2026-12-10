# tests/probe_qwen_classes.py — живой класс-снимник Qwen-вкладки (только чтение).
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_core
import cdp_chrome

URL = "https://chat.qwen.ai/"
JS = ("(function(){var out={title:document.title,url:location.href};"
      "var els=Array.prototype.slice.call(document.querySelectorAll('div,section,article,p,span')).filter(function(e){return e.textContent.trim()==='ОК' && (e.className||'').toString().indexOf('input')<0;});"
      "out.hits=els.slice(0,5).map(function(e){var chain=[];var x=e;"
      "for(var d=0;d<6&&x;d++){chain.push((x.tagName||'')+'.'+((x.className||'').toString().split(' ').join('.')));x=x.parentElement;}"
      "return chain;});return out;})()")


def main():
    cfg = bridge_core.load_config()
    tab_id = "A239CA0274E56FEA85FF9F2CDBC93EA6"
    import time
    time.sleep(1)
    cdp = cdp_chrome.Cdp(cfg.get("cdp_port"), cfg)
    try:
        cdp.attach(tab_id)
        print("PROBE:", json.dumps(cdp.evaluate(JS), ensure_ascii=False))
    finally:
        cdp.ws.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
