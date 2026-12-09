"""«Нет записи»: найти в исходнике после предыдущей найденной фразы (Audacity) и забрать дублем."""
import os

from pydub import AudioSegment


class _Aud:
    def __init__(self):
        self.cmds, self.next = [], None

    def send_command(self, cmd, auto_start=False, timeout=20):
        self.cmds.append(cmd)
        if cmd.startswith('Export2:') and self.next is not None:
            self.next.export(cmd.split('Filename="', 1)[1].split('"', 1)[0], format='wav')
        return '[]' if cmd.startswith('GetInfo') else 'OK'


def test_find_missing_and_take(studio, monkeypatch):
    a, st, U, wd = studio
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    aud = _Aud()
    a.audacity = aud
    raw = a._find_main_raw()
    assert raw
    found = sorted({t["unit"] for t in st["takes"] if t.get("unit") is not None and t.get("raw") == raw})
    uid = found[2]
    prev_end = max(max(r[1] for r in a._tts_take_ranges(t)) for t in st["takes"]
                   if t.get("unit") is not None and t["unit"] < uid and t.get("raw") == raw)
    st["takes"] = [t for t in st["takes"] if t.get("unit") != uid]     # фраза «не нашлась»
    r = a.tts_find_missing(uid)
    assert r["status"] == 'ok' and r["from_ms"] == max(0, prev_end - 2000) and r["prev"]
    imp = next(c for c in aud.cmds if c.startswith('Import2:'))
    sent = AudioSegment.from_file(imp.split('Filename="', 1)[1].split('"', 1)[0])
    assert abs(len(sent) - len(AudioSegment.from_file(raw))) < 30 and sent.channels == 1   # вся запись, моно
    sel = next(c for c in aud.cmds if c.startswith('SelectTime:'))
    assert abs(float(sel.split('Start=')[1].split()[0]) * 1000 - r["from_ms"]) < 2

    aud.next = sent                                                     # ничего не выделили — вся запись
    assert 'вся запись' in a.tts_find_take(uid)["error"]
    aud.next = sent[r["from_ms"]:r["from_ms"] + (max(r["from_ms"] + 1000, r["to_ms"]) - r["from_ms"])]
    assert 'участок' in a.tts_find_take(uid)["error"]                  # весь участок поиска — тоже нет
    aud.next = sent[2000:3500]
    n0 = len(st["takes"])
    r = a.tts_find_take(uid)
    t = st["takes"][r["index"]]
    assert len(st["takes"]) == n0 + 1 and t["unit"] == uid and abs(t["ms"] - 1500) < 30
    assert os.path.exists(os.path.join(wd, t["file"])) and os.path.exists(t["raw"])
    assert a.tts_find_take(uid + 1)["error"]                            # другая фраза — сначала «Найти»
