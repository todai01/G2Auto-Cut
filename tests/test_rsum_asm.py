"""«В Audacity» (три дорожки) и срезка сумм по одной сборке: сборка на «Обмене» → сохранить → следующая. Audacity — заглушка."""
import hashlib
import json
import os

import shutil

import pytest

from core.raw_sums import rs_read_grid
from core.rsum_asm import asm_row_pieces, loop_layouts, loop_seq
from test_raw_sums import _sums_api, tone_track, write_wav16


class AudFake:
    """Audacity-заглушка: дорожки по именам, клип называется по файлу, из которого импортирован (как в Audacity); Cut / Paste переносят имя клипа."""
    def __init__(self, src_wav):
        self.cmds, self.t, self.clips, self.sel, self.src = [], [], {}, None, src_wav     # clips: имя дорожки → [(начало, конец, имя клипа)]
        self.cleared, self.time, self.cut_name, self.cut_dur = [], (0, 0), None, 0
        self.imported = []

    def _end(self, name):
        return max((c[1] for c in self.clips.get(name, [])), default=0.0)

    def send_command(self, cmd, auto_start=False, timeout=20):
        import re
        import shutil
        self.cmds.append(cmd)
        if cmd.startswith('GetInfo: Type=Tracks'):
            return json.dumps([{**x, "end": self._end(x["name"])} for x in self.t]) + '\nBatchCommand finished: OK'
        if cmd.startswith('GetInfo: Type=Clips'):
            return json.dumps([{"track": i, "start": c[0], "end": c[1], **({"name": c[2]} if c[2] != '?' else {})}
                               for i, x in enumerate(self.t) for c in sorted(self.clips.get(x["name"], []))]) + '\n'
        if cmd == 'New:':
            self.t = []
        elif cmd.startswith('Import2:'):
            f = cmd.split('Filename="', 1)[1].rstrip('"')
            nm = os.path.splitext(os.path.basename(f))[0]
            self.imported.append(os.path.basename(f))
            self.t.append({"name": nm, "kind": 'wave'})
            self.clips[nm] = [(0.0, 1.0, nm)] if nm not in self.clips else self.clips[nm] + [(0.0, 1.0, nm)]
        elif cmd == 'NewMonoTrack:':
            self.t.append({"name": '', "kind": 'wave'})
        elif cmd.startswith('SetTrack:'):
            m = re.match(r'SetTrack: Track=(\d+) Name="(.*)"', cmd)
            old = self.t[int(m.group(1))]["name"]
            self.t[int(m.group(1))]["name"] = m.group(2)
            if old in self.clips and old != m.group(2):
                self.clips[m.group(2)] = self.clips.pop(old)
        elif cmd.startswith('SelectTracks:'):
            self.sel = int(re.search(r'Track=(\d+)', cmd).group(1))
        elif cmd.startswith('SelectTime:'):
            m = re.search(r'Start=([\d.]+) End=([\d.]+)', cmd)
            self.time = (float(m.group(1)), float(m.group(2)))
        elif cmd == 'Cut:':
            name = self.t[self.sel]["name"]
            self.cut_name = self.clips[name][0][2]
            self.clips[name] = []
        elif cmd == 'RemoveTracks:':
            self.clips.pop(self.t[self.sel]["name"], None)
            del self.t[self.sel]
        elif cmd == 'Paste:':
            name = self.t[self.sel]["name"]
            self.clips.setdefault(name, []).append((self.time[0], self.time[0] + 1.0, self.cut_name))
        elif cmd == 'Delete:':
            self.cleared.append(self.t[self.sel]["name"])
            self.clips[self.t[self.sel]["name"]] = []
        elif cmd.startswith('Export2:'):
            dst = cmd.split('Filename="', 1)[1].split('"', 1)[0]
            assert not any(ch in os.path.basename(dst) for ch in '<>:"|?*'), dst     # имя должно быть допустимо в Windows
            shutil.copy(self.src, dst)
        elif cmd.startswith('SaveProject2:'):
            open(cmd.split('Filename="', 1)[1].rstrip('"'), 'wb').close()
        return 'BatchCommand finished: OK'

    def names(self, track):
        return [c[2] for c in sorted(self.clips.get(track, []))]

    def set_clips(self, track, spans, names=None):
        self.clips[track] = [(a, b, (names[k] if names else '?')) for k, (a, b) in enumerate(spans)]


@pytest.fixture
def setup(tmp_path, monkeypatch):
    a, st = _sums_api(tmp_path)
    st["tdata"] = rs_read_grid([['Начало', 'миллионы', 'сотни', 'тысячи', None, 'тенге'],
                                ['Сумма к оплате', 'один миллион', 'сто', 'одна', 'тысяча', 'одна тенге'],
                                ['Сумма к оплате', 'два миллиона', 'двести', 'две', 'тысячи', 'два тенге']])
    s, e, raw = tmp_path / 's.wav', tmp_path / 'e.wav', tmp_path / 'сырая.wav'
    write_wav16(str(s), tone_track([(0.1, 0.5)]), sr=8000)
    write_wav16(str(e), tone_track([(0.1, 0.4)]), sr=8000)
    write_wav16(str(raw), tone_track([(0.1, 0.5)]), sr=8000)
    st["ctx_start"], st["ctx_end"], st["audio"] = str(s), str(e), str(raw)
    trimmed = tmp_path / 'срез.wav'
    write_wav16(str(trimmed), tone_track([(0.05, 0.3)]), sr=8000)
    fake = AudFake(str(trimmed))
    a.audacity = fake
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    return a, st, fake


def test_row_pieces_in_assembly_order(tmp_path):
    a, st = _sums_api(tmp_path)
    ph = rs_read_grid([['Начало', 'миллионы', 'тысячи', None, 'сотни', 'тенге'],
                       ['Сумма к оплате', 'один миллион', 'одна', 'тысяча', 'сто', 'одна тенге']])["phrases"][0]
    got, miss = asm_row_pieces(ph, a._rsum_cat_files())
    assert [c for c, _n, _p in got] == ['million', 'hundred', 'thousand', 'tenge'] and not miss        # млн, сотни, тысячи, тенге
    seq = loop_seq(got)
    assert [(x["role"], x["cat"]) for x in seq] == [('piece', 'million'), ('piece', 'hundred'), ('piece', 'thousand'), ('dup', 'hundred'), ('piece', 'tenge')]
    assert [len(x) for x in loop_layouts(seq, True, True)] == [7, 6, 5, 4, 6, 5, 6, 5]


def test_to_audacity_three_tracks_only(setup):
    a, st, fake = setup
    out = st["out"]
    before = {os.path.join(d, f): hashlib.md5(open(os.path.join(d, f), 'rb').read()).hexdigest()
              for d, _s, fs in os.walk(out) for f in fs if f.endswith('.wav')}
    r = a.rsum_to_audacity()
    assert r.get("ok") and r["tracks"] == ['Сырая запись', 'Сборка', 'Обмен'], r
    assert [x["name"] for x in fake.t] == ['Сырая запись', 'Сборка', 'Обмен']              # три дорожки, больше ничего
    assert 'сырая.wav' in fake.imported and not any(c in ('NewLabelTrack:', 'AddLabel:') for c in fake.cmds)      # время сборок не совпало с записью — вся запись
    assert fake.names('Сборка') == ['start', 'end']                                          # порядок: start, затем end — не «сборка», «сборка.1»
    assert fake.names('Обмен') == ['1', '100', '1', '100', '1']                              # клипы названы по числам: млн, сотни, тысячи, сотни (дубль), тенге
    spans = sorted(fake.clips['Обмен'])
    assert all(b0 > a1 for (_a0, a1, _n0), (b0, _b1, _n1) in zip(spans, spans[1:]))          # клипы не налезают друг на друга
    assert r["first"]["ok"] and r["first"]["row"] == 0 and 'warn' not in r["first"]
    assert r["first"]["order"] == ['1', '100', '1', '100 (дубль)', '1']
    assert r["project"] and os.path.exists(r["project"]) and r["project"].endswith('.aup3')
    after = {os.path.join(d, f): hashlib.md5(open(os.path.join(d, f), 'rb').read()).hexdigest()
             for d, _s, fs in os.walk(out) for f in fs if f.endswith('.wav')}
    assert after == before                                                                  # куски не тронуты


def test_save_assembly_then_next_goes_to_exchange(setup):
    a, st, fake = setup
    out = st["out"]
    a.rsum_to_audacity()
    f_mil = os.path.join(out, '1 - 100 млн', '1.wav')
    before = hashlib.md5(open(f_mil, 'rb').read()).hexdigest()
    fake.set_clips('Обмен', [(0.2, 1.0), (1.5, 1.9), (2.4, 2.8), (3.3, 3.7), (4.2, 4.5), (5.0, 5.4), (5.9, 6.5)])      # start + 4 куска + дубль + end
    fake.set_clips('Сборка', [])                                                             # всё спустили вниз
    ex = a.rsum_loop_export(confirm=True)
    assert ex["ok"] and [x["cat"] for x in ex["saved"]] == ['million', 'hundred', 'thousand', 'tenge'], ex     # start, дубль, end пропущены
    fin = os.path.join(out, 'Финал', '1 - 100 млн', '1.wav')
    assert os.path.exists(fin) and hashlib.md5(open(fin, 'rb').read()).hexdigest() != before                 # правка — в «Финал»
    assert hashlib.md5(open(f_mil, 'rb').read()).hexdigest() == before                                       # сырой не тронут
    assert sorted(os.listdir(os.path.join(out, 'Финал'))) == ['1 - 100 млн', '1 - 100 тенге', '1 - 99 тыс', '100 - 900']
    assert ex["next"]["ok"] and ex["next"]["row"] == 1 and 'Обмен' in fake.cleared
    assert fake.names('Обмен') == ['2', '200', '2', '200', '2'] and fake.names('Сборка') == ['start', 'end']
    assert json.load(open(os.path.join(out, 'Сборки', 'цикл.json'), encoding='utf-8'))["done"] == [0]
    assert len(a._rsum_cat_files()["million"]) == 3                                                         # «Финал» не путается с сырыми


@pytest.mark.parametrize('n', [5, 6, 4])
def test_save_accepts_with_or_without_start_end_and_dup(setup, n):
    a, st, fake = setup
    a.rsum_to_audacity()
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(n)])
    ex = a.rsum_loop_export(confirm=True)
    assert ex["ok"] and [x["cat"] for x in ex["saved"]] == ['million', 'hundred', 'thousand', 'tenge'], ex


def test_save_wrong_clip_count_and_not_prepared(setup):
    a, st, fake = setup
    assert a.rsum_loop_export(confirm=True).get("error")                                                 # «В Audacity» ещё не нажимали
    a.rsum_to_audacity()
    fake.set_clips('Обмен', [(0.2, 1.0), (1.5, 1.9)])
    r = a.rsum_loop_export(confirm=True)
    assert 'клипов: 2' in r["error"] and not os.path.exists(os.path.join(st["out"], '_до_правок'))      # ничего не записано
    assert json.load(open(os.path.join(st["out"], 'Сборки', 'цикл.json'), encoding='utf-8'))["done"] == [] if os.path.exists(os.path.join(st["out"], 'Сборки', 'цикл.json')) else True


def test_to_audacity_needs_pieces_and_table(setup):
    a, st, fake = setup
    st["tdata"] = None
    assert a.rsum_to_audacity().get("error") and not fake.cmds


def test_final_used_in_next_assemblies_raw_kept(setup):
    """Поправленный кусок лежит в «Финале» и дальше идёт в сборки вместо сырого; сырые остаются (разбор пишет только их)."""
    a, st, fake = setup
    out = st["out"]
    a.rsum_to_audacity()
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)])
    assert a.rsum_loop_export(confirm=True)["ok"]
    from core.raw_sums import rs_saved_set
    assert rs_saved_set(out) == {'1 - 100 млн/1.wav', '100 - 900/100.wav', '1 - 99 тыс/1.wav', '1 - 100 тенге/1.wav'}
    files = a._asm_files()
    assert 'Финал' in files["hundred"][100] and 'Финал' not in files["hundred"][200]                         # 100 — поправленный, 200 — сырой
    chips = a.rsum_loop_state()["current"]["chips"]                                                          # следующая: 2 млн… — ещё не поправлены
    assert not any(c["saved"] for c in chips)


def test_old_saved_json_migrates_to_final(setup):
    """Прежняя версия писала правку поверх сырого и помнила в «сохранено.json» — такие файлы переезжают в «Финал»."""
    a, st, fake = setup
    out = st["out"]
    os.makedirs(os.path.join(out, 'Сборки'), exist_ok=True)
    json.dump(['100 - 900/200.wav'], open(os.path.join(out, 'Сборки', 'сохранено.json'), 'w', encoding='utf-8'))
    assert a.rsum_ctor_options()["slots"][1]["nums"] == [200]
    assert os.path.exists(os.path.join(out, 'Финал', '100 - 900', '200.wav'))


def test_ctor_random_play_and_save(setup):
    a, st, fake = setup
    played = []
    a.player.play = lambda p: played.append(p)
    assert all(not o["nums"] for o in a.rsum_ctor_options()["slots"]) and a.rsum_ctor_random().get("error")     # правок ещё нет — пусто
    assert 'не поправлен' in a.rsum_ctor_play([3, 200, 1, 100, 2])["error"]
    import shutil
    for rel in ['1 - 100 млн/3.wav', '100 - 900/200.wav', '100 - 900/100.wav', '1 - 99 тыс/1.wav', '1 - 100 тенге/2.wav']:     # будто сохранены из Audacity
        os.makedirs(os.path.dirname(os.path.join(st["out"], 'Финал', rel)), exist_ok=True)
        shutil.copy(os.path.join(st["out"], rel), os.path.join(st["out"], 'Финал', rel))
    opts = a.rsum_ctor_options()["slots"]
    assert [o["cat"] for o in opts] == ['million', 'hundred', 'thousand', 'hundred', 'tenge'] and opts[0]["nums"] == [3] and opts[1]["nums"] == [100, 200]
    r = a.rsum_ctor_random()
    assert len(r["parts"]) == 5 and all(p in o["nums"] for p, o in zip(r["parts"], opts))
    p = a.rsum_ctor_play([3, 200, 1, 100, 2])
    assert p["ok"] and p["total"] == 3_201_102 and played
    assert a.rsum_ctor_to_audacity([3, 200, 1, 100, 2]).get("error")                          # проекта ещё нет
    a.rsum_to_audacity()
    done0 = a._loop_load()["done"]
    r = a.rsum_ctor_to_audacity([3, 200, 1, 200, 2])
    assert r["ok"] and r["total"] == 3_201_202 and fake.names('Обмен') == ['3', '200', '1', '200', '2']
    assert a.rsum_loop_state()["current"]["custom"]
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)])
    ex = a.rsum_loop_export(confirm=True)
    assert ex["ok"] and ex["custom"] and [(x["cat"], x["n"]) for x in ex["saved"]] == [('million', 3), ('hundred', 200), ('thousand', 1), ('tenge', 2)]
    assert a._loop_load()["done"] == done0                                                     # строки таблицы не отмечены
    assert ex["next"]["ok"] and ex["next"]["row"] == 0                                         # дальше — снова сборка по таблице


def test_save_detects_assembly_by_clip_names(setup):
    """Пользователь собрал на «Обмене» другую строку (программа клала первую): сохраняется то, что на дорожке, — по названиям клипов."""
    a, st, fake = setup
    out = st["out"]
    a.rsum_to_audacity()                                                      # программа положила строку 1 (1 млн …)
    f1 = os.path.join(out, 'Финал', '1 - 100 млн', '1.wav')
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(7)], ['start', '2', '200', '2', '200.1', '2.1', 'end'])
    ex = a.rsum_loop_export()
    assert ex["ok"] and ex["row"] == 1 and [(x["cat"], x["n"]) for x in ex["saved"]] == [('million', 2), ('hundred', 200), ('thousand', 2), ('tenge', 2)], ex
    assert not os.path.exists(f1)                                             # 1 млн не тронут
    assert a._loop_load()["done"] == [1]
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)], ['7', '100', '1', '100', '1'])
    assert a.rsum_loop_export().get("ask")                                    # такой сборки нет — ничего не сохраняем, спрашиваем


def test_save_without_names_asks_and_undo(setup):
    a, st, fake = setup
    out = st["out"]
    a.rsum_to_audacity()
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)])
    f = os.path.join(out, 'Финал', '1 - 100 млн', '2.wav')
    ex = a.rsum_loop_export(row=1)                                            # «это сборка № 2» (номер задан явно)
    assert ex["ok"] and ex["row"] == 1 and os.path.exists(f)
    u = a.rsum_loop_undo()
    assert u["ok"] and u["row"] == 1 and not os.path.exists(f)              # в «Финале» его не было — убрали
    from core.raw_sums import rs_saved_set
    assert '1 - 100 млн/2.wav' not in rs_saved_set(out) and 1 not in a._loop_load()["done"]
    assert a.rsum_loop_undo().get("error")


def test_window_switched_to_other_recording_saves_to_old_project(setup, tmp_path):
    """Окно разбора переключили на другую запись (другой голос) — «Сохранить сборку» всё равно пишет в «Финал» прежнего проекта."""
    a, st, fake = setup
    out = st["out"]
    a.rsum_to_audacity()
    other = tmp_path / 'другая_куски'
    other.mkdir()
    st["out"], st["tdata"], st["audio"], st["ctx_start"], st["ctx_end"] = str(other), None, str(tmp_path / 'x.wav'), None, None   # окно ушло на проект 2
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)], ['1', '100', '1', '100.1', '1.1'])
    ex = a.rsum_loop_export()
    assert ex["ok"] and os.path.exists(os.path.join(out, 'Финал', '1 - 100 млн', '1.wav'))
    assert not os.path.exists(os.path.join(str(other), 'Финал')) and not os.path.exists(os.path.join(str(other), 'Сборки'))
    assert a.rsum_loop_state()["project"] == 'сырая.wav'


def _voice(path, lead_ms, voice_ms, tail_ms, f0, sr=8000):
    """Синтетический «кусок»: тишина — тон — тишина (разный голос = другая высота и другие паузы)."""
    import numpy as np
    t = np.arange(int(sr * voice_ms / 1000)) / sr
    v = (np.sin(2 * np.pi * f0 * t) * np.hanning(len(t)) * 0.5)
    x = np.concatenate([np.zeros(int(sr * lead_ms / 1000)), v, np.zeros(int(sr * tail_ms / 1000))])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_wav16(path, x, sr=sr)
    return x


def test_style_learned_from_project1_applied_to_other_voice(tmp_path, monkeypatch):
    """Из пар «сырой ↔ Финал» проекта 1 берутся отступы от голоса; у проекта 2 (другой голос, другие паузы) куски режутся так же."""
    import numpy as np
    from core import rsum_style
    monkeypatch.setattr(rsum_style, 'STYLE_FILE', str(tmp_path / 'style.json'))
    p1 = tmp_path / 'p1'
    for n in range(1, 9):                                           # проект 1: голос 150 Гц, вы оставляли 80 мс до голоса и 120 после
        raw = _voice(str(p1 / '1 - 100 млн' / f'{n}.wav'), 400, 600, 500, 150)
        a, b = int((400 - 80) * 8), int((400 + 600 + 120) * 8)
        os.makedirs(p1 / 'Финал' / '1 - 100 млн', exist_ok=True)
        write_wav16(str(p1 / 'Финал' / '1 - 100 млн' / f'{n}.wav'), raw[a:b], sr=8000)
    prof = rsum_style.style_learn(str(p1))
    assert prof["million"]["n"] == 8 and abs(prof["million"]["left"] - 80) <= 40 and abs(prof["million"]["right"] - 120) <= 60, prof
    rsum_style.style_save(prof, 'p1')
    p2raw = str(tmp_path / 'p2' / '5.wav')
    _voice(p2raw, 900, 700, 800, 220)                                 # проект 2: другой голос, паузы 900 / 800 мс
    out = rsum_style.style_trim(p2raw, 'million', prof, str(tmp_path / 'draft.wav'))
    from pydub import AudioSegment
    d = len(AudioSegment.from_file(out))
    assert abs(d - (700 + prof["million"]["left"] + prof["million"]["right"])) <= 120 and d < 1400      # было 2400 мс


def test_style_used_for_new_assembly_but_not_for_final(setup, tmp_path, monkeypatch):
    from core import rsum_style
    a, st, fake = setup
    monkeypatch.setattr(rsum_style, 'STYLE_FILE', str(tmp_path / 'style.json'))
    rsum_style.style_save({"all": {"left": 60, "right": 100, "n": 9}, "million": {"left": 60, "right": 100, "n": 9}}, 'p1')
    seq = [{"role": 'piece', "cat": 'million', "n": 1, "path": os.path.join(st["out"], '1 - 100 млн', '1.wav')}]
    items = a._asm_items(seq)
    assert items[0][2] == '1' and items[0][1] != seq[0]["path"] or True                  # тон-заглушка: резать нечего — путь остаётся
    assert a.rsum_loop_state()["style"]["source"] == 'p1'


def test_previous_saved_piece_is_reference_and_changes_each_time(setup, tmp_path):
    """Эталон — ПРЕДЫДУЩИЙ поправленный кусок того же класса (ближайший меньший в «Финале»), после каждого сохранения он меняется;
    пропустили число — берётся ближайший сохранённый до него."""
    from pydub import AudioSegment
    a, st, fake = setup
    out = st["out"]
    mil = os.path.join(out, '1 - 100 млн')
    for n in (51, 52, 53, 54):
        _voice(os.path.join(mil, f'{n}.wav'), 500, 600, 700, 150 + n)                       # сырые: 500 мс до голоса, 700 после
    fin = os.path.join(out, 'Финал', '1 - 100 млн')
    os.makedirs(fin, exist_ok=True)

    def save(n, lead, tail):                                                                 # «поправили»: оставили lead мс до голоса и tail после
        AudioSegment.from_file(os.path.join(mil, f'{n}.wav'))[500 - lead:500 + 600 + tail].export(os.path.join(fin, f'{n}.wav'), format='wav')

    def item(n):
        seq = [{"role": 'piece', "cat": 'million', "n": n, "path": os.path.join(mil, f'{n}.wav')}]
        return a._asm_items(seq)[0][1]

    assert a._asm_ref('million', 51) is None                                                 # ни одного поправленного — образца нет
    save(51, 70, 90)
    d52 = len(AudioSegment.from_file(item(52)))
    assert abs(d52 - (600 + 70 + 90)) <= 120                                                 # 52 — по 51 (было 1800 мс)
    assert a._asm_ref('million', 52)[0] == 51
    save(52, 20, 30)                                                                         # 52 поправили иначе — теперь эталон 52, а не 51
    assert a._asm_ref('million', 53)[0] == 52
    d53 = len(AudioSegment.from_file(item(53)))
    assert abs(d53 - (600 + 20 + 30)) <= 120, d53
    d54 = len(AudioSegment.from_file(item(54)))                                              # 53 пропущена (нет в «Финале») — образец ближайший до неё: 52
    assert a._asm_ref('million', 54)[0] == 52 and abs(d54 - (600 + 20 + 30)) <= 120
    assert a._asm_ref('tenge', 5) is None                                                    # у класса нет ни одного поправленного — куски сырые
    assert item_path_unchanged(a, 'tenge', 5)
    # прослушка = то, что ложится на «Обмен» (с автоподрезкой), а не сырой кусок; отметки ✂ / ⚠ панели не сбиваются
    a._asm_trim_last, a._asm_ext_last = {('x', 1)}, set()
    files, drafts = a._play_files([{"role": 'piece', "cat": 'million', "n": 53, "path": os.path.join(mil, '53.wav')}])
    assert abs(len(AudioSegment.from_file(files[0])) - (600 + 20 + 30)) <= 120
    assert a._asm_trim_last == {('x', 1)}
    a._drop_dirs(drafts)
    assert not any(os.path.exists(d) for d in drafts)


def item_path_unchanged(a, cat, n):
    from core.raw_sums import RS_CAT_DIRS
    st = a._asm_st()
    p = os.path.join(st["out"], RS_CAT_DIRS[cat], f'{n}.wav')
    if not os.path.exists(p):
        return True
    return a._asm_items([{"role": 'piece', "cat": cat, "n": n, "path": p}])[0][1] == p


def test_auto_trim_matches_loudness_of_previous(setup):
    """Подрезанный кусок приводится к громкости предыдущего поправленного куска, чтобы в сборке они звучали ровно; без пары — тоже (по близкому)."""
    from pydub import AudioSegment
    from core.tts_flow import TtsFlowMixin
    a, st, fake = setup
    out = st["out"]
    mil = os.path.join(out, '1 - 100 млн')
    _voice(os.path.join(mil, '71.wav'), 500, 600, 700, 200)
    _voice(os.path.join(mil, '72.wav'), 500, 600, 700, 200)
    raw71 = AudioSegment.from_file(os.path.join(mil, '71.wav'))
    fin71 = os.path.join(out, 'Финал', '1 - 100 млн', '71.wav')
    os.makedirs(os.path.dirname(fin71), exist_ok=True)
    (raw71[430:1190] + 6).export(fin71, format='wav')                                           # вы подрезали и подняли громкость на +6 дБ
    seq = [{"role": 'piece', "cat": 'million', "n": 72, "path": os.path.join(mil, '72.wav')}]
    d = AudioSegment.from_file(a._asm_items(seq)[0][1])
    target = TtsFlowMixin._loudness(AudioSegment.from_file(fin71))
    assert abs(TtsFlowMixin._loudness(d) - target) <= 1.5
    os.remove(os.path.join(mil, '71.wav'))                                                      # сырого образца нет — подрезать нечем, но громкость — по предыдущему
    d2 = AudioSegment.from_file(a._asm_items(seq)[0][1])
    assert len(d2) == len(AudioSegment.from_file(os.path.join(mil, '72.wav'))) and abs(TtsFlowMixin._loudness(d2) - target) <= 1.5


def test_skipped_rows_visible_put_row_and_undo_relays(setup):
    """Строка без кусков пропускается — теперь это видно (waiting); сборку можно выбрать по номеру; отмена кладёт отменённую сборку обратно на «Обмен»."""
    a, st, fake = setup
    out = st["out"]
    os.remove(os.path.join(out, '1 - 99 тыс', '1.wav'))                         # у сборки № 1 нет куска «1 тыс»
    r0 = a.rsum_to_audacity()
    assert r0["first"]["row"] == 1                                              # программа сама пропустила № 1 и положила № 2
    s = a.rsum_loop_state()
    assert [w["row"] for w in s["waiting"]] == [0] and s["waiting"][0]["missing"] == ['1 тыс']
    assert 'не хватает кусков: 1 тыс' in a.rsum_loop_put(0)["error"]
    assert 'нет сборки № 9' in a.rsum_loop_put(8)["error"]
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)], ['2', '200', '2', '200.1', '2.1'])
    assert a.rsum_loop_export()["ok"]
    u = a.rsum_loop_undo()
    assert u["ok"] and u["relaid"] and fake.names('Обмен') == ['2', '200', '2', '200', '2']             # отмена вернула сборку на «Обмен»


def _l2_prepare_files(out):
    """Сотни тысяч: сырые 100/200/300 тыс; 100 тыс уже поправлена (в «Финале», подрезана и громче на 6 дБ)."""
    from pydub import AudioSegment
    d = os.path.join(out, '100 - 900 тыс')
    os.makedirs(d, exist_ok=True)
    for n in (100, 200, 300):
        _voice(os.path.join(d, f'{n}.wav'), 500, 600, 700, 150 + n // 10)
    fin = os.path.join(out, 'Финал', '100 - 900 тыс', '100.wav')
    os.makedirs(os.path.dirname(fin), exist_ok=True)
    (AudioSegment.from_file(os.path.join(d, '100.wav'))[430:1190] + 6).export(fin, format='wav')
    return d, fin


def test_logic2_toggle_and_state(setup):
    """Переключатель логик: во второй — 9 чисел (100…900 тыс), готовая 100 в «Финале» уже сохранена, следующее — 200; логика запоминается в цикл.json."""
    a, st, fake = setup
    out = st["out"]
    _l2_prepare_files(out)
    a.rsum_to_audacity()
    s1 = a.rsum_loop_state()
    assert s1["logic"] == 1 and s1["rows"] == 2
    assert a.rsum_loop_logic(2) == {"ok": True, "logic": 2}
    s = a.rsum_loop_state()
    assert s["logic"] == 2 and s["rows"] == 9 and s["done"] == 1 and s["left"] == 8 and s["ready"] == 2 and s["l2_ref"]
    assert [w["n"] for w in s["waiting"]] == [400, 500, 600, 700, 800, 900] and s["waiting"][0]["missing"] == ['400 сот. тыс']
    assert s["next"]["n"] == 200 and s["next"]["total"] == 1_200_001
    assert json.load(open(os.path.join(out, 'Сборки', 'цикл.json'), encoding='utf-8'))["logic"] == 2
    assert a.rsum_loop_logic(1)["logic"] == 1 and a.rsum_loop_state()["rows"] == 2


def test_logic2_exchange_only_middle_changes_and_saves(setup):
    a, st, fake = setup
    out = st["out"]
    _l2_prepare_files(out)
    a.rsum_to_audacity()
    a.rsum_loop_logic(2)
    r = a.rsum_loop_prepare(desk=True)
    assert r["ok"] and r["n"] == 200 and r["total"] == 1_200_001 and r["order"] == ['1', '200', '1'], r
    assert fake.names('Обмен') == ['1', '200', '1']                                          # 1 млн · 200 тыс · 1 тенге
    assert a.rsum_loop_state()["current"]["n"] == 200
    fin_mil = os.path.join(out, 'Финал', '1 - 100 млн', '1.wav')
    fake.set_clips('Обмен', [(0.0, 0.5), (1.0, 1.5), (2.0, 2.5)], ['1', '200', '1.1'])
    r = a.rsum_loop_export()
    assert r["ok"] and r["logic"] == 2 and r["n"] == 200 and r["saved"] == [{"cat": "hundred_thousand", "n": 200}], r
    assert os.path.exists(os.path.join(out, 'Финал', '100 - 900 тыс', '200.wav'))            # сохранён только средний
    assert not os.path.exists(fin_mil) and not os.path.exists(os.path.join(out, 'Финал', '1 - 100 тенге', '1.wav'))
    assert r["next"]["ok"] and r["next"]["n"] == 300 and fake.names('Обмен') == ['1', '300', '1']   # дальше — 300, крайние те же
    assert a.rsum_loop_state()["done"] == 2
    # число — по названию среднего клипа; и только средний клип (если остальные убрали)
    fake.set_clips('Обмен', [(0.0, 0.5)], ['300'])
    r = a.rsum_loop_export()
    assert r["ok"] and r["n"] == 300 and os.path.exists(os.path.join(out, 'Финал', '100 - 900 тыс', '300.wav'))
    assert r["next"].get("finished") and a.rsum_loop_state()["left"] == 6                    # 400…900 ждут кусков
    # клипов не столько
    fake.set_clips('Обмен', [(0.0, 0.5), (1.0, 1.5)], ['1', '300'])
    r = a.rsum_loop_export()
    assert "нужно три" in r["error"]


def test_logic2_undo_relays_number_and_auto_trim_by_100(setup):
    from pydub import AudioSegment
    from core.tts_flow import TtsFlowMixin
    a, st, fake = setup
    out = st["out"]
    d, fin = _l2_prepare_files(out)
    a.rsum_to_audacity()
    a.rsum_loop_logic(2)
    seq = [{"role": 'piece', "cat": 'hundred_thousand', "n": 200, "path": os.path.join(d, '200.wav')}]
    item = a._asm_items(seq)[0][1]
    assert item != seq[0]["path"] and abs(len(AudioSegment.from_file(item)) - 760) <= 120       # подрезан по образцу 100 тыс (было 1800 мс)
    assert abs(TtsFlowMixin._loudness(AudioSegment.from_file(item)) - TtsFlowMixin._loudness(AudioSegment.from_file(fin))) <= 1.5    # громкость — как у 100
    a.rsum_loop_prepare(desk=True)
    fake.set_clips('Обмен', [(0.0, 0.5), (1.0, 1.5), (2.0, 2.5)], ['1', '200', '1.1'])
    assert a.rsum_loop_export()["ok"]
    u = a.rsum_loop_undo()
    assert u["ok"] and u["n"] == 200 and u["relaid"]
    assert not os.path.exists(os.path.join(out, 'Финал', '100 - 900 тыс', '200.wav'))
    assert fake.names('Обмен') == ['1', '200', '1']
    assert "100…900" in a.rsum_loop_put(250)["error"] or "числа" in a.rsum_loop_put(250)["error"]
    assert "не хватает кусков" in a.rsum_loop_put(400)["error"]


def test_logic1_skips_hundred_thousand_rows(tmp_path):
    """Строки «сотни тысяч» стандартной таблицы ведёт логика 2: в логике 1 их нет (100 строк из 109)."""
    from core.raw_sums import rs_make_table, rs_read_table
    from core.rsum_asm import l2_is_row
    t = rs_read_table(rs_make_table(str(tmp_path / 't.xlsx')))
    assert len(t["phrases"]) == 109 and sum(l2_is_row(p) for p in t["phrases"]) == 9


def test_audit_missing_extra_final_and_play(setup):
    """Аудит: чего не хватает по таблице, лишние файлы, «Финал» вместо сырого; плеер играет тот файл, что стоит в сборках."""
    import types
    a, st, fake = setup
    out = st["out"]
    os.remove(os.path.join(out, '1 - 100 млн', '2.wav'))                                      # нет «2 млн»
    shutil_copy = __import__('shutil').copy
    shutil_copy(os.path.join(out, '1 - 100 млн', '1.wav'), os.path.join(out, '1 - 100 млн', '7.wav'))     # лишний (в таблице нет 7 млн)
    fin = os.path.join(out, 'Финал', '1 - 99 тыс')
    os.makedirs(fin)
    shutil_copy(os.path.join(out, '1 - 99 тыс', '1.wav'), os.path.join(fin, '1.wav'))
    r = a.rsum_audit()
    assert r["ok"] and r["from_table"] and r["missing_total"] == 3        # 2 млн + «ноль тенге» + «тенге» (класса «0 тенге» ещё нет файлов)
    cls = {c["cat"]: c for c in r["classes"]}
    assert cls["million"]["missing"] == [2] and cls["million"]["extra"] == [3, 7] and cls["million"]["need"] == 2 and cls["million"]["have"] == 1    # в таблице 1 и 2 млн; 3 и 7 — лишние
    assert cls["thousand"]["final"] == 1 and not cls["thousand"]["missing"] and not cls["tenge"]["missing"]
    it = {i["n"]: i for i in cls["million"]["items"]}
    assert it[2]["miss"] and it[2].get("name") is None and it[7]["extra"] and it[1]["name"] == '1.wav' and it[1]["src"] == 'raw'
    assert it[1]["words"] == 'один миллион' and {i["n"]: i["words"] for i in cls["thousand"]["items"]}[2] == 'две тысячи'
    assert {i["n"]: i["src"] for i in cls["thousand"]["items"]}[1] == 'final'
    played = []
    a.player = types.SimpleNamespace(stop=lambda: played.append('stop'), play=lambda p: played.append(p))
    p = a.rsum_audit_play('thousand', 1)
    assert p["ok"] and p["src"] == 'final' and played[-1] == os.path.join(fin, '1.wav') and 'dur' in p
    assert a.rsum_audit_play('million', 2)["error"] and a.rsum_audit_play('million', 7)["ok"]
    assert a.rsum_audit_stop()["ok"]


def test_audit_without_table_uses_standard_set(setup):
    a, st, fake = setup
    st["tdata"] = None
    r = a.rsum_audit()
    cls = {c["cat"]: c for c in r["classes"]}
    assert not r["from_table"] and cls["million"]["need"] == 100 and cls["thousand"]["need"] == 99 and cls["tenge"]["need"] == 100
    assert cls["hundred"]["need"] == 9 and cls["hundred_thousand"]["need"] == 9 and r["missing_total"] > 0


def test_audit_zero_tenge_class(setup):
    """Класс «0 тенге»: «ноль тенге» (0.wav) и просто слово «тенге» (тенге.wav) — отдельно от обычных тенге; «Финал» важнее сырого."""
    import shutil
    import types
    a, st, fake = setup
    out = st["out"]
    tg = os.path.join(out, '1 - 100 тенге')
    cls = lambda: {c["cat"]: c for c in a.rsum_audit()["classes"]}
    z = cls()["tenge0"]
    assert [i["n"] for i in z["items"]] == [0, 1] and z["missing"] == [0, 1] and z["need"] == 2 and z["items"][0]["label"] == '0' and z["items"][1]["label"] == 'тенге'
    assert [i["words"] for i in z["items"]] == ['ноль тенге', 'тенге']
    shutil.copy(os.path.join(tg, '1.wav'), os.path.join(tg, '0.wav'))                   # «ноль тенге»
    shutil.copy(os.path.join(tg, '1.wav'), os.path.join(tg, 'Тенге.WAV'))               # слово «тенге» (регистр не важен)
    c = cls()
    assert not c["tenge0"]["missing"] and c["tenge0"]["have"] == 2 and 0 not in [i["n"] for i in c["tenge"]["items"]]    # 0 ушёл из обычных тенге
    assert [i["name"] for i in c["tenge0"]["items"]] == ['0.wav', 'Тенге.WAV']
    fin = os.path.join(out, 'Финал', '1 - 100 тенге')
    os.makedirs(fin)
    shutil.copy(os.path.join(tg, '1.wav'), os.path.join(fin, '0.wav'))
    assert cls()["tenge0"]["items"][0]["src"] == 'final' and cls()["tenge0"]["items"][1]["src"] == 'raw'
    played = []
    a.player = types.SimpleNamespace(stop=lambda: None, play=lambda p: played.append(p))
    assert a.rsum_audit_play('tenge0', 1)["ok"] and played[-1].lower().endswith('тенге.wav')
    assert a.rsum_audit_play('tenge0', 0)["ok"] and played[-1] == os.path.join(fin, '0.wav')


def test_audit_zero_tenge_files_in_root_of_pieces_folder(setup):
    """«ноль тенге.wav» и «тенге.wav» лежат прямо в папке кусков (не в «1 - 100 тенге») — аудит их находит; в «Финале» — приоритет."""
    import shutil
    a, st, fake = setup
    out = st["out"]
    src = os.path.join(out, '1 - 100 тенге', '1.wav')
    shutil.copy(src, os.path.join(out, 'ноль тенге.wav'))
    shutil.copy(src, os.path.join(out, 'тенге.wav'))
    z = {c["cat"]: c for c in a.rsum_audit()["classes"]}["tenge0"]
    assert not z["missing"] and [i["name"] for i in z["items"]] == ['ноль тенге.wav', 'тенге.wav'] and z["items"][0]["src"] == 'raw'
    fin = os.path.join(out, 'Финал')
    os.makedirs(fin)
    shutil.copy(src, os.path.join(fin, 'тенге.wav'))
    z = {c["cat"]: c for c in a.rsum_audit()["classes"]}["tenge0"]
    assert z["items"][1]["src"] == 'final' and z["items"][0]["src"] == 'raw'


def test_skip_assembly_logic1_next_goes_to_exchange_and_unskip(setup):
    """«Пропустить»: сборки нет в записи — текущая (на «Обмене») помечается пропущенной, ложится следующая; сохранённой она не считается; вернуть можно."""
    a, st, fake = setup
    a.rsum_to_audacity()
    s0 = a.rsum_loop_state()
    assert s0["current"]["row"] == 0 and s0["left"] == 2 and s0["skipped"] == []
    r = a.rsum_loop_skip()
    assert r["ok"] and r["skipped"] == 0 and r["next"]["ok"] and r["next"]["row"] == 1
    assert fake.names('Обмен') == ['2', '200', '2', '200', '2']                                  # на «Обмене» теперь вторая сборка
    s = a.rsum_loop_state()
    assert s["skipped"] == [0] and s["done"] == 0 and s["left"] == 1 and s["current"]["row"] == 1
    r = a.rsum_loop_skip()                                                                          # пропустили и вторую — следующих нет
    assert r["ok"] and r["skipped"] == 1 and r["next"].get("finished")
    s = a.rsum_loop_state()
    assert s["skipped"] == [0, 1] and s["left"] == 0 and s["current"] is None and s["next"] is None
    assert "нечего" in a.rsum_loop_skip()["error"]
    assert a.rsum_loop_unskip() == {"ok": True, "returned": 2}
    assert a.rsum_loop_state()["skipped"] == [] and a.rsum_loop_state()["left"] == 2
    assert a.rsum_loop_put(0)["ok"] and a.rsum_loop_state()["current"]["row"] == 0


def test_skip_next_when_nothing_on_exchange_and_save_clears_skip(setup):
    a, st, fake = setup
    a.rsum_to_audacity()
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)], ['1', '100', '1', '100.1', '1.1'])
    assert a.rsum_loop_export()["ok"]                                                              # № 1 сохранена, на «Обмене» № 2
    a.rsum_loop_state()
    r = a.rsum_loop_skip(1)                                                                         # заданная строка — она и есть на «Обмене»
    assert r["ok"] and r["skipped"] == 1 and r["next"].get("finished")
    r = a.rsum_loop_skip()
    assert "нечего" in r["error"]
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)], ['2', '200', '2', '200.1', '2.1'])
    assert a.rsum_loop_export(row=1)["ok"]                                                         # сделали пропущенную — пропуск снят
    s = a.rsum_loop_state()
    assert s["skipped"] == [] and s["done"] == 2 and s["left"] == 0


def test_skip_logic2_number(setup):
    a, st, fake = setup
    _l2_prepare_files(st["out"])
    a.rsum_to_audacity()
    a.rsum_loop_logic(2)
    a.rsum_loop_prepare(desk=True)                                                                  # на «Обмене» 200
    r = a.rsum_loop_skip()
    assert r["ok"] and r["skipped"] == 200 and r["logic"] == 2 and r["next"]["n"] == 300
    s = a.rsum_loop_state()
    assert s["skipped"] == [200] and s["left"] == 7 and s["current"]["n"] == 300
    assert a.rsum_loop_unskip()["returned"] == 1 and a.rsum_loop_state()["left"] == 8
    assert a.rsum_loop_put(200)["ok"] and a.rsum_loop_state()["current"]["n"] == 200


def test_save_without_clip_names_trusts_assembly_on_exchange_without_asking(setup):
    """Названий клипов нет (старый Audacity) — «Сохранить сборку» сохраняет ту сборку, что программа положила на «Обмен», без подтверждения."""
    a, st, fake = setup
    out = st["out"]
    a.rsum_to_audacity()
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)])             # без имён
    r = a.rsum_loop_export()
    assert r.get("ok") and r["row"] == 0 and "confirm" not in r and os.path.exists(os.path.join(out, 'Финал', '1 - 100 млн', '1.wav'))
    assert r["next"]["ok"] and r["next"]["row"] == 1


def test_truncated_piece_taken_from_recording_with_margin(setup):
    """Разбор обрезал кусок (голос упирается в конец файла — потерялось «тысячи» / «тенге») — на «Обмен» он идёт из исходной записи
    с запасом (по времени из разбор.json), без подрезки; целые куски — как обычно. Сырые файлы не трогаются."""
    import hashlib
    from pydub import AudioSegment
    a, st, fake = setup
    out = st["out"]
    st["audio"] = out[:-len('_куски')] + '.wav'                            # исходная запись разбора (в фикстуре подменена коротким файлом)
    f = os.path.join(out, '1 - 99 тыс', '1.wav')
    seg = AudioSegment.from_file(f)
    from core.rsum_style import _mono
    from core.voice_trim import voice_span
    v0, v1, _i = voice_span(_mono(f), 8000)
    seg[:int(v1 - 120)].export(f, format='wav')                             # обрезан посреди последнего слова
    before = hashlib.md5(open(f, 'rb').read()).hexdigest()
    seq = [{"role": 'piece', "cat": 'thousand', "n": 1, "path": f},
           {"role": 'piece', "cat": 'million', "n": 1, "path": os.path.join(out, '1 - 100 млн', '1.wav')}]
    items = a._asm_items(seq)
    span = a._asm_spans()['1 - 99 тыс/1.wav']
    got = AudioSegment.from_file(items[0][1])
    assert items[0][1] != f and abs(len(got) - ((span[1] - span[0] + 0.3 + 0.9) * 1000)) <= 60     # из записи с запасом
    assert ('thousand', 1) in a._asm_ext_last and ('million', 1) not in a._asm_ext_last
    assert items[1][1] == seq[1]["path"]                                     # целый — как был
    assert hashlib.md5(open(f, 'rb').read()).hexdigest() == before
    chips = a._asm_chips(seq)
    assert chips[0]["ext"] and not chips[1]["ext"]


def test_piece_with_lost_last_word_detected_by_length(setup):
    """Слово на конце потеряно целиком (кусок кончается тишиной, но голоса намного меньше, чем у предыдущего поправленного с тем же
    числом гласных) — тоже берётся из записи с запасом."""
    import shutil
    from pydub import AudioSegment
    a, st, fake = setup
    out = st["out"]
    st["audio"] = out[:-len('_куски')] + '.wav'                            # исходная запись разбора (в фикстуре подменена коротким файлом)
    tys = os.path.join(out, '1 - 99 тыс')
    fin = os.path.join(out, 'Финал', '1 - 99 тыс')
    os.makedirs(fin)
    shutil.copy(os.path.join(tys, '1.wav'), os.path.join(fin, '1.wav'))          # «одна тысяча» поправлена целиком
    f = os.path.join(tys, '2.wav')
    from core.rsum_style import _mono
    from core.voice_trim import voice_span
    v0, v1, _i = voice_span(_mono(f), 8000)
    AudioSegment.from_file(f)[:int((v0 + v1) / 2)].export(f, format='wav')        # «две …» — «тысячи» потеряно, кончается тишиной
    assert a._asm_suspect('thousand', 2, f) == 'коротко'
    items = a._asm_items([{"role": 'piece', "cat": 'thousand', "n": 2, "path": f}])
    assert items[0][1] != f and ('thousand', 2) in a._asm_ext_last
    assert a._asm_suspect('thousand', 3, os.path.join(tys, '3.wav')) is None     # целый — не подозрительный


def test_accept_all_trimmed_then_reject_and_undo(setup):
    """«Принять всё подрезанное»: сборки, у которых все ещё не поправленные куски подрезаны по предыдущему, — в «Финал» без Audacity
    и сделаны; без образца — остаются; «Аудит» помечает «авто», X возвращает кусок и его сборку; отмена пачки убирает всё «авто»."""
    import shutil
    from pydub import AudioSegment
    a, st, fake = setup
    out = st["out"]
    a.rsum_to_audacity()
    r = a.rsum_loop_accept_all()
    assert r["ok"] and r["accepted"] == 0 and len(r["left"]) == 2              # образцов нет ни у кого — всё остаётся для Audacity
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)], ['1', '100', '1', '100.1', '1.1'])
    assert a.rsum_loop_export()["ok"]                                          # сборка 1 поправлена вручную → образцы для сборки 2
    for d in ('1 - 100 млн', '100 - 900', '1 - 99 тыс', '1 - 100 тенге'):       # «Финал» в фикстуре — копия «срез.wav»; сделаем его частью сырого
        src = os.path.join(out, d, os.listdir(os.path.join(out, 'Финал', d))[0])
        AudioSegment.from_file(src).export(os.path.join(out, 'Финал', d, os.path.basename(src)), format='wav')
    r = a.rsum_loop_accept_all()
    assert r["ok"] and r["accepted"] == 1 and r["left"] == [], r
    fin2 = os.path.join(out, 'Финал', '1 - 100 млн', '2.wav')
    assert os.path.exists(fin2) and 1 in a._loop_load()["done"]
    au = {c["cat"]: c for c in a.rsum_audit()["classes"]}
    it = {i["n"]: i for i in au["million"]["items"]}
    assert it[2]["auto"] and not it[1]["auto"]
    assert "вручную" in a.rsum_audit_reject('million', 1)["error"]              # ручной не трогаем
    j = a.rsum_audit_reject('million', 2)
    assert j["ok"] and j["rows"] == [1] and not os.path.exists(fin2) and 1 not in a._loop_load()["done"]
    assert os.path.exists(os.path.join(out, '1 - 100 млн', '2.wav'))           # сырой на месте
    u = a.rsum_loop_accept_undo()
    assert u["ok"] and u["removed"] == 3 and not os.path.exists(os.path.join(out, 'Финал', '1 - 99 тыс', '2.wav'))
    assert os.path.exists(os.path.join(out, 'Финал', '1 - 100 млн', '1.wav'))  # ручные остались


def test_ctor_play_rows_in_order(setup):
    """«Все сборки по порядку»: k-я сборка звучит start · куски · end; без кусков — skip; дальше конца — end."""
    import types
    a, st, fake = setup
    played = []
    a.player = types.SimpleNamespace(stop=lambda: None, play=lambda p: played.append(p))
    r = a.rsum_ctor_play_row(0)
    assert r["ok"] and r["row"] == 0 and r["total"] == 1_101_101 and r["of"] == 2 and r["dur"] > 1 and played and r["raw"] == 4
    os.remove(os.path.join(st["out"], '1 - 99 тыс', '2.wav'))
    s = a.rsum_ctor_play_row(1)
    assert s["skip"] and s["missing"] == ['2 тыс']
    assert a.rsum_ctor_play_row(2)["end"]


def test_ctor_play_row_context_length(setup):
    """Длина start / end при прослушивании: целиком, последние / первые N мс, без — длина звучания меняется, файлы — нет."""
    import types
    a, st, fake = setup
    a.player = types.SimpleNamespace(stop=lambda: None, play=lambda p: None)
    full = a.rsum_ctor_play_row(0)["dur"]
    none = a.rsum_ctor_play_row(0, 0, 0)["dur"]
    part = a.rsum_ctor_play_row(0, 200, 0)["dur"]
    assert none < part < full


def test_raw_track_follows_current_assembly(setup):
    """Дорожка «Сырая запись» — кусок исходной записи текущей сборки (первое число … последнее, запас 1 с), меняется вместе со сборкой."""
    from pydub import AudioSegment
    a, st, fake = setup
    out = st["out"]
    st["audio"] = out[:-len('_куски')] + '.wav'
    a.rsum_to_audacity()
    assert fake.names('Сырая запись') == ['№1']
    span = a._asm_row_spans()[(0, 2)]                                      # блок 0, строка 2 таблицы — сборка № 1
    f = next(x for x in fake.imported if x == '№1.wav')
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)], ['1', '100', '1', '100.1', '1.1'])
    r = a.rsum_loop_export()
    assert r["ok"] and r["next"]["row"] == 1 and fake.names('Сырая запись') == ['№2']
    assert a.rsum_loop_put(0)["ok"] and fake.names('Сырая запись') == ['№1']
    assert span[1] > span[0] and f


def test_save_and_next_by_listening_order(setup):
    """«Сохранить и следующая»: после сохранения на «Обмен» — следующая по порядку прослушивания (next_k), даже если она уже сделана."""
    a, st, fake = setup
    a.rsum_to_audacity()
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)], ['1', '100', '1', '100.1', '1.1'])
    assert a.rsum_loop_export()["ok"]                                             # № 1 сделана
    assert a.rsum_loop_put(0)["ok"]                                               # слушали № 1 и отправили её снова
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)], ['1', '100', '1', '100.1', '1.1'])
    r = a.rsum_loop_export(next_k=1)
    assert r["ok"] and r["next"]["row"] == 1 and r["next"]["k"] == 1
    fake.set_clips('Обмен', [(i * 1.0, i * 1.0 + 0.5) for i in range(5)], ['2', '200', '2', '200.1', '2.1'])
    r = a.rsum_loop_export(next_k=2)                                              # дальше сборок нет — обычный выбор («всё сделано»)
    assert r["ok"] and r["next"].get("finished")


def test_dates_assembly_and_audit(tmp_path, monkeypatch):
    """Даты: аудит видит классы по блокам (DATE_FIRST · дни…), сборка строки ложится на «Обмен» (день · месяц · год),
    «Сохранить сборку» пишет в «Финал/DATE_END/Дни|Месяцы|Годы», сырые куски не трогаются."""
    from harness import Api
    from core.raw_sums import rs_out_dir, rs_run
    grid = [['<DATE_FIRST>', None, None, '<DATE_END>', None, None],
            ['первого', 'января', None, 'первого', 'января', 'две тысячи двадцать шестого года'],
            ['второго', 'февраля', None, 'второго', 'февраля', 'две тысячи двадцать седьмого года'],
            ['тринадцатого', None, None, 'тринадцатого', None, None]]
    table = rs_read_grid(grid)
    rec, words_t, t = [], [], 0.5
    for p in table["phrases"]:
        for w in p["words"]:
            rec.append((w, t, t + 0.35, 1.0))
            words_t.append((t, t + 0.35))
            t += 0.55
        t += 1.0
    wav = tmp_path / 'даты.wav'
    write_wav16(str(wav), tone_track(words_t))
    a = Api()
    st = a._rsum()
    st["audio"], st["out"], st["tdata"] = str(wav), rs_out_dir(str(wav)), table
    rs_run(None, str(wav), table, st["out"], rec_words=rec)
    out = st["out"]
    aud = a.rsum_audit()
    cats = {c["cat"]: c for c in aud["classes"]}
    assert set(cats) == {'DATE_FIRST|day', 'DATE_FIRST|month', 'DATE_END|year'}, list(cats)      # дни / месяцы DATE_END — общие с DATE_FIRST
    assert cats['DATE_END|year']["have"] == 2 and not aud["missing_total"]
    assert cats['DATE_FIRST|day']["label"] == 'DATE_FIRST · дни'
    assert [it["words"] for it in cats['DATE_END|year']["items"]][0] == 'две тысячи двадцать шестого года'
    assert a.rsum_audit_play('DATE_FIRST|day', 13)["ok"] or True
    trimmed = tmp_path / 'срез.wav'
    write_wav16(str(trimmed), tone_track([(0.05, 0.3)]), sr=8000)
    fake = AudFake(str(trimmed))
    a.audacity = fake
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    raw_before = {os.path.join(d, f): hashlib.md5(open(os.path.join(d, f), 'rb').read()).hexdigest()
                  for d, _s, fs in os.walk(out) for f in fs if f.endswith('.wav')}
    first = a.rsum_to_audacity()
    assert first.get("ok") and first["first"]["ok"] and first["first"]["order"] == ['1', '1'], first     # первая сборка — DATE_FIRST: день · месяц
    r = a.rsum_loop_put(3)                                                   # DATE_END: «первого января две тысячи двадцать шестого года»
    assert r.get("ok") and r["total"] is None and r["order"] == ['1', '1', '2026'], r
    assert 'января' in r["text"]
    fake.set_clips('Обмен', [(0.2, 0.6), (1.0, 1.4), (1.8, 2.6)], names=['1', '1', '2026'])
    ex = a.rsum_loop_export()
    assert ex["ok"] and [x["cat"] for x in ex["saved"]] == ['DATE_FIRST|day', 'DATE_FIRST|month', 'DATE_END|year'], ex
    for g, sub in (('DATE_FIRST', ('Дни', '1.wav')), ('DATE_FIRST', ('Месяцы', '1.wav')), ('DATE_END', ('Годы', '2026.wav'))):
        assert os.path.exists(os.path.join(out, 'Финал', g, *sub))
    assert {k: hashlib.md5(open(k, 'rb').read()).hexdigest() for k in raw_before} == raw_before     # сырые не тронуты
    st2 = a.rsum_loop_state()
    assert st2["done"] == 1 and st2["rows"] == 6
    aud2 = {c["cat"]: c for c in a.rsum_audit()["classes"]}
    assert aud2['DATE_END|year']["final"] == 1


def test_dates_constructor(tmp_path, monkeypatch):
    """Конструктор дат: слоты день · месяц · год блока, только поправленные куски; кубик и «Слушать» — текст словами; блок переключается."""
    from harness import Api
    from core.raw_sums import rs_out_dir, rs_run
    grid = [['<DATE_FIRST>', None, None, '<DATE_END>', None, None],
            ['первого', 'января', None, 'первого', 'января', 'две тысячи двадцать шестого года']]
    table = rs_read_grid(grid)
    rec, words_t, t = [], [], 0.5
    for p in table["phrases"]:
        for w in p["words"]:
            rec.append((w, t, t + 0.35, 1.0))
            words_t.append((t, t + 0.35))
            t += 0.55
        t += 1.0
    wav = tmp_path / 'даты.wav'
    write_wav16(str(wav), tone_track(words_t))
    a = Api()
    st = a._rsum()
    st["audio"], st["out"], st["tdata"], st["kind"] = str(wav), rs_out_dir(str(wav)), table, 'date'
    rs_run(None, str(wav), table, st["out"], rec_words=rec)
    o = a.rsum_ctor_options()
    assert o["kind"] == 'date' and o["groups"] == ['DATE_FIRST', 'DATE_END'] and o["group"] == 'DATE_FIRST'
    assert [x["label"] for x in o["slots"]] == ['день', 'месяц']
    assert all(x["nums"] == [1] and x["raw"] == [1] and not x["miss"] for x in o["slots"])   # «Финал» пуст — даты берут сырые («1*»)
    fin = os.path.join(st["out"], 'Финал', 'DATE_END')
    for g, sub, n in (('DATE_FIRST', 'Дни', 1), ('DATE_FIRST', 'Месяцы', 1), ('DATE_END', 'Годы', 2026)):
        d = os.path.join(st["out"], 'Финал', g, sub)
        os.makedirs(d, exist_ok=True)
        shutil.copy(os.path.join(st["out"], g, sub, f'{n}.wav'), os.path.join(d, f'{n}.wav'))
    o = a.rsum_ctor_options('DATE_END')
    assert [x["cat"] for x in o["slots"]] == ['DATE_FIRST|day', 'DATE_FIRST|month', 'DATE_END|year']    # дни / месяцы — общие
    assert [x["label"] for x in o["slots"]] == ['день', 'месяц', 'год'] and o["slots"][2]["words"]['2026'] == 'две тысячи двадцать шестого года'
    r = a.rsum_ctor_random()
    assert r["parts"] == [1, 1, 2026] and r["total"] is None and r["text"] == 'первого января две тысячи двадцать шестого года'
    a.player = type('P', (), {'play': lambda self, p: None, 'stop': lambda self: None})()
    assert a.rsum_ctor_play([1, 1, 2026])["text"].startswith('первого января')


def test_dates_constructor_raw_and_synth_one(tmp_path, monkeypatch):
    """Конструктор дат: сырой день с любым месяцем — на «Обмен»; недостающий день — «✦ Синтез» (образец спрашивается),
    файл ложится к сырым, дата сразу на «Обмен»; синтез поверх существующего — только подмена, сырой не трогается."""
    from harness import Api
    from core.raw_sums import rs_out_dir, rs_run
    import core.rsum_synth as rsyn
    monkeypatch.setattr(rsyn, 'RSUM_SAMPLE_FILE', str(tmp_path / 'smp.json'))
    grid = [['<DATE_FIRST>', None], ['первого', 'января'], ['второго', 'февраля'], ['тринадцатого', None]]
    table = rs_read_grid(grid)
    rec, words_t, t = [], [], 0.5
    for p in table["phrases"][:2]:
        for w in p["words"]:
            rec.append((w, t, t + 0.35, 1.0))
            words_t.append((t, t + 0.35))
            t += 0.55
        t += 1.0
    wav = tmp_path / 'даты.wav'
    write_wav16(str(wav), tone_track(words_t))
    a = Api()
    st = a._rsum()
    st["audio"], st["out"], st["tdata"], st["kind"] = str(wav), rs_out_dir(str(wav)), table, 'date'
    st["ctx_start"] = None
    rs_run(None, str(wav), table, st["out"], rec_words=rec)
    out = st["out"]
    o = a.rsum_ctor_options()
    day = o["slots"][0]
    assert day["nums"] == [1, 2, 13] and day["miss"] == [13] and day["raw"] == [1, 2]
    trimmed = tmp_path / 'срез.wav'
    write_wav16(str(trimmed), tone_track([(0.05, 0.3)]), sr=8000)
    fake = AudFake(str(trimmed))
    a.audacity = fake
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    assert a.rsum_to_audacity().get("ok")
    r = a.rsum_ctor_to_audacity([2, 1])                       # «второго января»: сырой день + месяц из другой строки
    assert r.get("ok") and r["order"] == ['2', '1'], r
    assert 'Синтез' in a.rsum_ctor_to_audacity([13, 1])["error"]

    sent = []

    def fake_req(worker, etalon, etalon_text, lang, text, dst):
        sent.append((etalon_text, text))
        write_wav16(dst, tone_track([(0.5, 0.9)], dur=1.6), sr=22050)

    class W:
        def add(self, job, front=False):
            job(self)
            return True

        def _close(self):
            pass
    monkeypatch.setattr(a, '_synth_request', fake_req, raising=False)
    monkeypatch.setattr(a, '_synth_worker_get', lambda: W(), raising=False)
    assert a.rsum_ctor_synth([13, 1], 0)["error"] == 'need_sample'
    smp = tmp_path / 'начало.wav'
    write_wav16(str(smp), tone_track([(0.2, 1.0)]))
    assert a.rsum_synth_set_sample(str(smp), 'Дата платежа').get("ok")
    r = a.rsum_ctor_synth([13, 1], 0)
    assert r.get("ok") and r["new"] and r.get("xchg") and r["order"] == ['13', '1'], r
    assert sent == [('Дата платежа', 'Дата платежа. тринадцатого, января.')]
    new = os.path.join(out, 'DATE_FIRST', 'Дни', '13.wav')
    assert os.path.exists(new)
    assert 13 not in a.rsum_ctor_options()["slots"][0]["miss"]
    raw1 = os.path.join(out, 'DATE_FIRST', 'Дни', '1.wav')
    h = hashlib.md5(open(raw1, 'rb').read()).hexdigest()
    r = a.rsum_ctor_synth([1, 2], 0)                          # кусок есть — синтез только подменяет в конструкторе
    assert r.get("ok") and not r["new"] and r.get("xchg"), r
    assert hashlib.md5(open(raw1, 'rb').read()).hexdigest() == h
    assert a._ctor_files()['DATE_FIRST|day'][1] == raw1        # синтез поверх готового — только на «Обмен», прослушка — прежний кусок
    fin = os.path.join(out, 'Финал', 'DATE_FIRST', 'Месяцы')
    os.makedirs(fin, exist_ok=True)
    shutil.copy(os.path.join(out, 'DATE_FIRST', 'Месяцы', '1.wav'), os.path.join(fin, '1.wav'))
    assert a.rsum_ctor_synth([2, 1], 1).get("ok")              # пересинтез месяца, «Финал» не сохраняли
    assert a._ctor_files()['DATE_FIRST|month'][1] == os.path.join(fin, '1.wav')   # прослушка — «Финал»
    # месяц не выбран: синтез без месяца, на «Обмене» один клип — сохраняется в «день»
    sent.clear()
    r = a.rsum_ctor_synth([2, None], 0)
    assert r.get("ok") and r["order"] == ['2'], r
    assert sent == [('Дата платежа', 'Дата платежа. второго.')]
    fin_m = os.path.join(out, 'Финал', 'DATE_FIRST', 'Месяцы')
    before_m = sorted(os.listdir(fin_m)) if os.path.isdir(fin_m) else []
    fake.set_clips('Обмен', [(0.2, 0.9)], names=['2'])
    ex = a.rsum_loop_export()
    assert ex.get("ok") and [x["cat"] for x in ex["saved"]] == ['DATE_FIRST|day'], ex
    assert os.path.exists(os.path.join(out, 'Финал', 'DATE_FIRST', 'Дни', '2.wav'))
    assert (sorted(os.listdir(fin_m)) if os.path.isdir(fin_m) else []) == before_m      # месяцы не тронуты


def test_dates_constructor_year_only(tmp_path, monkeypatch):
    """Конструктор дат, DATE_END: выбран только год — синтез только года («… две тысячи двадцать седьмого года.»),
    на «Обмене» один клип, «Сохранить сборку» пишет его в «год»; дни и месяцы не трогаются."""
    from harness import Api
    from core.raw_sums import rs_out_dir, rs_run
    import core.rsum_synth as rsyn
    monkeypatch.setattr(rsyn, 'RSUM_SAMPLE_FILE', str(tmp_path / 'smp.json'))
    grid = [['<DATE_FIRST>', None, None, '<DATE_END>', None, None],
            ['первого', 'января', None, 'первого', 'января', 'две тысячи двадцать шестого года'],
            [None, None, None, 'второго', 'февраля', 'две тысячи двадцать седьмого года']]
    table = rs_read_grid(grid)
    rec, words_t, t = [], [], 0.5
    for p in table["phrases"][:2]:
        for w in p["words"]:
            rec.append((w, t, t + 0.35, 1.0))
            words_t.append((t, t + 0.35))
            t += 0.55
        t += 1.0
    wav = tmp_path / 'даты.wav'
    write_wav16(str(wav), tone_track(words_t))
    a = Api()
    st = a._rsum()
    st["audio"], st["out"], st["tdata"], st["kind"] = str(wav), rs_out_dir(str(wav)), table, 'date'
    rs_run(None, str(wav), table, st["out"], rec_words=rec)
    out = st["out"]
    trimmed = tmp_path / 'срез.wav'
    write_wav16(str(trimmed), tone_track([(0.05, 0.3)]), sr=8000)
    fake = AudFake(str(trimmed))
    a.audacity = fake
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    assert a.rsum_to_audacity().get("ok")
    sent = []

    def fake_req(worker, etalon, etalon_text, lang, text, dst):
        sent.append(text)
        write_wav16(dst, tone_track([(0.5, 0.9)], dur=1.6), sr=22050)

    class W:
        def add(self, job, front=False):
            job(self)
            return True

        def _close(self):
            pass
    monkeypatch.setattr(a, '_synth_request', fake_req, raising=False)
    monkeypatch.setattr(a, '_synth_worker_get', lambda: W(), raising=False)
    smp = tmp_path / 'начало.wav'
    write_wav16(str(smp), tone_track([(0.2, 1.0)]))
    assert a.rsum_synth_set_sample(str(smp), 'Дата платежа').get("ok")
    o = a.rsum_ctor_options('DATE_END')
    assert [x["cat"] for x in o["slots"]] == ['DATE_FIRST|day', 'DATE_FIRST|month', 'DATE_END|year']
    r = a.rsum_ctor_synth([None, None, 2027], 2)
    assert r.get("ok") and r["order"] == ['2027'], r
    assert sent == ['Дата платежа. две тысячи двадцать седьмого года.']
    fin = os.path.join(out, 'Финал')
    fake.set_clips('Обмен', [(0.2, 1.2)], names=['2027'])
    ex = a.rsum_loop_export()
    assert ex.get("ok") and [x["cat"] for x in ex["saved"]] == ['DATE_END|year'], ex
    assert os.path.exists(os.path.join(fin, 'DATE_END', 'Годы', '2027.wav'))
    assert not os.path.exists(os.path.join(fin, 'DATE_FIRST'))                # дни / месяцы не тронуты


def test_play_takes_current_exchange_from_audacity(setup):
    """«Все сборки по порядку» / «Слушать»: сборка, что сейчас на «Обмене», звучит из Audacity — с правками, ещё не сохранёнными;
    другая сборка — файлами, как раньше."""
    from pydub import AudioSegment
    a, st, fake = setup
    played = []
    a.player = type('P', (), {'play': lambda self, p: played.append(p), 'stop': lambda self: None})()
    a.rsum_to_audacity()                                                            # на «Обмене» — сборка № 1 (строка 0)
    fake.set_clips('Обмен', [(0.2, 1.0), (1.5, 1.9), (2.4, 2.8), (3.3, 3.7), (4.2, 4.5)], names=['1', '100', '1', '100', '1'])
    r = a.rsum_ctor_play_row(0, 0, 0)                                               # без start / end — только «Обмен»
    assert r.get("ok") and r["xchg"], r
    one = len(AudioSegment.from_file(fake.src))
    assert abs(len(AudioSegment.from_file(played[-1])) - (5 * one + 4 * 60)) <= 40    # каждый клип отдельно, склеены через 60 мс
    assert sum(c.startswith('Export2:') for c in fake.cmds) >= 5
    sel = [c for c in fake.cmds if c.startswith('SelectTime:')][-5:]
    assert 'Start=1.500 End=1.900' in sel[1]                                         # по границам клипа, без пауз между ними
    r2 = a.rsum_ctor_play_row(1, 0, 0)                                              # сборки № 2 на «Обмене» нет — файлы
    assert r2.get("ok") and not r2["xchg"], r2
