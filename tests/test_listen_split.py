"""Прослушка, «Разделить таблицу»: похожие фамилии — в одной части, ничего не потеряно, исходник не тронут."""
import os
import random
import time

import openpyxl

from conftest import md5
from core.listen_similar import listen_similar_find
from core.listen_split import listen_split_rows

SIM = [('Мырзагазы', 'Мырзағазы', 'Мирзагазы'), ('Умит', 'Үмит'), ('Асанов', 'Әсанов'), ('Иванов', 'Иванова')]
FAR = ['Громов', 'Шевцова', 'Петренко', 'Лебедева', 'Нурланбек', 'Жукова', 'Титов', 'Ким', 'Байжанов', 'Соколова', 'Орлов']


def test_similar_stay_together_any_order():
    base = [x for g in SIM for x in g] + FAR
    for seed in range(20):
        names = base[:]
        random.Random(seed).shuffle(names)
        for n in (2, 3, 5):
            parts, torn = listen_split_rows([names], n)
            assert sorted(i for p in parts for i in p) == list(range(len(names))) and not torn
            where = {names[i]: k for k, p in enumerate(parts) for i in p}
            for i, x in enumerate(names):                              # то же правило, что у блока «Похожие фамилии»
                assert all(where[names[j]] == where[x] for j, _p in listen_similar_find(x, names, i))


def test_second_language_links_too():
    ru, kz = ['Громов', 'Титов', 'Жукова', 'Ким'], ['Үмит', 'Байжанов', 'Соколова', 'Умит']
    parts, torn = listen_split_rows([ru, kz], 2)
    assert not torn and next(p for p in parts if 0 in p) == next(p for p in parts if 3 in p)


def test_long_chain_is_cut_but_twins_kept():
    """Случайные короткие слова сливаются в длинные цепочки: части всё равно примерно равны, одинаковые по звучанию — вместе."""
    rnd = random.Random(1)
    syl = ['ма', 'ра', 'са', 'та', 'на', 'ба', 'ка', 'ла']
    names = sorted({''.join(rnd.choice(syl) for _ in range(4)) + 'ов' for _ in range(1500)})
    names += [x.replace('а', 'ә') for x in names[:300]]
    t = time.time()
    parts, torn = listen_split_rows([names], 4)
    assert time.time() - t < 30
    assert sorted(i for p in parts for i in p) == list(range(len(names)))
    assert len(parts) == 4 and max(map(len, parts)) < 1.5 * len(names) / 4
    where = {i: k for k, p in enumerate(parts) for i in p}
    m = len(names) - 300
    assert all(where[k] == where[m + k] for k in range(300)) and torn  # разведённые пары честно в отчёте


def test_split_files(api, dialog, tmp_path):
    xl = tmp_path / 'Фамилии.xlsx'
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['№', 'Фамилия', 'Отдел'])
    names = ['Умит', 'Громов', 'Асанов', 'Титов', 'Ким', 'Жукова', 'Үмит', 'Әсанов']
    for k, x in enumerate(names, 1):
        ws.append([k, x, f'отдел {k}'])
    wb.save(xl)
    before = md5(str(xl))
    dialog(str(xl))
    r = api.listen_pick_table()
    assert [x["name"] for x in r["rows"]] == names                      # «Фамилия» — шапка, не строка
    r = api.listen_split_table(2, str(tmp_path))
    assert r["ok"] and sum(r["parts"]) == 8 and len(r["parts"]) == 2 and not r["torn"] and not r["no_name"], r
    got, files = [], sorted(os.listdir(r["dir"]))
    assert files == ['Фамилии — часть 1.xlsx', 'Фамилии — часть 2.xlsx']
    for f in files:
        grid = list(openpyxl.load_workbook(os.path.join(r["dir"], f)).active.iter_rows(values_only=True))
        assert grid[0] == ('№', 'Фамилия', 'Отдел')
        part = [x[1] for x in grid[1:]]
        assert ('Умит' in part) == ('Үмит' in part) and ('Асанов' in part) == ('Әсанов' in part)
        got += grid[1:]
        dialog(os.path.join(r["dir"], f))                               # часть открывается в Прослушке
        assert [x["name"] for x in api.listen_pick_table()["rows"]] == part
    assert sorted(got) == [(k, x, f'отдел {k}') for k, x in enumerate(names, 1)] and md5(str(xl)) == before
    dialog(str(xl))
    api.listen_pick_table()
    assert api.listen_split_table(2, str(tmp_path))["dir"] != r["dir"]  # второй раз — новая папка
    assert api.listen_split_table(1).get("error") and api.listen_split_table('x').get("error")
