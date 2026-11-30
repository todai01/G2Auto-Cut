"""Срезка сумм по одной сборке: сборка на дорожке «Сборка», экспорт срезанных кусков, следующая сборка."""
import os

from core.raw_sums import rs_read_grid
from core.rsum_asm import asm_row_pieces
from test_raw_sums import _sums_api, tone_track, write_wav16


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


def test_export_without_prepare_manual_assembly(tmp_path, monkeypatch):
    """Сборку собрали руками (программа её не готовила): экспорт берёт следующую строку таблицы, число клипов определяет start / end;
    куска, которого не было (сотни не нарезаны), создаётся в папке класса."""
    import json
    a, st = _sums_api(tmp_path)
    out = st["out"]
    st["tdata"] = rs_read_grid([['Начало', 'миллионы', 'сотни', 'тысячи', None, 'тенге'],
                                ['Сумма к оплате', 'один миллион', 'сто', 'одна', 'тысяча', 'одна тенге'],
                                ['Сумма к оплате', 'два миллиона', 'двести', 'две', 'тысячи', 'два тенге']])
    trimmed = tmp_path / 'срез.wav'
    write_wav16(str(trimmed), tone_track([(0.05, 0.3)]), sr=8000)
    fake = LoopFake(str(trimmed))
    a.audacity = fake
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    fake.clips = [(0.2, 1.0), (1.5, 1.9), (2.4, 2.8), (3.3, 3.7), (4.2, 4.5), (5.0, 5.4), (5.9, 6.5)]
    assert a.rsum_loop_state()["pending"] is False
    ex = a.rsum_loop_export()
    assert ex["ok"] and ex["manual"] and [x["cat"] for x in ex["saved"]] == ['million', 'hundred', 'thousand', 'tenge'], ex
    assert json.load(open(os.path.join(out, 'Сборки', 'цикл.json'), encoding='utf-8'))["done"] == [0]
    fake.clips = [(0.2, 1.0)]
    assert 'клипов' in a.rsum_loop_export()["error"]
