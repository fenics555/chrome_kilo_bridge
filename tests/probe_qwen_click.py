# tests/probe_qwen_click.py — факт-проверка: отправляет ли Qwen кнопкой и классы ответа.
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_core
import cdp_chrome

TAB = "A239CA0274E56FEA85FF9F2CDBC93EA6"
CLICK = ("(function(){var b=document.querySelector('.message-input-right-button-send');"
         "if(!b){return {error:'no send button'};}b.click();return {ok:true};})()")
CHAIN = ("(function(){var all=document.querySelectorAll('div,section,article,p,li,span');"
         "var best=null;"
         "for(var i=0;i<all.length;i++){var e=all[i];if((e.className||'').toString().indexOf('input')>=0){continue;}"
         "if(e.textContent.indexOf('fact-check 2')<0){continue;}"
         "var hasChild=false;for(var c=0;c<e.children.length;c++){if(e.children[c].textContent.indexOf('fact-check 2')>=0){hasChild=true;break;}}"
         "if(!hasChild){best=e;break;}}"
         "if(!best){return {error:'not found outside input'};}"
         "var chain=[];var x=best;"
         "for(var d=0;d<6&&x;d++){chain.push((x.tagName||'')+'.'+((x.className||'').toString().split(' ').join('.')));x=x.parentElement;}"
         "return {chain:chain};})()")


def main():
    cfg = bridge_core.load_config()
    cdp = cdp_chrome.Cdp(cfg.get("cdp_port"), cfg)
    try:
        cdp.attach(TAB)
        print("CLICK:", json.dumps(cdp.evaluate(CLICK), ensure_ascii=False))
        time.sleep(10)
        print("CHAIN:", json.dumps(cdp.evaluate(CHAIN), ensure_ascii=False))
    finally:
        cdp.ws.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
