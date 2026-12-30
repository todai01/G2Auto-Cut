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
    assert 'нет исходной записи' in a.tts_find_take(0)["error"]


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


def test_replace_take_with_selection(studio, monkeypatch):
    """Замена записи дубля выделенным: тот же дубль, прежний звук — в корзине, «Проверенные» и исходник не тронуты."""
    a, st, U, wd = studio
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    aud = a.audacity = _Aud()
    raw = a._find_main_raw()
    i = next(k for k, t in enumerate(st["takes"]) if t.get("unit") is not None and t.get("raw") == raw)
    t = st["takes"][i]
    t.update(gain_db=3.0, approved=True)
    path = os.path.join(wd, t["file"])
    before = open(path, 'rb').read()
    saved = a._tts_target(st["units"][t["unit"]])
    os.makedirs(os.path.dirname(saved), exist_ok=True)
    open(saved, 'wb').write(before)
    a.tts_find_in_source(i)
    src = AudioSegment.from_file(raw)
    aud.next = src                                                       # ничего не выделено — дубль не меняется
    assert a.tts_find_replace(i)["error"] and open(path, 'rb').read() == before
    aud.next = src[3000:4400]
    n, unit = len(st["takes"]), t["unit"]
    r = a.tts_find_replace(i)
    assert r["index"] == i and len(st["takes"]) == n and t["unit"] == unit and abs(t["ms"] - 1400) < 30
    assert not t.get("approved") and "gain_db" not in t
    assert abs(t["src"][1] - 3000) < 40 and t["src"][0] == raw
    trash = os.path.join(wd, '_Корзина')
    assert any(open(os.path.join(trash, x), 'rb').read() == before for x in os.listdir(trash))
    assert open(saved, 'rb').read() == before and len(AudioSegment.from_file(raw)) == len(src)
    assert a.tts_find_in_source(i)["located"]                            # место заменённого дубля известно
    a.tts_send_to_audacity(i)                                            # в Audacity теперь дубль, а не исходник
    assert 'нет исходной записи' in a.tts_find_replace(i)["error"]


def test_rec_map_shows_place_and_gap(studio):
    """Полоска исходной записи: место дубля, длина записи; для фразы без записи — промежуток после предыдущей."""
    a, st, U, wd = studio
    raw = a._find_main_raw()
    total = len(AudioSegment.from_file(raw))
    found = sorted({t["unit"] for t in st["takes"] if t.get("unit") is not None and t.get("raw") == raw})
    i = next(k for k, t in enumerate(st["takes"]) if t.get("unit") == found[1])
    r = a.tts_rec_map(i, None)
    assert abs(r["total"] - total) < 30 and 0 <= r["cur"][0] < r["cur"][1] <= total + 30
    assert any(s[3] == i and s[:2] == r["cur"] for s in r["spans"])
    uid = found[2]
    prev_end = r["cur"][1]
    st["takes"] = [t for t in st["takes"] if t.get("unit") != uid]
    m = a.tts_rec_map(None, uid)
    assert m["after"] == st["units"][found[1]]["name"] and m["cur"][0] == prev_end and m["cur"][1] > m["cur"][0]
    assert a.tts_rec_map(10 ** 6, None) is None and a.tts_rec_map(None, 10 ** 6) is None


def _edge(a, st, i):
    """Что лежит в исходнике дубля слева от его края (запас), и сам дубль."""
    t = st["takes"][i]
    return t, AudioSegment.from_file(t["raw"])


def test_selection_keeps_margin(studio, monkeypatch):
    """Выделенное в Audacity: дубль — ровно выделенное, а в исходнике дубля есть запас с обеих сторон — край можно вытянуть."""
    a, st, U, wd = studio
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    aud = a.audacity = _Aud()
    raw = a._find_main_raw()
    i = next(k for k, t in enumerate(st["takes"]) if t.get("unit") is not None and t.get("raw") == raw)
    uid = st["takes"][i]["unit"]
    a.tts_find_in_source(i)
    src = AudioSegment.from_file(raw).set_channels(1)
    aud.next = src[5000:6500]
    for r in (a.tts_find_replace(i), a.tts_find_take(uid)):
        t, own = _edge(a, st, r["index"])
        lo, hi = t["orig"]
        assert abs(lo - 2000) < 5 and abs(hi - lo - 1500) < 5 and len(own) - hi > 1900
        assert abs(own[:lo].rms - src[3000:5000].rms) <= 2 and abs(own[hi:hi + 1000].rms - src[6500:7500].rms) <= 2
        assert abs(len(AudioSegment.from_file(os.path.join(wd, t["file"]))) - 1500) < 5
        c = a.tts_clips_load(r["index"])["clips"][0]
        assert c["lo"] < c["a"] and c["hi"] > c["b"]                      # на волне есть куда тянуть
        c["a"] -= 400                                                     # вытянули левый край
        a.tts_clips_apply(r["index"], [c])
        assert abs(st["takes"][r["index"]]["ms"] - 1900) < 5
    aud.next = src[5000:6200] + src[7000:8500]                            # внутри вырезали — запас по краям всё равно есть
    t, own = _edge(a, st, a.tts_find_take(uid)["index"])
    assert abs(t["orig"][0] - 2000) < 5 and len(own) - t["orig"][1] > 1900 and abs(t["ms"] - 2700) < 5
    aud.next = src[5000:6500].set_frame_rate(44100)                       # Audacity отдал другую частоту
    t, own = _edge(a, st, a.tts_find_take(uid)["index"])
    assert abs(t["orig"][0] - 2000) < 8 and own.frame_rate == 44100 and len(own) - t["orig"][1] > 1900
    aud.next = src[100:1100]                                              # у самого начала записи — сколько есть
    t, _own = _edge(a, st, a.tts_find_take(uid)["index"])
    assert abs(t["orig"][0] - 100) < 5
