import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_core
import cdp_chrome

TAB = "49000076820B4AAFA06262BB6C474646"
JS = ("(function(){"
      "var out={};"
      "var els=document.querySelectorAll('button,[role=\"button\"]');"
      "out.buttons=[];"
      "for(var i=0;i<els.length;i++){var b=els[i];"
      "if(!b.offsetParent)continue;"
      "var r=b.getBoundingClientRect();"
      "out.buttons.push({tag:b.tagName,aria:b.getAttribute('aria-label')||'',"
      "cls:(b.className||'').toString().slice(0,60),dis:!!b.disabled,"
      "x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width)});"
      "if(out.buttons.length>=25)break;}"
      "var ta=document.querySelector('textarea');"
      "out.ta_len=ta?ta.value.length:null;"
      "var all=document.querySelectorAll('div,section,article,p,span,li');"
      "out.hits=[];"
      "for(var i=0;i<all.length;i++){var e=all[i];"
      "if(ta&&(e===ta||ta.contains(e)))continue;"
      "if(e.textContent.indexOf('Прикрепил файл')<0)continue;"
      "var hasChild=false;"
      "for(var c=0;c<e.children.length;c++){if(e.children[c].textContent.indexOf('Прикрепил файл')>=0){hasChild=true;break;}}"
      "if(hasChild)continue;"
      "out.hits.push({tag:e.tagName,cls:(e.className||'').toString().slice(0,60)});"
      "if(out.hits.length>=6)break;}"
      "return out;})()")


def main():
    cfg = bridge_core.load_config()
    cdp = cdp_chrome.Cdp(cfg.get("cdp_port"), cfg)
    try:
        cdp.attach(TAB)
        print(json.dumps(cdp.evaluate(JS), ensure_ascii=False, indent=1))
    finally:
        cdp.ws.close()


if __name__ == "__main__":
    main()
