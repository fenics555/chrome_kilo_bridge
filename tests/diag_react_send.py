# tests/diag_react_send.py — диагностика подачи текста в React-поле (только замер, ядро не трогает).
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_core
import cdp_chrome

PROMPT = "Приёмка моста Chrome↔Kilo. Ответь ровно одно слово: ПРИНЯТО."

JS_TYPE = ("(function(){var el=document.querySelector('textarea');if(!el)return{error:'NO TEXTAREA'};"
           "var setter=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set;"
           "setter.call(el," + json.dumps(PROMPT, ensure_ascii=False) + ");"
           "el.dispatchEvent(new Event('input',{bubbles:true}));el.focus();"
           "el.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',keyCode:13,bubbles:true,cancelable:true}));"
           "return {ok:true,post:el.value};})()")

JS_READ = ("(function(){var hits=[];var els=document.querySelectorAll('*');"
           "for(var i=0;i<els.length;i++){var e=els[i];if(e.children.length===0&&e.textContent.indexOf('ПРИНЯТО')>=0){"
           "var c=[];var x=e;for(var k=0;k<6&&x;k++){c.push(x.tagName+'.'+((x.className||'').toString().slice(0,60)));x=x.parentElement;}"
           "hits.push(c.join(' < '));}}return hits.slice(0,4);})()")


def main():
    cfg = bridge_core.load_config()
    tab = cdp_chrome.resolve_tab(bridge_core.get_state().get("selected_tab"), cfg, cfg.get("cdp_port"))
    if isinstance(tab, dict) and tab.get("error"):
        print(json.dumps(tab, ensure_ascii=False))
        return 1
    cdp = cdp_chrome.Cdp(cfg.get("cdp_port"), cfg)
    try:
        cdp.attach(tab["id"])
        print("TYPE:", json.dumps(cdp.evaluate(JS_TYPE), ensure_ascii=False))
        time.sleep(14)
        print("READ:", json.dumps(cdp.evaluate(JS_READ), ensure_ascii=False))
    finally:
        cdp.ws.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
