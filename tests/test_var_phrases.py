"""«Фразы с переменными»: скелет (E, G) → уникальные фразы → кусочки в ТТС своего языка → файлы → дорожки. Тексты придуманные."""
import json
import os

import openpyxl
import pytest
from pydub import AudioSegment

from conftest import md5, snapshot, wav
from core import var_phrases as V

SKEL_RU = [('E', 'Добрый день. Удобно говорить?', ''),
           ('E', 'Ваш заказ |<nomer>| в пункте |<gorod>|. Заберите его до пятницы.', 'Снова здравствуйте. Ваш заказ |<nomer>|готов.'),
           ('E', 'Ваш  заказ |<nomer>|в пункте |<gorod>|. Заберите его до пятницы.', ''),          # дубль, другие пробелы
           ('E', '|<imya>|, это вы?', 'Срок хранения |< srok >| дней, не продлевается')]
TTS_RU = [('Добрый день. Удобно говорить?', 'ord_ru_hi_1'),
          ('в пункте', 'ord_ru_old_9'),                                                             # тот же текст, но из другой фразы
          ('Ваш заказ', 'ord_ru_da_1_1'), ('в пункте', 'ord_ru_da_1_2'), ('Заберите его до пятницы.', 'ord_ru_da_1_3'),
          ('Снова здравствуйте.', 'ord_ru_re_1_1'), ('Ваш заказ', 'ord_ru_re_1_2'), ('готов', 'ord_ru_re_1_3'),
          ('Это вы?', 'ord_ru_who_2'), ('Срок хранение', 'ord_ru_srok_1'), ('дней, продлевается', 'ord_ru_srok_2')]
SKEL_KZ = [('E', 'Сіздің тапсырыс |<nomer>| дайын', '')]
TTS_KZ = [('Сіздiң тапсырыс', 'ord_kz_da_1_1'), ('дайын', 'ord_kz_da_1_2')]                        # «i» латинская


def book(path):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in (('Доставка рус', SKEL_RU), ('Доставка каз', SKEL_KZ)):
        ws = wb.create_sheet(title)
        ws.append(['№ вопроса', 'Вопрос', 'Значение |<нет>|', 'Класс', 'Ответ робота', 'Действие |<мимо>|', 'Ответы после сброса'])
        for _c, e, g in rows:
            ws.append(['', '', 'x |<c>| y', '', e, 'ссылка |<f>|', g])
    for title, rows in (('ТТС рус', TTS_RU), ('ТТС каз', TTS_KZ)):
        ws = wb.create_sheet(title)
        ws.append(['', 'Ответ робота', 'Название'])
        for t, n in rows:
            ws.append(['', t, n])
    wb.save(path)
    return str(path)


def names(p):
    return [f"<{c['name']}>" if c["kind"] == 'var' else c["name"] or '?' for c in p["clips"]]


def test_split_and_lang():
    assert V.vp_split('А |<x>|. Б|< y >|') == [('text', 'А'), ('var', 'x'), ('text', 'Б'), ('var', 'y')]
    assert V.vp_split('без переменной') is None
    assert [V.vp_lang(t) for t in ('Сегмент рус', 'ТТС каз', 'block_kz', 'Русские и каз', 'Лист1')] == ['ru', 'kz', 'kz', None, None]


def test_build_order_unique_and_right_names(tmp_path):
    phrases, warn = V.vp_build(V.vp_read(book(tmp_path / 'с.xlsx')))
    assert not warn
    got = {(p["lang"], tuple(names(p))) for p in phrases}
    assert got == {('ru', ('ord_ru_da_1_1', '<nomer>', 'ord_ru_da_1_2', '<gorod>', 'ord_ru_da_1_3')),       # не «old_9»
                   ('ru', ('ord_ru_re_1_1', 'ord_ru_re_1_2', '<nomer>', 'ord_ru_re_1_3')),                  # кусок разбит в ТТС на две строки
                   ('ru', ('<imya>', 'ord_ru_who_2')),
                   ('ru', ('ord_ru_srok_1', '<srok>', '?')),                                                # похожее — да, без «не» — нет
                   ('kz', ('ord_kz_da_1_1', '<nomer>', 'ord_kz_da_1_2'))}
    first = phrases[0]
    assert first["count"] == 2 and first["cell"] == 'E3' and phrases[-1]["lang"] == 'kz'
    srok = next(p for p in phrases if '<srok>' in names(p))
    assert srok["clips"][0]["sim"] < 1 and srok["clips"][2]["why"] == 'tts'


@pytest.fixture
def vp(api, dialog, tmp_path, monkeypatch):
    monkeypatch.setattr(V, 'VP_FILE', str(tmp_path / 'state.json'))
    d = tmp_path / 'аудио'
    for lg, rows in (('ru', TTS_RU), ('kz', TTS_KZ)):
        for t, n in rows:
            if n != 'ord_ru_re_1_3':
                wav(str(d / lg / f'{n}.wav'), t + n)
    wav(str(d / '_до_правок' / 'ord_ru_re_1_3.wav'), 'мимо')
    dialog(book(tmp_path / 'с.xlsx'), str(d))
    assert len(api.vphr_pick_table()["phrases"]) == 5
    st = api.vphr_pick_folder()
    return api, st, str(d)


def test_state_missing_file_and_restart(vp):
    a, st, d = vp
    p = st["phrases"][1]
    assert [bool(c.get("path")) for c in p["clips"] if c["kind"] == 'piece'] == [True, True, False] and p["clips"][-1]["why"] == 'file'
    assert st["vars"]["nomer"]["n"] == 3
    a.vphr_check(0)
    import harness
    b = harness.Api()                                                       # после перезапуска — та же таблица, папка и отметки
    s2 = b.vphr_state()
    assert [x["key"] for x in s2["phrases"]] == [x["key"] for x in st["phrases"]] and s2["phrases"][0]["done"] and not s2["phrases"][1]["done"]


def test_play_with_sample_and_save(vp, dialog, tmp_path):
    a, st, d = vp
    clips = st["phrases"][0]["clips"]
    path = clips[0]["path"]
    w = a.vphr_waves([path])[path]
    assert w["ranges"] == [[0, w["dur"]]] and 0 <= w["auto"][0] < w["auto"][1] <= w["dur"]
    r = a.vphr_play(0)
    ms = [m[1] for m in r["marks"]]
    assert ms[1] == V.VP_PAUSE_MS and abs(ms[0] - w["dur"]) <= 1 and len(ms) == 5
    sample = wav(str(tmp_path / 'пример.wav'), 'семь')
    dialog(sample)
    assert a.vphr_set_var('nomer', 'file')["vars"]["nomer"]["sample"] == 'пример.wav'
    r = a.vphr_play(0, {path: {"ranges": [[100, 300]], "gain": 0}})
    assert abs(r["marks"][0][1] - 200) <= 1 and abs(r["marks"][1][1] - len(AudioSegment.from_file(sample))) <= 1

    before, orig = snapshot(d), md5(path)
    r = a.vphr_save(0, {path: {"ranges": [[100, 300]], "gain": 0}, 'C:/чужой.wav': {"ranges": [[0, 1]]}})
    assert r["saved"] == [os.path.basename(path)] and r["state"]["phrases"][0]["done"]
    after = snapshot(d)
    rel = os.path.relpath(path, d).replace(os.sep, '/')
    assert {k for k in before if before[k] != after[k]} == {rel}            # тронут только этот файл
    assert md5(os.path.join(os.path.dirname(path), '_до_правок', os.path.basename(path))) == orig
    assert abs(len(AudioSegment.from_file(path)) - 200) <= 1
    a.vphr_restore(path)
    assert md5(path) == orig


def test_variables_folder(vp, dialog, tmp_path):
    """Общая папка переменных: подпапка — класс; ru / kz внутри — по языку фразы; несовпавшее имя выбирают из списка."""
    a, st, d = vp
    root = tmp_path / 'переменные'
    for n in (10, 2, 1):
        wav(str(root / 'Nomer' / f'{n}.wav'), 'раз ' * n)
    wav(str(root / 'gorod' / 'ru' / 'Алматы.wav'), 'город')
    wav(str(root / 'gorod' / 'kz' / 'Астана.wav'), 'қала')
    wav(str(root / 'punkt' / 'x.wav'), 'пункт')
    dialog(str(root / 'gorod' / 'ru'), str(root))
    assert 'общую папку' in a.vphr_pick_vars()["error"]
    s = a.vphr_pick_vars()
    assert s["vardirs"] == ['Nomer', 'gorod', 'punkt'] and s["vars"]["nomer"]["values"]["ru"] == ['1', '2', '10']
    assert s["vars"]["gorod"]["values"] == {"ru": ['Алматы'], "kz": ['Астана']} and not s["vars"]["srok"]["sample"]
    assert a.vphr_set_var('srok', 'dir:punkt')["vars"]["srok"]["values"]["ru"] == ['x']
    r = a.vphr_play(0, None, 50, {"nomer": 2}, 2)
    assert abs(r["marks"][1][1] - len(AudioSegment.from_file(str(root / 'Nomer' / '10.wav')))) <= 1 and r["from"] == r["marks"][2][0] + 50
    r = a.vphr_play(0, None, 50, None, 2, 200)                              # выделенный кусок
    assert r["ms"] - r["from"] == 150
    w = a.vphr_var_wave('nomer', 'ru', 2)
    assert abs(len(w["peaks"]) * V.VP_BUCKET - w["dur"]) <= 4


class Aud:
    """Audacity в памяти: дорожки с клипами (имя, начало, звук)."""
    def __init__(self):
        self.t, self.cur, self.sel, self.buf = [{"name": "старое", "clips": []}], 0, (0, 0), None

    def send_command(self, cmd, auto_start=False, timeout=20):
        arg = lambda k: cmd.split(k + '=', 1)[1].split()[0]
        quoted = lambda: cmd.split('"', 1)[1].rsplit('"', 1)[0]
        if cmd == 'New:':
            self.t = []
        elif cmd == 'NewMonoTrack:':
            self.t.append({"name": '', "clips": []})
        elif cmd.startswith('SetTrack:'):
            self.t[int(arg('Track'))]["name"] = quoted()
        elif cmd.startswith('Import2:'):
            f = quoted()
            self.t.append({"name": '', "clips": [(os.path.basename(f)[:-4], 0.0, AudioSegment.from_file(f))]})
        elif cmd.startswith('SelectTracks:'):
            self.cur = int(arg('Track'))
        elif cmd.startswith('SelectTime:'):
            self.sel = (float(arg('Start')), float(arg('End')))
        elif cmd == 'Cut:':
            self.buf = self.t[self.cur]["clips"].pop()
        elif cmd == 'RemoveTracks:':
            self.t.pop(self.cur)
        elif cmd == 'Paste:':
            self.t[self.cur]["clips"].append((self.buf[0], self.sel[0], self.buf[2]))
        elif cmd.startswith('Export2:'):
            c = next(c for c in self.t[self.cur]["clips"] if abs(c[1] - self.sel[0]) < .01)
            c[2].export(quoted(), format='wav')
        elif cmd.startswith('SaveProject2:'):
            open(quoted(), 'w').close()
        elif 'Type=Tracks' in cmd:
            return json.dumps([{"name": x["name"]} for x in self.t])
        elif 'Type=Clips' in cmd:
            return json.dumps([{"track": i, "name": c[0], "start": c[1], "end": c[1] + len(c[2]) / 1000} for i, x in enumerate(self.t) for c in x["clips"]])
        return 'OK'


def test_audacity_there_and_back(vp, monkeypatch):
    a, st, d = vp
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    a.audacity = au = Aud()
    before = snapshot(d)
    r = a.vphr_to_audacity()
    assert r["tracks"] == 5 and r["missing"] == ['ord_ru_re_1_3', 'дней, не продлевается'] and r["project"] == 'Фразы с переменными.aup3'
    assert [x["name"] for x in au.t][:2] == ['RU 1 · ord_ru_da_1_1', 'RU 2 · ord_ru_re_1_1']
    c = au.t[0]["clips"]
    assert [x[0] for x in c] == ['ord_ru_da_1_1', 'ord_ru_da_1_2', 'ord_ru_da_1_3']
    assert abs(c[1][1] - (len(c[0][2]) / 1000 + V.VP_GAP)) < .01                                    # место для переменной
    who = next(x for x in au.t if 'who' in x["name"])["clips"]
    assert who[0][1] == V.VP_GAP                                                                    # фраза начинается с переменной
    assert {k: v for k, v in snapshot(d).items() if not k.endswith('.aup3')} == before

    r = a.vphr_from_audacity()                                                                      # ничего не правили — файлы те же
    assert r["changed"] == [] and r["skipped"] == [] and {k: v for k, v in snapshot(d).items() if not k.endswith('.aup3')} == before
    n, t, seg = c[1]
    c[1] = (n, t, seg[50:-50])
    au.t[1]["clips"].pop()                                                                          # на дорожке 2 клип пропал
    r = a.vphr_from_audacity()
    assert r["changed"] == ['ord_ru_da_1_2.wav'] and len(r["skipped"]) == 1 and 'RU 2' in r["skipped"][0]
    after = snapshot(d)
    assert [k for k in before if before[k] != after[k]] == ['ru/ord_ru_da_1_2.wav'] and any('до_audacity' in k for k in after)
    ph = a.vphr_to_audacity([st["phrases"][-1]["id"]])
    assert ph["tracks"] == 1 and ph["project"] == 'Фразы с переменными 2.aup3'
