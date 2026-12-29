"""«Принять уверенные»: что считается уверенным, подрезка по образцу, метка «авто», отмена, чужое не тронуто."""
import os

import pytest
from pydub import AudioSegment

from conftest import md5
from core.tts_auto import auto_audio, auto_match


@pytest.mark.parametrize('heard, text, want', [
    ('здравствуйте вы получите заказ за 6 дней', 'Здравствуйте! Вы получите заказ за шесть дней.', 'strict'),
    ('напишите в чат каспи гид', 'Напишите в чат Kaspi Гид.', 'strict'),
    ('онлайн заказ уже готов', 'Онлайн-заказ уже готов', 'strict'),
    ('вы примет меры чтобы нарушения не повторились', 'Вы примете меры, чтобы нарушения не повторились?', 'soft'),
    ('вы примете меры чтобы нарушения повторились', 'Вы примете меры, чтобы нарушения не повторились?', None),   # потерялось «не»
    ('это допустимо по правилам магазина', 'Это недопустимо по правилам магазина', None),
    ('срок доставки семьдесят дней', 'Срок доставки восемьдесят дней', None),
    ('ваш заказ ваш заказ готов', 'Ваш заказ готов', None),                                                       # запинка
    ('ваш заказ', 'Ваш заказ готов', None),
    ('', 'Ваш заказ готов', None),
])
def test_match_by_words(heard, text, want):
    assert auto_match(heard, text) == want


def test_kazakh_only_exact():
    assert auto_match('тауарды жасамаңыз', 'Тауарды жасаңыз', 'kz') is None
    assert auto_match('тауарды жасаңыз', 'Тауарды жасаңыз', 'kz') == 'strict'


def _case(studio, free=4):
    """Сохранённые цельные фразы — образец; последние free — снова не сохранены."""
    a, st, U, wd = studio
    ph = [i for i, t in enumerate(st["takes"]) if st["units"][t["unit"]]["kind"] == 'phrase' and not st["units"][t["unit"]].get("tiers")]
    todo = ph[-free:]
    assert len(ph) - free >= 3
    for i in todo:
        p = a._tts_target(st["units"][st["takes"][i]["unit"]])
        if os.path.exists(p):
            os.remove(p)
        st["takes"][i]["approved"] = False
    st["takes"][:] = st["takes"]
    return a, st, wd, ph[:-free], todo


def _phrases(studio):
    a, st, U, wd = studio
    return sum(1 for t in st["takes"] if st["units"][t["unit"]]["kind"] == 'phrase' and not st["units"][t["unit"]].get("tiers"))


@pytest.fixture
def many(studio):
    """В демо цельных фраз мало — кусочки делаем цельными фразами."""
    a, st, U, wd = studio
    for t in st["takes"]:
        u = st["units"][t["unit"]]
        if u["kind"] == 'piece' and not u.get("subdir"):
            old = a._tts_target(u)
            u["kind"], u["role"] = 'phrase', None
            new = a._tts_target(u)
            if os.path.exists(old):
                os.makedirs(os.path.dirname(new), exist_ok=True)
                os.replace(old, new)
    return studio


def test_accept_trims_like_mine_and_undo(many):
    a, st, wd, mine, todo = _case(many)
    for i in mine:                                                # «мой» стиль: 60 мс до голоса, 90 после
        t = st["takes"][i]
        s = auto_audio(os.path.join(wd, t["file"]))
        o = t["orig"][0]
        a.tts_editor_apply(i, o + s["v0"] - 60, o + s["v1"] + 90, [])
        a.tts_approve(i)
    bad = st["takes"][todo[0]]
    bad["heard"] = bad["heard"] + ' лишнее слово'
    keep = {i: md5(a._tts_target(st["units"][st["takes"][i]["unit"]])) for i in mine}
    raw = md5(st["takes"][0]["raw"])
    before = {i: md5(os.path.join(wd, st["takes"][i]["file"])) for i in todo}
    idx = st["index"] = todo[-1]

    p = a.tts_auto_plan()
    assert p["strict"] == len(todo) - 1 and dict(p["why"])['услышано не то, что в таблице'] == 1
    assert abs(p["pads"]["left"] - 60) <= 25 and abs(p["pads"]["right"] - 90) <= 40
    assert before == {i: md5(os.path.join(wd, st["takes"][i]["file"])) for i in todo}      # проверка ничего не меняет

    r = a.tts_auto_accept()
    assert r["accepted"] == len(todo) - 1 and not r["failed"] and r["index"] == idx
    for i in todo[1:]:
        t = st["takes"][i]
        assert t["approved"] and t["auto_ok"] and os.path.exists(a._tts_target(st["units"][t["unit"]]))
        s = auto_audio(os.path.join(wd, t["file"]))
        assert abs(s["v0"] - p["pads"]["left"]) <= 30 and abs(s["dur"] - s["v1"] - p["pads"]["right"]) <= 40
    assert not bad.get("approved") and not os.path.exists(a._tts_target(st["units"][bad["unit"]]))
    assert keep == {i: md5(a._tts_target(st["units"][st["takes"][i]["unit"]])) for i in mine}
    assert md5(st["takes"][0]["raw"]) == raw

    a.tts_approve(todo[1])                                        # послушали и подтвердили — уже не «авто»
    assert not st["takes"][todo[1]].get("auto_ok")
    u = a.tts_auto_undo()
    assert u["undone"] == len(todo) - 2
    assert os.path.exists(a._tts_target(st["units"][st["takes"][todo[1]]["unit"]]))
    for i in todo[2:]:
        assert not os.path.exists(a._tts_target(st["units"][st["takes"][i]["unit"]]))
        assert md5(os.path.join(wd, st["takes"][i]["file"])) == before[i]                  # дубль — как был нарезан
    assert keep == {i: md5(a._tts_target(st["units"][st["takes"][i]["unit"]])) for i in mine}


def test_doubtful_left_to_user(many):
    a, st, wd, mine, todo = _case(many)
    t0, t1, t2, t3 = [st["takes"][i] for i in todo]
    st["takes"].append({**t0, "chunk": 900})                                               # повтор фразы
    st["takes"].append({**t1, "chunk": 901, "unit": None, "status": "none",                # рядом неузнанная похожая попытка
                        "heard": ' '.join(t1["heard"].split()[:4]), "orig": [t1["orig"][1], t1["orig"][1] + 900]})
    seg = AudioSegment.from_file(os.path.join(wd, t2["file"]))
    s = auto_audio(os.path.join(wd, t2["file"]))
    seg[s["v0"] + 40:].export(os.path.join(wd, t2["file"]), format='wav')                  # начало срезано
    t3["edit"] = {"a": t3["orig"][0], "b": t3["orig"][1], "cuts": []}                      # правится пользователем
    p = a.tts_auto_plan()
    assert p["soft"] == 0 and len(p["why"]) == 4, p
    assert a.tts_auto_accept(True)["accepted"] == 0


def test_needs_own_samples_first(many):
    a, st, wd, mine, todo = _case(many)
    for t in st["takes"]:
        t["approved"] = False
    assert 'Сначала подрежьте' in a.tts_auto_plan()["error"] and a.tts_auto_accept()["error"]


def test_inner_pause_and_clipping(tmp_path, many):
    a, st, wd, mine, todo = _case(many)
    src = AudioSegment.from_file(os.path.join(wd, st["takes"][mine[0]]["file"]))
    p = str(tmp_path / 'x.wav')
    half = len(src) // 2
    (src[:half] + AudioSegment.silent(2500, src.frame_rate) + src[half:]).export(p, format='wav')
    assert auto_audio(p)["pause"] >= 1500
    (src + 40).export(p, format='wav')
    assert auto_audio(p)["clip"] and not auto_audio(os.path.join(wd, st["takes"][mine[0]]["file"]))["clip"]
