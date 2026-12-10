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
    st["takes"] = [t for t in st["takes"] if t.get("unit") != uid]     # фраза «не нашлась»
    r = a.tts_find_missing(uid)
    assert r["status"] == 'ok' and r["name"]
    imp = next(c for c in aud.cmds if c.startswith('Import2:'))
    sent = AudioSegment.from_file(imp.split('Filename="', 1)[1].split('"', 1)[0])
    assert abs(len(sent) - len(AudioSegment.from_file(raw))) < 30 and sent.channels == 1   # вся запись, моно
    assert not any(c.startswith('SelectTime:') for c in aud.cmds)       # ничего не выделяем — выделяет пользователь

    aud.next = sent                                                     # ничего не выделили — вся запись
    assert 'вся запись' in a.tts_find_take(uid)["error"]
    aud.next = sent[2000:3500]
    n0 = len(st["takes"])
    r = a.tts_find_take(uid)
    t = st["takes"][r["index"]]
    assert len(st["takes"]) == n0 + 1 and t["unit"] == uid and abs(t["ms"] - 1500) < 30
    assert os.path.exists(os.path.join(wd, t["file"])) and os.path.exists(t["raw"])
    assert os.path.exists(raw)                                          # исходник не тронут
    aud.next = sent[5000:6200]                                          # другая фраза — из той же записи, без повторной отправки
    n1 = len(st["takes"])
    imports = sum(c.startswith('Import2:') for c in aud.cmds)
    r2 = a.tts_find_take(found[0])
    assert len(st["takes"]) == n1 + 1 and st["takes"][r2["index"]]["unit"] == found[0]
    assert sum(c.startswith('Import2:') for c in aud.cmds) == imports
    a._tts_find = None                                                  # после перезапуска — из состояния проекта
    aud.next = sent[7000:8000]
    assert "index" in a.tts_find_take(found[1])


def test_find_take_needs_source_once(studio, monkeypatch):
    a, st, U, wd = studio
    a._tts_find = None
    st.pop("find_src", None)
    assert 'Найти в записи' in a.tts_find_take(0)["error"]


def test_find_in_source_selects_take_and_after(studio, monkeypatch):
    """Дубль нашёлся не тот (повтор диктора срезан): исходник в Audacity, выделены дубль и продолжение; забрать — новый повтор."""
    a, st, U, wd = studio
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    aud = _Aud()
    a.audacity = aud
    raw = a._find_main_raw()
    i = next(k for k, t in enumerate(st["takes"]) if t.get("unit") is not None and t.get("raw") == raw)
    t = st["takes"][i]
    ta = min(r[0] for r in a._tts_take_ranges(t))
    r = a.tts_find_in_source(i)
    assert r["located"] and abs(r["from_s"] * 1000 - max(0, ta - 1500)) < 2
    sel = next(c for c in aud.cmds if c.startswith('SelectTime:'))
    assert float(sel.split('End=')[1].split()[0]) > r["take_s"][1]
    imp = next(c for c in aud.cmds if c.startswith('Import2:'))
    sent = AudioSegment.from_file(imp.split('Filename="', 1)[1].split('"', 1)[0])
    n0 = len(st["takes"])
    aud.next = sent[int(r["from_s"] * 1000):int(r["to_s"] * 1000)]
    assert 'подсвеченный' in a.tts_find_take(t["unit"])["error"]      # весь участок без уточнения — нет
    aud.next = sent[int(r["take_s"][1] * 1000):int(r["take_s"][1] * 1000) + 1500]
    r2 = a.tts_find_take(t["unit"])
    assert len(st["takes"]) == n0 + 1 and st["takes"][r2["index"]]["unit"] == t["unit"]
