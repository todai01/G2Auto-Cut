"""Авто-сборка сумм по шаблону первой сборки: паузы из клипов дорожки «Сборка», сборка остальных строк, принять / вернуть."""
import os

import numpy as np

from core.rsum_asm import asm_find_template, asm_row_pieces, asm_total
from core.raw_sums import rs_read_grid
from test_raw_sums import _sums_api, tone_track, write_wav16


def test_find_template_gaps_start_end():
    # клипы: start 0–1.0, затем куски 1.2–2.0 (млн), 2.15–3.15 (тыс), 3.3–3.9 (тенге), end 4.1–4.6 — и ещё одна сборка дальше
    clips = [(0.0, 1.0), (1.2, 2.0), (2.15, 3.15), (3.3, 3.9), (4.1, 4.6), (9.0, 9.8), (9.9, 10.9), (11.0, 11.6)]
    seq = [('million', 0.8), ('thousand', 1.0), ('tenge', 0.6)]
    t = asm_find_template(clips, seq, start_dur=1.0, end_dur=0.5)
    assert t["at"] == 1 and t["gaps"] == {('million', 'thousand'): 0.15, ('thousand', 'tenge'): 0.15}
    assert t["start"] == 0.2 and t["end"] == 0.2
    assert asm_find_template([(0, 5.0)], seq) is None                      # длины не те — шаблона нет


def test_build_rows_with_template_and_accept(tmp_path):
    a, st = _sums_api(tmp_path)
    out = st["out"]
    st["tdata"] = rs_read_grid([['Начало', 'миллионы', 'сотни', 'тысячи', None, 'тенге'],
                                ['Сумма к оплате', 'один миллион', 'сто', 'одна', 'тысяча', 'одна тенге'],
                                ['Сумма к оплате', 'два миллиона', 'двести', 'две', 'тысячи', 'два тенге'],
                                ['Сумма к оплате', 'три миллиона', 'триста', 'три', 'тысячи', 'три тенге']])
    st["asm_tpl"] = {"gaps": {('million', 'hundred'): 0.30, ('hundred', 'thousand'): 0.10, ('thousand', 'tenge'): 0.20}, "start": None, "end": None, "at": 0}
    r = a.rsum_asm_build()
    assert r.get("ok") and r["made"] >= 1, r
    d = os.path.join(out, 'Сборки')
    it = r["items"][0]
    assert os.path.exists(os.path.join(d, it["file"])) and it["status"] == 'new'
    assert not any(f.endswith('.part.wav') for f in os.listdir(d))
    n = r["made"]
    assert a.rsum_asm_build()["made"] == 0                                   # уже собранные не пересобираются
    assert a.rsum_asm_mark(0, 'ok')["items"][0]["status"] == 'ok' and os.path.exists(os.path.join(d, 'Готовые', it["file"]))
    assert a.rsum_asm_mark(0, 'new')["items"][0]["status"] == 'new' and not os.path.exists(os.path.join(d, 'Готовые', it["file"]))
    assert a.rsum_asm_play(0).get("playing") and a.rsum_asm_play(99).get("error")
    assert len(a.rsum_asm_list()["items"]) == n


def test_pause_length_follows_template(tmp_path):
    """Длина собранной суммы = куски + паузы шаблона."""
    from pydub import AudioSegment
    from core.rsum_asm import asm_render
    p1, p2 = str(tmp_path / 'a.wav'), str(tmp_path / 'b.wav')
    write_wav16(p1, tone_track([(0.1, 0.5)], dur=0.6))
    write_wav16(p2, tone_track([(0.1, 0.5)], dur=0.6))
    d1, d2 = len(AudioSegment.from_file(p1)), len(AudioSegment.from_file(p2))
    seg = asm_render([('million', 1, p1), ('thousand', 5, p2)], {"gaps": {('million', 'thousand'): 0.5}})
    assert abs(len(seg) - (d1 + 500 + d2)) < 80
    seg2 = asm_render([('million', 1, p1), ('thousand', 5, p2)], {"gaps": {('million', 'thousand'): -0.2}})
    assert abs(len(seg2) - (d1 - 200 + d2)) < 80                             # отрицательная пауза — наложение


def test_template_read_from_audacity_clips(tmp_path, monkeypatch):
    import json
    from pydub import AudioSegment
    a, st = _sums_api(tmp_path)
    st["tdata"] = rs_read_grid([['Начало', 'миллионы', 'сотни', 'тысячи', None, 'тенге'],
                                ['Сумма к оплате', 'один миллион', 'сто', 'одна', 'тысяча', 'одна тенге'],
                                ['Сумма к оплате', 'два миллиона', 'двести', 'две', 'тысячи', 'два тенге']])
    files = a._rsum_cat_files()
    first = [p for _c, _n, p in asm_row_pieces(st["tdata"]["phrases"][0], files)[0]]
    durs = [len(AudioSegment.from_file(p)) / 1000.0 for p in first]
    clips, t = [], 1.0
    for d, gap in zip(durs, [0.25, 0.1, 0.2, 0.0]):                         # первая сборка с известными паузами
        clips.append({"track": 0, "start": t, "end": t + d})
        t += d + gap

    class F:
        cmds = []

        def send_command(self, cmd, auto_start=False, timeout=20):
            if 'Type=Tracks' in cmd:
                return json.dumps([{"name": 'Сборка', "kind": 'wave', "end": t}])
            if 'Type=Clips' in cmd:
                return json.dumps(clips)
            return 'ok'
    a.audacity = F()
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    r = a.rsum_asm_template()
    assert r.get("ok"), r
    vals = sorted(r["gaps_ms"].values())
    assert vals == [100, 200, 250] and os.path.exists(os.path.join(st["out"], 'Сборки', 'шаблон.json'))
    st.pop("asm_tpl")
    assert a._asm_tpl_load()["gaps"][('million', 'hundred')] == 0.25         # шаблон переживает перезапуск


def test_template_between_start_and_end_even_if_pieces_trimmed():
    """Как в проекте пользователя: start, 4 куска (сотни подрезаны), end — длины кусков с файлами не совпадают, паузы берём всё равно."""
    clips = [(0.0, 5.0), (5.0, 6.6), (6.7, 7.15), (7.5, 9.2), (9.1, 10.2), (10.3, 15.0)]       # start | млн, сотни, тыс, тенге | end
    seq = [('million', 1.5), ('hundred', 0.9), ('thousand', 1.7), ('tenge', 1.1)]
    t = asm_find_template(clips, seq, start_dur=5.0, end_dur=4.7)
    assert t and t["gaps"] == {('million', 'hundred'): 0.1, ('hundred', 'thousand'): 0.35, ('thousand', 'tenge'): -0.1}
    assert t["start"] == 0.0 and t["end"] == 0.1
    t2 = asm_find_template(clips, seq)                                  # файлы start / end не выбраны — первый и последний клип
    assert t2 and t2["gaps"] == t["gaps"]
    assert asm_find_template(clips[1:3], seq) is None                   # клипов меньше, чем кусков — шаблона нет


def test_row_pieces_in_assembly_order(tmp_path):
    a, st = _sums_api(tmp_path)
    ph = rs_read_grid([['Начало', 'миллионы', 'тысячи', None, 'сотни', 'тенге'],
                       ['Сумма к оплате', 'один миллион', 'одна', 'тысяча', 'сто', 'одна тенге']])["phrases"][0]
    got, miss = asm_row_pieces(ph, a._rsum_cat_files())
    assert [c for c, _n, _p in got] == ['million', 'hundred', 'thousand', 'tenge'] and not miss        # млн, сотни, тысячи, тенге


class LoopFake:
    """Audacity для цикла: дорожки «Сырая запись» / «Сборка», клипы задаёт тест, Export2 пишет звук выделенного диапазона."""
    def __init__(self, src_wav):
        import json
        self.json, self.cmds, self.clips, self.src = json, [], [], src_wav
        self.t = [{"name": 'Сырая запись', "kind": 'wave', "end": 9.0}, {"name": 'Сборка', "kind": 'wave', "end": 0.0}]
        self.sel = (0, 0)

    def send_command(self, cmd, auto_start=False, timeout=20):
        import re
        import shutil
        self.cmds.append(cmd)
        if 'Type=Tracks' in cmd:
            return self.json.dumps(self.t)
        if 'Type=Clips' in cmd:
            return self.json.dumps([{"track": 1, "start": a, "end": b} for a, b in self.clips])
        if cmd.startswith('Import2:'):
            self.t.append({"name": '', "kind": 'wave', "end": 5.0})
        elif cmd.startswith('SetTrack:'):
            m = re.match(r'SetTrack: Track=(\d+) Name="(.*)"', cmd)
            self.t[int(m.group(1))]["name"] = m.group(2)
        elif cmd == 'RemoveTracks:':
            del self.t[-1]
        elif cmd.startswith('SelectTime:'):
            m = re.search(r'Start=([\d.]+) End=([\d.]+)', cmd)
            self.sel = (float(m.group(1)), float(m.group(2)))
        elif cmd.startswith('Export2:'):
            shutil.copy(self.src, cmd.split('Filename="', 1)[1].split('"', 1)[0])
        return 'BatchCommand finished: OK'


def test_loop_prepare_export_next(tmp_path, monkeypatch):
    """Сборка 1 на «Сборке»: start, млн, сотни, тысячи, сотни (дубль), тенге, end → пользователь срезает → экспорт: куски сохранены
    (прежние — в «_до_правок»), start / дубль / end пропущены → следующая сборка."""
    import hashlib
    import json
    a, st = _sums_api(tmp_path)
    out = st["out"]
    st["tdata"] = rs_read_grid([['Начало', 'миллионы', 'сотни', 'тысячи', None, 'тенге'],
                                ['Сумма к оплате', 'один миллион', 'сто', 'одна', 'тысяча', 'одна тенге'],
                                ['Сумма к оплате', 'два миллиона', 'двести', 'две', 'тысячи', 'два тенге']])
    s, e = tmp_path / 's.wav', tmp_path / 'e.wav'
    write_wav16(str(s), tone_track([(0.1, 0.5)]), sr=8000)
    write_wav16(str(e), tone_track([(0.1, 0.4)]), sr=8000)
    st["ctx_start"], st["ctx_end"] = str(s), str(e)
    trimmed = tmp_path / 'срез.wav'
    write_wav16(str(trimmed), tone_track([(0.05, 0.3)]), sr=8000)
    fake = LoopFake(str(trimmed))
    a.audacity = fake
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    r = a.rsum_loop_prepare()
    assert r["ok"] and r["row"] == 0 and r["order"] == ['start', 'million 1', 'hundred 100', 'thousand 1', 'hundred 100 (дубль)', 'tenge 1', 'end'], r
    assert fake.cmds.count('Cut:') == 1 and fake.cmds.count('Paste:') == 1 and 'Delete:' not in fake.cmds      # дорожка была пуста
    assert a.rsum_loop_state()["pending"] is True
    f_mil = os.path.join(out, '1 - 100 млн', '1.wav')
    before = hashlib.md5(open(f_mil, 'rb').read()).hexdigest()
    fake.clips = [(0.2, 1.0), (1.5, 1.9), (2.4, 2.8), (3.3, 3.7), (4.2, 4.5), (5.0, 5.4), (5.9, 6.5)]            # 7 клипов, как в сборке
    ex = a.rsum_loop_export()
    assert ex["ok"] and [x["cat"] for x in ex["saved"]] == ['million', 'hundred', 'thousand', 'tenge'], ex       # дубль и start / end пропущены
    assert hashlib.md5(open(f_mil, 'rb').read()).hexdigest() != before                                            # файл заменён срезом
    bak = os.path.join(out, '_до_правок', '1 - 100 млн', '1.wav')
    assert hashlib.md5(open(bak, 'rb').read()).hexdigest() == before                                              # оригинал сохранён
    assert ex["next"]["ok"] and ex["next"]["row"] == 1 and 'Delete:' in fake.cmds                                 # следующая сборка, прежняя убрана
    assert json.load(open(os.path.join(out, 'Сборки', 'цикл.json'), encoding='utf-8'))["done"] == [0]
    fake.clips = fake.clips[:5]
    assert 'клипов' in a.rsum_loop_export().get("error", '')                                                      # клипов не по числу — не гадаем
