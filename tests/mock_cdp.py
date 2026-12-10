# tests/mock_cdp.py - mock CDP server (stdlib only): HTTP /json/list, /json/version + minimal RFC-6455 WS on port 11522.
# Real Chrome is NOT touched. Console prints are ASCII-only.
import base64, hashlib, json, socket, sys
from urllib.parse import urlparse

PORT = 11522
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
TAB = {"id": "mock-tab-0001", "title": "Mock Chat (E2)", "url": "https://chat.qwen.ai/mock-chat", "type": "page"}


def mock_eval(expr):
    if "cleared:" in expr:
        return {"cleared": True, "message_found": True}
    if "querySelectorAll" in expr:
        return {"text": "MOCK E2: last assistant answer (mock DOM)", "source_selector": '[data-test-id="response-message"] [MOCK]'}
    if "activeElement" in expr:
        return {"ok": True, "selector": "textarea [MOCK]", "focused": True, "sent": True}
    return {"error": "MOCK: unknown expression"}


def read_exact(conn, buf, n):
    while len(buf) < n:
        chunk = conn.recv(65536)
        if not chunk:
            raise ConnectionError("peer closed")
        buf.extend(chunk)
    out = bytes(buf[:n])
    del buf[:n]
    return out


def http_res(conn, obj):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\n"
                 b"Content-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)


def send_frame(conn, payload):
    n = len(payload)
    head = bytearray([0x81])
    if n < 126:
        head.append(n)
    elif n < 65536:
        head.append(126)
        head += n.to_bytes(2, "big")
    else:
        head.append(127)
        head += n.to_bytes(8, "big")
    conn.sendall(bytes(head) + payload)


def recv_frame(conn, buf):
    b0, b1 = read_exact(conn, buf, 2)
    opcode, masked = b0 & 0x0F, b1 & 0x80
    n = b1 & 0x7F
    if n == 126:
        n = int.from_bytes(read_exact(conn, buf, 2), "big")
    elif n == 127:
        n = int.from_bytes(read_exact(conn, buf, 8), "big")
    mask = read_exact(conn, buf, 4) if masked else None
    payload = read_exact(conn, buf, n)
    if mask:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return opcode, payload


def ws_loop(conn, head, buf):
    key = ""
    for line in head.decode("ascii", "replace").split("\r\n")[1:]:
        if line.lower().startswith("sec-websocket-key:"):
            key = line.split(":", 1)[1].strip()
    accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
    conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                 b"Sec-WebSocket-Accept: " + accept.encode() + b"\r\n\r\n")
    print(f"MOCK OK: handshake, key={key}", flush=True)
    while True:
        opcode, payload = recv_frame(conn, buf)
        if opcode == 8:
            send_frame(conn, b"")
            print("MOCK OK: close frame", flush=True)
            return
        if opcode not in (1, 2):
            continue
        msg = json.loads(payload.decode("utf-8"))
        rid, method = msg.get("id"), msg.get("method")
        sid = msg.get("sessionId")
        if method == "Target.attachToTarget":
            assert msg.get("params", {}).get("flatten") is True, "flatten must be true"
            resp = {"id": rid, "result": {"targetId": TAB["id"], "sessionId": "mock-session-1"}}
        elif method == "Runtime.enable":
            resp = {"id": rid, "result": {}}
        elif method == "Runtime.evaluate":
            val = mock_eval(msg.get("params", {}).get("expression", ""))
            resp = {"id": rid, "result": {"result": {"type": "object", "value": val}}}
        else:
            resp = {"id": rid, "error": {"message": f"mock: method not implemented: {method}"}}
        if sid:
            resp["sessionId"] = sid
        send_frame(conn, json.dumps(resp, ensure_ascii=False).encode("utf-8"))
        print(f"MOCK OK: {method}", flush=True)


def handle(conn):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(65536)
        if not chunk:
            return
        data += chunk
    head, rest = data.split(b"\r\n\r\n", 1)
    line = head.decode("ascii", "replace").split("\r\n")[0]
    path = urlparse(line.split(" ")[1] if " " in line else "/").path
    if b"upgrade" in head.lower() and b"websocket" in head.lower():
        ws_loop(conn, head, bytearray(rest))
    elif path == "/json/list":
        http_res(conn, [TAB])
        print("MOCK OK: GET /json/list", flush=True)
    elif path == "/json/version":
        http_res(conn, {"Browser": "MockCDP/E2", "webSocketDebuggerUrl": f"ws://127.0.0.1:{PORT}/devtools/mock-browser"})
        print("MOCK OK: GET /json/version", flush=True)
    else:
        http_res(conn, {"error": f"mock: unknown path {path}"})


def main():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", PORT))
    srv.listen(8)
    print(f"MOCK READY port={PORT}", flush=True)
    while True:
        conn, _ = srv.accept()
        try:
            handle(conn)
        except ConnectionError as e:
            print(f"MOCK: {e}", flush=True)
        finally:
            conn.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
