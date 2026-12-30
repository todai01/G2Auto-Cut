"""Сверка записи с таблицей: длинные фразы, числа цифрами, мягкий проход (жёлтые вместо «нет записи»), сбой распознавания."""
import os

from pydub import AudioSegment

from conftest import wav
from core.auto_check import _ratio
from core.tts_flow import align_stream
from core.tts_match import align_soft

LONG = ('Если вы хотите изменить адрес доставки или перенести её на другой день, пожалуйста, скажите об этом после сигнала, и наш '
        'сотрудник свяжется с вами в течение двадцати минут, чтобы уточнить удобное время, а также напомнит, какие документы нужны для получения')
TEXTS = ['Добрый день', LONG, 'Курьер приедет завтра утром', 'Оплатить заказ можно картой или наличными при получении', 'Спасибо, до свидания']
UNITS = [{"id": i, "text": t, "lang": 'ru'} for i, t in enumerate(TEXTS)]


def stream(*texts):
    out, t = [], 0.0
    for k, x in enumerate(texts):
        for w in x.split():
            out.append((' ' + w, t, t + .25, k))
            t += .3
        t += 1
    return out


def names(found):
    return [f["unit"] for f in sorted(found, key=lambda f: f["i"])]


def test_long_phrase_with_one_wrong_word():
    heard = LONG.replace('пожалуйста', 'пожалуй')
    assert _ratio(heard, LONG) > 0.95                                   # было ≈ 0,1: difflib «выбрасывал» частые буквы
    f = align_stream(stream('Добрый день', heard), UNITS)
    assert names(f) == [0, 1] and f[1]["status"] == 'ok'


def test_digits_match_words():
    f = align_stream(stream('Осталось двадцать минут'), [{"id": 0, "text": 'Осталось 20 минут', "lang": 'ru'}])
    assert f and f[0]["score"] == 1.0


def test_soft_pass_marks_doubt_in_place():
    said = ['Добрый день', LONG, 'курер приехал задра', 'а закат можна карты налишными покупка', 'Спасибо, до свидания']
    st = stream(*said)
    found = align_stream(st, UNITS)
    assert names(found) == [0, 1, 4]                                    # строго — только уверенные
    soft = align_soft(st, UNITS, found)
    assert names(soft) == [2, 3] and all(f["status"] == 'doubt' for f in soft)
    assert not set(range(soft[0]["i"], soft[0]["j"])) & {x for f in found for x in range(f["i"], f["j"])}
    alien = stream('Добрый день', LONG, 'а у меня сегодня собака весь ковёр изгрызла представляешь', 'Спасибо, до свидания')
    got = align_soft(alien, UNITS, align_stream(alien, UNITS))
    assert not got                                                      # чужая речь фразой не становится


def test_rematch_from_loose_takes(studio, tmp_path):
    a, st, U, wd = studio
    order = [t for t in st["takes"] if t.get("unit") is not None and U[t["unit"]]["kind"] == 'phrase' and len(U[t["unit"]]["text"].split()) > 4]
    t = next(t for t in order if sum(x.get("unit") == t["unit"] for x in st["takes"]) == 1
             and not os.path.exists(a._tts_target(st["units"][t["unit"]])))
    uid, words = t["unit"], U[t["unit"]]["text"].split()
    t.update(unit=None, status='none', score=0.0, heard=' '.join(w[:-1] + 'о' if len(w) > 5 else w for w in words))
    before = [(x["file"], x.get("unit")) for x in st["takes"] if x is not t]
    r = a.tts_rematch()
    assert r["matched"] == 1 and t["unit"] == uid and t["status"] == 'doubt'
    assert [(x["file"], x.get("unit")) for x in st["takes"] if x is not t] == before    # остальные не тронуты
    assert a.tts_rematch()["matched"] == 0


def test_transcribe_retries_failed_and_silent(api, monkeypatch, tmp_path):
    """Пачка не прошла — по одному; без текста, но с голосом — ещё раз чувствительнее; совсем не вышло — считаем."""
    calls = []

    def pack(model, items, language, live=False, hotwords=None):
        calls.append(([it["index"] for it in items], live))
        if len(items) > 1 and not live:
            raise RuntimeError('CUDA out of memory')
        if items[0]["index"] == 2:
            raise RuntimeError('CUDA out of memory')
        return [[] if it["index"] == 1 and not live else [(f' слово{it["index"]}', 0, 1)] for it in items]
    monkeypatch.setattr(api, '_tts_transcribe_pack', pack, raising=False)
    monkeypatch.setattr(api, '_tts_push', lambda p: None, raising=False)
    seg = AudioSegment.from_file(wav(str(tmp_path / 'x.wav'), 'проверка голоса раз два три'))
    heard, words = api._tts_transcribe([seg, seg, seg], 'ru', object())
    assert heard == ['слово0', 'слово1', ''] and api._tts_unheard == 1 and ([1], True) in calls


def test_exact_short_beats_similar_longer_and_tail_belongs_to_whole():
    units = [{"id": 0, "text": 'При переносах доставки указывайте новые даты в приложении', "lang": 'ru'},
             {"id": 1, "text": 'При любых переносах доставки указывайте новые даты в приложении', "lang": 'ru'},
             {"id": 2, "text": 'Курьер задержится на складе до самого вечера. Поэтому доставка вашего заказа будет бесплатной', "lang": 'ru'},
             {"id": 3, "text": 'Поэтому доставка вашего заказа будет бесплатной', "lang": 'ru'}]
    f = align_stream(stream(units[1]["text"], units[0]["text"], units[1]["text"]), units)
    assert names(f) == [1, 0, 1]
    # начало цельной распознано криво — это всё равно она, а не «конец» другой фразы
    f = align_stream(stream('Курер задержатся на складе до самава вечира. Поэтому доставка вашего заказа будет бесплатной'), units)
    assert names(f) == [2] and f[0]["i"] == 0
    f = align_stream(stream('Вам начислено две тысячи бонусов. Поэтому доставка вашего заказа будет бесплатной'), units)
    assert names(f) == [3]


def test_other_language_phrase_inside_sheet(studio, monkeypatch):
    """Казахская фраза в «ТТС рус»: кусок без фразы дослушивается казахской моделью (на видеокарте) и находится."""
    a, st, U, wd = studio
    st["script"] = {"ver": 9}
    for u in st["units"]:
        u["lang"] = 'ru'
    uid = next(u["id"] for u in st["units"] if u["kind"] == 'phrase')
    st["units"][uid]["text"] = 'Сізге қазақ тілінде сөйлеген ыңғайлы ма?'
    assert a._tts_unit_lang(uid) == 'ru' and a._tts_say_lang(uid) == 'kz'

    class Gpu:
        _gvox_gpu = True
    monkeypatch.setattr(a, '_auto_check_model', lambda lg=None: (Gpu(), None), raising=False)
    monkeypatch.setattr(a, '_tts_transcribe', lambda segs, lang, model: (None, [[(' ' + w, i, i + 1) for i, w in enumerate(st["units"][uid]["text"].split())]
                                                                                 for _ in segs]), raising=False)
    words = [[(' что', 0, 1), (' то', 1, 2), (' непонятное', 2, 3)]]
    a._tts_mixed([('0001', None, 0)], words, 'ru')
    assert ''.join(w[0] for w in words[0]).split()[1] == 'қазақ'


def test_matching_reports_progress_and_is_fast(api, monkeypatch):
    """Сверка видна на экране (проценты растут до конца) и не зависает на нечёткой записи."""
    import random
    import time
    random.seed(4)
    voc = [''.join(random.choices(['ба', 'ве', 'до', 'ка', 'ли', 'мо', 'ну', 'ра', 'сы', 'те', 'шо', 'ин'], k=3)) for _ in range(300)]
    units = [{"id": i, "text": ' '.join(random.choices(voc, k=18)), "lang": 'ru'} for i in range(100)]
    said = [' '.join(w if random.random() > .45 else w[:2] + random.choice('аоуие') * 2 + w[4:] for w in u["text"].split()) for u in units]
    pushes = []
    monkeypatch.setattr(api, '_tts_push', pushes.append, raising=False)
    st, t0 = stream(*said), time.time()
    found = align_stream(st, units, note=api._tts_match_note(10, 60))
    soft = align_soft(st, units, found, api._tts_match_note(60, 100))
    assert time.time() - t0 < 15 and len(found) + len(soft) > 90
    done = [p["done"] for p in pushes]
    assert done and done == sorted(done) and done[-1] <= 100 and all(p["stage"] == 'match' and p["total"] == 100 for p in pushes)
