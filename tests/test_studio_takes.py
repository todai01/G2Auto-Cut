"""Студия: дубли не пропадают — смена таблицы, резервная копия tts_project.json, «Вернуть дубли» из «Чанки»."""
import json
import os
import shutil

import harness


def _disk_takes(wd):
    with open(os.path.join(wd, 'tts_project.json'), encoding='utf-8') as f:
        return json.load(f)["takes"]


def test_other_table_keeps_takes(studio, tmp_path):
    a, st, U, wd = studio
    n = len(st["takes"])
    moved = tmp_path / 'перенесли' / 'demo.xlsx'
    moved.parent.mkdir()
    shutil.copy(st["excel_path"], moved)                               # та же таблица в другой папке
    names = [U[t["unit"]]["name"] for t in st["takes"]]
    a.tts_load_excel(str(moved))
    st = a._tts()
    assert len(st["takes"]) == n and len(_disk_takes(wd)) == n
    assert [st["units"][t["unit"]]["name"] for t in st["takes"]] == names


def test_restore_from_backup(studio):
    a, st, U, wd = studio
    names = [U[t["unit"]]["name"] for t in st["takes"]]
    n = len(names)
    st["takes"] = []                                                   # дубли пропали
    a._tts_save()
    assert _disk_takes(wd) == []
    backups = [f for f in os.listdir(os.path.join(wd, '_Кэш')) if f.startswith('tts_project_до_')]
    assert len(backups) == 1
    assert a.tts_state()["free_chunks"] == n
    r = a.tts_restore_takes()
    assert r["backup"] == n and r["added"] == 0
    st = a._tts()
    assert sorted(st["units"][t["unit"]]["name"] for t in st["takes"]) == sorted(names)   # с привязкой к фразам
    assert len(_disk_takes(wd)) == n and a.tts_state()["free_chunks"] == 0


def test_restore_from_chunks_without_backup(studio):
    a, st, U, wd = studio
    n = len(st["takes"])
    data = json.load(open(os.path.join(wd, 'tts_project.json'), encoding='utf-8'))
    data["takes"] = []
    json.dump(data, open(os.path.join(wd, 'tts_project.json'), 'w', encoding='utf-8'))   # обнулили «снаружи», копии нет
    b = harness.Api()
    b.tts_open_project(wd)
    assert b.tts_state()["takes"] == []
    r = b.tts_restore_takes()
    assert r["added"] == n and r["backup"] == 0
    takes = b._tts()["takes"]
    assert all(t["unit"] is None and os.path.exists(os.path.join(wd, t["file"])) for t in takes)
    assert [t["chunk"] for t in takes] == sorted(t["chunk"] for t in takes)
    assert b.tts_restore_takes().get("error")                           # второй раз — нечего возвращать
    assert len(_disk_takes(wd)) == n


def test_single_delete_makes_no_backup(studio):
    a, st, U, wd = studio
    a.tts_take_delete(0)
    d = os.path.join(wd, '_Кэш')
    assert not os.path.isdir(d) or not [f for f in os.listdir(d) if f.startswith('tts_project_до_')]


class _AudExport:
    """Audacity-заглушка: Export2 пишет заданный звук (как будто там срезали лишнее)."""
    def __init__(self):
        self.next = None

    def send_command(self, cmd, auto_start=False, timeout=20):
        if cmd.startswith('Export2:') and self.next is not None:
            self.next.export(cmd.split('Filename="', 1)[1].split('"', 1)[0], format='wav')
        return '[]' if cmd.startswith('GetInfo') else 'OK'


def test_audacity_round_trip_twice_wave_follows(studio, monkeypatch):
    """Дубль в Audacity и обратно дважды: волна «Сборки» (исходник клипа) — от последней правки, не от первой."""
    from pydub import AudioSegment
    a, st, U, wd = studio
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    aud = _AudExport()
    a.audacity = aud
    i = 0
    src = AudioSegment.from_file(os.path.join(wd, st["takes"][i]["file"]))
    raws = []
    for cut_to in (len(src) - 300, len(src) - 900):                    # каждый раз срезали лишнее
        assert a.tts_send_to_audacity(i).get("status") == 'ok'
        aud.next = src[:cut_to]
        assert not a.tts_take_from_audacity(i).get("error")
        clips = a.tts_clips_load(i)["clips"]
        assert len(clips) == 1 and abs((clips[0]["b"] - clips[0]["a"]) - cut_to) <= 5
        raws.append(clips[0]["raw"])
        assert abs(len(AudioSegment.from_file(os.path.join(wd, st["takes"][i]["file"]))) - cut_to) <= 5
    assert raws[0] != raws[1] and all(os.path.exists(r) for r in raws)


def test_mixed_ru_kz_recording_each_phrase_from_its_language(studio, tmp_path):
    """Запись RU и KZ вперемешку: распознана двумя моделями; русская фраза берётся из русского потока, казахская — из казахского,
    на одно место записи — одна находка; неузнанная речь — дублем без фразы."""
    from pydub import AudioSegment
    a, st, U, wd = studio
    st["units"] = [{"id": 0, "text": "Ваша заявка принята в обработку", "name": "ru_1", "lang": "ru"},
                   {"id": 1, "text": "Сіздің өтінішіңіз қабылданды", "name": "kz_1", "lang": "kz"}]
    audio = AudioSegment.silent(8000, frame_rate=16000)
    raw = tmp_path / 'mix.wav'
    audio.export(str(raw), format='wav')
    pieces = [("0001", audio[0:3000], 0), ("0002", audio[3000:6000], 3000)]
    ru = [[("Ваша", 0.2, 0.5), (" заявка", 0.5, 0.9), (" принята", 0.9, 1.3), (" в", 1.3, 1.4), (" обработку", 1.4, 2.0)],
          [("Сезден", 0.2, 0.6), (" отениш", 0.6, 1.0), (" кабылданды", 1.0, 1.6)]]
    kz = [[("Ваша", 0.2, 0.5), (" заявка", 0.5, 0.9), (" қабылдады", 0.9, 1.3)],
          [("Сіздің", 0.2, 0.6), (" өтінішіңіз", 0.6, 1.0), (" қабылданды", 1.0, 1.6)]]
    chunks = tmp_path / 'Чанки'
    chunks.mkdir()
    takes = a._tts_build_takes_multi(audio, pieces, {"ru": ru, "kz": kz}, st["units"], str(chunks), str(raw))
    got = [(t["unit"], round(t["start_ms"] / 1000)) for t in takes if t["unit"] is not None]
    assert sorted(u for u, _ in got) == [0, 1]                                    # обе фразы найдены, каждая один раз
    by = {t["unit"]: t for t in takes if t["unit"] is not None}
    assert by[0]["start_ms"] < 2500 <= by[1]["start_ms"]                          # русская — в первом куске, казахская — во втором
    assert 'өтініш' in by[1]["heard"] and 'заявка' in by[0]["heard"]
    assert all(os.path.exists(os.path.join(str(tmp_path), t["file"])) for t in takes)


def test_export_raw_with_pad_and_repeats(studio, tmp_path):
    """«Выгрузить»: найденные дубли — кусками исходника с запасом 2 с, повторы — в «_повторы», ничего не перезаписано."""
    from utils.wav_io import wav_layout
    a, st, U, wd = studio
    found = [t for t in st["takes"] if t.get("unit") is not None and not t.get("rejected")]
    assert found
    dup = dict(found[0]); dup["chunk"] = 999                           # второй дубль той же фразы
    st["takes"].append(dup)
    for t in st["takes"]:
        t["i"] = st["takes"].index(t)
    dst = tmp_path / 'выгрузка'
    dst.mkdir()
    r = a.tts_export_raw(str(dst))
    assert r["ok"] and r["count"] == len(found) + 1 and r["repeats"] == 1
    out = r["dir"]
    from core.tts_flow import clean_name
    base = clean_name(U[found[0]["unit"]]["name"])
    assert os.path.exists(os.path.join(out, base + '.wav'))
    assert os.path.exists(os.path.join(out, '_повторы', base + '_2.wav'))
    # Запас: длина = дубль + до 2 с с каждой стороны (у краёв записи — меньше).
    t = found[0]
    lo, hi = t["orig"]
    _, _, size, block, rate = wav_layout(os.path.join(out, base + '.wav'))
    ms = size / block / rate * 1000
    total = wav_layout(a._tts_raw(t))
    rec_ms = total[2] / total[3] / total[4] * 1000
    want = min(rec_ms, hi + 2000) - max(0, lo - 2000)
    assert abs(ms - want) < 5
    assert os.path.exists(os.path.join(out, '_список.txt'))
    r2 = a.tts_export_raw(str(dst))                                    # второй раз — новая папка
    assert r2["dir"] != out and os.path.exists(os.path.join(out, base + '.wav'))


def test_export_missing_as_recorded(studio, tmp_path):
    """«Недостающие»: только фразы не из «Проверенных»; дубль — от нажатия Space до отпускания (ptt), без срезки;
    дубль без отметки — по своим границам; ничего не перезаписано, сохранённые не выгружаются."""
    from utils.wav_io import wav_layout
    from core.tts_flow import clean_name
    a, st, U, wd = studio
    live = [t for t in st["takes"] if t.get("unit") is not None and not t.get("rejected")
            and U[t["unit"]]["kind"] != "value"]
    t0 = next(t for t in live if not os.path.exists(a._tts_target(U[t["unit"]])))        # ещё не в «Проверенных»
    t1 = next(t for t in live if os.path.exists(a._tts_target(U[t["unit"]])))            # уже сохранена — мимо
    lo, hi = t0["orig"]
    t0["ptt"], t0["ptt_raw"] = [max(0, lo - 400), hi + 300], a._tts_raw(t0)
    dst = tmp_path / 'нед'
    dst.mkdir()
    r = a.tts_export_missing(str(dst))
    assert r["ok"], r
    out = r["dir"]
    names = os.listdir(out)
    assert clean_name(U[t1["unit"]]["name"]) + '.wav' not in names
    f0 = os.path.join(out, clean_name(U[t0["unit"]]["name"]) + '.wav')
    _, _, size, block, rate = wav_layout(f0)
    assert rate == 8000 and block == 2                                              # 8 кГц / 16 бит / моно
    total = wav_layout(t0["ptt_raw"])
    rec_ms = total[2] / total[3] / total[4] * 1000
    want = min(rec_ms, t0["ptt"][1] + a.MISS_PAD_AFTER_MS) - max(0, t0["ptt"][0] - a.MISS_PAD_BEFORE_MS)
    assert abs(size / block / rate * 1000 - want) < 20                              # нажатие → отпускание + запас
    lst = open(os.path.join(out, '_список.txt'), encoding='utf-8').read()
    assert 'нажатие–отпускание' in lst
    r2 = a.tts_export_missing(str(dst))
    assert r2["dir"] != out and os.path.exists(f0)


def test_level_env_for_meter():
    """Индикатор громкости «Сборки»: [RMS, пик] в дБ на каждые 25 мс — тишина −90, полная шкала у 0."""
    from pydub import AudioSegment
    from pydub.generators import Sine
    import core.tts_flow as tf
    cls = next(v for v in vars(tf).values() if isinstance(v, type) and hasattr(v, '_tts_level_env'))
    seg = AudioSegment.silent(200, frame_rate=8000) + Sine(440).to_audio_segment(duration=200, volume=-6).set_frame_rate(8000)
    env = cls._tts_level_env(seg.set_channels(1).set_sample_width(2))
    assert len(env) == 16 and env[0] == [-90, -90]
    rms, peak = env[-1]
    assert -12 <= peak <= -5 and rms < peak and rms >= -12      # синус −6 дБ: пик ≈ −6, RMS ≈ −9


def test_take_play_returns_level_env(studio):
    """«Слушать» в «Сборке» отдаёт громкость по кадрам для индикатора; выделенное — своя огибающая."""
    a, st, U, wd = studio
    a.player.play = lambda p: None
    r = a.tts_play(0)
    assert r["playing"] and r["env_ms"] == 25 and len(r["env"]) > 4
    assert all(-90 <= v <= 0 for pair in r["env"] for v in pair)
    part = a.tts_play(0, 200, 600)
    assert part["playing"] and abs(len(part["env"]) * 25 - 400) <= 50


def test_export_raw_by_language(studio, tmp_path, monkeypatch):
    """Фразы на двух языках — выгрузка по папкам ru / kz, повторы — внутри папки языка."""
    a, st, U, wd = studio
    found = [t for t in st["takes"] if t.get("unit") is not None and not t.get("rejected")]
    kz = {found[1]["unit"]}
    monkeypatch.setattr(type(a), '_tts_unit_lang', lambda self, uid: 'kz' if uid in kz else 'ru')
    dup = dict(found[1]); dup["chunk"] = 998
    st["takes"].append(dup)
    from core.tts_flow import clean_name
    r = a.tts_export_raw(str(tmp_path))
    out = r["dir"]
    assert r["langs"] == {'ru': len(found) - 1, 'kz': 2}
    kname = clean_name(U[found[1]["unit"]]["name"])
    assert os.path.exists(os.path.join(out, 'kz', kname + '.wav'))
    assert os.path.exists(os.path.join(out, 'kz', '_повторы', kname + '_2.wav'))
    assert os.path.exists(os.path.join(out, 'ru', clean_name(U[found[0]["unit"]]["name"]) + '.wav'))
    assert not [f for f in os.listdir(out) if f.endswith('.wav')]


def test_saved_take_goes_to_audacity_as_saved(studio, tmp_path, monkeypatch):
    from pydub import AudioSegment
    """Сохранённый дубль → в Audacity уходит файл из «Проверенных»; вернулся — громкость не применяется второй раз."""
    a, st, U, wd = studio
    cmds = []

    class Aud:
        def send_command(self, c, **kw):
            cmds.append(c)
            return 'OK'
    a.audacity = Aud()
    monkeypatch.setattr(a, '_ensure_audacity_ready', lambda: True, raising=False)
    i = next(k for k, t in enumerate(st["takes"]) if t.get("unit") is not None)
    st["takes"][i]["gain_db"] = 4.0
    a.tts_approve(i)
    target = a._tts_target(st["units"][st["takes"][i]["unit"]])
    r = a.tts_send_to_audacity(i)
    assert r.get("saved") and any(os.path.abspath(target).replace('\\', '/') in c for c in cmds if c.startswith('Import2:'))
    tmp = str(tmp_path / 'back.wav')
    AudioSegment.from_file(target).export(tmp, format='wav')
    a._tts_take_apply_audio(i, tmp)
    assert "gain_db" not in st["takes"][i]
