# chrome_kilo_bridge — генератор build.json (V1 версионность моста, ТЗ 31.12.2026).
# Детерминированно: повторный запуск даёт идентичный build.json, кроме поля build (UTC timestamp).
import hashlib, json, os, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION_PATH = ROOT / "VERSION"
BUILD_PATH = ROOT / "build.json"
TRACKED = ["bridge_core.py", "ext_transport.py",
           "extension/background.js", "extension/content.js", "extension/manifest.json"]


def sha_file(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:  # noqa: BLE001
        return ""


def ext_build(base=None):
    """SHA-256 concatenation содержимого extension/* (sorted by name) — первые 12 hex."""
    folder = (Path(base) if base else ROOT) / "extension"
    h = hashlib.sha256()
    try:
        for f in sorted(folder.iterdir()):
            if f.is_file():
                h.update(f.read_bytes())
    except OSError:  # noqa: BLE001
        return ""
    return h.hexdigest()[:12]


def sync_manifest_version(base=None):
    """V2 (ТЗ 31.12.2026): manifest.json version := VERSION. Атомарно: tmp -> os.replace,
    UTF-8 без BOM; manifest.json остаётся в TRACKED. Идемпотентно: без расхождений — не пишем."""
    base = Path(base) if base else ROOT
    try:
        version = (base / "VERSION").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):  # noqa: BLE001
        return "unknown"
    man = base / "extension" / "manifest.json"
    try:
        raw = man.read_text(encoding="utf-8")
        old = str(json.loads(raw).get("version") or "")
    except (OSError, UnicodeError, ValueError):  # noqa: BLE001
        return version
    if old == version:
        return version
    new = raw.replace('"version": "%s"' % old, '"version": "%s"' % version, 1)
    if new == raw:
        return version
    tmp = man.parent / (man.name + ".tmp")
    tmp.write_text(new, encoding="utf-8")
    os.replace(tmp, man)
    return version


def read_prev_build(base=None):
    """Прошлый build.json — база для VERSION_STALE; нет/битый -> {} (не падать)."""
    base = Path(base) if base else ROOT
    try:
        obj = json.loads((base / BUILD_PATH.name).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):  # noqa: BLE001
        return {}
    return obj if isinstance(obj, dict) else {}


def version_stale(prev, obj):
    """VERSION_STALE: VERSION относительно прошлого build.json не изменился,
    но sha трекнутых файлов изменились -> warn-поле. Первый build / без расхождения -> None."""
    if not isinstance(prev, dict) or not prev:
        return None
    if str(prev.get("version") or "") != str(obj.get("version") or ""):
        return None
    recorded = prev.get("files") or {}
    changed = sorted(rel for rel, digest in (obj.get("files") or {}).items()
                     if str(recorded.get(rel) or "") != digest)
    if not changed:
        return None
    return {"marker": "VERSION_STALE", "version": obj.get("version"), "changed": changed}


def stale_warn_line(stale):
    """Warn-строка в лог сборки (маркер VERSION_STALE)."""
    if not stale:
        return ""
    return "warn VERSION_STALE: version=%s не изменён относительно прошлого build.json, " \
           "sha изменились: %s" % (stale.get("version"), ", ".join(stale.get("changed") or []))


def git_field(args, base=None):
    try:
        p = subprocess.run(["git"] + list(args), cwd=str(base or ROOT),
                           capture_output=True, timeout=10)
        if p.returncode == 0:
            return p.stdout.decode("utf-8", "replace").strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def git_dirty(base=None):
    """porcelain без build.json: build.json сам не делает dirty; dirty = другие трекнутые файлы."""
    raw = git_field(["status", "--porcelain"], base)
    return any((line.split(" ", 1)[1] if " " in line else "") != "build.json"
               for line in raw.splitlines())


def build_object(base=None, timestamp=None):
    base = Path(base) if base else ROOT
    try:
        version = (base / "VERSION").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):  # noqa: BLE001
        version = "unknown"
    files = {rel: sha_file(base / rel) for rel in TRACKED}
    obj = {
        "version": version or "unknown",
        "files": files,
        "ext_build": ext_build(base),
        "git_commit": git_field(["rev-parse", "HEAD"], base) or "unknown",
        "git_branch": git_field(["branch", "--show-current"], base) or "unknown",
        "git_dirty": git_dirty(base),
        "build": timestamp or datetime.now(timezone.utc).isoformat(),
    }
    stale = version_stale(read_prev_build(base), obj)
    if stale:
        obj["VERSION_STALE"] = stale
    return obj


def write_build(obj, base=None):
    """Атомарно: tmp -> os.replace; UTF-8 без BOM, ensure_ascii=False."""
    base = Path(base) if base else ROOT
    tmp = base / (BUILD_PATH.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, base / BUILD_PATH.name)
    return base / BUILD_PATH.name


def main(argv=None):
    ext_ver = sync_manifest_version()
    obj = build_object()
    out = write_build(obj)
    print("build.json: version=%s ext_version=%s ext_build=%s git=%s dirty=%s files=%d -> %s"
          % (obj["version"], ext_ver, obj["ext_build"], obj["git_commit"][:7] or "unknown",
             str(obj["git_dirty"]).lower(), len(obj["files"]), out))
    stale = obj.get("VERSION_STALE")
    if stale:
        print(stale_warn_line(stale))
    return 0


if __name__ == "__main__":
    sys.exit(main())
