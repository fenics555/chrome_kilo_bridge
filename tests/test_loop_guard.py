# -*- coding: utf-8 -*-
# E4-тест: echo-детектор + счётчик повторов (анти-петля §4.7). Вывод зелёный.
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402
from bridge_daemon import LoopGuard  # noqa: E402

GREEN, RED, OFF = "\033[32m", "\033[31m", "\033[0m"
FAILED = 0
TOTAL = 0


def emit(s):
    sys.stdout.buffer.write((s + "\n").encode("utf-8"))


def check(name, cond, evidence=""):
    global FAILED, TOTAL
    TOTAL += 1
    if cond:
        emit(f"{GREEN}[OK]{OFF} {name}" + (f" -> {evidence}" if evidence else ""))
    else:
        FAILED += 1
        emit(f"{RED}[FAIL]{OFF} {name}" + (f" -> {evidence}" if evidence else ""))


def main():
    check("is_echo — эхо моста", bridge_core.is_echo("[BRIDGE:] эхо"), "True")
    check("is_echo — обычный текст", not bridge_core.is_echo("обычный текст"), "False")
    check("detect_question — явный вопрос", bridge_core.detect_question("подтвердите, готов?"), "True")
    check("detect_question — утверждение", not bridge_core.detect_question("просто утверждение"), "False")

    g = LoopGuard()
    a1, a2 = g.text("сообщение А"), g.text("сообщение А")
    check("тот же хеш дважды -> guard на 2-м", a1["action"] == "pass" and a2["action"] == "guard",
          f"{a1['action']} -> {a2['action']}")
    check("разный хеш не фейит", g.text("сообщение Б")["action"] == "pass")

    g2 = LoopGuard()
    b1, b2 = g2.failure("read timeout"), g2.failure("read timeout")
    check("тот же провал дважды -> guard", b1["action"] == "pass" and b2["action"] == "guard",
          f"{b1['action']} -> {b2['action']}")
    check("разный провал не фейит", g2.failure("другой провал")["action"] == "pass")

    g3 = LoopGuard()
    e1, e2 = g3.text("[BRIDGE:] эхо"), g3.text("[BRIDGE:] эхо")
    check("эхо: 1-й skip, 2-й тот же хеш -> guard", e1["action"] == "skip" and e2["action"] == "guard",
          f"{e1['action']} -> {e2['action']}")

    emit(f"{GREEN if not FAILED else RED}[ИТОГ]{OFF} {TOTAL - FAILED}/{TOTAL} зелёных, FAILED={FAILED}")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
