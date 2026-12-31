# -*- coding: utf-8 -*-
"""Guard: данные/fixtures .db не должны попадать в git (CULTURE §0).
Без git-команд: сверка паттернов по содержимому .gitignore (read-only, fnmatch)."""
import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = ["tests/fixtures/kilo_test.db", "tests/fixtures/kilo_synth.db", "recon_kilo_db.out",
           "__pycache__/", "api/", "chrome_profile/", "chrome_profile_main",
           "tests/_acceptance_http.txt", "*.db"]


def _covered(lines, p):
    if p in lines:
        return True
    base = p.rstrip("/")
    folder = base.split("/")[0]
    if folder in lines:
        return True
    for l in lines:
        if fnmatch.fnmatch(p, l) or fnmatch.fnmatch(p, l.rstrip("/")):
            return True
        if fnmatch.fnmatch(Path(p).name, l):
            return True
    return False


def test_gitignore_patterns_cover_data():
    text = (ROOT / ".gitignore").read_text(encoding="utf-8-sig")
    lines = {l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#")}
    missing = [p for p in PATTERNS if not _covered(lines, p)]
    assert not missing, f"нет покрытия в .gitignore: {missing}"


if __name__ == "__main__":
    test_gitignore_patterns_cover_data()
    print("GITIGNORE GUARD OK")
