# tests/probe_shadow.py — живой DOM-пробег с обходом shadow-roots (только чтение).
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_core
import cdp_chrome

JS = ("(function(){var r=[];function walk(root,d){var els=root.querySelectorAll('textarea,input,[contenteditable=\"true\"]');"
      "for(var i=0;i<els.length;i++){var el=els[i];r.push({tag:el.tagName,cls:(el.className||'').toString().slice(0,120),"
      "aria:(el.getAttribute('aria-label')||''),depth:d});}"
      "var hosts=root.querySelectorAll('*');for(var j=0;j<hosts.length;j++){var h=hosts[j];if(h.shadowRoot)walk(h.shadowRoot,d+1);}}"
      "walk(document,0);return {ready:document.readyState,url:location.href,n:r.length,rows:r.slice(0,20),"
      "bodytext:document.body?document.body.innerText.slice(0,300):'',hosts:r.length,"
      "ce:Array.prototype.slice.call(document.querySelectorAll('*'),0).filter(function(e){return e.isContentEditable;}).slice(0,10).map(function(e){return e.tagName+':'+(e.getAttribute('contenteditable')||'')+':'+((e.className||'').toString().slice(0,80));}),"
      "total:document.querySelectorAll('*').length,"
      "iframes:Array.prototype.slice.call(document.querySelectorAll('iframe'),0,10).map(function(f){return f.src||f.id||'';}),"
      "buttons:document.querySelectorAll('button').length,"
      "ql:document.querySelectorAll('.ql-editor').length,"
      "hits:Array.prototype.slice.call(document.querySelectorAll('*'),0).filter(function(e){return e.children.length===0&&e.textContent.indexOf('ПРИНЯТО')>=0;}).slice(0,5).map(function(e){var c=[];var x=e;for(var k=0;k<6&&x;k++){c.push(x.tagName+'.'+((x.className||'').toString().slice(0,60)));x=x.parentElement;}return c.join(' < ');})};})()")


def main():
    cfg = bridge_core.load_config()
    tab = cdp_chrome.resolve_tab(bridge_core.get_state().get("selected_tab"), cfg, cfg.get("cdp_port"))
    if isinstance(tab, dict) and tab.get("error"):
        print(json.dumps(tab, ensure_ascii=False))
        return 1
    cdp = cdp_chrome.Cdp(cfg.get("cdp_port"), cfg)
    try:
        cdp.attach(tab["id"])
        raw = cdp.call("Runtime.evaluate", {"expression": JS, "returnByValue": True}, 8.0)
        print(json.dumps(raw, ensure_ascii=False, indent=1))
    finally:
        cdp.ws.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
