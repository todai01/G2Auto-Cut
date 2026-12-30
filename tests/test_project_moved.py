"""Папку проекта отдали на другой компьютер: пути в tts_project.json чужие, записи лежат внутри папки."""
import json
import os
import shutil

import pytest

import harness


@pytest.fixture
def moved(studio, tmp_path):
    """move(куда положить запись внутри папки | None) → (Api на «другом компьютере», папка, номер дубля, прежняя волна)."""
    a, st, U, wd = studio
    i = next(k for k, t in enumerate(st["takes"]) if t.get("raw") and t.get("unit") is not None)
    before = a.tts_clips_load(i)["clips"]

    def move(sub):
        a._tts_save()
        new = str(tmp_path / 'Чужой' / 'Проект')
        shutil.copytree(wd, new)
        raws = {t["raw"] for t in st["takes"] if t.get("raw")}
        keep = os.path.join(new, *([sub] if sub else []))
        for r in raws:
            inside = os.path.join(new, os.path.relpath(r, wd))
            if sub is None:
                os.remove(inside)
            else:
                os.makedirs(keep, exist_ok=True)
                if os.path.join(keep, os.path.basename(r)) != inside:
                    shutil.move(inside, os.path.join(keep, os.path.basename(r)))
        p = os.path.join(new, 'tts_project.json')
        with open(p, encoding='utf-8') as f:
            data = json.load(f)
        win = lambda r: 'D:\\Работа\\KZ\\' + (sub + '\\' if sub else '') + os.path.basename(r) if r else r
        for t in data["takes"]:
            t["raw"] = win(t.get("raw"))
            for c in (t.get("clips") or []) + (t.get("clips_orig") or []):
                c["raw"] = win(c["raw"])
        data["raw_path"] = win(data.get("raw_path"))
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        b = harness.Api()
        assert b.tts_open_project(new)["loaded"]
        return b, new, i, before
    return move


@pytest.mark.parametrize('sub', ['', 'Записи', 'Исходники'])
def test_wave_after_move(moved, sub):
    b, new, i, before = moved(sub)
    t = b._tts()["takes"][i]
    assert t["raw"].startswith(new) and os.path.exists(t["raw"]) and not t.get("lost")
    r = b.tts_clips_load(i)
    assert not r.get("error") and [c["peaks"] for c in r["clips"]] == [c["peaks"] for c in before]


def test_wave_without_source_and_back(moved):
    """Запись не передали: волна — из файла дубля, править можно; запись положили позже — прежняя привязка вернулась."""
    b, new, i, before = moved(None)
    chunk = os.path.join(new, b._tts()["takes"][i]["file"])
    with open(chunk, 'rb') as f:
        data = f.read()
    old = dict(b._tts()["takes"][i])
    r = b.tts_clips_load(i)
    assert not r.get("error") and r["clips"][0]["a"] == 0 and max(r["clips"][0]["peaks"]) > .1
    with open(chunk, 'rb') as f:
        assert f.read() == data                                   # сам дубль не тронут
    src = b._tts()["takes"][i]["raw"]
    assert src != chunk and os.path.dirname(src) == os.path.join(new, 'Записи')
    n = len(os.listdir(os.path.dirname(src)))
    b.tts_clips_load(i)
    assert len(os.listdir(os.path.dirname(src))) == n             # второй раз копия не делается

    name = old["raw"].replace('\\', '/').rsplit('/', 1)[-1]
    shutil.copy2(src, os.path.join(new, name))                    # запись нашлась
    c = harness.Api()
    c.tts_open_project(new)
    t = c._tts()["takes"][i]
    assert t["raw"] == os.path.join(new, name) and t["orig"] == old["orig"] and "lost" not in t


def test_relink_prefers_same_place(tmp_path):
    from core.tts_flow import _relinker
    root = tmp_path / 'p'
    for d in ('Записи', 'Чанки', 'Другое'):
        (root / d).mkdir(parents=True)
        (root / d / '0001.wav').write_bytes(b'x')
    (root / 'rec.wav').write_bytes(b'x')
    f = _relinker(str(root))
    assert f('D:\\a\\p\\Чанки\\0001.wav') == str(root / 'Чанки' / '0001.wav')
    assert f('/home/a/p/Записи/0001.wav') == str(root / 'Записи' / '0001.wav')
    assert f('D:\\a\\p\\rec_моно.wav') == str(root / 'rec.wav')
    assert f('D:\\a\\p\\нет.wav') == 'D:\\a\\p\\нет.wav' and f(None) is None
