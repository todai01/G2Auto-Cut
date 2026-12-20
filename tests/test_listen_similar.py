"""Прослушка: похожие фамилии (другое написание / язык), синтез вариантов и «Сохранить все версии»."""
import os

from core.listen_similar import listen_similar_find, listen_similar_pct

NAMES = ['Мырзагазы', 'Мырзағазы', 'Мирзагазы', 'Умит', 'Үмит', 'Иванов', 'Иваненко', 'Мырзахметов', 'Асанов', 'Әсанов']


def _found(name):
    return {NAMES[j]: p for j, p in listen_similar_find(name, NAMES, NAMES.index(name))}


def test_similar_find():
    a = _found('Мырзагазы')
    assert set(a) == {'Мырзағазы', 'Мирзагазы'}                  # Мырзахметов — не похожа
    assert a['Мырзағазы'] == listen_similar_pct('Мырзагазы', 'Мырзағазы') and 80 <= a['Мырзағазы'] < 100
    assert set(_found('Умит')) == {'Үмит'}
    assert set(_found('Асанов')) == {'Әсанов'}
    assert 'Иваненко' not in _found('Иванов')


def test_similar_synth_and_save_all(api, dialog, tmp_path, monkeypatch):
    import openpyxl
    from conftest import md5, wav
    from test_listen_synth import FakeWorker
    folder = tmp_path / 'Фамилии'
    for n in ('Мырзагазы', 'Мирзагазы', 'Иванов'):
        wav(str(folder / f'{n}.wav'), n)
    xl = tmp_path / 'фамилии.xlsx'
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['имя'])
    for n in ('Мырзагазы', 'Мырзағазы', 'Мирзагазы', 'Иванов'):
        ws.append([n])
    wb.save(xl)
    dialog(str(folder), str(xl))
    api.listen_pick_folder()
    api.listen_pick_table()
    w = FakeWorker()
    monkeypatch.setattr(api, '_listen_synth_worker', w, raising=False)
    names = [r["name"] for r in api.listen_state()["rows"]]
    k = names.index('Мырзагазы')
    r = api.listen_similar(k)
    got = {x["name"]: x for x in r["items"]}
    assert set(got) == {'Мырзағазы', 'Мирзагазы'} and all(0 < x["pct"] < 100 for x in got.values())
    j = got['Мырзағазы']["k"]
    assert got['Мырзағазы']["path"] is None and got['Мирзагазы']["path"]
    # синтез варианта голосом «по образцу» — эталон — запись оригинала, его текст — название оригинала
    api.listen_set_voice(-1)
    seen = {}
    monkeypatch.setattr(type(api), '_listen_etalon', lambda self, kk, ref=None: (seen.update(ref=ref) or (ref["path"], ref["text"], None)))
    assert api.listen_similar_synth(j, k).get("queued") and len(w.jobs) == 1
    assert seen["ref"]["text"] == 'Мырзагазы' and seen["ref"]["path"].endswith('Мырзагазы.wav')
    # синтез готов (заглушка) → «Сохранить все версии»
    f = wav(str(tmp_path / 'synth.wav'), 'мырзағазы')
    api._ls()["synth"][j] = {"status": "ready", "file": f, "lang": "ru"}
    assert api.listen_similar_play(j).get("playing")
    before = md5(str(folder / 'Мирзагазы.wav'))
    r = api.listen_similar_save([j, got['Мирзагазы']["k"]])
    assert sorted(r["saved"]) == ['Мирзагазы', 'Мырзағазы'] and not r["skipped"] and not r["errors"]
    assert md5(str(folder / 'Мырзағазы.wav')) == md5(f)                     # синтез — файлом этой фамилии
    assert md5(str(folder / 'Мирзагазы.wav')) == before                     # запись варианта — как есть, отмечена
    rows = {x["name"]: x for x in r["state"]["rows"]}
    assert rows['Мырзағазы']["done"] and rows['Мирзагазы']["done"]
    assert not rows['Мырзагазы']["done"]                                     # оригинал сохраняет обычное «Сохранить»
