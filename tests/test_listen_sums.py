"""Синтез сумм по ярусам: что звучит до и после, числа в именах файлов, «Сохранить» → «Финал», чужие файлы целы."""
import os

import pytest
from pydub import AudioSegment

from conftest import md5, snapshot, wav
from core.raw_sums import RS_CAT_DIRS
from test_listen_synth import FakeWorker
from test_tts_sums import proj          # noqa: F401  (фикстура: «Стоимость доставки |<sum>|. Оплата…», оба кусочка сохранены)

M, H, T = (RS_CAT_DIRS[c] for c in ('million', 'hundred', 'thousand'))
ms = lambda p: len(AudioSegment.from_file(p))


@pytest.fixture
def ss(proj, monkeypatch):              # noqa: F811
    a, wd, ch = proj
    w = FakeWorker()
    w.page_ready = lambda: None
    monkeypatch.setattr(a, '_listen_synth_worker', w, raising=False)
    said = []

    def page(_page, v, etalon, etalon_text, text, lang, raw):
        said.append((text, lang, etalon_text))
        wav(raw + '.wav', text)
        os.replace(raw + '.wav', raw)
        return 'по образцу', 'Русский'
    monkeypatch.setattr(a, '_listen_synth_page', page)
    a.pushed = []
    monkeypatch.setattr(a, '_listen_push', a.pushed.append)

    def run(n=99):
        while w.jobs and n:
            w.jobs.pop(0)(w)
            n -= 1
    out = a.lsum_state('ru')["out"]
    assert out == os.path.join(wd, 'Суммы', 'Синтез')
    return a, wd, out, w, said, run


def save(a, name=None):
    ls = a._ls()
    k = next(i for i, r in enumerate(ls["rows"]) if name is None and not a._listen_row(i)["done"] or r["name"] == name)
    e = a.listen_edit_load(ls["rows"][k]["path"])
    assert a.listen_edit_save(e["path"], [[20, e["dur"] - 20]], as_var=True, light=True)["ok"]
    return ls["rows"][k]["path"]


def test_stage_context_and_final(ss):
    a, wd, out, w, said, run = ss
    assert a.lsum_open('ru')["error"]                                                     # начальной фразы нет
    o = a.lsum_state('ru')["phrases"]
    assert [(x["name"], x["ready"], x["end"]["name"]) for x in o] == [('p_1', True, 'p_2')]
    s = a.lsum_set('ru', 'start', 'p_1')
    assert s["start"]["text"] == 'Стоимость доставки' and s["end"]["name"] == 'p_2'
    r = a.lsum_open('ru')
    assert r["sum"]["cat"] == 'million' and r["sum"]["around"] == {"before": 'Стоимость доставки', "after": 'сто'}
    assert len(r["state"]["rows"]) == 100 and r["state"]["start"] and not r["state"]["end"] and r["state"]["tail"] == ','
    run()
    assert said[0] == ('один миллион,', 'ru', 'Стоимость доставки') and said[1][0] == 'сто,'          # это имя, «сто» для конца, потом впрок
    assert [t for t, *_ in said[2:]] == ['два миллиона,', 'три миллиона,'] and [p["stage"] for p in a.pushed].count('sumctx') == 1
    assert sorted(os.listdir(os.path.join(out, M)))[:3] == ['1.wav', '2.wav', '3.wav'] and os.path.exists(os.path.join(out, H, '100.wav'))
    st = a.listen_state()
    assert st["end"] == 'million_конец.wav' and st["mode"] == 'sum'
    assert not a.lsum_state('ru')["stages"][0]["done"]                                    # синтез сам в «Финал» не попадает
    p = save(a)
    fin = os.path.join(out, 'Финал', M, '1.wav')
    assert md5(fin) == md5(p) and a.lsum_state('ru')["stages"][0]["done"] == 1
    # сотни: перед ними — фраза и первый миллион, после — первая тысяча
    r = a.lsum_open('ru', 'hundred')
    assert r["sum"]["around"] == {"before": 'Стоимость доставки один миллион', "after": 'одна тысяча'} and len(r["state"]["rows"]) == 9
    head = ms(os.path.join(wd, 'Фразы_Переменные', 'p_1.wav'))
    assert abs(ms(r["state"]["start_path"]) - head - ms(fin)) <= 3
    run()
    assert os.path.exists(os.path.join(out, T, '1.wav')) and a.listen_state()["end"] == 'hundred_конец.wav'
    # тысяча — «51», а не 51000; тенге — в конце, дальше конечная фраза
    r = a.lsum_open('ru', 'thousand')
    a.listen_synth(50, 'пятьдесят одна тысяча', take=True)
    run()
    assert os.path.exists(os.path.join(out, T, '51.wav'))
    r = a.lsum_open('ru', 'tenge')
    assert r["sum"]["around"]["before"] == 'Стоимость доставки один миллион сто одна тысяча сто' and r["sum"]["around"]["after"] == 'Оплата в приложении.'
    # эти куски — суммы проекта: фраза с sum уже собирается
    assert a.tts_var_samples()["vars"]["sum"]["tiers"]["ru"]["have"] > 5
    assert a.lsum_close()["mode"] == 'var'


def test_synth_lands_in_its_stage(ss):
    a, _wd, out, w, _said, run = ss
    a.lsum_set('ru', 'start', 'p_1')
    a.lsum_open('ru', 'million')
    run(1)
    a.lsum_open('ru', 'hundred')                                                          # ушли на сотни — миллионы из очереди ложатся к миллионам
    run()
    assert {'1.wav', '2.wav', '3.wav'} <= set(os.listdir(os.path.join(out, M))) and '2.wav' not in os.listdir(os.path.join(out, H))
    a.lsum_open('ru', 'thousand')
    a.lsum_close()                                                                        # и в Прослушку фамилий ничего не попадает
    n = len(a.pushed)
    run()
    assert os.path.exists(os.path.join(out, T, '1.wav')) and len(a.pushed) == n and a._ls()["mode"] == 'var'


def test_foreign_final_is_kept(ss):
    a, _wd, out, w, _said, run = ss
    old = wav(os.path.join(out, 'Финал', M, '1.wav'), 'правка из Audacity')
    raw = wav(os.path.join(out, M, '1.wav'), 'сырой миллион')
    os.utime(raw, (1, 1))
    was = md5(old)
    a.lsum_set('ru', 'start', 'p_1')
    r = a.lsum_open('ru', 'million')
    assert r["state"]["rows"][0]["done"] and r["state"]["rows"][0]["path"] == old and r["state"]["pos"] == 1        # готовое — готово, начинаем со второго
    a.listen_synth(0, 'один миллион', take=True)
    run()
    assert md5(old) == was and not a._listen_row(0)["done"]                               # новый синтез «Финал» не трогает, пока не сохранён
    p = save(a, 'один миллион')
    assert p == raw and md5(old) == md5(raw) != was
    assert was in snapshot(os.path.join(out, 'Финал')).values()                           # прежняя правка лежит рядом
    a.listen_edit_restore(raw)
    assert md5(old) == was                                                                # отменили сохранение — она вернулась
    save(a, 'один миллион')
    b = wav(old, 'снова поправили в Audacity')
    a.listen_edit_restore(raw)
    assert os.path.exists(b)                                                              # чужое не удаляем


def test_kz_separate(ss):
    a, wd, out, w, said, run = ss
    f = wav(os.path.join(wd, 'kz_start.wav'), 'баға')
    assert a.lsum_set('kz', 'start', f, '')["error"]
    s = a.lsum_set('kz', 'start', f, 'Жеткізу бағасы')
    assert s["out"].endswith('Синтез_kz') and s["phrases"] == []
    r = a.lsum_open('kz', 'thousand')
    assert r["state"]["rows"][50]["name"] == 'елу бір мың' and r["sum"]["around"]["before"] == 'Жеткізу бағасы бір миллион жүз'
    run()
    assert said[0][1:] == ('kz', 'Жеткізу бағасы') and os.path.exists(os.path.join(s["out"], T, '1.wav')) and not os.path.exists(out)
    assert a._tts()["sum_dirs"]["sum_kz"] == s["out"] and a.tts_var_samples()["vars"]["sum"]["tiers"]["ru"]["have"] == 0
