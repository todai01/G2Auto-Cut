"""«Сборка» — Фраза с переменной: слоты начало / конец, значение из сервиса (заглушка), прослушка, сохранение."""
import os
import random
import shutil

from core import tts_varasm
from core.tts_varasm import var_random_date, var_random_sum, var_value_ok


def test_random_values_format():
    rng = random.Random(1)
    for _ in range(200):
        s = var_random_sum(rng)
        assert s.isdigit() and var_value_ok('sum', s)
        n = int(s)
        m, th, rest = n // 1_000_000, n // 1000 % 1000, n % 1000
        assert 1 <= m <= 100 and th // 100 == rest // 100 and th % 100 >= 1 and rest % 100 >= 1
        d = var_random_date(rng)
        assert var_value_ok('date', d) and int(d.split('.')[2]) <= 2025
    assert not var_value_ok('date', '01.01.2026') and not var_value_ok('sum', '1 101 101')


def test_slots_fetch_play_save(studio, tmp_path, monkeypatch):
    a, st, U, wd = studio
    monkeypatch.setattr(tts_varasm, 'VAR_CACHE', str(tmp_path / 'cache'))
    takes = [k for k, t in enumerate(st["takes"]) if t.get("unit") is not None]
    s0, s1 = takes[0], takes[1]
    r = a.tts_varasm_set({"start": s0, "end": s1, "kind": "sum", "end_shared": False})
    assert r["start"]["i"] == s0 and r["end"]["i"] == s1

    calls = []

    class Fake:
        def fetch(self, voice, text, lang, dst):
            calls.append((voice, text, lang))
            shutil.copy(os.path.join(wd, st["takes"][s0]["file"]), dst)
            return dst
    a._va_svc = Fake()
    r = a.tts_varasm_fetch()
    assert r["fetched"] and r["value"].isdigit() and calls[0][0] == 'kamila_r' and calls[0][2] in ('ru', 'kz')

    # имя без ввода — просим ввести
    a.tts_varasm_set({"kind": "name"})
    assert a.tts_varasm_fetch()["error"] == "need_name"

    class Missing:
        def fetch(self, *x):
            raise LookupError("нет такого имени")
    a._va_svc = Missing()
    a.tts_varasm_set({"name": "Гизат"})
    r = a.tts_varasm_fetch()
    assert r["error"] == "missing"
    own = tmp_path / 'свой.wav'
    shutil.copy(os.path.join(wd, st["takes"][s1]["file"]), own)
    r = a.tts_varasm_pick_file(str(own))
    assert r["file"] == str(own)

    played = []
    a.player.play = lambda p: played.append(p)
    r = a.tts_varasm_play()
    assert r["playing"] and r["var"] and played

    # сохранение: начало и конец — в Проверенные под названиями фраз дублей, старое — в корзину
    names = a.tts_varasm_state()["names"]
    d = os.path.join(wd, 'Проверенные')
    os.makedirs(d, exist_ok=True)
    old = os.path.join(d, names["start"] + '.wav')
    with open(old, 'wb') as f:
        f.write(b'old')
    r = a.tts_varasm_save()
    assert sorted(r["saved"]) == sorted([names["start"] + '.wav', names["end"] + '.wav'])
    assert os.path.getsize(old) > 100
    assert any(f.startswith(names["start"]) for f in os.listdir(os.path.join(wd, '_Корзина')))


def test_slot_survives_delete_and_base_name(studio):
    a, st, U, wd = studio
    t = st["takes"][2]
    t["unit"] = None
    a.tts_varasm_set({"start": 2})
    assert a.tts_varasm_save()["error"] == "need_base"
    a.tts_varasm_set({"base": "hi_1"})
    assert a.tts_varasm_state()["names"]["start"] == "hi_1_start"
    del st["takes"][0]                                  # номер на ленте сдвинулся — слот тот же дубль
    assert a.tts_varasm_state()["start"]["i"] == 1


def test_pretty_values():
    from core.tts_varasm import var_pretty
    assert var_pretty('sum', '8763718', 'ru')[0] == '8 763 718 ₸'
    assert var_pretty('sum', '1101101', 'ru')[1].startswith('один миллион сто одна тысяча')
    assert var_pretty('date', '05.03.2020', 'ru')[0] == '5 марта 2020 г.'
    assert var_pretty('date', '05.03.2020', 'kz')[0] == '2020 ж. 5 наурыз'


def test_to_audacity_three_clips(studio, tmp_path, monkeypatch):
    """«В Audacity»: чистый проект, начало · значение · конец — клипами на одной дорожке по порядку."""
    a, st, U, wd = studio
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    cmds = []

    class Aud:
        def send_command(self, cmd, auto_start=False, timeout=20):
            cmds.append(cmd)
            return '[]' if cmd.startswith('GetInfo') else 'OK'
    a.audacity = Aud()
    takes = [k for k, t in enumerate(st["takes"]) if t.get("unit") is not None]
    a.tts_varasm_set({"start": takes[0], "end": takes[1], "kind": "sum"})
    own = tmp_path / 'v.wav'
    shutil.copy(os.path.join(wd, st["takes"][takes[0]]["file"]), own)
    a.tts_varasm_pick_file(str(own))
    st["varasm"]["value"] = '1101101'
    r = a.tts_varasm_to_audacity()
    assert r["status"] == 'ok' and r["clips"] == ['начало', '1 101 101 ₸', 'конец']
    imports = [c for c in cmds if c.startswith('Import2:')]
    assert len(imports) == 3 and 'RemoveTracks:' in cmds
    assert imports[0].index('1_') < len(imports[0]) and '3_конец' in imports[2]


def test_from_audacity_takes_start_and_end(studio, monkeypatch):
    """«Из Audacity» / «Сохранить из Audacity»: клип «начало» — в дубль начала, «конец» — в дубль конца, переменная — мимо."""
    import json
    from pydub import AudioSegment
    a, st, U, wd = studio
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    sel = {}

    class Aud:
        def send_command(self, cmd, auto_start=False, timeout=20):
            if cmd.startswith('GetInfo: Type=Tracks'):
                return json.dumps([{"name": "Фраза с переменной", "kind": "wave"}])
            if cmd.startswith('GetInfo: Type=Clips'):
                return json.dumps([{"track": 0, "start": 0.0, "end": 1.0, "name": "1_начало"},
                                   {"track": 0, "start": 1.3, "end": 2.0, "name": "2_1 101 101 ₸"},
                                   {"track": 0, "start": 2.3, "end": 3.5, "name": "3_конец"}])
            if cmd.startswith('SelectTime:'):
                sel["len"] = float(cmd.split('End=')[1].split()[0]) - float(cmd.split('Start=')[1].split()[0])
            if cmd.startswith('Export2:'):
                AudioSegment.silent(int(sel["len"] * 1000), frame_rate=16000).export(
                    cmd.split('Filename="', 1)[1].split('"', 1)[0], format='wav')
            return 'OK'
    a.audacity = Aud()
    takes = [k for k, t in enumerate(st["takes"]) if t.get("unit") is not None]
    a.tts_varasm_set({"start": takes[0], "end": takes[1], "end_shared": False})
    r = a.tts_varasm_from_audacity(False)
    assert r["taken"] == ['начало', 'конец']
    assert abs(st["takes"][takes[0]]["ms"] - 1000) < 30 and abs(st["takes"][takes[1]]["ms"] - 1200) < 30
    r = a.tts_varasm_from_audacity(True)
    assert len(r["saved"]) == 2


def test_shared_end_saved_once(studio):
    """Общий конец («…это вы?»): первый раз сохраняется вместе с началом, дальше — только начало; снять «общий» — снова оба."""
    a, st, U, wd = studio
    takes = [k for k, t in enumerate(st["takes"]) if t.get("unit") is not None]
    a.tts_varasm_set({"start": takes[0], "end": takes[2]})
    pre = os.path.join(wd, 'Проверенные', a.tts_varasm_state()["names"]["end"] + '.wav')
    if os.path.exists(pre):
        os.remove(pre)                                                 # конец ещё не сохраняли
    r = a.tts_varasm_save()
    assert len(r["saved"]) == 2 and not r["kept_end"] and r["end_done"]
    end_file = os.path.join(wd, 'Проверенные', r["names"]["end"] + '.wav')
    mtime = os.path.getmtime(end_file)
    a.tts_varasm_set({"start": takes[1]})                              # следующая фраза — тот же конец
    r = a.tts_varasm_save()
    assert r["saved"] == [r["names"]["start"] + '.wav'] and r["kept_end"]
    assert os.path.getmtime(end_file) == mtime
    a.tts_varasm_set({"end_shared": False})
    assert len(a.tts_varasm_save()["saved"]) == 2


def test_synth_value_with_start_as_sample(studio, tmp_path, monkeypatch):
    """«✦ Синтез»: образец — дубль «Начало» и его текст, текст синтеза — сумма словами."""
    from core import tts_varasm
    monkeypatch.setattr(tts_varasm, 'VAR_CACHE', str(tmp_path / 'cache'))
    a, st, U, wd = studio
    takes = [k for k, t in enumerate(st["takes"]) if t.get("unit") is not None]
    a.tts_varasm_set({"start": takes[0], "kind": "sum"})
    st["varasm"]["value"] = '15110115'
    got = {}

    class W:
        def add(self, job, front=False):
            job(self)
        def _close(self):
            pass
    a._synth_worker_get = lambda: W()

    def fake_request(worker, ref, ref_text, lang, text, dst):
        got.update(ref=ref, ref_text=ref_text, text=text)
        shutil.copy(ref, dst)
    a._synth_request = fake_request
    r = a.tts_varasm_synth()
    assert r["synth"] and r["file"] and got["text"].startswith('пятнадцать миллионов сто десять тысяч')
    assert got["ref_text"] == U[st["takes"][takes[0]]["unit"]]["text"]
    assert a.tts_varasm_synth()["synth"]                               # второй раз — из кэша


def test_synth_piece_from_itself(studio, monkeypatch):
    """«✦ Синтез» в слоте: образец и текст — сам дубль; результат — новый дубль той же фразы в слоте, живой цел."""
    a, st, U, wd = studio
    takes = [k for k, t in enumerate(st["takes"]) if t.get("unit") is not None]
    a.tts_varasm_set({"start": takes[0]})
    live = dict(st["takes"][takes[0]])
    live_bytes = open(os.path.join(wd, live["file"]), 'rb').read()
    got = []

    class W:
        def add(self, job, front=False):
            job(self)
        def _close(self):
            pass
    a._synth_worker_get = lambda: W()

    def fake_request(worker, ref, ref_text, lang, text, dst):
        got.append((ref_text, text))
        shutil.copy(ref, dst)
    a._synth_request = fake_request
    n0 = len(st["takes"])
    r = a.tts_varasm_synth_piece('start')
    t = st["takes"][r["index"]]
    txt = U[live["unit"]]["text"]
    assert got[-1] == (txt, txt)                                        # образец и синтез — текст самой фразы
    assert len(st["takes"]) == n0 + 1 and t["synth"] and t["unit"] == live["unit"] and t["synth_of"] == live["file"]
    assert r["start"]["synth"] and r["start"]["live_i"] == takes[0]
    assert open(os.path.join(wd, live["file"]), 'rb').read() == live_bytes  # живой не тронут
    r2 = a.tts_varasm_synth_piece('start')                              # синтез из синтеза — образец снова живой
    assert len(st["takes"]) == n0 + 2 and st["takes"][r2["index"]]["synth_of"] == live["file"]
    assert a.tts_varasm_set({"start": takes[0]})["start"]["synth"] is False   # «↶ живой»
