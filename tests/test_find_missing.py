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
    prev = next(t for t in st["takes"] if t.get("unit") == found[1] and t.get("raw") == raw)
    want = max(0, min(x[0] for x in a._tts_take_ranges(prev)) - 500)
    assert want > 0 and abs(r["from_s"] * 1000 - want) < 60 and r["prev"] == st["units"][found[1]]["name"]
    assert abs(len(sent) - (len(AudioSegment.from_file(raw)) - want)) < 30 and sent.channels == 1   # с прошлой фразы и до конца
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
    assert t["src"][0] == raw and abs(t["src"][1] - (want + 2000)) < 40  # место в исходнике найдено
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


def _place(a, raw, unit, at, ms=1000):
    return {"file": 'x.wav', "unit": unit, "raw": raw, "orig": [at, at + ms], "start_ms": at, "ms": ms}


def test_find_starts_from_last_cut_phrase(studio, monkeypatch):
    """Начало — последняя срезанная: забранная из Audacity, поправленная там же; узнанная не по порядку — не в счёт."""
    a, st, U, wd = studio
    raw = a._find_main_raw()
    lang = a._tts_unit_lang(0)
    u = [i for i in range(len(st["units"])) if a._tts_unit_lang(i) == lang][:6]
    assert len(u) == 6
    st["takes"] = [_place(a, raw, u[0], 1000), _place(a, raw, u[1], 90000),        # u1 узнана не там
                   _place(a, raw, u[2], 5000), _place(a, raw, u[5], 20000)]
    assert a._find_prev(u[3]) == (raw, 5000, u[2])
    assert a._find_prev(u[0])[2] is None                                           # первая — с начала записи
    st["takes"].append({"file": 'y.wav', "unit": u[3], "raw": 'z.wav', "found_manual": True, "src": [raw, 9000, 9900]})
    assert a._find_prev(u[4]) == (raw, 9000, u[3])                                 # только что забранная
    st["takes"].append({"file": 'w.wav', "unit": u[4], "raw": 'z.wav', "synth": True})
    assert a._find_prev(u[5]) == (raw, 9000, u[3])                                 # синтеза в записи нет


def test_find_place_survives_audacity_edit(studio, tmp_path):
    a, st, U, wd = studio
    raw = a._find_main_raw()
    i = next(k for k, t in enumerate(st["takes"]) if t.get("unit") is not None and t.get("raw") == raw)
    t = st["takes"][i]
    was = a._find_place(t)
    for _ in range(2):                                                             # второй возврат место не портит
        tmp = str(tmp_path / 'ed.wav')
        AudioSegment.from_file(os.path.join(wd, t["file"])).export(tmp, format='wav')
        a._tts_take_apply_audio(i, tmp)
        assert t["raw"] != raw and a._find_place(t) == was
