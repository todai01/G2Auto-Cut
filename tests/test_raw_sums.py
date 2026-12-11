import shutil
import glob
"""Разбор сырой записи сумм (core/raw_sums.py) — только синтетика: выдуманная таблица, тоны вместо речи.
Модель распознавания не нужна: распознанные слова подаются готовыми, выравнивание без модели — по ним."""
import hashlib
import os
import struct

import numpy as np
import openpyxl

from core.raw_sums import (rs_align, rs_canon, rs_cells_bounds, rs_choose, rs_envelope, rs_merge_windows,
                           rs_out_dir, rs_read_grid, rs_read_table, rs_run)


def md5(p):
    with open(p, 'rb') as f:
        return hashlib.md5(f.read()).hexdigest()


def write_wav16(path, x, sr=8000):
    data = (np.clip(x, -1, 1) * 32767).astype('<i2').tobytes()
    fmt = struct.pack('<HHIIHH', 1, 1, sr, sr * 2, 2, 16)
    body = b'WAVE' + b'fmt ' + struct.pack('<I', 16) + fmt + b'data' + struct.pack('<I', len(data)) + data
    with open(path, 'wb') as f:
        f.write(b'RIFF' + struct.pack('<I', len(body)) + body)


def test_canon_fixes_typos():
    assert rs_canon('двесте') == ['двести']
    assert rs_canon('пятнадцат ьмиллионов') == ['пятнадцать', 'миллионов']
    assert rs_canon('шестьдесят деввять миллионов') == ['шестьдесят', 'девять', 'миллионов']
    assert rs_canon('семьдесять семь миллионов') == ['семьдесят', 'семь', 'миллионов']
    assert rs_canon(' С суммой задолженности') == ['с', 'суммой', 'задолженности']   # не число — как есть


GRID = [
    ['Начало', 'миллионы', 'тысячи', None, 'тенге', None, 'Начало', 'сотни', 'тенге'],
    ['Сумма к оплате', 'один миллион', 'две', 'тысячи', 'одна тенге', None, 'Сумма к оплате', 'сто', 'двадцать тенге'],
    ['Сумма к оплате', 'два миллиона', 'три', 'тысячи', 'два тенге', None, 'Сумма к оплате', None, None],
    ['Сумма к оплате', 'три миллиона', 'пять', 'тысяч', 'три тенге', None, None, '100-900 к', None],
    [None, None, None, None, None, None, 'Сумма к оплате', 'сто тысяч', 'пятьдесят одна тенге'],
]


def test_read_grid_blocks_labels_order():
    t = rs_read_grid(GRID)
    ph = t["phrases"]
    assert [(p["block"], p["row"]) for p in ph] == [(0, 2), (0, 3), (0, 4), (1, 2), (1, 5)]
    assert [c["text"] for c in ph[0]["cells"]] == ['сумма к оплате', 'один миллион', 'две тысячи', 'одна тенге']
    assert ph[0]["cells"][2]["tier"] == 'C тысячи'          # «тысячи» отдельной ячейкой — часть яруса слева
    assert ph[4]["cells"][1]["tier"] == 'H 100-900 к'           # заголовок посреди таблицы — для ячеек ниже
    assert [s["row"] for s in t["skipped"]] == [3]              # одна ячейка — не фраза


def rec_of(text, t0=0.0, step=0.5):
    out = []
    for w in text.split():
        out.append((w, t0, t0 + step * 0.8))
        t0 += step
    return out, t0


def test_align_repeats_last_full_is_main():
    ph = rs_read_grid(GRID)["phrases"]
    seq = ['сумма к оплате один миллион две тысячи одна тенге',
           'сумма к оплате два миллиона три',                     # оборвал
           'ой ещё раз',                                          # разговор
           'сумма к оплате два миллиона три тысячи два тенге',    # повтор целиком
           'сумма к оплате три миллиона пять тысяч три тенге']
    rec, t = [], 0.0
    for s in seq:
        r, t = rec_of(s, t)
        rec += r
        t += 1.0
    at = rs_align(rec, ph)
    assert [a["r"] for a in at] == [0, 1, 1, 2]
    ch = rs_choose(at, ph)
    assert ch[1]["main"] == 2 and ch[1]["spare"] == [1]
    assert at[1]["complete"] is False and at[2]["complete"] is True
    assert 3 not in ch and 4 not in ch                          # второй блок не читали


def test_align_handles_digits_and_typos_in_recognition():
    from core.raw_sums import rs_rec_words
    ph = rs_read_grid(GRID)["phrases"]
    rec = rs_rec_words([('Сумма', 0, .4, 1), ('к', .4, .5, 1), ('оплате', .5, .9, 1), ('1', 1, 1.2, 1),
                        ('миллион', 1.2, 1.6, 1), ('2', 1.7, 1.9, 1), ('тысячи', 1.9, 2.3, 1),
                        ('одна', 2.4, 2.6, 1), ('тинге.', 2.6, 3.0, 1)])
    at = rs_align(rec, ph)
    assert len(at) == 1 and at[0]["r"] == 0 and at[0]["complete"]


def test_merge_windows_drops_zero_and_edge_duplicates():
    w = [('сто', 1.0, 1.4, .9, 0.2), ('сто', 1.05, 1.42, .9, 3.0),   # то же слово из двух окон — центральнее
         ('тенге', 1.5, 1.5, .9, 3.0)]                               # нулевой длины — выдумка
    assert rs_merge_windows(w) == [('сто', 1.05, 1.42, .9)]


def tone_track(words_t, sr=8000, dur=None):
    """Тон на месте каждого слова, тишина между словами."""
    dur = dur or (words_t[-1][1] + 0.6)
    x = np.zeros(int(dur * sr), np.float32) + np.random.RandomState(1).randn(int(dur * sr)).astype(np.float32) * 1e-4
    for s, e in words_t:
        n = np.arange(int(s * sr), int(e * sr))
        x[n] += 0.4 * np.sin(2 * np.pi * 220 * n / sr)
    return x


def test_cells_bounds_cut_in_silence():
    ph = rs_read_grid(GRID)["phrases"][0]          # 4 яруса, 9 слов
    words_t, t = [], 0.5
    for w in ph["words"]:
        words_t.append((t, t + 0.35))
        t += 0.55
    x = tone_track(words_t)
    db, thr = rs_envelope(x, 8000)
    b = rs_cells_bounds(ph, words_t, 0, db, thr, 0.0, len(x) / 8000)
    assert [k for k, _, _ in b] == [0, 1, 2, 3]
    # каждая граница — в паузе между словами соседних ячеек
    for (k1, s1, e1), (k2, s2, e2) in zip(b, b[1:]):
        last = max(i for i, c in enumerate(ph["cell_of"]) if c == k1)
        assert words_t[last][1] <= e1 <= words_t[last + 1][0]
        assert e1 == s2
    assert b[0][1] < words_t[0][0] and b[-1][2] > words_t[-1][1]


def test_run_writes_pieces_without_touching_source(tmp_path):
    grid = GRID
    xl = tmp_path / 'таблица.xlsx'
    wb = openpyxl.Workbook()
    for row in grid:
        wb.active.append(row)
    wb.save(xl)
    table = rs_read_table(str(xl))
    # запись: фраза 1 целиком, фраза 2 дважды (первая оборвана)
    seq = [(0, 'сумма к оплате один миллион две тысячи одна тенге'), (1, 'сумма к оплате два миллиона'),
           (1, 'сумма к оплате два миллиона три тысячи два тенге')]
    rec, words_t, t = [], [], 0.5
    for _, s in seq:
        for w in s.split():
            rec.append((w, t, t + 0.35, 1.0))
            words_t.append((t, t + 0.35))
            t += 0.55
        t += 1.0
    wav = tmp_path / 'запись.wav'
    write_wav16(str(wav), tone_track(words_t))
    before = md5(str(wav))
    out = rs_out_dir(str(wav))
    res = rs_run(None, str(wav), table, out, rec_words=rec)      # без модели: границы по распознанным словам
    assert md5(str(wav)) == before                               # исходник не тронут
    main = [p for p in res["pieces"] if p["role"] == 'main']
    # начальная фраза «сумма к оплате» не сохраняется: 2 фразы × 3 числовых яруса
    assert len(main) == 6 and not any('оплате' in p["text"] for p in res["pieces"])
    assert len([p for p in res["pieces"] if p["role"] == 'spare']) == 1      # «два миллиона» из оборванной
    for p in res["pieces"]:
        assert os.path.getsize(os.path.join(out, p["file"])) > 44
    assert os.path.exists(os.path.join(out, '1 - 100 млн', '1.wav'))              # классы сумм, имя — число
    assert os.path.exists(os.path.join(out, '1 - 99 тыс', '2.wav'))
    assert os.path.exists(os.path.join(out, '1 - 100 тенге', '1.wav'))
    assert os.path.exists(os.path.join(out, '_запасные', '1 - 100 млн', '2 — попытка 1.wav'))
    assert not os.path.exists(os.path.join(out, 'A Начало'))
    for f in ('разбор.xlsx', 'разбор.json', os.path.join('1 - 100 млн', '_проверка.xlsx')):
        assert os.path.exists(os.path.join(out, f))
    assert {m["row"] for m in res["missing"]} == {4, 2, 5}       # не прочитано — в списке «не найдено»
    # повторный разбор не перезаписывает прежнюю папку
    snap = {f: md5(os.path.join(r, f)) for r, _, fs in os.walk(out) for f in fs}
    out2 = rs_out_dir(str(wav))
    assert out2 != out and out2.endswith('_куски_2')
    rs_run(None, str(wav), table, out2, rec_words=rec)
    assert snap == {f: md5(os.path.join(r, f)) for r, _, fs in os.walk(out) for f in fs}


def test_start_answers_at_once_while_model_loads(tmp_path):
    """«Разобрать» отвечает сразу: модель грузится в потоке, окно видит этап «model» и время."""
    import time
    from harness import Api
    xl = tmp_path / 'таблица.xlsx'
    wb = openpyxl.Workbook()
    for row in GRID:
        wb.active.append(row)
    wb.save(xl)
    wav = tmp_path / 'запись.wav'
    write_wav16(str(wav), np.zeros(8000, np.float32))
    a = Api()
    assert not a.rsum_load_table(str(xl)).get("error")
    a._rsum()["audio"] = str(wav)
    a._auto_check_model = lambda lang=None: (time.sleep(0.5), (None, 'нет модели'))[1]
    t = time.time()
    s = a.rsum_start()
    assert time.time() - t < 0.3 and s["run"] and s["stage"] == 'model' and s["elapsed"] is not None
    for _ in range(50):
        if not a.rsum_state()["run"]:
            break
        time.sleep(0.05)
    s = a.rsum_state()
    assert not s["run"] and s["msg"] == 'нет модели'


def test_repeated_value_in_column_saved_once(tmp_path):
    """«сто» в столбце сотен после «девятьсот» — вспомогательное: сохраняется одно, без копий и запасных."""
    grid = [['Начало', 'миллионы', 'сотни', 'тенге'],
            ['Сумма к оплате', 'один миллион', 'сто', 'одна тенге'],
            ['Сумма к оплате', 'два миллиона', 'сто', 'два тенге'],
            ['Сумма к оплате', 'три миллиона', 'сто', 'три тенге']]
    table = rs_read_grid(grid)
    rec, words_t, t = [], [], 0.5
    for p in table["phrases"]:
        for w in p["words"]:
            rec.append((w, t, t + 0.35, 1.0))
            words_t.append((t, t + 0.35))
            t += 0.55
        t += 1.0
    wav = tmp_path / 'запись.wav'
    write_wav16(str(wav), tone_track(words_t))
    out = rs_out_dir(str(wav))
    res = rs_run(None, str(wav), table, out, rec_words=rec)
    files = sorted(p["file"] for p in res["pieces"])
    assert [f for f in files if f.startswith('100 - 900')] == [os.path.join('100 - 900', '100.wav')]
    assert len(files) == 7 and res["skipped_repeats"] == 2
    assert sorted(os.listdir(os.path.join(out, '100 - 900'))) == ['100.wav', '_проверка.xlsx']

def test_live_cutting_same_files_as_single_pass(tmp_path):
    """Нарезка по ходу распознавания (куски сразу в папке) даёт ровно те же файлы, что разовая в конце:
    ничего лишнего не остаётся, ничего не пропадает; фразы с повтором после «готовности» режутся заново."""
    from core.raw_sums import RsCutter, rs_envelope
    table = rs_read_grid(GRID)
    seq = ['сумма к оплате один миллион две тысячи одна тенге', 'сумма к оплате два миллиона',
           'сумма к оплате два миллиона три тысячи два тенге', 'сумма к оплате три миллиона пять тысяч три тенге']
    rec, words_t, t = [], [], 0.5
    for s in seq:
        for w in s.split():
            rec.append((w, t, t + 0.35, 1.0))
            words_t.append((t, t + 0.35))
            t += 0.55
        t += 12.0                                  # длинные паузы — чтобы фразы «созревали» по ходу
    wav = tmp_path / 'запись.wav'
    x = tone_track(words_t)
    write_wav16(str(wav), x)

    def files(d):
        return sorted(os.path.relpath(os.path.join(r, f), d) for r, _, fs in os.walk(d) for f in fs if f.endswith('.wav'))
    a16 = rs_to16k_for_test(x)
    db, thr = rs_envelope(a16, 16000)
    live = RsCutter(None, str(wav), table, str(tmp_path / 'live'), a16, db, thr)
    seen = []
    for k in range(1, len(rec) + 1):                # слова приходят по одному, как из распознавания
        live.process(rec[:k], upto=rec[k - 1][2])
        seen.append(len(files(str(tmp_path / 'live'))))
    assert max(seen[:-5]) > 0                         # куски появились задолго до конца
    live.process(rec, final=True)
    live.finish(rec)
    single = rs_run(None, str(wav), table, str(tmp_path / 'one'), rec_words=rec)
    assert files(str(tmp_path / 'live')) == files(str(tmp_path / 'one'))
    assert len(single["pieces"]) == len([f for f in files(str(tmp_path / 'one')) if not f.startswith('_фразы')])


def rs_to16k_for_test(x):
    from core.raw_sums import rs_to16k
    return rs_to16k(x, 8000)


def test_cell_cat_like_studio():
    from core.raw_sums import rs_cell_cat
    assert rs_cell_cat('пятьдесят одна тысяча'.split()) == ('thousand', 51)
    assert rs_cell_cat('сто тысяч'.split()) == ('hundred_thousand', 100)
    assert rs_cell_cat(['сто']) == ('hundred', 100)
    assert rs_cell_cat('пятьдесят пять миллионов'.split()) == ('million', 55)
    assert rs_cell_cat(['миллион']) == ('million', 1)
    assert rs_cell_cat('ноль тенге'.split()) == ('tenge', 0)
    assert rs_cell_cat(['тенге']) is None and rs_cell_cat('сумма к оплате'.split()) is None


def _sums_api(tmp_path):
    """Api с готовым разбором: 3 суммы (логика 1: миллионы, сотни, тысячи, тенге)."""
    from harness import Api
    grid = [['Начало', 'миллионы', 'сотни', 'тысячи', None, 'тенге'],
            ['Сумма к оплате', 'один миллион', 'сто', 'одна', 'тысяча', 'одна тенге'],
            ['Сумма к оплате', 'два миллиона', 'двести', 'две', 'тысячи', 'два тенге'],
            ['Сумма к оплате', 'три миллиона', 'триста', 'три', 'тысячи', 'три тенге']]
    table = rs_read_grid(grid)
    rec, words_t, t = [], [], 0.5
    for p in table["phrases"]:
        for w in p["words"]:
            rec.append((w, t, t + 0.35, 1.0))
            words_t.append((t, t + 0.35))
            t += 0.55
        t += 1.0
    wav = tmp_path / 'запись.wav'
    write_wav16(str(wav), tone_track(words_t))
    a = Api()
    st = a._rsum()
    st["audio"], st["out"] = str(wav), rs_out_dir(str(wav))
    st["result"] = rs_run(None, str(wav), table, st["out"], rec_words=rec)
    return a, st






def test_transcribe_parallel_same_words_in_order():
    """Пачки параллельно (workers=3) — те же слова, в том же порядке и с тем же временем, что по одной."""
    import threading
    import time as _t
    from types import SimpleNamespace as NS
    from core.raw_sums import rs_transcribe, rs_envelope

    class FakeModel:
        """«Распознаёт» каждый звучащий кусок пачки словом «сто», время — по громкости (как настоящая)."""
        def transcribe(self, audio, **kw):
            _t.sleep(0.01 * (threading.get_ident() % 3))     # потоки заканчивают вразнобой
            db, thr = rs_envelope(audio, 16000)
            words, s = [], None
            for i, v in enumerate(list(db >= thr) + [False]):
                if v and s is None:
                    s = i
                elif not v and s is not None:
                    words.append(NS(word=' сто', start=s * 0.01, end=i * 0.01, probability=0.9))
                    s = None
            return [NS(text=' '.join(w.word for w in words), words=words)], None
    words_t, t = [], 0.5
    for k in range(40):
        words_t.append((t, t + 0.4))
        t += 0.7 + (1.2 if k % 5 == 4 else 0)
    from core.raw_sums import rs_to16k
    a16 = rs_to16k(tone_track(words_t), 8000)
    one = rs_transcribe(FakeModel(), a16, workers=1)
    par = rs_transcribe(FakeModel(), a16, workers=3)
    assert len(one) == 40 and [w[:3] for w in one] == [w[:3] for w in par]
    assert all(abs(w[1] - s) < 0.08 for w, (s, e) in zip(one, words_t))      # время — время записи


def test_transcribe_resumes_from_part_file(tmp_path):
    """Распознавание прервали — по файлу пачек продолжается с того же места: готовые пачки модель не считает заново,
    итог тот же, что без перерыва."""
    from types import SimpleNamespace as NS
    from core.raw_sums import rs_transcribe, rs_envelope, rs_to16k

    class Counting:
        calls = 0

        def transcribe(self, audio, **kw):
            Counting.calls += 1
            db, thr = rs_envelope(audio, 16000)
            words, s = [], None
            for i, v in enumerate(list(db >= thr) + [False]):
                if v and s is None:
                    s = i
                elif not v and s is not None:
                    words.append(NS(word=' сто', start=s * 0.01, end=i * 0.01, probability=0.9))
                    s = None
            return [NS(text=' '.join(w.word for w in words), words=words)], None
    words_t, t = [], 0.5
    for k in range(60):
        words_t.append((t, t + 0.4))
        t += 0.7 + (1.2 if k % 5 == 4 else 0)
    a16 = rs_to16k(tone_track(words_t), 8000)
    full = rs_transcribe(Counting(), a16)
    n_full, Counting.calls = Counting.calls, 0
    part = str(tmp_path / 'rec.part')
    seen = []

    def stop():
        return len(seen) >= 2                           # остановили после двух пачек
    rs_transcribe(Counting(), a16, stop=stop, on_pack=lambda i: i["words"] is not None and seen.append(1), part=part)
    first = Counting.calls
    with open(part, 'a', encoding='utf-8') as f:
        f.write('{"n": 9, "win": [[0')                   # недописанная строка (выключили компьютер) — не мешает
    Counting.calls = 0
    resumed = rs_transcribe(Counting(), a16, part=part)
    assert [w[:3] for w in resumed] == [w[:3] for w in full]
    assert Counting.calls == n_full - 2 and first >= 2


def test_worker_main_runs_and_resumes(tmp_path, monkeypatch):
    """Отдельный процесс разбора (здесь — в этом же процессе): пишет ход в state, куски в папку, распознавание в кэш."""
    import json as _json
    import core.raw_sums as R
    from types import SimpleNamespace as NS

    class Fake:
        def transcribe(self, audio, **kw):
            return [NS(text='', words=[])], None
    a, st = _sums_api(tmp_path)
    xl = tmp_path / 't.xlsx'
    wb = openpyxl.Workbook()
    for row in [['Начало', 'миллионы', 'тенге'], ['Сумма к оплате', 'один миллион', 'одна тенге']]:
        wb.active.append(row)
    wb.save(xl)
    monkeypatch.setattr(R, '_rs_load_model', lambda path, threads: Fake())
    job = {"wav": st["audio"], "table": str(xl), "out": str(tmp_path / 'out'), "model": 'x', "threads": 2,
           "cache": str(tmp_path / 'c.json'), "part": str(tmp_path / 'c.json.part'), "reuse": True,
           "state": str(tmp_path / 'state.json'), "stop": str(tmp_path / 'stop')}
    (tmp_path / 'job.json').write_text(_json.dumps(job, ensure_ascii=False), encoding='utf-8')
    assert R.rs_worker_main(str(tmp_path / 'job.json')) == 0
    state = _json.loads((tmp_path / 'state.json').read_text(encoding='utf-8'))
    assert state["done"] and not state["error"] and state["stage"] == 'done'
    assert os.path.exists(job["cache"]) and not os.path.exists(job["part"])
    assert os.path.exists(os.path.join(job["out"], 'разбор.json'))


def _free_table(path):
    """Свободная таблица сумм (синтетика) — как в «Разборе записи сумм»."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['Сумма к оплате', '1-50 миллионов', '51-100 к', None, '100-900', '1-50 тенге', None, None,
               'Сумма к оплате', '100-900'])
    rows = [('один миллион', 'пятьдесят одна', 'тысяча', 'сто', 'одна тенге', 'двадцать тенге'),
            ('два миллиона', 'пятьдесят две', 'тысячи', 'двесте', 'два тенге', 'двадцать одна тенге'),
            ('три миллиона', 'пятьдесят три', 'тысячи', 'триста', 'три тенге', 'двадцать два тенге')]
    for m, t, tw, h, tg, t2 in rows:
        ws.append([' С суммой задолженности', m, t, tw, h, tg, None, None, 'Сумма к оплате', h, t2])
    ws.append([None] * 8 + ['Сумма к оплате', 'сто тысяч', 'пятьдесят одна тенге'])
    wb.save(path)
    return str(path)


def test_studio_reads_free_sums_table(tmp_path):
    """Студия понимает свободную таблицу сумм: лист <sum_ru> с классами Студии и числами, «только переменные»,
    суммы по логикам 1 и 2, эталоны — Значения/sum_ru/<класс>/<число>.wav (туда же кладёт «В проект Студии»)."""
    from harness import Api
    from core.tts_flow import parse_tts_workbook
    xl = _free_table(tmp_path / 'суммы.xlsx')
    p = parse_tts_workbook(xl)
    sh = p["var_sheets"]["sum_ru"]
    got = {c["key"]: c["values"] for c in sh["categories"]}
    assert got == {'million_ru': ['1', '2', '3'], 'hundred_thousand_ru': ['100'], 'hundred_ru': ['100', '200', '300'],
                   'thousand_ru': ['51', '52', '53'], 'tenge_ru': ['1', '2', '3', '20', '21', '22', '51']}
    a = Api()
    st = a._tts()
    st["work_dir"] = str(tmp_path / 'проект')
    os.makedirs(st["work_dir"])
    r = a.tts_load_excel(xl)
    assert not r.get("error"), r
    assert r["free_sums"]["phrases"] == ['с суммой задолженности', 'сумма к оплате']
    assert a._tts()["vars_only"] and a._tts_is_sum_sheet(a._tts()["var_sheets"]["sum_ru"])
    sh = a._tts()["var_sheets"]["sum_ru"]
    assert a._tts_sum_rows(sh, 1)[:2] == [1_151_001, 2_252_002]          # 1 млн + (100 + 51) тыс + 1
    assert a._tts_sum_rows(sh, 2)[0] == 1_100_001
    assert a._tts_value_file('sum_ru', 'thousand_ru', '51').endswith(os.path.join('Значения', 'sum_ru', 'thousand_ru', '51.wav'))










def test_zero_tenge_last(tmp_path):
    """Студия: «ноль тенге» — в конце, первая строка суммы — «один миллион сто одна тысяча одна тенге»."""
    import harness
    from core.tts_flow import parse_tts_workbook
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['Начало', 'миллионы', 'сотни', 'тысячи', None, 'тенге'])
    ws.append(['Сумма', 'один миллион', 'сто', 'одна', 'тысяча', 'ноль тенге'])
    ws.append(['Сумма', 'два миллиона', 'двести', 'две', 'тысячи', 'одна тенге'])
    ws.append(['Сумма', 'три миллиона', 'триста', 'три', 'тысячи', 'два тенге'])
    xl = str(tmp_path / 't.xlsx')
    wb.save(xl)
    a = harness.Api()
    sh = parse_tts_workbook(xl)["var_sheets"]["sum_ru"]
    rows = a._tts_sum_rows(sh, 1)
    assert rows[0] == 1_101_001 and rows[-1] % 1000 == 0



def _sum_table(tmp_path):
    wb = openpyxl.Workbook()
    for row in [['Начало', 'миллионы', 'сотни', 'тысячи', None, 'тенге'],
                ['Сумма к оплате', 'один миллион', 'сто', 'одна', 'тысяча', 'одна тенге'],
                ['Сумма к оплате', 'два миллиона', 'двести', 'две', 'тысячи', 'два тенге'],
                ['Сумма к оплате', 'три миллиона', 'триста', 'три', 'тысячи', 'три тенге']]:
        wb.active.append(row)
    p = str(tmp_path / 'таблица.xlsx')
    wb.save(p)
    return p


def test_start_phrases_cut_from_phrase_recording(tmp_path):
    """Запись начальных фраз → «_фразы_переменные/Фразы/<текст>.wav» (основная — последняя полная попытка)."""
    from core.raw_sums import RS_PHR_DIR, rs_phrase_table, rs_start_texts
    a, st = _sums_api(tmp_path)
    texts = rs_start_texts(rs_read_table(_sum_table(tmp_path)))
    assert texts == ['сумма к оплате']
    words_t, rec, t = [], [], 0.5
    for _take in range(2):
        for w in ['сумма', 'к', 'оплате']:
            rec.append((w, t, t + 0.3, 1.0))
            words_t.append((t, t + 0.3))
            t += 0.45
        t += 1.2
    wav = tmp_path / 'фразы.wav'
    write_wav16(str(wav), tone_track(words_t))
    res = rs_run(None, str(wav), rs_phrase_table(texts), os.path.join(st["out"], RS_PHR_DIR), rec_words=rec)
    assert os.path.exists(os.path.join(st["out"], RS_PHR_DIR, 'Фразы', 'сумма к оплате.wav'))
    assert any(pc["role"] == 'main' for pc in res["pieces"])


def test_worker_cuts_phrases_only(tmp_path, monkeypatch):
    """Куски уже есть — процесс режет только начальные фразы, суммы не трогает."""
    import json as _json
    import core.raw_sums as R
    from types import SimpleNamespace as NS

    class Fake:
        def transcribe(self, audio, **kw):
            return [NS(text='', words=[])], None
    a, st = _sums_api(tmp_path)
    xl = _sum_table(tmp_path)
    snap = lambda: {p: md5(p) for p in glob.glob(os.path.join(st["out"], '**', '*.wav'), recursive=True)}
    before = snap()
    monkeypatch.setattr(R, '_rs_load_model', lambda path, threads: Fake())
    job = {"wav": st["audio"], "table": xl, "out": st["out"], "model": 'x', "threads": 2, "cache": None, "part": None,
           "reuse": True, "phr_wav": st["audio"], "only_phrases": True,
           "state": str(tmp_path / 'state.json'), "stop": str(tmp_path / 'stop')}
    (tmp_path / 'job.json').write_text(_json.dumps(job, ensure_ascii=False), encoding='utf-8')
    assert R.rs_worker_main(str(tmp_path / 'job.json')) == 0
    state = _json.loads((tmp_path / 'state.json').read_text(encoding='utf-8'))
    assert state["done"] and not state["error"] and state["info"]["phr"]["of"] == 1
    assert snap() == before


def test_ctx_files_picked_in_window(tmp_path):
    import harness
    a, st = _sums_api(tmp_path)
    s_f = tmp_path / 'start.wav'
    write_wav16(str(s_f), tone_track([(0.1, 0.6)]))
    harness.DIALOG.append([str(s_f)])
    r = a.rsum_pick_ctx('start')
    assert r["ctx_start"] == str(s_f) and not r["ctx_end"]
    assert a.rsum_clear_ctx('start')["ctx_start"] is None


def test_auto_table_covers_all_classes_and_attaches(tmp_path):
    """Таблицы нет — создаётся стандартная рядом с записью и прикрепляется; готовый файл не перезаписывается."""
    import harness
    from core.raw_sums import RS_AUTO_TABLE_SUFFIX, rs_make_table, rs_read_table
    t = rs_read_table(rs_make_table(str(tmp_path / 'x.xlsx')))
    got = {}
    for ph in t["phrases"]:
        for c in ph["cells"]:
            if c.get("cat"):
                got.setdefault(c["cat"][0], set()).add(c["cat"][1])
    assert got["million"] == set(range(1, 101)) and got["tenge"] == set(range(1, 101))
    assert got["thousand"] == set(range(1, 100)) and got["hundred"] == set(range(100, 1000, 100))
    assert got["hundred_thousand"] == set(range(100, 1000, 100))
    a = harness.Api()
    rec = tmp_path / 'запись.wav'
    rec.write_bytes(b'RIFF')
    st = a._rsum()
    st["audio"] = str(rec)
    path = a._rsum_auto_table()
    assert path == str(tmp_path / ('запись' + RS_AUTO_TABLE_SUFFIX)) and st["tdata"] and st["table"] == path
    mt = os.path.getmtime(path)
    st["tdata"] = None
    assert a._rsum_auto_table() == path and os.path.getmtime(path) == mt          # правки пользователя целы


def test_ensure_ct2_vocabulary_from_tokenizer(tmp_path):
    """В папке модели нет vocabulary.json — собирается из tokenizer.json; готовый словарь не трогается."""
    import json
    from core.auto_check import ensure_ct2_vocabulary
    (tmp_path / 'model.bin').write_bytes(b'x')
    (tmp_path / 'tokenizer.json').write_text(json.dumps({"model": {"vocab": {"a": 0, "b": 1, "d": 3}},
                                                          "added_tokens": [{"id": 4, "content": "<|endoftext|>"}]}), encoding='utf-8')
    assert ensure_ct2_vocabulary(str(tmp_path))
    v = json.loads((tmp_path / 'vocabulary.json').read_text(encoding='utf-8'))
    assert v[:2] == ['a', 'b'] and v[3] == 'd' and v[4] == '<|endoftext|>' and len(v) == 5 and v[2].startswith('<|unused')
    (tmp_path / 'vocabulary.json').write_text('["keep"]', encoding='utf-8')
    assert not ensure_ct2_vocabulary(str(tmp_path)) and (tmp_path / 'vocabulary.json').read_text(encoding='utf-8') == '["keep"]'


def _seq_rec(seq):
    rec, words_t, t = [], [], 0.5
    for s in seq:
        for w in s.split():
            rec.append((w, t, t + 0.35, 1.0))
            words_t.append((t, t + 0.35))
            t += 0.55
        t += 3.0
    return rec, words_t


def test_pieces_normalized_to_start_and_no_phrase_files(tmp_path):
    """Выгрузка: громкость каждого куска — как у start; папки «_фразы» нет; без start — куски байт в байт."""
    from pydub import AudioSegment
    from core.tts_flow import TtsFlowMixin
    table = rs_read_grid(GRID)
    rec, words_t = _seq_rec(['сумма к оплате один миллион две тысячи одна тенге'])
    wav = tmp_path / 'запись.wav'
    x = tone_track(words_t)
    write_wav16(str(wav), x)
    ref = tmp_path / 'start.wav'
    write_wav16(str(ref), tone_track([(0.1, 1.5)]) * 1.8)                      # start заметно громче записи
    plain = rs_run(None, str(wav), table, str(tmp_path / 'plain'), rec_words=rec)
    norm = rs_run(None, str(wav), table, str(tmp_path / 'norm'), rec_words=rec, norm_ref=str(ref))
    assert plain and norm and not os.path.exists(str(tmp_path / 'norm' / '_фразы'))
    ref_l = TtsFlowMixin._loudness(AudioSegment.from_file(str(ref)))
    n = 0
    for pc in norm["pieces"]:
        if pc["role"] != 'main':
            continue
        a = TtsFlowMixin._loudness(AudioSegment.from_file(os.path.join(str(tmp_path / 'norm'), pc["file"])))
        b = TtsFlowMixin._loudness(AudioSegment.from_file(os.path.join(str(tmp_path / 'plain'), pc["file"])))
        if a is None or b is None:
            continue
        n += 1
        assert abs(a - ref_l) < 2.0 and abs(b - ref_l) > 3.0                    # выровнено, а без start — как в записи
    assert n >= 2


def test_resume_goes_to_same_folder(tmp_path, monkeypatch):
    """Разбор прерван (есть .part) — продолжаем в ту же папку; закончен — новая «_2»."""
    import core.raw_sums as rsmod
    wav = tmp_path / 'запись.wav'
    wav.write_bytes(b'RIFF')
    monkeypatch.setattr(rsmod, 'RS_CACHE_DIR', str(tmp_path / 'cache'))
    os.makedirs(str(tmp_path / 'cache'))
    out = tmp_path / 'запись_куски'
    os.makedirs(str(out / '1 - 100 млн'))
    (out / '1 - 100 млн' / '1.wav').write_bytes(b'x')
    assert rsmod.rs_out_dir(str(wav), resume=True) == str(tmp_path / 'запись_куски_2')   # распознавание закончено — новая папка
    cf = rsmod._rs_cache_file(str(wav))
    open(cf + '.part', 'w').write('{}')
    assert rsmod.rs_out_dir(str(wav), resume=True) == str(out)                            # прервано — в ту же
    assert rsmod.rs_out_dir(str(wav), resume=False) == str(tmp_path / 'запись_куски_2')   # «Сначала» — новая


def test_cell_cut_does_not_cut_inside_word_tail():
    """«ты-ся | ча»: провал-смычка внутри слова — не граница; режем после хвоста, по настоящей тишине."""
    import numpy as np
    from core.raw_sums import RS_FRAME, rs_cell_cut
    db = np.full(400, -85.0)
    db[100:140] = -20.0          # «ты-ся»   1.00–1.40
    db[140:144] = -58.0          # смычка перед «ч» (провал)
    db[144:158] = -22.0          # «ча»      1.44–1.58
    db[158:170] = -85.0          # настоящая тишина
    db[170:230] = -20.0          # следующее слово
    # whisper: слово заканчивается на 1.58 (после хвоста), следующее начинается встык
    c = rs_cell_cut(db, -54.0, 1.58, 1.58)
    assert 1.58 <= c <= 1.70, c
    # whisper закончил слово РАНЬШЕ (1.40): всё равно не режем по провалу 1.40–1.44 — идём до тишины после хвоста
    c2 = rs_cell_cut(db, -54.0, 1.40, 1.40)
    assert c2 >= 1.40 - 0.02 and c2 <= 1.70


def test_trim_piece_drops_foreign_words(tmp_path):
    """В куске «восемьсот» оказалось «сумма задолженности» перед ним — граница уходит в тишину перед «восемьсот»."""
    import numpy as np
    from core.raw_sums import RsCutter, rs_envelope, rs_read_grid
    x = np.zeros(8000 * 12)
    for a, b in ((1.0, 1.6), (2.0, 2.8), (3.5, 4.3)):                  # три слова с паузами
        i0, i1 = int(round(a * 8000)), int(round(b * 8000))
        x[i0:i1] = 0.2 * np.sin(np.arange(i1 - i0) * 0.2)
    a16 = rs_to16k_for_test(x)
    db, thr = rs_envelope(a16, 16000)
    cut = RsCutter(None, str(tmp_path / 'x.wav'), rs_read_grid(GRID), str(tmp_path / 'o'), a16, db, thr)
    cut.rec = [('сумма', 1.0, 1.6, 1.0), ('задолженности', 2.0, 2.8, 1.0), ('восемьсот', 3.5, 4.3, 1.0)]
    pc = {"text": 'восемьсот', "start": 0.9, "end": 4.5}
    cut._trim_piece(pc)
    assert pc.get("trimmed") and 2.8 <= pc["start"] <= 3.5 and pc["end"] <= 4.5
    ok = {"text": 'восемьсот', "start": 3.4, "end": 4.4}                 # лишнего нет — не трогаем
    cut._trim_piece(ok)
    assert not ok.get("trimmed") and ok["start"] == 3.4


def test_misread_number_is_not_accepted_wait_for_expected():
    """Диктор назвал ДРУГУЮ сумму (по буквам похожую: «восемьдесят» вместо «пятьдесят») — это не прочтение строки таблицы;
    основной становится перечитанная правильно попытка. Без правильной — попытка не «полная»."""
    from core.raw_sums import rs_text_sim
    ph = rs_read_grid(GRID)["phrases"]
    seq = ['сумма к оплате два миллиона четыре тысячи два тенге',         # 4 вместо 3
           'ой',
           'сумма к оплате два миллиона три тысячи два тенге']           # перечитал
    rec, t = [], 0.0
    for s_ in seq:
        r, t = rec_of(s_, t)
        rec += r
        t += 1.0
    at = rs_align(rec, ph)
    ch = rs_choose(at, ph)
    r1 = [a for a in at if a["r"] == 1]
    assert len(r1) >= 1 and ch[1]["main"] == [k for k, a in enumerate(at) if a["r"] == 1][-1]
    assert at[ch[1]["main"]]["complete"] and not any(a["complete"] for a in at[:ch[1]["main"]] if a["r"] == 1)
    only = rec_of('сумма к оплате два миллиона четыре тысячи два тенге')[0]
    a1 = rs_align(only, ph)
    assert not any(a["complete"] and a["r"] == 1 for a in a1)             # неверное число — не полная попытка строки
    assert rs_text_sim('восемьдесят восемь тысяч'.split(), 'пятьдесят восемь тысяч'.split()) < 0.6
    assert rs_text_sim('пятьдесят восемь тысячи'.split(), 'пятьдесят восемь тысяч'.split()) == 1.0


def test_portion_pauses_after_n_phrases_and_resumes(tmp_path, monkeypatch):
    import json
    """«Порциями»: после N новых фраз разбор встаёт на паузу ({"paused"}), следующий запуск идёт дальше с того же места."""
    import core.raw_sums as rsmod
    table = rs_read_grid(GRID)
    seq = ['сумма к оплате один миллион две тысячи одна тенге', 'сумма к оплате два миллиона три тысячи два тенге',
           'сумма к оплате три миллиона пять тысяч три тенге']
    rec, words_t, t = [], [], 0.5
    for s_ in seq:
        for w in s_.split():
            rec.append((w, t, t + 0.35, 1.0))
            words_t.append((t, t + 0.35))
            t += 0.55
        t += 30.0                                                   # пауза больше RS_SETTLE — фразы «созревают» по ходу
    wav = tmp_path / 'запись.wav'
    write_wav16(str(wav), tone_track(words_t))
    calls = {"n": 0}

    def fake_transcribe(model, a16, progress=None, stop=None, db=None, thr=None, on_pack=None, workers=1, part=None):
        out = []
        for k in range(0, len(rec), 4):                              # «пачки» по 4 слова
            out += rec[k:k + 4]
            calls["n"] += 1
            if on_pack:
                on_pack({"pack": k // 4 + 1, "packs": 99, "pos": out[-1][2] + 0.3, "dur": 9999.0, "words": list(out), "text": ''})
            if stop and stop():
                break
        return [w[:4] for w in out]
    monkeypatch.setattr(rsmod, 'rs_transcribe', fake_transcribe)
    monkeypatch.setattr(rsmod, 'RS_LIVE_STEP', 0.0)
    part = str(tmp_path / 'p.part')
    open(part, 'w').write('')
    r = rs_run(None, str(wav), table, str(tmp_path / 'o'), part=part, portion=1)
    assert r and r.get("paused") and r["n"] >= 1 and r["n"] < 3
    assert json.load(open(part + '.portion'))["done"] == r["n"]
    r2 = rs_run(None, str(wav), table, str(tmp_path / 'o'), part=part, portion=1)
    assert r2 and r2.get("paused") and r2["n"] > r["n"]            # следующая порция — дальше, а не заново


def test_worker_lock_and_retry(tmp_path, monkeypatch):
    """Один процесс разбора на запись: чужой живой — отказ с понятным текстом; мёртвый — замок снимается; занятый файл — повтор."""
    import os
    import subprocess
    import sys
    import core.raw_sums as rsmod
    cache = str(tmp_path / 'abc.json')
    assert rsmod.rs_lock_take(cache) is None and open(cache + '.lock').read() == str(os.getpid())
    rsmod.rs_lock_free(cache)
    assert not os.path.exists(cache + '.lock')
    p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
    try:
        open(cache + '.lock', 'w').write(str(p.pid))
        assert rsmod.rs_lock_take(cache) == p.pid                      # чужой процесс жив — не лезем
    finally:
        p.kill()
        p.wait()
    assert rsmod.rs_lock_take(cache) is None                            # умер — замок наш
    rsmod.rs_lock_free(cache)
    n = {"k": 0}

    def flaky():
        n["k"] += 1
        if n["k"] < 3:
            raise PermissionError(32, 'занят')
        return 'ok'
    monkeypatch.setattr(rsmod.time, 'sleep', lambda s: None)
    assert rsmod.rs_retry(flaky) == 'ok' and n["k"] == 3


def test_dates_table_cut_by_blocks(tmp_path):
    """Даты: «<DATE_FIRST>» (день + месяц) и «<DATE_END>» (день + месяц + год), строки из одного дня — тоже фразы;
    распознавание пишет цифрами («1 января 2026 года», «13-го») — сверяется словами. Куски — по блокам и классам."""
    from core.raw_sums import rs_rec_words
    grid = [['<DATE_FIRST>', None, None, '<DATE_END>', None, None],
            ['первого', 'января', None, 'первого', 'января', 'две тысячи двадцать шестого года'],
            ['второго', 'февраля', None, 'второго', 'февраля', 'две тысячи двадцать седьмого года'],
            ['тринадцатого', None, None, 'тринадцатого', None, None]]
    table = rs_read_grid(grid)
    assert len(table["phrases"]) == 6 and not table["skipped"]
    said = [['1', 'января'], ['2', 'февраля'], ['13-го'],
            ['1', 'января', '2026', 'года'], ['2', 'февраля', '2027', 'г.'], ['тринадцатого']]
    rec, words_t, t = [], [], 0.5
    for ph in said:
        for w in ph:
            rec.append((w, t, t + 0.35, 1.0))
            t += 0.55
        t += 1.0
    spoken = rs_rec_words(rec)
    for w, s, e, *_ in spoken:
        words_t.append((s, e))
    wav = tmp_path / 'даты.wav'
    write_wav16(str(wav), tone_track(words_t))
    out = rs_out_dir(str(wav))
    res = rs_run(None, str(wav), table, out, rec_words=rec)
    files = {p["file"] for p in res["pieces"] if p["role"] == 'main'}
    want = {os.path.join('DATE_FIRST', 'Дни', '1.wav'), os.path.join('DATE_FIRST', 'Месяцы', '1.wav'),
            os.path.join('DATE_FIRST', 'Дни', '2.wav'), os.path.join('DATE_FIRST', 'Месяцы', '2.wav'),
            os.path.join('DATE_FIRST', 'Дни', '13.wav'),
            os.path.join('DATE_END', 'Годы', '2026.wav'), os.path.join('DATE_END', 'Годы', '2027.wav')}
    assert want <= files, sorted(files)
    # DATE_END = DATE_FIRST + год: дни и месяцы у DATE_END общие с DATE_FIRST — своих папок нет
    assert not [f for f in files if f.startswith(os.path.join('DATE_END', 'Дни')) or f.startswith(os.path.join('DATE_END', 'Месяцы'))]
    for f in want:
        assert os.path.getsize(os.path.join(out, f)) > 44


def test_kind_date_does_not_create_sums_table(tmp_path):
    """«С чем работаем — даты»: стандартная таблица сумм сама не создаётся, «Разобрать» просит таблицу дат."""
    from harness import Api
    wav = tmp_path / 'запись.wav'
    write_wav16(str(wav), np.zeros(8000, np.float32))
    a = Api()
    assert a.rsum_set_kind('date')["kind"] == 'date'
    a._rsum()["audio"] = str(wav)
    assert 'таблицу дат' in a.rsum_start()["error"]
    assert not list(tmp_path.glob('*таблица_сумм*'))
