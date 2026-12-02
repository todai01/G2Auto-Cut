"""«В Audacity» (три дорожки) и срезка сумм по одной сборке: сборка на «Обмене» → сохранить → следующая. Audacity — заглушка."""
import hashlib
import json
import os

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
            shutil.copy(self.src, cmd.split('Filename="', 1)[1].split('"', 1)[0])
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
    assert 'сырая.wav' in fake.imported and not any(c in ('NewLabelTrack:', 'AddLabel:') for c in fake.cmds)      # меток и дорожек сумм нет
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
    c = a.rsum_loop_export()
    assert c["confirm"]["row"] == 0 and c["confirm"]["order"][0] == '1'      # названий нет — сперва подтверждение
    f = os.path.join(out, 'Финал', '1 - 100 млн', '2.wav')
    ex = a.rsum_loop_export(row=1)                                            # «это сборка № 2»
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
