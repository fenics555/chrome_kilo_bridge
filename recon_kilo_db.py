import sqlite3, os, json, sys

DB = r"C:\Users\User\.local\share\kilo\kilo.db"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recon_kilo_db.out")

con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
cur = con.cursor()

lines = []
def L(s):
    lines.append(s)
    print(s)
tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
L("TABLES: " + ", ".join(tables))
for t in tables:
    try:
        n = cur.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        cols = [c[1] for c in cur.execute(f"PRAGMA table_info({t})").fetchall()]
        L(f"{t}: rows={n} cols={','.join(cols)}")
    except Exception as e:
        L(f"{t}: ERR {e}")

scols = [c[1] for c in cur.execute("PRAGMA table_info(session)").fetchall()]
srt = "time_updated" if "time_updated" in scols else ("updated" if "updated" in scols else scols[0])
try:
    roots = cur.execute(f"SELECT id, title FROM session WHERE parent_id IS NULL ORDER BY {srt} DESC LIMIT 5").fetchall()
    L("ROOT SESSIONS: " + json.dumps([[r[0], r[1]] for r in roots], ensure_ascii=False))
except Exception as e:
    L("session query ERR: " + str(e))
    roots = []

if roots:
    sid = roots[0][0]
    try:
        parts = cur.execute("SELECT COUNT(*) FROM part WHERE session_id=?", (sid,)).fetchone()[0]
        L(f"PARTS in root session {sid}: {parts}")
        kinds = {}
        for (data,) in cur.execute("SELECT data FROM part WHERE session_id=? ORDER BY time_created DESC LIMIT 200", (sid,)):
            try:
                d = json.loads(data)
                k = d.get("type", "?")
                kinds[k] = kinds.get(k, 0) + 1
                if k == "step-finish":
                    L("LAST STEP-FINISH: " + json.dumps(d, ensure_ascii=False)[:500])
                    break
            except Exception:
                pass
        L("PART KINDS (last 200 parts): " + json.dumps(kinds))
    except Exception as e:
        L("part query ERR: " + str(e))

with open(OUT, "w", encoding="utf-8") as f:
    f.write("\n".join(lines))
print("OK, wrote", OUT)
