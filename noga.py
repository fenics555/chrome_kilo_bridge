import sqlite3, json, os

DB = r"C:\Users\User\.local\share\kilo\kilo.db"
LIMIT = 262144
CFG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge_session.json")

con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
cur = con.cursor()

if os.path.exists(CFG):
    sid = json.load(open(CFG, encoding="utf-8")).get("session_id")
else:
    sid = cur.execute("SELECT id FROM session WHERE parent_id IS NULL ORDER BY time_created DESC LIMIT 1").fetchone()[0]
row = cur.execute("SELECT data FROM part WHERE session_id=? AND json_extract(data,'$.type')='step-finish' ORDER BY time_created DESC LIMIT 1", (sid,)).fetchone()
d = json.loads(row[0])
tk = d.get("tokens", {})
used = tk.get("input", 0) + (tk.get("cache") or {}).get("read", 0)
den = (d.get("limit") or {}).get("context") or LIMIT
pct = used * 100.0 / den
KR = r"D:\AI\tools\agent\loop_watch\key_rule.json"
band = None
if os.path.exists(KR):
    bands = json.load(open(KR, encoding="utf-8")).get("bands", {})
    band = bands.get("ge_262144") if den >= 262144 else bands.get("le_131072")
if band:
    print(f"session={sid} used={used} limit={den} pct={pct:.1f} downshift {band['downshift']}% / стоп {band['stop']}%")
else:
    print(f"session={sid} used={used} limit={den} pct={pct:.1f}")
