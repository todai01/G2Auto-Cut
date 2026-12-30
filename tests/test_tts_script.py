"""Книга сценария (скелет + ТТС) в Студии: цельные и переменные фразы, прослушивание во фразе, запись одного языка из двух."""
import json
import os

import harness
import openpyxl
import pytest
from pydub import AudioSegment

from conftest import snapshot, wav
from core import tts_script as S
from core.tts_flow import parse_tts_workbook
from test_var_phrases import TTS_KZ, TTS_RU, book

EXTRA_RU = [('Ваш заказ', 'ord_ru_two_1'), ('в пункте', 'ord_ru_two_2'), ('Заберите его до пятницы.', 'ord_ru_two_3'),   # та же фраза ещё раз
            ('Это вы?', 'ord_ru_q'), ('Готов', 'ord_ru_gotov'), ('До свидания!', 'ord_ru_bye'), ('До свидания!', 'ord_ru_bye')]


@pytest.fixture
def table(tmp_path, monkeypatch):
    monkeypatch.setattr(S, 'VP_FILE', str(tmp_path / 'state.json'))
    path = book(tmp_path / 'с.xlsx')
    wb = openpyxl.load_workbook(path)
    for t, n in EXTRA_RU:
        wb['ТТС рус'].append(['', t, n])
    wb.save(path)
    return path


def test_script_split(table):
    got = parse_tts_workbook(table)["phrase_sheets"]
    assert len(got) == 1                                                   # один список — не спрашиваем «какой лист»
    sh = got[0]
    U = {u["name"]: u for u in sh["units"]}
    assert len(sh["units"]) == len(TTS_RU) + len(TTS_KZ) + len(EXTRA_RU) - 1 and [u["id"] for u in sh["units"]] == list(range(len(U)))
    whole = {n for n, u in U.items() if u["kind"] == 'phrase'}
    assert whole == {'ord_ru_hi_1', 'ord_ru_srok_2', 'ord_ru_q', 'ord_ru_bye'}      # «Это вы?» со знаком — цельная
    old = sh["chains"][U['ord_ru_old_9']["chain"]]                                   # «в пункте» под другим названием — кусочек
    assert old["parts"] == [U['ord_ru_old_9']["id"]] and [x.get("var") for x in old["seq"]] == [None, 'nomer', None, 'gorod', None]
    a, b, c = (U[f'ord_ru_da_1_{k}'] for k in (1, 2, 3))
    assert [x["role"] for x in (a, b, c)] == ['start', 'start_2', 'end']
    assert (a["var_after"], b["var_before"], b["var_after"], c["var_before"]) == ('nomer', 'nomer', 'gorod', 'gorod')
    assert U['ord_ru_who_2']["role"] == 'end' and U['ord_ru_who_2']["var_before"] == 'imya'
    assert U['ord_kz_da_1_1']["lang"] == 'kz'
    ch = {c["name"]: c for c in sh["chains"]}
    assert [x.get("var") or sh["units"][x["unit"]]["name"] for x in ch['ord_ru_two']["seq"]] == \
        ['ord_ru_two_1', 'nomer', 'ord_ru_two_2', 'gorod', 'ord_ru_two_3']
    s = sh["script"]
    assert s["whole"] == 4 and s["whole"] + s["pieces"] == len(U) and s["chains"] == 6 and s["langs"]["kz"] == {"whole": 0, "pieces": 2, "chains": 1}
    assert [m["text"] for m in s["miss"]] == ['дней, не продлевается']


def test_plain_tables_stay_as_were(tmp_path):
    wb = openpyxl.Workbook()                                               # лист «ТТС RU» с тегами и лист без шапки (A — текст, B — имя)
    ws = wb.active
    ws.title = 'ТТС RU'
    ws.append(['<phrase>', '<name_phrase>'])
    ws.append(['Привет', 'hi_1'])
    ws = wb.create_sheet('tts_kz')
    ws.append(['Сәлем', 'kz_1'])
    wb.save(tmp_path / 'a.xlsx')
    assert [s["title"] for s in parse_tts_workbook(str(tmp_path / 'a.xlsx'))["phrase_sheets"]] == ['ТТС RU', 'tts_kz']


@pytest.fixture
def st_script(api, table, tmp_path):
    """Проект: таблица загружена, у фразы «da_1» есть дубль начала и сохранённый конец."""
    a, wd = api, str(tmp_path / 'Проект')
    os.makedirs(os.path.join(wd, 'Чанки'))
    a._tts()["work_dir"] = wd
    r = a.tts_load_excel(table)
    assert r["loaded"] and r["script"]["chains"] == 6 and r["lang_auto"]
    U = {u["name"]: u for u in r["units"]}
    wav(os.path.join(wd, 'Чанки', '0001.wav'), 'начало')
    ms = len(AudioSegment.from_file(os.path.join(wd, 'Чанки', '0001.wav')))
    a._tts()["takes"].append({"file": os.path.join('Чанки', '0001.wav'), "start_ms": 0, "ms": ms, "orig": [0, ms], "raw": os.path.join(wd, 'Чанки', '0001.wav'),
                              "heard": 'ваш заказ', "chunk": 1, "unit": U['ord_ru_da_1_1']["id"], "score": 1.0, "status": 'ok'})
    wav(os.path.join(wd, 'Фразы_Переменные', 'ord_ru_da_1_3.wav'), 'конец')
    return a, wd, U


def test_play_inside_phrase(st_script, dialog, tmp_path):
    a, wd, U = st_script
    u = U['ord_ru_da_1_1']
    r = a.tts_phrase_play(u["chain"], u["id"], 0)
    ms = [m[1] for m in r["marks"]]
    assert r["playing"] and r["me"] == 0 and ms[0] > 0 and ms[1:4] == [0, 0, 0] and ms[4] > 0      # значения и середины нет — паузы
    root = tmp_path / 'переменные'
    for f in ('nomer/2.wav', 'nomer/10.wav', 'gorod/ru/а.wav', 'gorod/kz/б.wav'):
        wav(str(root / f), f)
    dialog(str(root))
    v = a.tts_var_root()
    assert v["vars"]["nomer"]["values"]["ru"] == ['2', '10'] and v["vars"]["gorod"]["values"] == {"ru": ['а'], "kz": ['б']}
    assert v["vars"]["imya"]["sample"] == '' and set(v["dirs"]) == {'nomer', 'gorod'}
    r2 = a.tts_phrase_play(u["chain"], u["id"], 0, {"nomer": 1})
    assert abs(r2["marks"][1][1] - len(AudioSegment.from_file(str(root / 'nomer/10.wav')))) <= 2 and r2["marks"][3][1] > 0
    near = a.tts_phrase_play(u["chain"], u["id"], 0, None, True)                                  # только стык: кусочек и переменная
    assert [bool(m[1]) for m in near["marks"]] == [True, True, False, False, False] and near["duration"] < r2["duration"]
    w = a.tts_var_wave('nomer', 'ru', 1)
    assert abs(w["dur"] - r2["marks"][1][1]) <= 2 and abs(len(w["peaks"]) * w["bucket"] - w["dur"]) < 5 and max(w["peaks"]) <= 0.91
    assert a.tts_phrase_play(U['ord_kz_da_1_1']["chain"])["error"]                                # записей нет
    # выбор помнится: в проекте и для следующего проекта; убранное вручную само не возвращается
    assert a.tts_var_sample_set('nomer', None)["vars"]["nomer"]["sample"] == ''
    a._scr_match()
    assert not a.tts_var_samples()["vars"]["nomer"]["values"]["ru"]
    assert a.tts_var_sample_set('nomer', 'dir:nomer')["vars"]["nomer"]["sample"] == 'nomer'
    b = harness.Api()
    b.tts_load_excel(a._tts()["excel_path"])
    assert b.tts_var_samples()["vars"]["gorod"]["values"]["ru"] == ['а']


def test_old_table_replaced_by_script(api, table, tmp_path):
    """Раньше кусочки шли цельными фразами: дубли привязываются по названию, сохранённый файл переезжает к кусочкам."""
    a, wd = api, str(tmp_path / 'Проект')
    wb = openpyxl.Workbook()
    wb.active.append(['Ваш заказ', 'ord_ru_da_1_1'])
    wb.active.append(['Добрый день. Удобно говорить?', 'ord_ru_hi_1'])
    wb.save(tmp_path / 'old.xlsx')
    a._tts()["work_dir"] = wd
    os.makedirs(wd)
    a.tts_load_excel(str(tmp_path / 'old.xlsx'))
    a._tts()["takes"] = [{"file": f'Чанки/000{k + 1}.wav', "unit": k, "ms": 1, "start_ms": 0} for k in (0, 1)]
    for n in ('ord_ru_da_1_1', 'ord_ru_hi_1'):
        wav(os.path.join(wd, 'Проверенные', n + '.wav'), n)
    was = snapshot(wd)
    r = a.tts_load_excel(table)
    U = r["units"]
    assert [U[t["unit"]]["name"] for t in r["takes"]] == ['ord_ru_da_1_1', 'ord_ru_hi_1'] and r["moved"] == 1
    now = snapshot(wd)
    assert now['Фразы_Переменные/ord_ru_da_1_1.wav'] == was['Проверенные/ord_ru_da_1_1.wav'] and 'Проверенные/ord_ru_da_1_1.wav' not in now
    assert now['Проверенные/ord_ru_hi_1.wav'] == was['Проверенные/ord_ru_hi_1.wav']
    assert all(t["unit_saved"] for t in r["takes"])


def test_approve_piece_leaves_one_file(st_script):
    a, wd, U = st_script
    wav(os.path.join(wd, 'Проверенные', 'ord_ru_da_1_1.wav'), 'старое')
    assert next(u for u in a.tts_state()["units"] if u["name"] == 'ord_ru_da_1_1')["saved"]
    a.tts_approve(0)
    assert os.path.exists(os.path.join(wd, 'Фразы_Переменные', 'ord_ru_da_1_1.wav'))
    assert not os.path.exists(os.path.join(wd, 'Проверенные', 'ord_ru_da_1_1.wav')) and os.listdir(os.path.join(wd, '_Корзина'))
    with open(os.path.join(wd, 'tts_project.json'), encoding='utf-8') as f:
        assert json.load(f)["script"]["chains"] == 6


def test_second_language_recording_keeps_first(st_script, monkeypatch, tmp_path):
    """Запись KZ после RU: слушает одна модель, дубли RU и их файлы остаются, номера идут дальше."""
    a, wd, U = st_script
    ru = snapshot(os.path.join(wd, 'Чанки'))
    langs = []
    said = [u["text"] for u in a._tts()["units"] if u["lang"] == 'kz']

    def pack(model, items, language, *x, **k):
        return [[(w, .2 + i * .3, .4 + i * .3) for i, w in enumerate(said[it["index"]].split())] if it["index"] < len(said) else [] for it in items]
    monkeypatch.setattr(a, '_auto_check_model', lambda lg=None: (langs.append(lg), (object(), None))[1], raising=False)
    monkeypatch.setattr(a, '_tts_transcribe_pack', pack, raising=False)
    monkeypatch.setattr(a, '_audit_asr_samples', lambda seg: (seg, 2000, -10), raising=False)
    parts = [AudioSegment.from_file(wav(str(tmp_path / f'{k}.wav'), t + ' ' + t)) for k, t in enumerate(said)]
    raw = str(tmp_path / 'kz.wav')
    gap = AudioSegment.silent(1500, frame_rate=parts[0].frame_rate)
    (gap + parts[0] + gap + parts[1] + gap).export(raw, format='wav')
    assert a._tts_cut_and_check(raw, 'kz') == {"status": 'ok'}
    T = a._tts()["takes"]
    assert langs == ['kz'] and T[0]["unit"] == U['ord_ru_da_1_1']["id"] and len(T) > 1
    assert all(a._tts_take_lang(t) == 'kz' and t["chunk"] > 1 for t in T[1:])
    now = snapshot(os.path.join(wd, 'Чанки'))
    assert now['0001.wav'] == ru['0001.wav'] and all(os.path.exists(os.path.join(wd, t["file"])) for t in T)
    n = len(T)
    assert a._tts_cut_and_check(raw, 'kz') == {"status": 'ok'} and len(a._tts()["takes"]) == n        # заново — заменяются только KZ


def test_excel_progress_and_empty_tail(api, table, tmp_path, monkeypatch):
    """Чтение таблицы видно на экране: первый шаг — сразу, последний — «конец» (и при ошибке); пустые оформленные строки не читаются."""
    wb = openpyxl.load_workbook(table)
    fill = openpyxl.styles.PatternFill('solid', fgColor='FFFF00')
    for ws in wb.worksheets:
        ws.cell(30000, 5).fill = fill
    wb.save(tmp_path / 'хвост.xlsx')
    pushes, seen = [], []
    monkeypatch.setattr(api, '_tts_push', lambda p: pushes.append(p), raising=False)
    from core import var_phrases as V
    real = V.sheet_rows
    monkeypatch.setattr(V, 'sheet_rows', lambda ws: (lambda r: (seen.append(len(r)), r)[1])(real(ws)))
    r = api.tts_load_excel(str(tmp_path / 'хвост.xlsx'))
    assert r["script"]["chains"] == 6 and max(seen) < 40                    # каждый лист — один раз и без хвоста
    assert len(seen) == 4
    assert all(p["stage"] == 'excel' for p in pushes) and pushes[0]["file"] == 'хвост.xlsx' and pushes[-1] == {"stage": 'excel', "end": True}
    assert any('Читаю лист' in p.get("text", '') for p in pushes) and any('цельные' in p.get("text", '') and p["total"] for p in pushes)
    (tmp_path / 'битая.xlsx').write_bytes(b'x')
    assert api.tts_load_excel(str(tmp_path / 'битая.xlsx'))["error"] and pushes[-1] == {"stage": 'excel', "end": True}


@pytest.fixture
def grouped(table, tmp_path):
    """Лист ТТС как у пользователя: группы «Ответ робота» и «Ответы после сброса», одна строка без названия."""
    wb = openpyxl.load_workbook(table)
    for t, name in (('ТТС рус', 'Повторно звоним вам.'), ('ТТС каз', 'Қайта хабарласып тұрмыз.')):
        ws = wb[t]
        ws.append(['', 'Ответы после сброса', 'Название'])
        ws.append(['', name, 'ord_sbros_' + ('ru' if 'рус' in t else 'kz')])
        ws.append(['', 'Ответ после сброса', ''])
        ws.append(['', 'ОТВЕТ РОБОТА', 'название'])
    wb['ТТС рус'].append(['', 'Текст без названия', ''])
    path = tmp_path / 'группы.xlsx'
    wb.save(path)
    return str(path)


def test_total_is_all_named_rows_of_both_languages(grouped):
    sh = parse_tts_workbook(grouped)["phrase_sheets"][0]
    ru, kz = len(TTS_RU) + len(EXTRA_RU) - 1 + 1, len(TTS_KZ) + 1          # одна строка в EXTRA_RU повторена дословно
    s = sh["script"]
    assert s["count"] == [['ТТС рус', ru], ['ТТС каз', kz]] and len(sh["units"]) == ru + kz == s["whole"] + s["pieces"]
    texts = {u["text"].lower() for u in sh["units"]}
    assert not texts & {'ответ робота', 'ответы после сброса', 'ответ после сброса', 'текст без названия'}
    assert any('Без названия, не в счёт: 1' in w for w in s["warn"]) and any('один раз: 1' in w for w in s["warn"])


def test_old_project_is_recounted_on_open(api, grouped, tmp_path):
    """Проект, где разделители посчитаны фразами: при открытии таблица перечитывается, дубль остаётся при своей фразе."""
    a, wd = api, str(tmp_path / 'Проект')
    os.makedirs(os.path.join(wd, 'Чанки'))
    a._tts()["work_dir"] = wd
    U = a.tts_load_excel(grouped)["units"]
    n, uid = len(U), next(u["id"] for u in U if u["name"] == 'ord_kz_da_1_2')
    st = a._tts()
    head = {**U[0], "name": 'фраза_0001', "text": 'Ответ робота', "row": 1, "kind": 'phrase', "chain": None}
    st["units"] = [head] + [{**u, "id": u["id"] + 1} for u in st["units"]]   # как разобрала прежняя версия
    st["units"][0]["id"] = 0
    st["script"].pop("ver")
    wav(os.path.join(wd, 'Чанки', '0001.wav'), 'а')
    st["takes"] = [{"file": 'Чанки/0001.wav', "unit": uid + 1, "ms": 1, "start_ms": 0, "chunk": 1}]
    a._tts_save()
    r = a.tts_open_project(wd)
    assert len(r["units"]) == n and r["units"][r["takes"][0]["unit"]]["name"] == 'ord_kz_da_1_2' and r["script"]["ver"] == S.SCRIPT_VER


def test_home_strip_language_not_recorded_is_not_missing(st_script):
    from core.home import project_cells
    a, wd, U = st_script
    a._tts_save()
    cells = {n: c for _i, n, c in project_cells(wd)}
    assert cells['ord_ru_da_1_1'] == 'f' and cells['ord_ru_da_1_3'] == 's' and cells['ord_ru_bye'] == 'm' and cells['ord_kz_da_1_1'] == 'e'


def test_hidden_sheets_are_ignored_and_takes_return(api, grouped, tmp_path):
    """Скрытый старый лист TTS раздувал счёт и забирал дубли с тем же текстом: не читается, дубли возвращаются по тексту."""
    wb = openpyxl.load_workbook(grouped)
    ws = wb.create_sheet('TTS старый')
    ws.append(['', 'Ответ робота', 'Название'])
    ws.append(['', 'Добрый день. Удобно говорить?', 'old_hi_1'])
    ws.append(['', 'Этой фразы больше нет.', 'old_gone'])
    ws.append(['', 'Неразделённая фраза |<nomer>| целиком', 'old_var'])
    path = str(tmp_path / 'скрытый.xlsx')
    wb.save(path)
    a = api
    a._tts()["work_dir"] = str(tmp_path / 'П')
    os.makedirs(a._tts()["work_dir"])
    r = a.tts_load_excel(path)                                              # лист виден — читается
    U = {u["name"]: u["id"] for u in r["units"]}
    assert 'old_hi_1' in U and any('не разделено' in w and 'old_var' in w for w in r["script"]["warn"])
    a._tts()["takes"] = [{"file": f'Чанки/000{k}.wav', "unit": U[n], "ms": 1, "start_ms": 0, "approved": True}
                         for k, n in enumerate(('old_hi_1', 'old_gone', 'ord_ru_bye'), 1)]
    wb[ws.title].sheet_state = 'hidden'
    wb.save(path)
    r = a.tts_load_excel(path)
    names = {u["id"]: u["name"] for u in r["units"]}
    assert len(r["units"]) == len(U) - 3 and len(r["script"]["count"]) == 2
    assert [names.get(t["unit"]) for t in r["takes"]] == ['ord_ru_hi_1', None, 'ord_ru_bye']
    assert [t["approved"] for t in r["takes"]] == [False, True, True]
