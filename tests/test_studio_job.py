"""Запись из файла распознаётся в фоне: ход виден с любого экрана, до конца проект не подменить."""
import json
import os
import threading
import time

import harness
import pytest


@pytest.fixture
def job(studio, monkeypatch, dialog):
    """Разбор записи, который ждёт отмашки go."""
    a, st, U, wd = studio
    go, langs, pushes = threading.Event(), [], []

    def pack(model, items, language, *x, **k):
        go.wait(10)
        return [[(w, i * .3, i * .3 + .25) for i, w in enumerate(U[it['index'] % len(U)]['text'].split())] for it in items]
    monkeypatch.setattr(a, '_auto_check_model', lambda lg=None: (langs.append(lg), (object(), None))[1], raising=False)
    monkeypatch.setattr(a, '_tts_transcribe_pack', pack, raising=False)
    monkeypatch.setattr(a, 'ui_confirm', lambda *x, **k: True, raising=False)
    monkeypatch.setattr('core.tts_flow.ui_confirm', lambda *x, **k: True)
    real = a._tts_push
    monkeypatch.setattr(a, '_tts_push', lambda p: (pushes.append(p), real(p)), raising=False)
    raw = next(t["raw"] for t in st["takes"] if t.get("raw"))
    dialog(raw)
    yield a, wd, go, langs, pushes
    go.set()


def _wait(f, s=15):
    t = time.time()
    while not f():
        assert time.time() - t < s, 'не дождались'
        time.sleep(.02)


def test_project_locked_until_done(job, tmp_path):
    a, wd, go, langs, pushes = job
    r = a.tts_pick_recording()
    assert r["status"] == 'started' and os.path.normpath(r["job"]["path"]) == os.path.normpath(wd)
    _wait(lambda: langs)
    harness.DIALOG.append(['не должно открываться'])                     # второй раз файл не спрашиваем
    again = a.tts_pick_recording()
    assert again["job"]["path"] == r["job"]["path"] and 'распознаётся' in again["error"] and len(harness.DIALOG) == 1
    harness.DIALOG.clear()
    units = len(a._tts()["units"])
    other = tmp_path / 'Другой'
    other.mkdir()
    (other / 'tts_project.json').write_text(json.dumps({"units": [], "takes": []}), encoding='utf-8')
    assert a.tts_open_project(str(other)).get("error") and a.tts_reset().get("error") and a.tts_rec_start().get("error")
    assert len(a._tts()["units"]) == units and a._tts()["work_dir"] == wd
    assert a.tts_open_project(wd)["loaded"]                              # сам распознаваемый проект — показать можно
    go.set()
    _wait(lambda: any(p["stage"] in ('done', 'error') for p in pushes))
    end = next(p for p in pushes if p["stage"] in ('done', 'error'))
    assert end["stage"] == 'done' and end["state"]["takes"]
    with open(os.path.join(wd, 'tts_project.json'), encoding='utf-8') as f:
        assert len(json.load(f)["takes"]) == len(end["state"]["takes"])  # дубли — в своём проекте
    assert a._tts_job is None and not a.tts_reset().get("error")


def test_kz_names_are_one_language(job):
    """Казахская таблица, где у части фраз нет казахских букв: язык — из названия, запись слушается один раз, казахской моделью."""
    a, wd, go, langs, pushes = job
    st = a._tts()
    for u, text in zip(st["units"], ['Сәлем', 'болды?', 'сатып алу бойынша акция болды', 'жок'] * 50):
        u.update(name=f'demo_kz_{u["id"]}', text=text, lang=None)
    assert a._tts_langs() == ['kz'] and a.tts_state()["lang"] == 'kz' and not a.tts_state()["lang_auto"]
    go.set()
    a.tts_pick_recording()
    _wait(lambda: any(p["stage"] in ('done', 'error') for p in pushes))
    assert langs == ['kz']
