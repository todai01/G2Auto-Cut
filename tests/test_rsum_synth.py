"""«Аудит» разбора дат: недостающие куски — синтезом (сервис — заглушка), к сырым кускам, существующие не трогаются."""
import hashlib
import os
import time

from core.raw_sums import rs_read_grid
from test_raw_sums import tone_track, write_wav16


def test_dates_missing_synth(tmp_path, monkeypatch):
    from harness import Api
    from core.raw_sums import rs_out_dir, rs_run
    import core.rsum_synth as rsyn
    monkeypatch.setattr(rsyn, 'RSUM_SAMPLE_FILE', str(tmp_path / 'smp.json'))
    monkeypatch.setattr(rsyn, 'RSUM_SYNTH_PAUSE', 0.0)
    grid = [['<DATE_FIRST>', None],
            ['первого', 'января'],
            ['второго', 'февраля'],
            ['тринадцатого', None]]
    table = rs_read_grid(grid)
    rec, words_t, t = [], [], 0.5
    for p in table["phrases"][:2]:                    # «тринадцатого» диктор не прочитал
        for w in p["words"]:
            rec.append((w, t, t + 0.35, 1.0))
            words_t.append((t, t + 0.35))
            t += 0.55
        t += 1.0
    wav = tmp_path / 'даты.wav'
    write_wav16(str(wav), tone_track(words_t))
    a = Api()
    st = a._rsum()
    st["audio"], st["out"], st["tdata"] = str(wav), rs_out_dir(str(wav)), table
    rs_run(None, str(wav), table, st["out"], rec_words=rec)
    out = st["out"]
    aud = a.rsum_audit()
    assert aud["date_missing"] == 1 and a.rsum_synth_state()["missing"] == 1, aud
    before = {os.path.join(d, f): hashlib.md5(open(os.path.join(d, f), 'rb').read()).hexdigest()
              for d, _s, fs in os.walk(out) for f in fs if f.endswith('.wav')}

    sample = tmp_path / 'начало.wav'
    write_wav16(str(sample), tone_track([(0.2, 1.0)]))
    sent = []

    def fake_req(worker, etalon, etalon_text, lang, text, dst):
        sent.append((etalon_text, lang, text))
        write_wav16(dst, tone_track([(0.5, 0.9)], dur=1.6), sr=22050)
    monkeypatch.setattr(a, '_synth_request', fake_req, raising=False)

    class W:
        def add(self, job, front=False):
            job(self)
            return True

        def _close(self):
            pass
    monkeypatch.setattr(a, '_synth_worker_get', lambda: W(), raising=False)

    assert 'расшифровка' in a.rsum_synth_start(str(sample), '  ')["error"]
    r = a.rsum_synth_start(str(sample), 'Дата платежа')
    assert not r.get("error"), r
    for _ in range(100):
        if not a.rsum_synth_state()["running"]:
            break
        time.sleep(0.05)
    s = a.rsum_synth_state()
    assert s["done"] == 1 and not s["errors_n"], s
    assert sent == [('Дата платежа', 'ru', 'Дата платежа. тринадцатого, января.')]   # подводка с точкой, день и месяц через запятую
    new = os.path.join(out, 'DATE_FIRST', 'Дни', '13.wav')
    assert os.path.exists(new)
    import wave
    with wave.open(new) as w:                         # формат — как у соседних кусков класса (8 кГц)
        assert w.getframerate() == 8000
    for p, h in before.items():                       # прежние куски не тронуты
        assert hashlib.md5(open(p, 'rb').read()).hexdigest() == h
    aud = a.rsum_audit()
    assert aud["date_missing"] == 0 and a.rsum_synth_state()["missing"] == 0
    day = next(c for c in aud["classes"] if c["cat"] == 'DATE_FIRST|day')
    it = next(x for x in day["items"] if x["n"] == 13)
    assert it["synth"] and it["src"] == 'raw'
    assert a.rsum_synth_sample()["text"] == 'Дата платежа'
    assert 'нет' in a.rsum_synth_start(str(sample), 'Дата платежа')["error"].lower()


def test_synth_text_and_cut_lead(tmp_path):
    """Текст синтеза — последние слова начальной фразы, точка, переменная; подводка отрезается по паузе после точки."""
    from pydub import AudioSegment
    from core.rsum_synth import rsum_synth_cut_ctx, rsum_synth_text
    from core.rsum_synth import rsum_date_words
    assert rsum_synth_text('Банк предоставляет только эту дату', ['четырнадцатого', 'января']) == \
        ('только эту дату. четырнадцатого, января.', 'только эту дату')
    assert rsum_synth_text('Банк предоставляет только эту дату.', 'января', 2) == ('эту дату. января.', 'эту дату')
    assert rsum_synth_text('Банк предоставляет', 'января', 0) == ('января.', '')
    tbl = rs_read_grid([['<DATE_END>', None, None], ['второго', 'февраля', 'две тысячи двадцать седьмого года'], ['тринадцатого', None, None]])
    assert rsum_date_words(tbl, 'DATE_END|month', 2) == ['второго', 'февраля', 'две тысячи двадцать седьмого года']
    assert rsum_date_words(tbl, 'DATE_END|day', 13) == ['тринадцатого', 'января']           # месяца в строке нет — «января»
    assert rsum_date_words(tbl, 'DATE_END|day', 14, {'DATE_END|month': 3}) == ['четырнадцатого', 'марта']
    # «только эту дату» 0.2–1.2 с (слова через короткие провалы 40 мс), пауза 0.35 с, «четырнадцатого» 1.55–2.35 с
    words_t = [(0.2, 0.5), (0.54, 0.8), (0.84, 1.2), (1.55, 2.35)]
    p = str(tmp_path / 's.wav')
    write_wav16(p, tone_track(words_t, sr=16000, dur=2.7), sr=16000)
    seg = AudioSegment.from_file(p)
    rest = rsum_synth_cut_ctx(seg, 'только эту дату', 'четырнадцатого')
    assert rest is not None
    cut_at = len(seg) - len(rest)
    assert 1200 <= cut_at <= 1550, cut_at                  # отрезано по паузе, голос переменной цел
    one = str(tmp_path / 'one.wav')
    write_wav16(one, tone_track([(0.3, 1.5)], sr=16000, dur=1.8), sr=16000)
    assert rsum_synth_cut_ctx(AudioSegment.from_file(one), 'только эту дату', 'четырнадцатого') is None   # паузы нет — как есть
