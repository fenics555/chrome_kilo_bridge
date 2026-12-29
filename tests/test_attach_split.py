# -*- coding: utf-8 -*-
"""Мини-тест (а): авто-сплит файла 70 КБ на части ≤50 КБ по границе строки.
Изолированно, без живого моста/сети: только bridge_core._attach_validate/_split_text_file."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402

def main():
    tmp = ROOT / "tests" / "_tmp_split"
    tmp.mkdir(exist_ok=True)
    text = "".join("line %04d %s\n" % (i, "x" * 50) for i in range(1200))
    src = tmp / "big70k.txt"
    src.write_text(text, encoding="utf-8")
    assert src.stat().st_size > 70 * 1024, src.stat().st_size
    files, split, err = bridge_core._attach_validate([str(src)])
    assert err is None, err
    assert len(files) >= 2, files
    for f in files:
        assert pathlib.Path(f).stat().st_size <= 50 * 1024, (f, pathlib.Path(f).stat().st_size)
    total = sum(pathlib.Path(f).stat().st_size for f in files)
    assert total == src.stat().st_size, (total, src.stat().st_size)
    for f in files[:-1]:
        assert pathlib.Path(f).read_text(encoding="utf-8").endswith("\n"), f
    binf = tmp / "big70k.bin"
    binf.write_bytes(bytes(range(1, 256)) * 280)
    _, _, err2 = bridge_core._attach_validate([str(binf)])
    assert err2 and err2.get("error") == "ATTACH_FILE_TOO_LARGE", err2
    assert bridge_core.ATTACH_MAX_FILE_BYTES == 50 * 1024
    for f in files:
        pathlib.Path(f).unlink(missing_ok=True)
    binf.unlink(missing_ok=True)
    src.unlink(missing_ok=True)
    print("[OK] split: parts=%d <=50K, total=%d, binary_reject=%s" % (len(files), total, err2.get("error")))

if __name__ == "__main__":
    main()
