# tests/test_gitignore_db.py — guard: данные/fixtures .db не должны попадать в git (CULTURE §0).
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = ["tests/fixtures/kilo_test.db", "tests/fixtures/kilo_synth.db", "recon_kilo_db.out",
           "__pycache__/", "api/", "chrome_profile/", "chrome_profile_main", "tests/_acceptance_http.txt"]
FAILED = []
for p in PATTERNS:
    r = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", p], timeout=20)
    ok = r.returncode == 0
    print(("[OK] " if ok else "[FAIL] ") + p)
    if not ok:
        FAILED.append(p)
if FAILED:
    print("FAILED: " + "; ".join(FAILED))
    raise SystemExit(1)
print("GITIGNORE GUARD OK")
raise SystemExit(0)
