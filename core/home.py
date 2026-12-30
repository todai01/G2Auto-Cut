"""Главное меню: имя для приветствия и карточка проекта — какие фразы сохранены, найдены или без записи. Проект не открывается."""
import json
import os

from core.tts_flow import TTS_DONE_DIR, TTS_STATE_FILE, TTS_VAR_DIR

NAME_FILE = os.path.join(os.path.expanduser('~'), '.gvox', 'user_name.txt')
NAME_MAX = 40
SIDE_FILE = os.path.join(os.path.expanduser('~'), '.gvox', 'home_side.txt')


def _wavs(folder):
    try:
        return {e.name.lower() for e in os.scandir(folder) if e.name.lower().endswith('.wav')}
    except OSError:
        return set()


def project_cells(path):
    """Фразы таблицы по порядку: [(номер фразы, название, 's' сохранена / 'f' найдена / 'm' нет записи / 'e' этот язык ещё не записывали)]. Папки читаются по одному разу."""
    with open(os.path.join(path, TTS_STATE_FILE), 'r', encoding='utf-8') as f:
        st = json.load(f)
    found = {t.get("unit") for t in st.get("takes") or [] if not t.get("rejected")}
    dirs = {}

    def has(name, *sub):
        d = os.path.join(path, *sub)
        if d not in dirs:
            dirs[d] = _wavs(d)
        return f"{name}.wav".lower() in dirs[d]
    out, units = [], st.get("units") or []
    heard = {units[i].get("lang") for i in found if i is not None and i < len(units)}      # языки, запись которых уже нарезана
    for u in units:
        if u.get("kind") == 'value' or u.get("tiers"):
            continue
        name = u["name"]
        if u.get("kind") == 'piece':
            saved = has(name, TTS_VAR_DIR, u["subdir"]) if u.get("subdir") else has(name, TTS_VAR_DIR) or has(name, TTS_DONE_DIR)
        else:
            saved = has(name, TTS_DONE_DIR)
        out.append((u["id"], name, 's' if saved else 'f' if u["id"] in found else
                    'e' if st.get("script") and u.get("lang") not in heard else 'm'))
    return out


class HomeMixin:

    def home_mini(self, on=None):
        """Боковая панель меню свёрнута? Файлом, а не localStorage: он у окна между запусками может не сохраняться."""
        if on is not None:
            try:
                os.makedirs(os.path.dirname(SIDE_FILE), exist_ok=True)
                with open(SIDE_FILE, 'w', encoding='utf-8') as f:
                    f.write('mini' if on else '')
            except OSError:
                pass                                     # не запомнилось — панель всё равно свернётся
            return {"mini": bool(on)}
        try:
            with open(SIDE_FILE, 'r', encoding='utf-8') as f:
                return {"mini": f.read().strip() == 'mini'}
        except (OSError, UnicodeDecodeError):
            return {"mini": False}

    def home_name(self, name=None):
        """Имя для приветствия; name — записать новое (пустое — убрать)."""
        if name is not None:
            name = ' '.join(str(name).split())[:NAME_MAX]
            try:
                os.makedirs(os.path.dirname(NAME_FILE), exist_ok=True)
                with open(NAME_FILE, 'w', encoding='utf-8') as f:
                    f.write(name)
            except OSError as e:
                return {"error": f"Не удалось сохранить имя: {e}"}
            return {"name": name}
        try:
            with open(NAME_FILE, 'r', encoding='utf-8') as f:
                return {"name": f.read().strip()[:NAME_MAX]}
        except (OSError, ValueError):
            return {"name": ''}

    def home_project(self, path):
        try:
            cells = project_cells(path)
        except (OSError, ValueError, KeyError, TypeError):
            return {"error": "Проект не читается."}
        st = [c[2] for c in cells]
        return {"path": path, "ids": [c[0] for c in cells], "names": [c[1] for c in cells], "cells": ''.join(st),
                "total": len(st), "saved": st.count('s'), "missing": st.count('m')}
