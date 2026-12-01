"""«В Audacity» (три дорожки) и срезка сумм по одной сборке: сборка на «Обмене» → сохранить → следующая. Audacity — заглушка."""
import hashlib
import json
import os

import pytest

from core.raw_sums import rs_read_grid
from core.rsum_asm import asm_row_pieces, loop_layouts, loop_seq
from test_raw_sums import _sums_api, tone_track, write_wav16


class AudFake:
    """Audacity-заглушка: дорожки по именам, клипы задаёт тест (по имени дорожки), Export2 пишет звук."""
    def __init__(self, src_wav):
        self.cmds, self.t, self.clips, self.sel, self.src = [], [], {}, None, src_wav
        self.pasted, self.cleared = [], []
        self.save_ok = True

    def send_command(self, cmd, auto_start=False, timeout=20):
        import re
        import shutil
        self.cmds.append(cmd)
        if cmd.startswith('GetInfo: Type=Tracks'):
            return json.dumps(self.t) + '\nBatchCommand finished: OK'
        if cmd.startswith('GetInfo: Type=Clips'):
            return json.dumps([{"track": i, "start": a, "end": b} for i, x in enumerate(self.t) for a, b in self.clips.get(x["name"], [])]) + '\n'
        if cmd == 'New:':
            self.t = []
        elif cmd.startswith('Import2:'):
            self.t.append({"name": '', "kind": 'wave', "end": 5.0})
        elif cmd == 'NewMonoTrack:':
            self.t.append({"name": '', "kind": 'wave', "end": 0.0})
        elif cmd.startswith('SetTrack:'):
            m = re.match(r'SetTrack: Track=(\d+) Name="(.*)"', cmd)
            self.t[int(m.group(1))]["name"] = m.group(2)
        elif cmd.startswith('SelectTracks:'):
            self.sel = int(re.search(r'Track=(\d+)', cmd).group(1))
        elif cmd == 'RemoveTracks:':
            del self.t[self.sel]
        elif cmd == 'Paste:':
            name = self.t[self.sel]["name"]
            self.pasted.append(name)
            self.clips[name] = [(0.25, 1.0)]
        elif cmd == 'Delete:':
            self.cleared.append(self.t[self.sel]["name"])
            self.clips[self.t[self.sel]["name"]] = []
        elif cmd.startswith('Export2:'):
            shutil.copy(self.src, cmd.split('Filename="', 1)[1].split('"', 1)[0])
        elif cmd.startswith('SaveProject2:') and self.save_ok:
            open(cmd.split('Filename="', 1)[1].rstrip('"'), 'wb').close()
        return 'BatchCommand finished: OK'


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
    assert sum(c.startswith('Import2:') for c in fake.cmds) == 3 and any('сырая.wav' in c for c in fake.cmds if c.startswith('Import2:'))   # исходник + start/end + сборка
    assert not any(c in ('NewLabelTrack:', 'AddLabel:') for c in fake.cmds)                # меток и дорожек сумм нет
    assert fake.pasted == ['Сборка', 'Обмен'] and r["first"]["ok"] and r["first"]["row"] == 0
    assert r["first"]["order"] == ['million 1', 'hundred 100', 'thousand 1', 'hundred 100 (дубль)', 'tenge 1']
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
    fake.clips['Обмен'] = [(0.2, 1.0), (1.5, 1.9), (2.4, 2.8), (3.3, 3.7), (4.2, 4.5), (5.0, 5.4), (5.9, 6.5)]        # start + 4 куска + дубль + end
    fake.clips['Сборка'] = []                                                                # всё спустили вниз
    fake.pasted.clear()
    ex = a.rsum_loop_export()
    assert ex["ok"] and [x["cat"] for x in ex["saved"]] == ['million', 'hundred', 'thousand', 'tenge'], ex     # start, дубль, end пропущены
    assert hashlib.md5(open(f_mil, 'rb').read()).hexdigest() != before                       # файл заменён срезом
    bak = os.path.join(out, '_до_правок', '1 - 100 млн', '1.wav')
    assert hashlib.md5(open(bak, 'rb').read()).hexdigest() == before                         # оригинал сохранён
    assert ex["next"]["ok"] and ex["next"]["row"] == 1 and 'Обмен' in fake.cleared          # следующая сборка, прежняя убрана
    assert fake.pasted == ['Обмен', 'Сборка']                                                # и start / end вернулись на пустую «Сборку»
    assert json.load(open(os.path.join(out, 'Сборки', 'цикл.json'), encoding='utf-8'))["done"] == [0]


@pytest.mark.parametrize('n', [5, 6, 4])
def test_save_accepts_with_or_without_start_end_and_dup(setup, n):
    a, st, fake = setup
    a.rsum_to_audacity()
    fake.clips['Обмен'] = [(i * 1.0, i * 1.0 + 0.5) for i in range(n)]
    ex = a.rsum_loop_export()
    assert ex["ok"] and [x["cat"] for x in ex["saved"]] == ['million', 'hundred', 'thousand', 'tenge'], ex


def test_save_wrong_clip_count_and_not_prepared(setup):
    a, st, fake = setup
    assert a.rsum_loop_export().get("error")                                                 # «В Audacity» ещё не нажимали
    a.rsum_to_audacity()
    fake.clips['Обмен'] = [(0.2, 1.0), (1.5, 1.9)]
    r = a.rsum_loop_export()
    assert 'клипов: 2' in r["error"] and not os.path.exists(os.path.join(st["out"], '_до_правок'))      # ничего не записано
    assert json.load(open(os.path.join(st["out"], 'Сборки', 'цикл.json'), encoding='utf-8'))["done"] == [] if os.path.exists(os.path.join(st["out"], 'Сборки', 'цикл.json')) else True


def test_to_audacity_needs_pieces_and_table(setup):
    a, st, fake = setup
    st["tdata"] = None
    assert a.rsum_to_audacity().get("error") and not fake.cmds
