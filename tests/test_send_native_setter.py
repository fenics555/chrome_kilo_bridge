# tests/test_send_native_setter.py — guard: send использует native value-setter и пост-фактум.
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _checks():
    src = (ROOT / "cdp_chrome.py").read_text(encoding="utf-8")
    core = (ROOT / "bridge_core.py").read_text(encoding="utf-8")
    return [
        ("native setter", "Object.getOwnPropertyDescriptor(proto,'value').set" in src),
        ("input+change", "new Event('input'" in src and "new Event('change'" in src),
        ("post-factum", "NO POST-FACTUM" in src),
        ("post-factum outside input", "el.contains(e)" in src),
        ("real key fallback", "Input.dispatchKeyEvent" in src and "via_real_key" in src),
        ("send_file", "send_file" in core and "def cmd_send_file" in core),
        ("deepseek selectors", ".ds-assistant-message-main-content" in core and ".ds-markdown" in core),
        ("qwen selectors", ".response-message-content" in core and ".custom-qwen-markdown" in core
         and ".chat-response-message" not in core.split('"dom_selectors": [', 1)[1].split("]", 1)[0]),
        ("google ai selectors", ".uMrZF" in core and ".sJ0xEf" not in core),
        ("platform rules", "PLATFORM_SELECTORS" in src and "platform_of" in src),
        ("gigachat platform", "gigachat" in src and "MessageItem-styled__AssistantContent" in src),
        ("alice platform", '"alice"' in src and "MessageBubble-Container_type_text" in src),
        ("kimi platform", '"kimi"' in src and "chat-input-editor" in src),
        ("longcat platform", '"longcat"' in src and "v-chat-assistant-message" in src),
        ("blocked guard", "_js_blocked" in src and "SITE_BLOCKED" in src
         and "app-unavailable-in-region" in src),
        ("dedup per tab", 'recent_sent_sha(digest, tab_id=tab["id"])' in src),
        ("read stabilization", "_stabilized_read" in src and "_looks_unfinished" in src),
        ("no bridge prefix in send", "signed = raw" in src and "BRIDGE_SIGNATURE + str(text" not in src),
        ("dedup by sha256", "recent_sent_sha" in core and "DUPLICATE_SEND" in src),
        ("advisor wrapper never sent", "strip_advisor_envelope" in src and "SEND_REFUSED" in src),
        ("real attach", "DOM.setFileInputFiles" in src and "ATTACHMENT_UNSUPPORTED" in src),
        ("attach manifest", "sha256" in src and "\"bytes\"" in src),
        ("send_files", "\"send_files\": cmd_send_files" in core and "def cmd_send_files" in core),
    ]


def test_send_native_setter_contract():
    failed = [name for name, ok in _checks() if not ok]
    assert not failed, "FAILED: " + "; ".join(failed)


if __name__ == "__main__":
    for name, ok in _checks():
        print(("[OK] " if ok else "[FAIL] ") + name)
    raise SystemExit(0)
