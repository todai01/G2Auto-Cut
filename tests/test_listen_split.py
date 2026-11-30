"""Прослушка: разбивка имён между сотрудниками (поровну, по папкам), «открыть свою часть», финальная папка части."""
import json
import os

import openpyxl
import pytest

from conftest import wav


def _table(tmp_path, n, two_lang=False):
    xl = tmp_path / 'имена.xlsx'
    wb = openpyxl.Workbook()
    ws = wb.active
    if two_lang:
        ws.append(['ru', 'kz'])
    for i in range(n):
        ws.append([f'Имя{i + 1}', f'Ат{i + 1}'] if two_lang else [f'Имя{i + 1}'])
    wb.save(xl)
    return str(xl)


def names_of(path):
    ws = openpyxl.load_workbook(path).active
    return [r[0] for r in ws.iter_rows(values_only=True)][1:]


def test_sizes_equal_with_remainder(api):
    assert api.listen_split_sizes(10, 3) == [4, 3, 3]
    assert api.listen_split_sizes(3000, 8) == [375] * 8
    assert api.listen_split_sizes(2, 5) == [1, 1]                      # людей больше, чем имён


def test_split_info_and_make_partition_is_complete(api, dialog, tmp_path):
    api.listen_mode('var')
    assert api.listen_split_info().get("error")                         # таблицы ещё нет
    dialog(_table(tmp_path, 10))
    api.listen_pick_table()
    assert api.listen_split_info() == {"total": 10, "suggest": 1}
    root = tmp_path / 'части'
    root.mkdir()
    assert api.listen_split_make(['Айдар', '']).get("error")            # у части нет имени
    dialog(str(root))
    r = api.listen_split_make(['Айдар', 'Иван / Петров', 'Мария'])
    assert r["ok"] and [p["n"] for p in r["parts"]] == [4, 3, 3]
    seen = []
    for p in r["parts"]:
        meta = json.load(open(os.path.join(p["folder"], 'часть.json'), encoding='utf-8'))
        assert meta["n"] == p["n"] and meta["total"] == 10
        seen += names_of(os.path.join(p["folder"], 'имена.xlsx'))
    assert seen == [f'Имя{i}' for i in range(1, 11)]                    # все имена, по порядку, без повторов и потерь
    assert sorted(os.listdir(str(root))) == ['01_Айдар', '02_Иван _ Петров', '03_Мария', 'Разбивка.xlsx']
    assert openpyxl.load_workbook(str(root / 'Разбивка.xlsx')).active.max_row == 4
    dialog(str(root))
    assert api.listen_split_make(['Айдар']).get("error")                # «01_Айдар» уже есть — не затираем


def test_split_two_languages_keeps_both_columns(api, dialog, tmp_path):
    api.listen_mode('var')
    dialog(_table(tmp_path, 4, two_lang=True))
    api.listen_pick_table()
    root = tmp_path / 'р'
    root.mkdir()
    dialog(str(root))
    r = api.listen_split_make(['А', 'Б'])
    ws = openpyxl.load_workbook(os.path.join(r["parts"][1]["folder"], 'имена.xlsx')).active
    assert [list(x) for x in ws.iter_rows(values_only=True)] == [['ru', 'kz'], ['Имя3', 'Ат3'], ['Имя4', 'Ат4']]


def test_open_part_then_final_folder_only_ready(api, dialog, tmp_path):
    """Сотрудник открывает свою часть → записи пишутся в её папку → «Финальная папка» берёт только сохранённые."""
    api.listen_mode('var')
    dialog(_table(tmp_path, 6))
    api.listen_pick_table()
    root = tmp_path / 'части'
    root.mkdir()
    dialog(str(root))
    r = api.listen_split_make(['Айдар', 'Иван'])
    mine = r["parts"][1]["folder"]
    dialog(str(tmp_path / 'пусто'))
    os.makedirs(str(tmp_path / 'пусто'))
    assert api.listen_open_part().get("error")                          # нет «имена.xlsx»
    dialog(mine)
    st = api.listen_open_part()
    assert [x["name"] for x in st["rows"]] == ['Имя4', 'Имя5', 'Имя6'] and st["part"]["who"] == 'Иван'
    assert st["folder"] == mine and st["qmark"] and st["autosynth"]
    for n in ('Имя4', 'Имя5'):                                           # две записи положили в папку части
        wav(os.path.join(mine, n + '.wav'), 'имя')
    api._listen_scan()
    k = next(i for i, x in enumerate(api.listen_state()["rows"]) if x["name"] == 'Имя4')
    meta = api._listen_meta(api.listen_state()["rows"][k]["path"])
    os.makedirs(os.path.dirname(meta), exist_ok=True)
    open(meta, 'w').write('{}')                                          # Имя4 — «Сохранить» нажато
    out = tmp_path / 'сдача'
    out.mkdir()
    dialog(str(out))
    ex = api.listen_export('done')
    assert ex["copied"] == 1 and ex["todo"] == 1 and ex["missing"] == 1
    assert sorted(os.listdir(ex["dest"])) == ['Имя4.wav'] and os.path.basename(ex["dest"]) == '02_Иван_финал'
    dialog(mine)                                                         # финал внутри папки части не мешает повторному открытию
    shutil_dest = os.path.join(mine, '02_Иван_финал')
    os.makedirs(shutil_dest)
    wav(os.path.join(shutil_dest, 'Имя6.wav'), 'имя')
    api.listen_open_part()
    api._listen_scan()
    assert next(x for x in api.listen_state()["rows"] if x["name"] == 'Имя6')["path"] is None
