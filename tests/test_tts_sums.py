"""Суммы внутри Студии: переменная `sum` в фразе собирается из ярусов, раздел «Суммы» помнит выбранное в проекте."""
import os

import openpyxl
import pytest
from pydub import AudioSegment

from conftest import snapshot, wav
from core.raw_sums import RS_CAT_DIRS, rs_find_sum_dirs, rs_make_table
from core.tts_sums import sum_nth, tier_kind


def test_tier_kind():
    assert [tier_kind(n) for n in ('sum', 'summa', 'sum_ru', 'summa_dolga', 'Сумма')] == ['sum'] * 5
    assert tier_kind('date_end') == 'date' and tier_kind('data') == 'date'
    assert not any(tier_kind(n) for n in ('nomer', 'summary', 'category_name', 'update', 'resume'))


def pieces(folder, nums=(1, 2), sub=''):
    for c, d in RS_CAT_DIRS.items():
        for n in nums if 'hundred' not in c else [n * 100 for n in nums]:
            wav(os.path.join(folder, sub, d, f'{n}.wav'), f'{c} {n}')


def ms(*p):
    return len(AudioSegment.from_file(os.path.join(*p)))


@pytest.fixture
def proj(api, tmp_path):
    wb = openpyxl.Workbook()
    sk, tts, kz = wb.active, wb.create_sheet('ТТС рус'), wb.create_sheet('ТТС каз')
    sk.title = 'Доставка рус'
    sk.append(['', '', '', '', 'Ответ робота', '', 'Ответы после сброса'])
    sk.append(['', '', '', '', 'Стоимость доставки |<sum>|. Оплата в приложении.'])
    for t, n in (('Стоимость доставки', 'p_1'), ('Оплата в приложении.', 'p_2')):
        tts.append(['', t, n])
    kz.append(['', 'Рахмет!', 'kz_1'])
    wb.save(tmp_path / 'т.xlsx')
    wd = str(tmp_path / 'Проект')
    os.makedirs(wd)
    api._tts()["work_dir"] = wd
    r = api.tts_load_excel(str(tmp_path / 'т.xlsx'))
    ch = r["chains"][0]
    assert ch["vars"] == ['sum']
    for n in ('p_1', 'p_2'):
        wav(os.path.join(wd, 'Фразы_Переменные', n + '.wav'), n)
    return api, wd, ch


def test_sum_inside_phrase(proj, tmp_path):
    a, wd, ch = proj
    t = a.tts_var_samples()["vars"]["sum"]["tiers"]
    assert t["kind"] == 'sum' and t["ru"]["slots"] == [] and t["ru"]["have"] == 0
    assert a.tts_phrase_play(ch["id"])["marks"][1][1] == 0                                # сумм ещё нет — пауза
    out = str(tmp_path / 'суммы_куски')
    pieces(out)
    fin = wav(os.path.join(out, 'Финал', RS_CAT_DIRS['million'], '1.wav'), 'поправленный один миллион')
    a._tts()["rsum"] = {"sum": {"out": out}}
    was = snapshot(out)
    t = a.tts_var_samples()["vars"]["sum"]["tiers"]["ru"]
    assert [s["label"] for s in t["slots"]] == ['млн', 'сотни', 'тыс', 'сотни', 'тенге'] and (t["ready"], t["have"]) == (1, 10)
    assert t["slots"][0]["nums"] == [1, 2] and t["slots"][0]["raw"] == [2]                # 1 млн — из «Финала»
    join = a.tts_phrase_play(ch["id"])["marks"]
    gap = join[1][0] - (join[0][0] + join[0][1])
    want = ms(fin) + sum(ms(out, RS_CAT_DIRS[c], f) for c, f in (('hundred', '100.wav'), ('thousand', '1.wav'), ('hundred', '100.wav'), ('tenge', '1.wav')))
    assert abs(join[1][1] - want - 4 * gap) <= 8                                          # 1 101 101: пять кусков встык через ту же паузу
    two = a.tts_phrase_play(ch["id"], None, None, {"sum": [2, None, None, None, None]})["marks"]
    assert abs(two[1][1] - ms(out, RS_CAT_DIRS['million'], '2.wav')) <= 3
    # сотни без тысяч за ними — «сто тысяч», а не «сто»
    i = a._sum_info('sum', 'ru')
    assert a._sum_seq(i, [None, 100, None, 200, 1]) == [('hundred_thousand', 100), ('hundred', 200), ('tenge', 1)]
    w = a.tts_var_wave('sum', 'ru', [2, None, None, None, None])
    assert abs(w["dur"] - two[1][1]) <= 2
    assert a.tts_sum_play('sum', 'ru', [1, 100, 1, 100, 1])["playing"] and a.tts_sum_play('sum', 'kz', 0)["error"]
    assert snapshot(out) == was                                                           # прослушка куски не трогает


def test_kz_folder_and_plain_file(proj, dialog, tmp_path):
    a, wd, _ch = proj
    kz = str(tmp_path / 'қаз')
    for c in RS_CAT_DIRS:
        wav(os.path.join(kz, f'{c}_kz', '1.wav' if 'hundred' not in c else '100.wav'), c)
    assert rs_find_sum_dirs(kz) == {} and len(rs_find_sum_dirs(kz, lang='kz')) == 5
    dialog(str(tmp_path / 'Проект'), kz)
    assert a.tts_sum_folder('sum', 'kz')["error"]
    v = a.tts_sum_folder('sum', 'kz')["vars"]["sum"]
    assert v["tiers"]["kz"]["have"] == 5 and v["tiers"]["ru"]["have"] == 0 and a._sum_sound('sum', 'kz', 0) is not None
    one = wav(str(tmp_path / 'сумма.wav'), 'готовая сумма')                               # один файл — уже не конструктор; обратно — «Собирать из ярусов»
    dialog(one)
    v = a.tts_var_sample_set('sum', 'file')["vars"]["sum"]
    assert v["tiers"] is None and v["values"]["ru"] == ['сумма']
    assert a.tts_var_sample_set('sum', 'tiers')["vars"]["sum"]["tiers"]["kz"]["have"] == 5
    a._scr_match(force=True)
    assert a._tts()["var_samples"]["sum"] == 'tiers:sum'


def test_dates_and_nth(proj, tmp_path):
    a, wd, _ch = proj
    out = str(tmp_path / 'даты_куски')
    for f in ('DATE_FIRST/Дни/13.wav', 'DATE_FIRST/Месяцы/1.wav', 'DATE_END/Годы/2026.wav'):
        wav(os.path.join(out, f), f)
    a._tts()["rsum"] = {"date": {"out": out}}
    i = a._sum_info('date_end', 'ru')
    assert [s["label"] for s in i["slots"]] == ['день', 'месяц', 'год'] and a._sum_seq(i, sum_nth(i["slots"], 5)) == [
        ('DATE_FIRST|day', 13), ('DATE_FIRST|month', 1), ('DATE_END|year', 2026)]
    assert sum_nth([{"nums": [1, 2, 3, 0]}, {"nums": [0]}, {"nums": []}], 3) == [1, 0, None]


def test_sums_section_remembered(proj, tmp_path):
    a, wd, _ch = proj
    rec, tbl = wav(str(tmp_path / 'суммы.wav'), 'x'), str(tmp_path / 'суммы.xlsx')
    rs_make_table(tbl)
    out = str(tmp_path / 'суммы_куски')
    pieces(out)
    assert a.tts_sums_open()["kind"] == 'sum'
    a._rsum().update(audio=rec)
    a.rsum_load_table(tbl)
    a.tts_sums_keep()
    assert a._tts()["rsum"]["sum"]["out"] == out
    d = a.tts_sums_open('date')                                                           # даты — своё, суммы не теряются
    assert d["kind"] == 'date' and not d["audio"] and not d["table"]
    s = a.tts_sums_open('sum')
    assert s["audio"] == rec and s["table"]["path"] == tbl and s["out"] == out
    from harness import Api
    b = Api()                                                                             # новый запуск, тот же проект
    st = b.tts_open_project(wd)
    assert not st.get("error")
    s = b.tts_sums_open()
    assert (s["audio"], s["out"], s["table"]["path"]) == (rec, out, tbl)
    b._rsum()["run"] = True
    assert b.tts_sums_open('date')["busy"] and b._rsum()["audio"] == rec                  # разбор идёт — под ним ничего не меняется
