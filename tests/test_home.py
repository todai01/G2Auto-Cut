"""Главное меню: карточка проекта считает то же, что Студия, и ничего не меняет; имя для приветствия."""
import json
import os

from conftest import snapshot
from core import home


def test_card_matches_studio(studio, monkeypatch):
    a, st, U, wd = studio
    before = snapshot(wd)
    a.tts = None                                         # проект закрыт — карточка читает только папку
    r = a.home_project(wd)
    assert snapshot(wd) == before and a.tts is None
    s = a.tts_open_project(wd)
    rows = [u for u in s["units"] if u["kind"] != 'value' and not u.get("tiers")]
    assert r["names"] == [u["name"] for u in rows] and r["ids"] == [u["id"] for u in rows]
    assert r["cells"] == ''.join('s' if u["saved"] else 'f' if u["takes"] else 'm' for u in rows)
    assert r["total"] == len(rows) and r["saved"] == s["stats"]["saved"] and r["missing"] == s["stats"]["missing"] > 0


def test_broken_project_is_error(api, tmp_path):
    assert api.home_project(str(tmp_path))["error"]
    (tmp_path / 'tts_project.json').write_text('{"units": [{}', encoding='utf-8')
    assert api.home_project(str(tmp_path))["error"]
    (tmp_path / 'tts_project.json').write_text(json.dumps({"units": [], "takes": []}), encoding='utf-8')
    assert api.home_project(str(tmp_path))["total"] == 0


def test_name(api, monkeypatch, tmp_path):
    monkeypatch.setattr(home, 'NAME_FILE', str(tmp_path / 'x' / 'user_name.txt'))
    assert api.home_name() == {"name": ''}
    assert api.home_name('  Анна   Мария ')["name"] == 'Анна Мария' and api.home_name()["name"] == 'Анна Мария'
    assert len(api.home_name('я' * 99)["name"]) == home.NAME_MAX
    assert api.home_name('')["name"] == '' and os.path.exists(tmp_path / 'x' / 'user_name.txt')


def test_side_remembered(api, monkeypatch, tmp_path):
    monkeypatch.setattr(home, 'SIDE_FILE', str(tmp_path / 'x' / 'home_side.txt'))
    assert api.home_mini() == {"mini": False}
    assert api.home_mini(True)["mini"] and api.home_mini()["mini"]
    assert not api.home_mini(False)["mini"] and not api.home_mini()["mini"]
