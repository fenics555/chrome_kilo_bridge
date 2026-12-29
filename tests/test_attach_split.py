# -*- coding: utf-8 -*-
"""Мини-тест вложений (Вариант А): лимиты 20 файлов / 50 МБ, текстовый сплит по строкам
только для текста >50 КБ, бинарники (PDF и т.п.) идут сырыми без нарезки.
Изолированно, без живого моста/сети: только bridge_core._attach_validate/_split_text_file."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge_core  # noqa: E402


def main():
    tmp = ROOT / "tests" / "_tmp_split"
    tmp.mkdir(exist_ok=True)
    made = []

    # Новые лимиты в едином конфиге
    assert bridge_core.ATTACH_MAX_FILES == 20, bridge_core.ATTACH_MAX_FILES
    assert bridge_core.ATTACH_MAX_FILE_BYTES == 50 * 1024 * 1024, bridge_core.ATTACH_MAX_FILE_BYTES
    assert bridge_core.ATTACH_TEXT_SPLIT_BYTES == 50 * 1024, bridge_core.ATTACH_TEXT_SPLIT_BYTES

    # (а) текст 70 КБ -> сплит по строкам на части <=50 КБ
    text = "".join("line %04d %s\n" % (i, "x" * 50) for i in range(1200))
    src = tmp / "big70k.txt"
    src.write_text(text, encoding="utf-8")
    made.append(src)
    assert src.stat().st_size > 70 * 1024, src.stat().st_size
    files, split, err = bridge_core._attach_validate([str(src)])
    assert err is None, err
    assert len(files) >= 2, files
    for f in files:
        assert pathlib.Path(f).stat().st_size <= 50 * 1024, (f, pathlib.Path(f).stat().st_size)
        made.append(pathlib.Path(f))
    total = sum(pathlib.Path(f).stat().st_size for f in files)
    assert total == src.stat().st_size, (total, src.stat().st_size)
    for f in files[:-1]:
        assert pathlib.Path(f).read_text(encoding="utf-8").endswith("\n"), f

    # (б) PDF 435 КБ (бинарный) -> сырым без сплита
    pdf = tmp / "card.pdf"
    pdf.write_bytes(bytes(range(1, 256)) * 1710)  # ~436 КБ, не UTF-8
    made.append(pdf)
    assert pdf.stat().st_size > 400 * 1024, pdf.stat().st_size
    files_pdf, split_pdf, err_pdf = bridge_core._attach_validate([str(pdf)])
    assert err_pdf is None, err_pdf
    assert files_pdf == [str(pdf)], files_pdf
    assert split_pdf == [], split_pdf

    # (в) пачка из 6+ файлов проходит (<=20)
    batch = []
    for i in range(6):
        p = tmp / ("small_%d.txt" % i)
        p.write_text("small %d\n" % i, encoding="utf-8")
        made.append(p)
        batch.append(str(p))
    files_batch, split_batch, err_batch = bridge_core._attach_validate(batch)
    assert err_batch is None, err_batch
    assert len(files_batch) == 6, files_batch
    assert split_batch == [], split_batch

    # (г) превышение числа файлов -> отказ по лимиту 20
    many = [str(tmp / ("small_%d.txt" % (i % 6))) for i in range(21)]
    _, _, err_many = bridge_core._attach_validate(many)
    assert err_many and err_many.get("error") == "ATTACHMENT_TOO_MANY_FILES", err_many
    assert err_many.get("limit") == 20, err_many

    for p in made:
        try:
            pathlib.Path(p).unlink()
        except OSError:
            pass
    print("[OK] limits 20/50MB, text_split_parts=%d, pdf_raw=%s, batch=%d, too_many=%s"
          % (len(files), files_pdf == [str(pdf)], len(files_batch), err_many.get("error")))


if __name__ == "__main__":
    main()
