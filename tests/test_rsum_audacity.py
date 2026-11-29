"""«В Audacity» из «Разбора записи сумм» — без Audacity: команды пишутся в список, звук — синтетика."""
import glob
import os
import wave

from core.rsum_audacity import AUD_DESK, aud_plan, aud_render
from test_raw_sums import _sums_api, md5, tone_track, write_wav16


class FakeAudacity:
    """Отвечает как Audacity на GetInfo; Import2 / NewLabelTrack добавляют дорожку."""
    def __init__(self):
        self.cmds, self.tracks, self.new_ok, self.opened = [], 0, True, []

    def send_command(self, cmd, auto_start=False, timeout=20):
        self.cmds.append(cmd)
        if cmd.startswith('GetInfo: Type=Tracks'):
            return '[' + ','.join('{}' for _ in range(self.tracks)) + ']'
        if cmd.startswith('Import2:') or cmd == 'NewLabelTrack:':
            self.tracks += 1
        if cmd == 'New:' and self.new_ok:
            self.opened.append(self.tracks)                     # прежний проект остаётся как был
            self.tracks = 0
        if cmd.startswith('SaveProject2:'):
            p = cmd.split('Filename="', 1)[1].rstrip('"')
            open(p, 'wb').close()
        return 'BatchCommand finished: OK'


def test_plan_order_and_desk(tmp_path):
    a, st = _sums_api(tmp_path)
    out = st["out"]
    write_wav16(os.path.join(out, '1 - 100 тенге', '0.wav'), tone_track([(0.05, 0.3)]))
    s, e = tmp_path / 's.wav', tmp_path / 'e.wav'
    write_wav16(str(s), tone_track([(0.1, 0.5)]), sr=16000)
    write_wav16(str(e), tone_track([(0.1, 0.4)]))
    plan = aud_plan(out, str(s), str(e))
    assert [t["name"] for t in plan] == ['Сборка', '1 - 100 млн', '100 - 900', '1 - 99 тыс', '1 - 100 тенге']
    assert [l for l, _p in plan[-1]["pieces"]] == ['1', '2', '3', '0']        # ноль — в конце
    path, spots, rate = aud_render(plan[0], str(tmp_path), 8000)
    assert rate == 8000 and [l for l, *_ in spots] == ['start', 'end']
    assert abs((spots[1][1] - spots[0][2]) - AUD_DESK) < 0.01                 # свободное место на «Сборке»
    with wave.open(path) as w:
        assert w.getframerate() == 8000 and w.getnchannels() == 1


def test_to_audacity_builds_tracks_and_keeps_pieces(tmp_path, monkeypatch):
    a, st = _sums_api(tmp_path)
    out = st["out"]
    s = tmp_path / 's.wav'
    write_wav16(str(s), tone_track([(0.1, 0.5)]))
    st["ctx_start"] = str(s)
    before = {p: md5(p) for p in glob.glob(os.path.join(out, '**', '*.wav'), recursive=True)}
    fake = FakeAudacity()
    fake.tracks = 4                                             # в Audacity уже открыт чужой проект
    a.audacity = fake
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    r = a.rsum_to_audacity()
    assert r.get("ok"), r
    assert fake.opened == [4] and 'RemoveTracks:' not in fake.cmds and 'SelectAll:' not in fake.cmds
    assert [t["name"] for t in r["tracks"]] == ['Сырая запись', 'Сборка', '1 - 100 млн', '100 - 900', '1 - 99 тыс', '1 - 100 тенге']
    assert [t["n"] for t in r["tracks"]] == [1, 1, 3, 3, 3, 3]
    names = [c for c in fake.cmds if c.startswith('SetTrack:')]
    assert names[0] == 'SetTrack: Track=0 Name="Сырая запись"' and names[1] == 'SetTrack: Track=1 Name="Сборка"' and names[3] == 'SetTrack: Track=3 Name="1 - 100 млн"'
    assert sum(c == 'SplitDelete:' for c in fake.cmds) == 0 + 2 * 4                # паузы между кусками классов
    labels = [c for c in fake.cmds if c.startswith('SetLabel:')]
    assert len(labels) == 13 and labels[-1] == 'SetLabel: Label=12 Text="3"'
    assert r["project"] and os.path.exists(r["project"]) and r["project"].endswith('.aup3')
    assert {p: md5(p) for p in before} == before                                 # куски не тронуты


def test_to_audacity_no_new_project_touches_nothing(tmp_path, monkeypatch):
    """Новый проект не открылся — ничего не импортируем и не трогаем в открытом."""
    a, st = _sums_api(tmp_path)
    fake = FakeAudacity()
    fake.tracks, fake.new_ok = 3, False
    a.audacity = fake
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    monkeypatch.setattr('core.rsum_audacity.time.sleep', lambda s: None)
    r = a.rsum_to_audacity()
    assert r.get("error") and fake.tracks == 3
    assert not any(c.startswith(('Import2', 'Remove', 'SplitDelete', 'SaveProject')) for c in fake.cmds)


def test_to_audacity_without_pieces(tmp_path):
    import harness
    a = harness.Api()
    a._rsum()["out"] = str(tmp_path)
    assert a.rsum_to_audacity().get("error")


def test_to_audacity_raw_only(tmp_path, monkeypatch):
    """Есть только сырая запись: 1-я дорожка — она целиком, 2-я — пустая «Сборка» для работы руками."""
    import harness
    a = harness.Api()
    raw = tmp_path / 'сырая.wav'
    write_wav16(str(raw), tone_track([(0.1, 0.5)]))
    a._rsum()["audio"] = str(raw)
    fake = FakeAudacity()
    a.audacity = fake
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    r = a.rsum_to_audacity()
    assert r.get("ok"), r
    assert [t["name"] for t in r["tracks"]] == ['Сырая запись']
    assert any(c.startswith('Import2:') and 'сырая.wav' in c for c in fake.cmds)
    assert 'NewMonoTrack:' in fake.cmds and any('Name="Сборка"' in c for c in fake.cmds)
    assert not any(c == 'SplitDelete:' for c in fake.cmds) and raw.exists()


def test_pad_edges_uses_silence_only():
    """Запас по краям куска — только в тишине (соседнее слово не попадает), не больше RS_PAD."""
    import numpy as np
    from core.raw_sums import RS_FRAME, RS_PAD, rs_pad_edges
    db = np.full(300, -80.0)
    db[100:150] = -10.0                  # слово 1.00–1.50 с
    db[152:200] = -10.0                  # соседнее слово 1.52–2.00 с (пауза 20 мс)
    s, e = rs_pad_edges(db, -40.0, 1.00, 1.50)
    assert abs(s - (1.00 - RS_PAD)) < RS_FRAME * 1.5                 # слева — тишина, запас полный
    assert 1.50 <= e <= 1.52 + 1e-9                                  # справа — до соседнего слова, не дальше
    s2, e2 = rs_pad_edges(db, -40.0, 0.0, 0.4)
    assert s2 == 0.0 and e2 > 0.4


def test_to_audacity_while_running_uses_ready_pieces(tmp_path, monkeypatch):
    """Разбор идёт — «В Audacity» берёт уже нарезанное (битый / пишущийся файл пропускается), с предупреждением."""
    a, st = _sums_api(tmp_path)
    out = st["out"]
    bad = os.path.join(out, '1 - 100 тенге', '9.wav')
    open(bad, 'wb').write(b'RIFF')                                  # файл ещё пишется
    st["run"] = True
    fake = FakeAudacity()
    a.audacity = fake
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    r = a.rsum_to_audacity()
    assert r.get("ok") and r["running"] and 'идёт' in r["warn"], r
    assert [t["n"] for t in r["tracks"] if t["name"] == '1 - 100 тенге'] == [3]
