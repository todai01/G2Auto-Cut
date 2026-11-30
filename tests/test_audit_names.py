"""Аудит: таблица — просто список имён (как в Прослушке), папка — аудио с этими именами."""
import os

import openpyxl

from conftest import wav


def _xl(path, rows, head=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    if head:
        ws.append(head)
    for r in rows:
        ws.append(r if isinstance(r, list) else [r])
    wb.save(path)
    return str(path)


def test_audit_names_list_found_missing_extra(api, tmp_path):
    xl = _xl(tmp_path / 'имена.xlsx', ['Динара', 'Азамат', 'Айдана', 'Руслан', 'Динара', 'Елена'])
    folder = tmp_path / 'аудио'
    for n in ('Динара', 'азамат', 'Руслан', 'Посторонний'):               # регистр не важен; одно имя — лишнее
        wav(str(folder / (n + '.wav')), n)
    wav(str(folder / 'sub' / 'Елена.wav'), 'елена')                       # в подпапке — тоже находится
    r = api._audit_studio(str(folder), xl)
    assert not r.get("error"), r
    g = r["groups"][0]
    assert g["section"] == "Имена" and g["total"] == 5 and g["found"] == 4 and g["missing"] == 1      # «Динара» дважды — одно имя
    assert [m["text"] for m in r["missing"]] == ['Айдана']
    assert [e["filename"] for e in r["extra"]] == ['Посторонний.wav']


def test_audit_names_two_language_columns(api, tmp_path):
    xl = _xl(tmp_path / 'имена.xlsx', [['Дина', 'Дина'], ['Айдана', 'Айдана']], head=['ru', 'kz'])
    folder = tmp_path / 'аудио'
    wav(str(folder / 'ru' / 'Дина.wav'), 'дина')
    exp = api._audit_names_expected(xl, str(folder))
    assert [(e[2], e[4]) for e in exp] == [('ph_ru', 'Дина'), ('ph_ru', 'Айдана'), ('ph_kz', 'Дина'), ('ph_kz', 'Айдана')]


def test_audit_empty_table_still_error(api, tmp_path):
    xl = _xl(tmp_path / 'пусто.xlsx', [])
    (tmp_path / 'а').mkdir()
    assert api._audit_studio(str(tmp_path / 'а'), xl).get("error")
