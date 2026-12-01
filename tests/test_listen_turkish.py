"""Прослушка: турецкие имена — таблица в несколько столбцов (по строкам слева направо), поиск записи с ı / İ, язык синтеза."""
import json
import os

import openpyxl

from conftest import wav
from core.listen_mode import listen_norm, listen_tr_title, listen_is_turkish

ROWS = [('BERİTAN', 'GÜZELERGENE', 'KADİR'), ('FAHRİYE', 'AZHAR', 'KAĞAN'), ('GÜLSEHER', 'DOKUMACİ', 'NERGİS'),
        ('ABDULHAKİM', 'ÇELER', 'NİSA'), ('AYTUNÇ', 'YURTTAŞ', 'HÜLYA'), ('ÇAĞIL', 'YUKA', 'NAZ'),
        ('NAZ', 'YUKA', 'ŞAMİL')]                                   # повторы: «YUKA», «NAZ»


def _table(tmp_path, rows=ROWS, heads=('<firstname>', '<surname>', '<patronymic>')):
    xl = tmp_path / 'турецкие.xlsx'
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(heads))
    for r in rows:
        ws.append(list(r))
    wb.save(xl)
    return str(xl)


def test_norm_and_title():
    assert listen_norm('KADIR') == listen_norm('Kadır') == listen_norm('KADİR') == listen_norm('kadir.wav')
    assert listen_tr_title('AYTUNÇ') == 'Aytunç' and listen_tr_title('KADIR') == 'Kadır' and listen_tr_title('İLKAY') == 'İlkay'
    assert listen_tr_title('ÖZKAN KIRANÇ') == 'Özkan Kıranç' and listen_tr_title('McDonald') == 'McDonald'
    assert listen_is_turkish(['ŞİFA', 'ÇETİN', 'AĞA']) and not listen_is_turkish(['Гизат', 'Айдар', 'Мария'])


def test_grid_order_row_by_row_left_to_right(api, dialog, tmp_path):
    api.listen_mode('var')
    dialog(_table(tmp_path))
    r = api.listen_pick_table()
    assert not r.get("error"), r
    names = [x["name"] for x in r["rows"]]
    assert names[:6] == ['BERİTAN', 'GÜZELERGENE', 'KADİR', 'FAHRİYE', 'AZHAR', 'KAĞAN']        # A2, B2, C2, A3, B3, C3
    assert r["tr"] and r["grid"]["labels"] == ['Имя', 'Фамилия', 'Отчество'] and r["dups"] == 2     # YUKA и NAZ — один раз
    assert [(x["gr"], x["gc"]) for x in r["rows"][:4]] == [(2, 0), (2, 1), (2, 2), (3, 0)]
    assert r["rows"][0]["say"] == 'Beritan' and r["voice"] and 'турец' in r["voice"]["label"]
    assert api._listen_synth_lang('ru') == 'tr'


def test_records_found_with_dotless_i(api, dialog, tmp_path):
    api.listen_mode('var')
    rec = tmp_path / 'записи'
    rec.mkdir()
    wav(str(rec / 'Kadır.wav'))
    wav(str(rec / 'Aytunç.wav'))
    api._listen_set_folder(str(rec))
    dialog(_table(tmp_path))
    r = api.listen_pick_table()
    got = {x["name"]: x["file"] for x in r["rows"] if x["path"]}
    assert got == {'KADİR': 'Kadır.wav', 'AYTUNÇ': 'Aytunç.wav'}
    t = api.listen_totals()
    assert t["all"][2] == len(r["rows"])                              # один язык — каждая строка считается один раз


def test_other_tables_unchanged(api, dialog, tmp_path):
    api.listen_mode('var')
    dialog(_table(tmp_path, rows=[('Айдар', 'Серик'), ('Мария', 'Иван')], heads=('<firstname>', '<surname>')))
    r = api.listen_pick_table()
    assert not r.get("tr") and not r.get("grid")                      # русские имена — прежнее чтение (один столбец)


def test_split_keeps_grid(api, dialog, tmp_path):
    api.listen_mode('var')
    dialog(_table(tmp_path))
    r = api.listen_pick_table()
    root = tmp_path / 'части'
    root.mkdir()
    dialog(str(root))
    res = api.listen_split_make(['А', 'Б'])
    assert res["ok"]
    seen = []
    for p in res["parts"]:
        ws = openpyxl.load_workbook(os.path.join(p["folder"], 'имена.xlsx')).active
        rows = list(ws.iter_rows(values_only=True))
        assert rows[0] == ('<firstname>', '<surname>', '<patronymic>')
        seen += [v for row in rows[1:] for v in row if v]
    assert seen == [x["name"] for x in r["rows"]]
