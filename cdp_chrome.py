# chrome_kilo_bridge — E2: транспорт chrome. CDP-клиент на чистом stdlib (urllib + socket RFC-6455).
import base64, hashlib, json, os, socket, struct, subprocess, sys, time
import threading
from pathlib import Path
from urllib.parse import urlparse
from urllib.error import URLError
from urllib.request import urlopen

import bridge_core

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
DEFAULT_DOM_SELECTORS = [
    ".uMrZF",                            # Google AI Mode (udm=50): чистый ответ
    '[class*="MessageItem-styled__AssistantContent"]',  # GigaChat: чистый ответ
    ".MarkdownText",                     # Алиса: чистый ответ
    ".v-chat-assistant-message",         # LongCat: чистый ответ
    ".MessageBubble-Container_type_text:not(.MessageBubble-Container_from-user)",  # Алиса fallback
    ".ds-assistant-message-main-content",  # DeepSeek: финал, без thinking
    ".ds-markdown",                      # DeepSeek fallback
    ".response-message-content",         # Qwen: чистый ответ
    ".custom-qwen-markdown",             # Qwen fallback
    '[data-test-id="response-message"]',
    '[data-test-id="markdown"]',
    ".model-response-text",
    ".model-response",
    ".response-container-content",
    ".message-content",
    ".markdown-content",
]
DEFAULT_INPUT_SELECTORS = [
    "textarea.ITIRGe",                   # Google AI Mode
    "textarea._27c9245",                 # DeepSeek
    "textarea.message-input-textarea",   # Qwen
    'textarea[placeholder*="Спросите ГигаЧат"]',  # GigaChat
    'textarea[placeholder*="Спросите"]',          # Алиса AI
    'div.chat-input-editor[contenteditable="true"]',  # Kimi
    '.chat-input [contenteditable="true"]',           # LongCat
    'div.ql-editor[contenteditable="true"]',
    "textarea",
    '[contenteditable="true"]',
]

# Платформенные правила по живому факту (10.12.2026): ввод, чтение, клик-фолбэк, вложения.
PLATFORM_SELECTORS = {
    "google": {"input": ["textarea.ITIRGe", "textarea"], "read": [".uMrZF"],
               "click_fallback": True, "attach": False},
    "deepseek": {"input": ["textarea._27c9245", "textarea"],
                 "read": [".ds-assistant-message-main-content", ".ds-markdown"],
                 "click_fallback": True, "attach": True},
    "qwen": {"input": ["textarea.message-input-textarea", "textarea"],
             "read": [".response-message-content", ".custom-qwen-markdown"],
             "click_fallback": True, "attach": False},
    "gigachat": {"input": ['textarea[placeholder*="Спросите ГигаЧат"]', "textarea"],
                 "read": ['[class*="MessageItem-styled__AssistantContent"]',
                          '[class*="ResponseTextSegmentRoot"]'],
                 "click_fallback": True, "attach": True},
    "alice": {"input": ['textarea[placeholder*="Спросите"]', "textarea"],
              "read": [".MarkdownText", ".FuturisMarkdown",
                       ".MessageBubble-Container_type_text:not(.MessageBubble-Container_from-user)"],
              "click_fallback": True, "attach": False},
    "kimi": {"input": ["div.chat-input-editor[contenteditable=\"true\"]", '[contenteditable="true"]'],
             "read": ['[data-testid*="assistant"]', ".segment-content .markdown",
                      ".markdown-container", ".markdown"],
             "click_fallback": True, "attach": True},
    "longcat": {"input": [".chat-input [contenteditable=\"true\"]", '[contenteditable="true"]'],
                "read": [".v-chat-assistant-message .md-show-container",
                         ".v-chat-assistant-message", ".assistant-message", ".md-show-container"],
                "click_fallback": True, "attach": True},
}

BLOCK_MARKERS = [
    "app-unavailable-in-region",
    "only available in certain regions",
    "not available in your region",
    "unavailable in your region",
    "service is not available in your region",
    "not supported in your country",
    "не поддерживается в вашей стране",
    "unable to load site",
]
REGION_LOCKED_HOSTS = ["claude.ai", "claude.com", "chatgpt.com", "grok.com", "gemini.google.com"]


def _js_blocked():
    return ("(function(){var u=(location.href||'').toLowerCase();"
            "var b=(document.body?document.body.innerText:'').toLowerCase();"
            "var t=(document.title||'').toLowerCase();"
            "var m=%s;for(var i=0;i<m.length;i++){"
            "if(u.indexOf(m[i])>=0||b.indexOf(m[i])>=0||t.indexOf(m[i])>=0)"
            "return {blocked:true,marker:m[i]};}"
            "var host=(location.hostname||'').toLowerCase();var locked=%s;"
            "if(locked.indexOf(host)>=0&&b.length<220)"
            "return {blocked:true,marker:'region-locked-host:'+host};"
            "return {blocked:false};})()") % (
        json.dumps(BLOCK_MARKERS, ensure_ascii=False),
        json.dumps(REGION_LOCKED_HOSTS, ensure_ascii=False))


def platform_of(url):
    u = (url or "").lower()
    if "gemini.google.com" in u:
        return "gemini_blocked"
    if "google.com/search" in u and "udm=50" in u:
        return "google"
    if "chat.deepseek.com" in u:
        return "deepseek"
    if "chat.qwen.ai" in u:
        return "qwen"
    if "giga.chat" in u:
        return "gigachat"
    if "alice.yandex.ru" in u:
        return "alice"
    if "kimi.com" in u or "kimi.moonshot.cn" in u or "kimi.ai" in u:
        return "kimi"
    if "longcat.ai" in u:
        return "longcat"
    return "generic"


def _selectors_for(tab, cfg, kind):
    rule = PLATFORM_SELECTORS.get(platform_of((tab or {}).get("url")))
    if rule and rule.get(kind):
        return list(rule[kind]), rule
    if kind == "input":
        return list(cfg.get("input_selectors") or DEFAULT_INPUT_SELECTORS), {}
    return list(cfg.get("dom_selectors") or DEFAULT_DOM_SELECTORS), {}


def out(obj):
    sys.stdout.buffer.write((json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def http_json(path, port, timeout=8):
    try:
        with urlopen(f"http://127.0.0.1:{int(port)}{path}", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except (URLError, OSError, ValueError) as e:
        raise RuntimeError(f"CDP unavailable: {e}") from e


def list_tabs(port=None, config=None):
    cfg = config or bridge_core.load_config()
    p = int(port or cfg.get("cdp_port", 9222))
    tabs = http_json("/json/list", p)
    return [{"id": t.get("id"), "title": t.get("title"), "url": t.get("url")} for t in tabs if t.get("type") == "page"]


def find_tab(config=None, port=None):
    cfg = config or bridge_core.load_config()
    parts = [p.strip().lower() for p in str(cfg.get("tab_filter", "")).split("|") if p.strip()]
    for t in list_tabs(port=port, config=cfg):
        hay = f"{t['url']} {t['title']}".lower()
        if any(p in hay for p in parts):
            return t
    return None


def no_tab_error(cfg, port=None):
    try:
        tabs = list_tabs(port, cfg)
    except RuntimeError as e:
        return {"error": str(e)}
    if not tabs:
        return {"error": "NO PAGE TARGET — CDP жив, но открытых вкладок нет",
                "hint": "открой вкладку: POST /api/tabs/open или кнопка в пульте"}
    return {"error": "NO TAB MATCH", "tab_filter": cfg.get("tab_filter")}


def wait_for_tab(target_id, cfg, port=None, timeout=40):
    """Ждать, пока реально созданная вкладка появится в /json/list (Chrome регистрирует
    page-target после загрузки страницы). Честно: None, если не появилась."""
    for _ in range(int(timeout) * 2):
        try:
            tab = next((x for x in list_tabs(port, cfg) if x.get("id") == target_id), None)
        except Exception:  # noqa: BLE001
            tab = None
        if tab:
            return tab
        time.sleep(0.5)
    return None


def resolve_tab(tab, cfg, port=None):
    if isinstance(tab, str):
        t = next((x for x in list_tabs(port, cfg) if x.get("id") == tab), None)
        if t is None:
            return {"error": "SELECTED TAB NOT FOUND", "selected_tab": tab,
                    "note": "выбранная вкладка закрыта — выбери её заново в пульте"}
        return t
    return find_tab(cfg, port)


def _js_read(selectors):
    return ("(function(){var sels=%s;"
            "function bad(el){if(!el)return true;var c=(el.className||'').toString().toLowerCase();"
            "if(c.indexOf('disclaimer')>=0||c.indexOf('footer')>=0||c.indexOf('clipboard')>=0)return true;"
            "return !!(el.closest&&el.closest('footer,header,nav,aside'));}"
            "for(var i=0;i<sels.length;i++){var els=document.querySelectorAll(sels[i]);"
            "for(var j=els.length-1;j>=0;j--){var el=els[j];if(bad(el))continue;var t=el.textContent.trim();"
            "if(t){return {text:t,source_selector:sels[i],len:t.length,element_tag:el.tagName,"
            "streaming:!!document.querySelector('[class*=\"typing\"],[aria-busy=\"true\"]')};}}}"
            "var input=!!document.querySelector('[contenteditable=\"true\"],textarea');"
            "return {error:'NO DOM MATCH — блок ответа модели не найден',checked:sels,chat_empty:input,"
            "note:input?'чат пуст: ответа модели ещё нет':'на странице нет поля чата'};})()") % json.dumps(selectors, ensure_ascii=False)


def _looks_unfinished(text):
    s = (text or "").strip()
    if not s:
        return True
    if "размышление" in s.lower() and "завершено размышление" not in s.lower():
        return True
    return s.endswith(("...", "…", "думаю", "анализ"))


def _stabilized_read(evaluate, selectors, timeout=8.0, interval=0.6):
    """Явный стоп-маркер стриминга: индикаторов нет + текст совпал дважды; недождание —
    явная ошибка «НЕПОЛНЫЙ ОТВЕТ» (код 1005), а не мягкая эвристика с последним снимком."""
    deadline = time.time() + max(3.0, float(timeout))
    prev = None
    last = None
    while time.time() < deadline:
        last = evaluate(_js_read(selectors))
        if last and not last.get("error"):
            t = last.get("text") or ""
            if t and t == prev and not last.get("streaming") and not _looks_unfinished(t):
                return last
            prev = t
        time.sleep(interval)
    return {"error": "НЕПОЛНЫЙ ОТВЕТ", "code": 1005,
            "detail": "стриминг не завершился: стоп-маркер (стабилизация без индикаторов) не достигнут",
            "timeout": max(3.0, float(timeout)),
            "last_seen": (last or {}).get("text", "")[:160]}


def _js_send(selectors, text):
    return ("(function(){var sels=%s,text=%s;var el=null,used='';"
            "for(var i=0;i<sels.length;i++){var els=document.querySelectorAll(sels[i]);"
            "for(var j=0;j<els.length;j++){var e=els[j];"
            "if(e.type==='file'||e.hidden||!e.offsetParent)continue;el=e;used=sels[i];break;}"
            "if(el)break;}"
            "if(!el)return {error:'NO INPUT MATCH',checked:sels};"
            "if(el.isContentEditable){el.textContent=text;}"
            "else{var proto=(el.tagName==='TEXTAREA')?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;"
            "var setter=Object.getOwnPropertyDescriptor(proto,'value').set;"
            "if(setter){setter.call(el,text);}else{el.value=text;}}"
            "el.dispatchEvent(new Event('input',{bubbles:true}));"
            "el.dispatchEvent(new Event('change',{bubbles:true}));"
            "el.focus();"
            "var ae=document.activeElement;"
            "if(ae!==el&&!(el.contains&&el.contains(ae)))return {error:'NO FOCUS',selector:used};"
            "if(el.getAttribute('data-composing')==='true')return {error:'NO SEND: COMPOSING',selector:used};"
            "var busy=document.querySelector('[class*=\"typing\"],[aria-busy=\"true\"]');"
            "if(busy)return {error:'NO SEND: TYPING-BUSY',selector:used};"
            "var k=new KeyboardEvent('keydown',{key:'Enter',code:'Enter',keyCode:13,charCode:13,bubbles:true,cancelable:true});"
            "el.dispatchEvent(k);return {ok:true,selector:used};})()") % (json.dumps(selectors, ensure_ascii=False), json.dumps(text, ensure_ascii=False))


def _js_send_btn_rect():
    return ("(function(){var aria=document.querySelector('button[aria-label*=\"Send\"],button[aria-label*=\"Отправ\"]');"
            "if(aria){var ra=aria.getBoundingClientRect();return {found:true,x:ra.x+ra.width/2,y:ra.y+ra.height/2,via:'aria'};}"
            "var ta=document.querySelector('textarea,[contenteditable=\"true\"]');"
            "if(!ta)return {found:false};"
            "var box=ta;"
            "for(var d=0;d<6&&box.parentElement;d++){box=box.parentElement;"
            "if(box.querySelectorAll('[class*=\"ds-button\"],button,[role=\"button\"]').length>1)break;}"
            "var els=box.querySelectorAll('[class*=\"ds-button\"],button,[role=\"button\"]');"
            "var best=null,bx=-1;"
            "for(var i=0;i<els.length;i++){var b=els[i];var r=b.getBoundingClientRect();"
            "if(!b.offsetParent||r.width===0||r.height===0)continue;"
            "if(r.y<0||r.y>window.innerHeight)continue;"
            "if(r.x>bx){bx=r.x;best=r;}}"
            "if(!best)return {found:false};"
            "return {found:true,x:best.x+best.width/2,y:best.y+best.height/2,via:'rightmost'};})()")


def _js_click_send():
    return ("(function(){var sels=['button[aria-label*=\"Send\"]','button[aria-label*=\"Отправить\"]','button[aria-label*=\"Отправ\"]','button[aria-label*=\"send\"]','button[type=\"submit\"]'];"
            "for(var i=0;i<sels.length;i++){var b=document.querySelector(sels[i]);"
            "if(b&&!b.disabled){try{b.click();}catch(e){}return {clicked:true,selector:sels[i]};}}"
            "return {clicked:false};})()")


def _js_post_factum(selector, text):
    return ("(function(used,text){var el=document.querySelector(used);"
            "var cur=el?(el.isContentEditable?el.textContent:el.value):null;"
            "var btn=document.querySelector('button[aria-label*=\"Send\"],button[aria-label*=\"Отправить\"],button[aria-label*=\"Отправ\"],button[aria-label*=\"send\"],button[type=\"submit\"]');"
            "var msg=false;"
            "var els=document.querySelectorAll('div,section,article,p,span,li,button');"
            "for(var i=0;i<els.length;i++){var e=els[i];"
            "if(el&&(e===el||el.contains(e))){continue;}"
            "if(btn&&(e===btn||btn.contains(e)||e.contains(btn))){continue;}"
            "if(e.textContent.indexOf(text)<0){continue;}"
            "var hasChild=false;"
            "for(var c=0;c<e.children.length;c++){if(e.children[c].textContent.indexOf(text)>=0){hasChild=true;break;}}"
            "if(hasChild){continue;}"
            "msg=true;break;}"
            "return {cleared:cur!==text&&cur!==null,message_found:msg};})(%s,%s)") % (json.dumps(selector, ensure_ascii=False), json.dumps(text, ensure_ascii=False))


def _post_factum(evaluate, selector, text, timeout=6.0, require_clear=False, require_message=True):
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        last = evaluate(_js_post_factum(selector, text)) or {}
        if last.get("message_found") and (not require_clear or last.get("cleared")):
            return {"ok": True, "selector": selector, "post_factum": last}
        time.sleep(0.15)
    return {"error": "NO POST-FACTUM: message_found обязателен — доставка в DOM не подтверждена",
            "code": 1006, "selector": selector, "post_factum": last}


ATTACH_GATE_CODE = 1004
SEND_VERIFY_CODE = 1006


def _js_send_state():
    return ("(function(){var btn=document.querySelector('button[aria-label*=\"Send\"],button[aria-label*=\"Отправить\"],"
            "button[aria-label*=\"Отправ\"],button[aria-label*=\"send\"],button[type=\"submit\"]');"
            "return {send_button:!!btn,send_disabled:!!(btn&&btn.disabled)};})()")


def _js_attach_gate(names):
    """Честный гейт вложений: ВСЕ N чипов (leaf с именем), у каждого нет локального
    спиннера, Send разблокирован. Готовность одного чипа — не успех."""
    return ("(function(names){var fi=document.querySelector('input[type=\"file\"]');"
            "var all=document.querySelectorAll('div,section,article,p,span,li,button');"
            "var ready=0,total=names.length,chips={};"
            "for(var n=0;n<names.length;n++){var name=names[n];var chip=null;"
            "for(var i=0;i<all.length;i++){var e=all[i];"
            "if(fi&&(e===fi||fi.contains(e))){continue;}"
            "var t=(e.textContent||'').trim();"
            "if(t.indexOf(name)<0){continue;}"
            "if(e.querySelector('*')){continue;}"
            "chip=e;break;}"
            "if(!chip){chips[name]={chip:false,spinner:false};continue;}"
            "var spin=false,p=chip;"
            "for(var d=0;d<4&&p;d++){"
            "if(p.querySelector&&p.querySelector('[class*=\"spin\"],[class*=\"loading\"],"
            "[class*=\"progress\"],[aria-busy=\"true\"]')){spin=true;break;}p=p.parentElement;}"
            "chips[name]={chip:true,spinner:spin};"
            "if(!spin){ready++;}}"
            "var btn=document.querySelector('button[aria-label*=\"Send\"],button[aria-label*=\"Отправить\"],"
            "button[aria-label*=\"Отправ\"],button[aria-label*=\"send\"],button[type=\"submit\"]');"
            "return {file_input:!!fi,files:fi&&fi.files?fi.files.length:0,"
            "total:total,ready:ready,chips:chips,"
            "send_button:!!btn,send_disabled:!!(btn&&btn.disabled)};})(%s)") % json.dumps(names, ensure_ascii=False)


def _attach_gate_ok(g):
    total = int(g.get("total") or 0)
    return total > 0 and int(g.get("ready") or 0) == total \
        and bool(g.get("send_button")) and not g.get("send_disabled")


def _js_chips_state(names):
    """Сколько чипов ещё висит в composer-панели (scope — контейнер ввода, не лента сообщений)."""
    return ("(function(names){var fi=document.querySelector('input[type=\"file\"]');"
            "var el=document.querySelector('textarea,[contenteditable=\"true\"]');"
            "var box=el;for(var d=0;d<6&&box&&box.parentElement;d++){box=box.parentElement;}"
            "var scope=box||document;"
            "var all=scope.querySelectorAll('div,section,article,p,span,li,button');"
            "var left=0,found={};"
            "for(var n=0;n<names.length;n++){var name=names[n];var hit=false;"
            "for(var i=0;i<all.length;i++){var e=all[i];"
            "if(fi&&(e===fi||fi.contains(e))){continue;}"
            "var t=(e.textContent||'').trim();"
            "if(t.indexOf(name)<0){continue;}"
            "if(e.querySelector('*')){continue;}"
            "hit=true;break;}"
            "found[name]=hit;if(hit){left++;}}"
            "return {chips_remaining:left,total:names.length,found:found,"
            "file_input_files:fi&&fi.files?fi.files.length:0};})(%s)") % json.dumps(names, ensure_ascii=False)


def _wait_chips_cleared(evaluate, names, timeout=6.0):
    deadline = time.time() + max(1.0, float(timeout))
    last = {}
    while time.time() < deadline:
        last = evaluate(_js_chips_state(names)) or {}
        if int(last.get("chips_remaining") or 0) == 0:
            return last
        time.sleep(0.15)
    return last


def _strict_delivery(evaluate, selector, text, timeout=6.0, max_retries=2, retry_fn=None):
    """Жёсткий пост-чек: message_found обязателен; при незакрытом поле/недоставке — до max_retries отправок."""
    fact = _post_factum(evaluate, selector, text, timeout, require_clear=True)
    attempts = 1
    while not fact.get("ok") and attempts <= max_retries:
        attempts += 1
        if retry_fn:
            try:
                retry_fn()
            except (RuntimeError, ConnectionError, TimeoutError, OSError) as e:
                fact["retry_note"] = str(e)[:120]
        fact = _post_factum(evaluate, selector, text, timeout, require_clear=True)
    fact["delivery_attempts"] = attempts
    return fact


class WsClient:
    def __init__(self, url, timeout=10.0):
        u = urlparse(url)
        if u.scheme not in ("ws", "wss"):
            raise RuntimeError(f"not a ws url: {url}")
        host, port = u.hostname, int(u.port or 80)
        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = u.path or "/"
        req = (f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode("ascii"))
        head = self._read_until_head()
        status = head.split("\r\n")[0]
        if "101" not in status:
            raise RuntimeError(f"handshake failed: {status}")
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
        if accept.lower() not in head.lower():
            raise RuntimeError("bad Sec-WebSocket-Accept")
        self.timeout = timeout
        self.closed = False

    def _read_until_head(self):
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("server closed during handshake")
            data += chunk
        head, rest = data.split(b"\r\n\r\n", 1)
        self.buf = rest
        return head.decode("ascii", "replace")

    def _read_exact(self, n):
        while len(self.buf) < n:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                raise TimeoutError(f"ws recv timeout ({self.timeout}s)")
            if not chunk:
                raise ConnectionError("server closed mid-frame")
            self.buf += chunk
        outb, self.buf = self.buf[:n], self.buf[n:]
        return outb

    def _send_frame(self, opcode, payload):
        frame = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            frame.append(0x80 | n)
        elif n < 65536:
            frame.append(0x80 | 126)
            frame += struct.pack(">H", n)
        else:
            frame.append(0x80 | 127)
            frame += struct.pack(">Q", n)
        mask = os.urandom(4)
        frame += mask
        frame += bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(frame))

    def send_json(self, obj):
        if self.closed:
            raise ConnectionError("ws closed")
        self._send_frame(1, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _read_frame(self):
        b0, b1 = self._read_exact(2)
        fin, opcode = b0 & 0x80, b0 & 0x0F
        masked = b1 & 0x80
        n = b1 & 0x7F
        if n == 126:
            n = int.from_bytes(self._read_exact(2), "big")
        elif n == 127:
            n = int.from_bytes(self._read_exact(8), "big")
        if n > 4_000_000:
            raise RuntimeError("frame too large")
        mask = self._read_exact(4) if masked else None
        payload = self._read_exact(n)
        if mask:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return fin, opcode, payload

    def recv_json(self, timeout=None):
        if timeout is not None:
            self.sock.settimeout(timeout)
        text = None
        while True:
            fin, opcode, payload = self._read_frame()
            if opcode == 8:
                self.close()
                raise ConnectionError("server sent close frame")
            if opcode == 9:
                self._send_frame(10, payload)
                continue
            if opcode == 10:
                continue
            if opcode == 0:
                if text is None:
                    continue
                text += payload
            elif opcode == 1:
                text = payload
            else:
                continue
            if fin and text is not None:
                return json.loads(bytes(text).decode("utf-8"))

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self._send_frame(8, b"")
            except Exception:
                pass
            try:
                self.sock.close()
            except Exception:
                pass


class Cdp:
    def __init__(self, port=None, config=None, timeout=10.0):
        cfg = config or bridge_core.load_config()
        self.port = int(port or cfg.get("cdp_port", 9222))
        ver = http_json("/json/version", self.port)
        url = ver.get("webSocketDebuggerUrl")
        if not url:
            raise RuntimeError("no webSocketDebuggerUrl in /json/version")
        self.ws = WsClient(url, timeout=timeout)
        self.session = None
        self.seq = 0

    def call(self, method, params=None, timeout=8.0):
        self.seq += 1
        msg = {"id": self.seq, "method": method, "params": params or {}}
        if self.session:
            msg["sessionId"] = self.session
        self.ws.send_json(msg)
        while True:
            r = self.ws.recv_json(timeout)
            if r.get("id") == self.seq:
                if "error" in r:
                    raise RuntimeError(f"CDP {method}: {r['error'].get('message') if isinstance(r['error'], dict) else r['error']}")
                return r.get("result", {})

    def attach(self, tab_id):
        res = self.call("Target.attachToTarget", {"targetId": tab_id, "flatten": True})
        self.session = res.get("sessionId")
        if not self.session:
            raise RuntimeError("attachToTarget returned no sessionId")
        self.call("Runtime.enable")

    def real_enter(self):
        for t in ("keyDown", "keyUp"):
            self.call("Input.dispatchKeyEvent", {"type": t, "key": "Enter", "code": "Enter",
                                                  "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})

    def set_file_input(self, selector, files):
        self.call("DOM.enable")
        doc = self.call("DOM.getDocument", {"depth": 0})
        root_id = (doc.get("root") or {}).get("nodeId")
        if not root_id:
            raise RuntimeError("DOM.getDocument: no root nodeId")
        q = self.call("DOM.querySelector", {"nodeId": root_id, "selector": selector})
        node_id = q.get("nodeId")
        if not node_id:
            raise RuntimeError(f"DOM.querySelector: no node for {selector}")
        abs_files = [os.path.abspath(str(f)) for f in files]
        self.call("DOM.setFileInputFiles", {"nodeId": node_id, "files": abs_files})
        return node_id

    def click_point(self, x, y):
        for t in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", {"type": t, "x": float(x), "y": float(y),
                                                    "button": "left", "clickCount": 1})

    def evaluate(self, expression, timeout=8.0):
        res = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True}, timeout)
        val = (res.get("result") or {}).get("value")
        if isinstance(val, str):
            try:
                val = json.loads(val)
            except Exception:
                val = {"value": val}
        return val


def read_last_assistant(tab=None, port=None, config=None, timeout=10.0):
    cfg = config or bridge_core.load_config()
    try:
        tab = resolve_tab(tab, cfg, port)
    except RuntimeError as e:
        return {"error": str(e)}
    if isinstance(tab, dict) and tab.get("error"):
        return tab
    if tab is None:
        return no_tab_error(cfg, port)
    selectors, rule = _selectors_for(tab, cfg, "read")
    cdp = Cdp(port, cfg, timeout)
    try:
        cdp.attach(tab["id"])
        blocked = cdp.evaluate(_js_blocked()) or {}
        if blocked.get("blocked"):
            return {"error": "SITE_BLOCKED", "detail": blocked.get("marker"),
                    "tab": tab, "platform": platform_of(tab.get("url"))}
        val = _stabilized_read(cdp.evaluate, selectors, timeout=min(float(timeout), 9.0))
    except (RuntimeError, ConnectionError, TimeoutError, OSError) as e:
        return {"error": f"CDP read: {e}"}
    finally:
        cdp.ws.close()
    if not val or val.get("error"):
        return val or {"error": "NO DOM MATCH"}
    text = val.get("text", "")
    env = bridge_core.advisor_envelope(text, source=f"browser:{tab.get('url') or tab.get('id')}")
    return {"text": env["text"], "raw": env["raw"], "sha256": env["sha256"], "untrusted": True,
            "source_selector": val.get("source_selector"), "source": "CDP/E2",
            "platform": platform_of(tab.get("url")), "tab": tab, "is_echo": bridge_core.is_echo(text)}


def _js_probe_input(selectors):
    return ("(function(){var sels=%s;for(var i=0;i<sels.length;i++){var els=document.querySelectorAll(sels[i]);"
            "for(var j=0;j<els.length;j++){var e=els[j];if(e.type==='file'||e.hidden||!e.offsetParent)continue;"
            "return {selector:sels[i],tag:e.tagName,aria:(e.getAttribute('aria-label')||'')};}}"
            "return {error:'NO INPUT MATCH',checked:sels};})()") % json.dumps(selectors, ensure_ascii=False)


ATTACHMENT_BUTTON_SELECTORS = [
    'button[aria-label*="Attach"]', 'button[aria-label*="attach"]',
    'button[aria-label*="Upload"]', 'button[aria-label*="upload"]',
    'button[aria-label*="Прикреп"]', 'button[aria-label*="прикреп"]',
    'button[aria-label*="файл"]', 'button[aria-label*="Файл"]',
    '[data-testid*="attach"]', '[data-testid*="upload"]',
]


def _js_input_file_size():
    return ("(function(){var fi=document.querySelector('input[type=\"file\"]');"
            "if(!fi||!fi.files)return {files:0,items:[]};"
            "var a=[];for(var i=0;i<fi.files.length;i++){var f=fi.files[i];"
            "a.push({name:f.name,size:f.size,type:f.type});}"
            "return {files:fi.files.length,items:a};})()")


def _js_attach_probe(button_sels):
    return ("(function(){var sels=%s;"
            "var fi=document.querySelector('input[type=\"file\"]');"
            "if(fi){return {file_input:true,clicked:null};}"
            "for(var i=0;i<sels.length;i++){var b=document.querySelector(sels[i]);"
            "if(b){try{b.click();}catch(e){}return {file_input:false,clicked:sels[i]};}}"
            "return {file_input:false,clicked:null};})()") % json.dumps(button_sels, ensure_ascii=False)


def _js_attach_state(name):
    return ("(function(name){var fi=document.querySelector('input[type=\"file\"]');"
            "var n=fi&&fi.files?fi.files.length:0;"
            "var all=document.querySelectorAll('div,section,article,p,span,li,button');"
            "var prev=false;"
            "for(var i=0;i<all.length;i++){var e=all[i];"
            "if(fi&&(e===fi||fi.contains(e))){continue;}"
            "if(e.textContent.indexOf(name)<0){continue;}"
            "var child=false;"
            "for(var c=0;c<e.children.length;c++){if(e.children[c].textContent.indexOf(name)>=0){child=true;break;}}"
            "if(child){continue;}"
            "prev=true;break;}"
            "return {file_input:!!fi,files:n,preview:prev};})(%s)") % json.dumps(name, ensure_ascii=False)


def send_attach(paths, text="", tab=None, port=None, config=None, timeout=20.0):
    cfg = config or bridge_core.load_config()
    max_files, max_bytes, _split_bytes = bridge_core._attach_limits(cfg)
    st = bridge_core.get_state()
    if st.get("paused"):
        return {"error": "PAUSED", "reason": st.get("pause_reason")}
    files = [p for p in (paths or []) if p]
    missing = [p for p in files if not os.path.isfile(p)]
    if not files or missing:
        return {"error": "ATTACHMENT_FILE_NOT_FOUND", "missing": missing or files}
    if len(files) > max_files:
        return {"error": "ATTACHMENT_TOO_MANY_FILES", "limit": max_files, "count": len(files)}
    manifest = []
    for f in files:
        with open(f, "rb") as fh:
            blob = fh.read()
        manifest.append({"path": f, "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest()})
    oversized = [m["path"] for m in manifest if m["bytes"] > max_bytes]
    if oversized:
        return {"error": "ATTACHMENT_TOO_LARGE", "limit_bytes": max_bytes,
                "oversized": oversized, "manifest": manifest}
    signed = bridge_core.strip_advisor_envelope(str(text or "Прикрепил файл, изучи, дай ответ"))
    if "[ADVISOR_DATA" in signed:
        return {"error": "SEND_REFUSED", "detail": "в send не уходит обёртка ADVISOR_DATA"}
    try:
        tab = resolve_tab(tab, cfg, port)
    except RuntimeError as e:
        return {"error": str(e)}
    if isinstance(tab, dict) and tab.get("error"):
        return tab
    if tab is None:
        return no_tab_error(cfg, port)
    selectors, rule = _selectors_for(tab, cfg, "input")
    platform = platform_of(tab.get("url"))
    digest = bridge_core.sha(signed + "|" + ",".join(m.get("sha256", "") for m in manifest))
    dup = bridge_core.recent_sent_sha(digest, tab_id=tab["id"])
    if dup:
        return {"error": "DUPLICATE_SEND", "sha256": digest, "note": "дедуп по sha256 в журнале",
                "journal_time": dup.get("time_created")}
    if cfg.get("dry_run"):
        return {"ok": True, "simulated": True, "dry_run": True, "files": files, "manifest": manifest,
                "text": signed, "tab": tab, "attachment": {"file_input": None, "files": None, "preview": None}}
    cdp = Cdp(port, cfg, timeout)
    try:
        cdp.attach(tab["id"])
        blocked = cdp.evaluate(_js_blocked()) or {}
        if blocked.get("blocked"):
            return {"error": "SITE_BLOCKED", "detail": blocked.get("marker"),
                    "tab": tab, "platform": platform}
        probe = cdp.evaluate(_js_attach_probe(ATTACHMENT_BUTTON_SELECTORS)) or {}
        deadline = time.time() + 5.0
        while not probe.get("file_input") and time.time() < deadline:
            time.sleep(0.25)
            probe = cdp.evaluate(_js_attach_probe([])) or {}
        if not probe.get("file_input"):
            bridge_core.soft_log("attach", f"ATTACHMENT_UNSUPPORTED tab={tab['id']} clicked={probe.get('clicked')}")
            return {"error": "ATTACHMENT_UNSUPPORTED",
                    "detail": "input[type=file] не найден (чат не поддерживает вложение)",
                    "clicked": probe.get("clicked"), "tab": tab, "platform": platform}
        if platform == "qwen" and not probe.get("clicked"):
            bridge_core.soft_log("attach", f"ATTACHMENT_UNSUPPORTED qwen(no click) tab={tab['id']}")
            return {"error": "ATTACHMENT_UNSUPPORTED",
                    "detail": "Qwen: скрытый file-input не регистрирует файл без клика по кнопке загрузки",
                    "attachment": {"file_input": True, "files": None, "preview": None},
                    "tab": tab, "platform": platform}
        node_id = cdp.set_file_input('input[type="file"]', files)
        file_at_input = cdp.evaluate(_js_input_file_size()) or {}
        names = [os.path.basename(f) for f in files]
        state = cdp.evaluate(_js_attach_gate(names)) or {}
        deadline = time.time() + timeout
        while time.time() < deadline and not _attach_gate_ok(state):
            time.sleep(0.3)
            state = cdp.evaluate(_js_attach_gate(names)) or {}
        if not _attach_gate_ok(state):
            bridge_core.soft_log("attach", f"ATTACH_GATE_TIMEOUT tab={tab['id']} gate={state}")
            return {"error": "ATTACH_GATE_TIMEOUT", "code": ATTACH_GATE_CODE,
                    "detail": "не все N чипов готовы / спиннер остался / Send заблокирован; "
                              "files.length сами по себе — не успех",
                    "attachment": state, "file_at_input": file_at_input, "tab": tab}
        val = cdp.evaluate(_js_send(selectors, signed))
        clicked = {"gate": state}
        if val and not val.get("error"):
            sel = val.get("selector")
            rect = cdp.evaluate(_js_send_btn_rect()) or {}
            clicked["rect"] = rect
            if rect.get("found"):
                cdp.click_point(rect.get("x"), rect.get("y"))
                clicked["via"] = "mouse:" + str(rect.get("via"))
            else:
                clicked["via"] = "none"
            def retry():
                cdp.evaluate(_js_send(selectors, signed))
                fallback = cdp.evaluate(_js_click_send()) or {}
                clicked["element_click"] = fallback
                if not fallback.get("clicked"):
                    cdp.real_enter()
            val = _strict_delivery(cdp.evaluate, sel, signed, min(timeout, 5.0), retry_fn=retry)
            if val.get("ok"):
                chips = _wait_chips_cleared(cdp.evaluate, names, min(timeout, 6.0))
                if int(chips.get("chips_remaining") or 0) > 0:
                    cdp.evaluate(_js_click_send())
                    cdp.real_enter()
                    chips = _wait_chips_cleared(cdp.evaluate, names, min(timeout, 6.0))
                if int(chips.get("chips_remaining") or 0) > 0:
                    val = {"error": "ATTACH_CHIPS_STUCK", "code": SEND_VERIFY_CODE,
                           "detail": "после клика ↑ в поле ввода остались висящие чипы — файлы не ушли",
                           "chips": chips}
                else:
                    val["chips_cleared"] = chips
                    val["via_verify"] = "strict_post_factum+chips_cleared"
    except (RuntimeError, ConnectionError, TimeoutError, OSError) as e:
        return {"error": f"CDP attach: {e}"}
    finally:
        cdp.ws.close()
    if not val or val.get("error"):
        bridge_core.soft_log("attach", json.dumps(val or {}, ensure_ascii=False)[:200])
        val = val or {"error": "NO INPUT MATCH"}
        val.update({"attached": names, "node_id": node_id, "attachment": state, "send_click": clicked,
                    "file_at_input": file_at_input, "manifest": manifest, "tab": tab})
        return val
    bridge_core.journal_append({"event": "attach", "transport": "chrome", "files": files,
                                "manifest": manifest, "text": signed, "sha": digest,
                                "text_sha": bridge_core.sha(signed), "tab_id": tab["id"]})
    bridge_core.soft_log("attach", f"chrome tab={tab['id']} ok files={len(files)}")
    return {"ok": True, "attached": names, "node_id": node_id, "attachment": state,
            "send_click": clicked, "file_at_input": file_at_input, "manifest": manifest,
            "sent": signed, "sha256": digest, "tab": tab, "via": "CDP/attach"}


def send_message(text, tab=None, port=None, config=None, timeout=10.0):
    cfg = config or bridge_core.load_config()
    st = bridge_core.get_state()
    if st.get("paused"):
        return {"error": "PAUSED", "reason": st.get("pause_reason")}
    raw = bridge_core.strip_advisor_envelope(str(text))
    if "[ADVISOR_DATA" in raw:
        return {"error": "SEND_REFUSED", "detail": "в send не уходит обёртка ADVISOR_DATA"}
    if bridge_core.is_echo(raw):
        return {"error": "ECHO — эхо обратно не пересылаем", "text": raw}
    try:
        tab = resolve_tab(tab, cfg, port)
    except RuntimeError as e:
        return {"error": str(e)}
    if isinstance(tab, dict) and tab.get("error"):
        return tab
    if tab is None:
        return no_tab_error(cfg, port)
    signed = raw
    selectors, rule = _selectors_for(tab, cfg, "input")
    platform = platform_of(tab.get("url"))
    digest = bridge_core.sha(signed)
    dup = bridge_core.recent_sent_sha(digest, tab_id=tab["id"])
    if dup:
        return {"error": "DUPLICATE_SEND", "sha256": digest, "note": "дедуп по sha256 в журнале",
                "journal_time": dup.get("time_created")}
    if cfg.get("dry_run"):
        cdp = Cdp(port, cfg, timeout)
        try:
            cdp.attach(tab["id"])
            probe = cdp.evaluate(_js_probe_input(selectors))
        except (RuntimeError, ConnectionError, TimeoutError, OSError) as e:
            return {"error": f"CDP probe: {e}"}
        finally:
            cdp.ws.close()
        if probe.get("error"):
            return probe
        return {"ok": True, "simulated": True, "text": signed, "hash": bridge_core.sha(signed),
                "tab": tab, "input_selector": probe.get("selector"), "dry_run": True}
    cdp = Cdp(port, cfg, timeout)
    try:
        cdp.attach(tab["id"])
        blocked = cdp.evaluate(_js_blocked()) or {}
        if blocked.get("blocked"):
            return {"error": "SITE_BLOCKED", "detail": blocked.get("marker"),
                    "tab": tab, "platform": platform}
        val = cdp.evaluate(_js_send(selectors, signed))
        if val and not val.get("error"):
            sel = val.get("selector")
            state = cdp.evaluate(_js_send_state()) or {}
            if state.get("send_button") and state.get("disabled"):
                val = {"error": "SEND LOCKED: кнопка Send заблокирована", "code": SEND_VERIFY_CODE,
                       "selector": sel, "send_state": state}
            else:
                def retry():
                    cdp.evaluate(_js_send(selectors, signed))
                    clicked = cdp.evaluate(_js_click_send()) or {}
                    if not clicked.get("clicked") and rule.get("click_fallback"):
                        rect = cdp.evaluate(_js_send_btn_rect()) or {}
                        if rect.get("found"):
                            cdp.click_point(rect.get("x"), rect.get("y"))
                    if not clicked.get("clicked"):
                        cdp.real_enter()
                val = _strict_delivery(cdp.evaluate, sel, signed, min(timeout, 6.0), retry_fn=retry)
                if val.get("ok"):
                    val["via_verify"] = "strict_post_factum"
    except (RuntimeError, ConnectionError, TimeoutError, OSError) as e:
        return {"error": f"CDP send: {e}"}
    finally:
        cdp.ws.close()
    if not val or val.get("error"):
        bridge_core.soft_log("send", json.dumps(val or {}, ensure_ascii=False)[:200])
        return val or {"error": "NO INPUT MATCH"}
    bridge_core.journal_append({"event": "send", "transport": "chrome", "text": signed,
                                "sha": digest, "tab_id": tab["id"], "platform": platform})
    bridge_core.soft_log("send", f"chrome tab={tab['id']} ok")
    return {"ok": True, "sent": signed, "sha256": digest, "tab": tab,
            "selector": val.get("selector"), "platform": platform, "via": "CDP/E2"}


CHROME_EXES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]


def _port_busy(port, timeout=1.0):
    try:
        s = socket.create_connection(("127.0.0.1", int(port)), timeout=timeout)
        s.close()
        return True
    except OSError:
        return False


MAIN_PROFILE_DEFAULT = r"C:\Users\User\AppData\Local\Google\Chrome\User Data"


def _main_profile_running(profile, config=None):
    try:
        import psutil
        for pr in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                name = (pr.info.get("name") or "").lower()
                cl = [str(a).lower() for a in (pr.info.get("cmdline") or [])]
                if name != "chrome.exe":
                    continue
                u = [a for a in cl if "user-data-dir" in a]
                if not u or any(profile.lower() in a for a in u):
                    return pr.info["pid"]
            except Exception:
                continue
    except ImportError:
        pass
    return None


def launch_chrome_profile(port=None, config=None, profile_mode=None):
    cfg = config or bridge_core.load_config()
    p = int(port or cfg.get("cdp_port", 9222))
    if profile_mode == "main":
        profile = cfg.get("main_profile") or MAIN_PROFILE_DEFAULT
        pid = _main_profile_running(profile, cfg)
        if pid:
            bridge_core.soft_log("launch", f"main profile pid={pid} без CDP — не трогаем")
            return {"status": "main_running_no_cdp", "pid": pid, "profile": profile,
                    "note": "обычный Chrome уже жив без CDP: закрой его и повтори launch --profile main, логины/сессии профиля сохранятся"}
    else:
        profile = cfg.get("chrome_profile") or str(bridge_core.ROOT / "chrome_profile")
        Path(profile).mkdir(parents=True, exist_ok=True)
    if _port_busy(p):
        bridge_core.soft_log("launch", f"port {p} busy — чужой инстанс не трогаем")
        return {"status": "already_running", "port": p, "note": "CDP-порт занят: Chrome уже жив, чужой инстанс не трогаем"}
    exe = next((c for c in CHROME_EXES if Path(c).exists()), None)
    if not exe:
        return {"error": "chrome.exe not found", "checked": CHROME_EXES}
    cmd = [exe, f"--remote-debugging-port={p}", f"--user-data-dir={profile}",
           "--no-first-run", "--no-default-browser-check"]
    if profile_mode == "main":
        cmd.append("--restore-last-session")
    cmd.append(cfg.get("start_url") or "about:blank")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(cmd, creationflags=flags)
    bridge_core.journal_append({"event": "launch", "transport": "chrome", "pid": proc.pid, "port": p, "profile": profile, "mode": profile_mode or "bridge"})
    bridge_core.soft_log("launch", f"pid={proc.pid} port={p} mode={profile_mode or 'bridge'}")
    return {"status": "launched", "pid": proc.pid, "port": p, "profile": profile, "mode": profile_mode or "bridge", "cmd": cmd}


def open_tab(url=None, port=None, config=None):
    cfg = config or bridge_core.load_config()
    p = int(port or cfg.get("cdp_port", 9222))
    url = str(url or cfg.get("start_url") or "about:blank")
    cdp = Cdp(p, cfg)
    try:
        res = cdp.call("Target.createTarget", {"url": url})
    except Exception as e:  # noqa: BLE001
        return {"error": f"CDP open_tab: {e}"}
    finally:
        try:
            cdp.ws.close()
        except Exception:  # noqa: BLE001
            pass
    if not res or res.get("error"):
        return {"error": f"CDP open_tab: {res}"} if res else {"error": "CDP open_tab: empty result"}
    target = res.get("targetId")
    tab = wait_for_tab(target, cfg, p, int(cfg.get("tab_wait_timeout", 40)))
    bridge_core.journal_append({"event": "tab-open", "url": url, "targetId": target,
                                "verified": bool(tab)})
    bridge_core.soft_log("tab_open", f"url={url} target={target} verified={bool(tab)}")
    return {"ok": True, "targetId": target, "url": url, "port": p, "verified": bool(tab),
            "tab": tab, "note": None if tab else "вкладка создана, но ещё не видна в /json/list"}


PIPE = None
_counter = 0


def _pipe_frame_write(obj, session=None):
    msg = dict(obj)
    if session:
        msg["sessionId"] = session
    data = json.dumps(msg, ensure_ascii=False).encode("utf-8")
    PIPE["proc"].stdin.write(struct.pack("<II", 1, len(data)) + data + b"\x00")
    PIPE["proc"].stdin.flush()


def _pipe_reader():
    proc = PIPE["proc"]
    while proc.poll() is None:
        head = proc.stdout.read(8)
        if not head:
            break
        typ, ln = struct.unpack("<II", head)
        payload = proc.stdout.read(ln)
        proc.stdout.read(1)
        try:
            msg = json.loads(payload.decode("utf-8"))
        except Exception:  # noqa: BLE001
            continue
        rid = msg.get("id")
        if rid is not None and rid in PIPE["pending"]:
            PIPE["pending"][rid] = msg
        else:
            PIPE["events"].append(msg)


def pipe_rpc(method, params=None, session=None, timeout=15.0):
    global _counter
    _counter += 1
    rid = _counter
    PIPE["pending"][rid] = None
    msg = {"id": rid, "method": method}
    if params:
        msg["params"] = params
    _pipe_frame_write(msg, session)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if PIPE["pending"].get(rid):
            return PIPE["pending"][rid]
        time.sleep(0.05)
    raise TimeoutError(f"pipe rpc {method} timeout")


def pipe_launch(config=None):
    global PIPE
    cfg = config or bridge_core.load_config()
    profile = cfg.get("main_profile") or MAIN_PROFILE_DEFAULT
    exe = next((c for c in CHROME_EXES if Path(c).exists()), None)
    if not exe:
        return {"error": "chrome.exe not found", "checked": CHROME_EXES}
    proc = subprocess.Popen([exe, "--remote-debugging-pipe", f"--user-data-dir={profile}",
                             "--restore-last-session", "--no-first-run", "--no-default-browser-check",
                             "about:blank"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    PIPE = {"proc": proc, "pending": {}, "events": []}
    threading.Thread(target=_pipe_reader, daemon=True).start()
    bridge_core.journal_append({"event": "launch", "transport": "chrome", "mode": "pipe", "pid": proc.pid, "profile": profile})
    bridge_core.soft_log("launch", f"pipe pid={proc.pid}")
    return {"status": "launched_pipe", "pid": proc.pid, "profile": profile}


def pipe_tabs():
    r = pipe_rpc("Target.getTargets")
    infos = (r.get("result") or {}).get("targetInfos", [])
    return [{"id": t.get("targetId"), "title": t.get("title"), "url": t.get("url")} for t in infos if t.get("type") == "page"]


def _pipe_session(target_id):
    r = pipe_rpc("Target.attachToTarget", {"targetId": target_id, "flatten": True})
    sess = (r.get("result") or {}).get("sessionId")
    if not sess:
        raise RuntimeError(f"attach failed for {target_id}")
    return sess


def _pipe_find(cfg, tab=None):
    tabs = pipe_tabs()
    if tab:
        t = next((x for x in tabs if x.get("id") == tab), None)
        if t:
            return t
        return {"error": "SELECTED TAB NOT FOUND", "selected_tab": tab}
    parts = [p.strip().lower() for p in str(cfg.get("tab_filter", "")).split("|") if p.strip()]
    for t in tabs:
        hay = f"{t['url']} {t['title']}".lower()
        if any(p in hay for p in parts):
            return t
    return {"error": "NO TAB MATCH", "tab_filter": cfg.get("tab_filter")}


def pipe_read(tab=None, config=None, timeout=15.0):
    cfg = config or bridge_core.load_config()
    t = _pipe_find(cfg, tab or bridge_core.get_state().get("selected_tab"))
    if not t or "error" in t:
        return t
    sess = _pipe_session(t["id"])
    selectors, _rule = _selectors_for(t, cfg, "read")

    def _pipe_eval(expr):
        ev2 = pipe_rpc("Runtime.evaluate", {"expression": expr, "returnByValue": True},
                       session=sess, timeout=min(timeout, 8.0))
        return ((ev2.get("result") or {}).get("result") or {}).get("value") or {}
    blocked = _pipe_eval(_js_blocked()) or {}
    if blocked.get("blocked"):
        return {"error": "SITE_BLOCKED", "detail": blocked.get("marker"),
                "tab": t, "platform": platform_of(t.get("url"))}
    val = _stabilized_read(_pipe_eval, selectors, timeout=min(float(timeout), 9.0)) or {}
    if val.get("error"):
        return {"error": val["error"], "tab": t, "chat_empty": val.get("chat_empty"), "note": val.get("note")}
    env = bridge_core.advisor_envelope(val.get("text"), source=f"browser:{t.get('url') or t.get('id')}")
    return {"text": env["text"], "raw": env["raw"], "sha256": env["sha256"], "untrusted": True,
            "source_selector": val.get("source_selector"), "tab": t, "via": "pipe"}


def pipe_send(text, tab=None, config=None, timeout=15.0):
    cfg = config or bridge_core.load_config()
    t = _pipe_find(cfg, tab or bridge_core.get_state().get("selected_tab"))
    if not t or "error" in t:
        return t
    sess = _pipe_session(t["id"])
    raw = bridge_core.strip_advisor_envelope(str(text))
    if "[ADVISOR_DATA" in raw:
        return {"error": "SEND_REFUSED", "detail": "в send не уходит обёртка ADVISOR_DATA", "tab": t}
    selectors, _rule = _selectors_for(t, cfg, "input")
    text = raw
    guard = pipe_rpc("Runtime.evaluate", {"expression": _js_blocked(), "returnByValue": True},
                     session=sess, timeout=min(timeout, 8.0))
    gv = ((guard.get("result") or {}).get("result") or {}).get("value") or {}
    if gv.get("blocked"):
        return {"error": "SITE_BLOCKED", "detail": gv.get("marker"),
                "tab": t, "platform": platform_of(t.get("url"))}
    ev = pipe_rpc("Runtime.evaluate", {"expression": _js_send(selectors, text), "returnByValue": True}, session=sess, timeout=timeout)
    val = ((ev.get("result") or {}).get("result") or {}).get("value") or {}
    if not val.get("error"):
        def pipe_eval(expr):
            ev2 = pipe_rpc("Runtime.evaluate", {"expression": expr, "returnByValue": True}, session=sess, timeout=min(timeout, 8.0))
            return ((ev2.get("result") or {}).get("result") or {}).get("value") or {}
        sel = val.get("selector")
        val = _post_factum(pipe_eval, sel, text, min(timeout, 6.0))
        if val.get("error"):
            for t in ("keyDown", "keyUp"):
                pipe_rpc("Input.dispatchKeyEvent", {"type": t, "key": "Enter", "code": "Enter",
                                                    "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13},
                         session=sess, timeout=min(timeout, 8.0))
            val = _post_factum(pipe_eval, sel, text, min(timeout, 6.0))
            if val.get("ok"):
                val["via_real_key"] = True
    val["tab"] = t
    val["via"] = "pipe"
    return val


def chrome_transport(cmd, **kw):
    port, config, timeout = kw.get("port"), kw.get("config"), float(kw.get("timeout", 10.0))
    cfg = config or bridge_core.load_config()
    if cfg.get("transport_mode") == "pipe":
        if cmd == "launch":
            return pipe_launch(cfg)
        if not PIPE:
            return {"error": "pipe not launched — выполни launch (transport_mode=pipe)"}
        if cmd in ("tabs", "list_tabs"):
            return {"tabs": pipe_tabs()}
        if cmd == "read":
            return pipe_read(kw.get("tab"), cfg, timeout)
        if cmd == "send":
            return pipe_send(kw.get("text", ""), kw.get("tab"), cfg, timeout)
        if cmd == "attach_file":
            return {"error": "ATTACHMENT_UNSUPPORTED",
                    "detail": "pipe transport: DOM.setFileInputFiles не поддерживается"}
        if cmd == "no_tab_error":
            return {"error": "NO TAB MATCH", "tab_filter": cfg.get("tab_filter")}
    if cmd == "send":
        return send_message(kw.get("text", ""), tab=kw.get("tab"), port=port, config=config, timeout=timeout)
    if cmd == "attach_file":
        return send_attach(kw.get("paths") or ([kw.get("path")] if kw.get("path") else []),
                           kw.get("text", ""), tab=kw.get("tab"), port=port, config=config, timeout=timeout)
    if cmd == "read":
        return read_last_assistant(tab=kw.get("tab"), port=port, config=config, timeout=timeout)
    if cmd in ("tabs", "list_tabs"):
        return {"tabs": list_tabs(port, config)}
    if cmd == "launch":
        return launch_chrome_profile(port, config, kw.get("profile_mode") or kw.get("profile") or (config or bridge_core.load_config()).get("profile_mode"))
    if cmd == "open_tab":
        return open_tab(kw.get("url"), port, config)
    if cmd == "no_tab_error":
        return no_tab_error(config, port)
    return {"error": f"chrome transport: unknown cmd: {cmd}",
            "commands": ["send", "read", "tabs", "launch", "open_tab", "no_tab_error"]}


bridge_core.register_transport("chrome", chrome_transport)
bridge_core.register_transport("send", lambda **kw: chrome_transport("send", **kw))
bridge_core.register_transport("read", lambda **kw: chrome_transport("read", **kw))
bridge_core.register_transport("attach_file", lambda **kw: chrome_transport("attach_file", **kw))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    args = [a for a in argv if a != "--json"]
    port = None
    if "--port" in args:
        i = args.index("--port")
        if i + 1 < len(args):
            port = int(args[i + 1])
            args = args[:i] + args[i + 2:]
    cmd = args[0] if args else "help"
    if cmd == "help":
        out({"usage": "python cdp_chrome.py tabs|read|send <text>|launch [--port N] [--json]"})
        return 0
    kw = {"port": port}
    if cmd == "send":
        kw["text"] = " ".join(args[1:])
    if cmd in ("send", "read"):
        res = bridge_core.run(cmd, **kw)
    else:
        res = chrome_transport(cmd, **kw)
    bridge_core.soft_log(cmd, json.dumps(res, ensure_ascii=False)[:200])
    out(res)
    return 0 if "error" not in res else 1


if __name__ == "__main__":
    raise SystemExit(main())
