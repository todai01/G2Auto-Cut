"""«Фразы с переменными»: скелет сценария (Excel) → фразы вида «начало |<переменная>| продолжение» → их кусочки в листе ТТС →
аудиофайлы по названиям → дорожка на фразу: кусочки по порядку, между ними место для переменной (в GVox и / или в Audacity).

Скелет — листы «<сегмент> рус / каз»: столбцы E («Ответ робота») и G («Ответы после сброса»). ТТС — листы «ТТС рус / каз»: B — текст
кусочка, C — название аудио. Язык — по названию листа. Повторы в скелете — одна фраза."""
import difflib
import json
import os
import re
import tempfile
import time
from collections import Counter

import numpy as np
import webview
from pydub import AudioSegment

from core.listen_mode import (LISTEN_LANG_DIRS, _LISTEN_PLAY, _LISTEN_PLAY_LOCK, listen_lang_of, listen_lang_root)
from core.voice_trim import voice_span
from utils.wav_io import segment_like, segment_to

VP_FILE = os.path.join(os.path.expanduser('~'), '.gvox', 'var_phrases.json')
VP_AUDIO = ('.wav', '.mp3', '.m4a', '.ogg', '.flac')
VP_GAP = 2.0                    # место для переменной на дорожке Audacity, с
VP_SPLIT_GAP = 0.3              # между файлами одного куска (в ТТС он разбит на несколько строк)
VP_PAUSE_MS = 700               # пример значения не выбран — столько тишины при прослушивании
VP_JOIN_MS = 60                 # стык кусков при прослушивании — как в «Прослушке»
VP_SIM = 0.86                   # похожий, но не совпавший текст — только с пометкой «похоже»
VP_BUCKET = 2                   # шаг волны, мс
VP_PAD = (40, 60)               # автосрезка: запас до и после голоса, мс

_VAR = re.compile(r'\|?\s*<\s*([^<>|]+?)\s*>\s*\|?')
# одинаковые на вид буквы: латиница среди кириллицы (в казахских текстах — «i» вместо «і»)
_LOOK = str.maketrans({'a': 'а', 'b': 'в', 'c': 'с', 'e': 'е', 'h': 'һ', 'i': 'і', 'k': 'к', 'm': 'м', 'o': 'о', 'p': 'р', 't': 'т',
                       'x': 'х', 'y': 'у', 'ё': 'е', 'ə': 'ә'})


def vp_norm(text):
    """Текст для сравнения: без меток переменных, знаков, регистра и подмен букв."""
    t = _VAR.sub(' ', str(text or '')).lower().translate(_LOOK)
    return ' '.join(re.findall(r'\w+', t))


def vp_lang(title):
    """Язык по названию листа: «… рус», «ТТС каз», «block_kz»."""
    got = {LISTEN_LANG_DIRS.get(w) or (w.startswith(('рус', 'rus')) and 'ru') or (w.startswith(('каз', 'қаз', 'kaz')) and 'kz') or None
           for w in re.findall(r'[^\W\d_]+', str(title or '').lower())} - {None, False}
    return got.pop() if len(got) == 1 else None


def vp_split(text):
    """«Начало |<x>| продолжение» → [('text', 'Начало'), ('var', 'x'), ('text', 'продолжение')]; нет переменной — None.
    Кусок из одних знаков («.» после переменной) — не кусок."""
    text = ' '.join(str(text or '').split())
    out, pos = [], 0
    for m in _VAR.finditer(text):
        out += [('text', text[pos:m.start()]), ('var', m.group(1).strip())]
        pos = m.end()
    if not out:
        return None
    out.append(('text', text[pos:]))
    clean = lambda s: re.sub(r'^[\s|.,;:!?…)»–—-]+|[\s|]+$', '', s)
    return [(k, v if k == 'var' else clean(v)) for k, v in out if k == 'var' or re.search(r'\w', v)]


def _head_cols(rows, want):
    """Столбцы по шапке (первые 5 строк): want — [(признак, столбец по умолчанию)] → (столбцы, номер строки шапки или -1)."""
    for r, row in enumerate(rows[:5]):
        low = [' '.join(str(v or '').lower().split()) for v in row]
        hit = [next((c for c, v in enumerate(low) if key in v), None) for key, _d in want]
        if hit[0] is not None:
            return [h if h is not None else d for h, (_k, d) in zip(hit, want)], r
    return [d for _k, d in want], -1


EMPTY_STOP = 500                 # столько пустых строк подряд — дальше на листе ничего нет (только оформление)


# строки-разделители внутри листа ТТС: «Ответ робота | Название», «Ответы после сброса» — группы, а не фразы
TTS_HEAD = re.compile(r'(ответы? (робота|после сброса)|название( аудио| файла)?)')


def is_tts_head(text, name=''):
    return any(TTS_HEAD.fullmatch(' '.join(re.findall(r'\w+', str(v or '').lower()))) for v in (text, name))


def sheet_rows(ws):
    """Строки листа без хвоста: Excel хранит и пустые оформленные строки — десятки тысяч, чтение на них зависало."""
    rows, last = [], 0
    for r in ws.iter_rows(values_only=True):
        rows.append(r)
        if any(v is not None and v != '' for v in r):
            last = len(rows)
        elif len(rows) - last >= EMPTY_STOP:
            break
    return rows[:last]


def vp_read(path, sheets=None):
    """sheets — уже прочитанные листы [(название, строки)]. Книга → {"skeletons": [{sheet, lang, cells: [(адрес, текст)]}], "tts": [{sheet, lang, rows: [(строка, текст, название)]}]}."""
    import openpyxl
    from openpyxl.utils import get_column_letter
    if sheets is None:
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        shown = [ws for ws in wb.worksheets if ws.sheet_state == 'visible']      # скрытые листы — прежние версии
        sheets = [(ws.title, sheet_rows(ws)) for ws in (shown if any(re.search(r'ттс|tts', ws.title.lower()) for ws in shown) else wb.worksheets)]
        wb.close()
    skel, tts = [], []
    for title, rows in sheets:
        cell = lambda row, c: row[c] if c < len(row) and row[c] is not None else ''
        lang = vp_lang(title)
        if re.search(r'ттс|tts', title.lower()):
            (ct, cn), head = _head_cols(rows, [('ответ робота', 1), ('назван', 2)])
            got = [(r + 1, ' '.join(str(cell(row, ct)).split()), str(cell(row, cn)).strip()) for r, row in enumerate(rows) if r > head]
            tts.append({"sheet": title, "lang": lang, "rows": [x for x in got if vp_norm(x[1]) and not is_tts_head(x[1], x[2])]})
            continue
        cols, head = _head_cols(rows, [('ответ робота', 4), ('после сброса', 6)])
        cells = [(f"{get_column_letter(c + 1)}{r + 1}", str(cell(row, c))) for r, row in enumerate(rows) if r > head for c in cols if cell(row, c)]
        cells = [x for x in cells if _VAR.search(x[1])]
        if cells:
            if not lang:                                       # язык в названии не указан — по казахским буквам
                lang = 'kz' if re.search('[әғқңөұүһі]', ' '.join(t for _a, t in cells).lower()) else 'ru'
            skel.append({"sheet": title, "lang": lang, "cells": cells})
    return {"skeletons": skel, "tts": tts}


class _Tts:
    """Кусочки листов ТТС одного языка: поиск по тексту — точный, разбитый на соседние строки, похожий."""

    def __init__(self, sheets, prefer):
        words = lambda s: set(re.findall(r'[^\W_]+', s.lower())) - set(LISTEN_LANG_DIRS)
        sheets = sorted(sheets, key=lambda s: -len(words(s["sheet"]) & words(prefer)))       # лист ТТС своего сегмента — первым
        self.rows, self.exact, base = [], {}, 0
        for s in sheets:
            for n, text, name in s["rows"]:
                k = vp_norm(text)
                self.exact.setdefault(k, []).append(len(self.rows))
                self.rows.append({"pos": base + n, "row": n, "sheet": s["sheet"], "text": text, "norm": k,
                                  "name": re.sub(r'\.(wav|mp3|m4a|ogg|flac)$', '', name, flags=re.I)})
            base += 100000

    def find(self, text):
        """→ [(номера строк подряд, сходство)] — все подходящие места."""
        k = vp_norm(text)
        if k in self.exact:
            return [([i], 1.0) for i in self.exact[k]]
        out = []
        for i, r in enumerate(self.rows):                      # кусок разбит в ТТС на несколько строк подряд
            if not k.startswith(r["norm"] + ' '):
                continue
            got, j = r["norm"], i + 1
            while j < len(self.rows) and len(got) < len(k):
                got += ' ' + self.rows[j]["norm"]
                j += 1
            if got == k:
                out.append((list(range(i, j)), 1.0))
        if out:
            return out
        marks = lambda s: (re.findall(r'\d+', s), sorted(w for w in s.split() if w in ('не', 'нет', 'ни', 'без', 'емес', 'жоқ')))
        best, mine, letters = [], marks(k), Counter(k)
        for i, r in enumerate(self.rows):
            n, both = len(r["norm"]), len(k) + len(r["norm"])
            if 2 * min(len(k), n) < VP_SIM * both:             # длина не та — похожими быть не могут
                continue
            if "cnt" not in r:
                r["cnt"], r["marks"] = Counter(r["norm"]), marks(r["norm"])
            if mine != r["marks"]:                             # другое число или потерянное «не» — это другая фраза
                continue
            if 2 * sum(min(c, r["cnt"][x]) for x, c in letters.items()) >= VP_SIM * both:
                sm = difflib.SequenceMatcher(None, k, r["norm"], autojunk=False)
                q = sm.ratio()
                if q >= VP_SIM:
                    best.append((q, i))
        top = max((q for q, _i in best), default=0)
        return [([i], round(q, 2)) for q, i in best if q >= top - 1e-9]


def _choose(options):
    """По одному месту на кусок так, чтобы строки ТТС шли подряд: кусочки одной фразы стоят в ТТС рядом, а одинаковый текст
    («в вашем магазине») бывает в нескольких фразах — нужен свой."""
    best = {None: (0, [])}                                     # последняя строка → (цена, выбор)
    for opts in options:
        if not opts:
            best = {k: (c, p + [None]) for k, (c, p) in best.items()}
            continue
        nxt = {}
        for o in opts:
            a, z = o[2], o[3]
            c, p = min(((c + (0 if k is None else min(abs(a - k - 1), 5000) + (0 if a > k else 1)), p) for k, (c, p) in best.items()),
                       key=lambda x: x[0])
            if z not in nxt or c < nxt[z][0]:
                nxt[z] = (c, p + [o])
        best = nxt
    return min(best.values(), key=lambda x: x[0])[1]


def vp_build(book, note=None):
    """note(сделано, всего) — ход. Книга → (фразы, замечания). Фраза: {id, lang, sheet, cell, count, clips: [{kind: 'piece' | 'var', …}]}."""
    phrases, warn, seen, cache, n, total = [], [], {}, {}, 0, sum(len(s["cells"]) for s in book["skeletons"])
    for sk in book["skeletons"]:
        sheets = [t for t in book["tts"] if t["lang"] in (sk["lang"], None)]
        if not sheets:
            warn.append(f"Для листа «{sk['sheet']}» нет листа «ТТС {'каз' if sk['lang'] == 'kz' else 'рус'}».")
        key = (sk["lang"], sk["sheet"])
        tts = cache.setdefault(key, _Tts(sheets, sk["sheet"]))
        for addr, text in sk["cells"]:
            n += 1
            if note:
                note(n, total)
            parts = vp_split(text)
            if not parts or not any(k == 'text' for k, _v in parts):
                continue
            opts = [[(ix, q, tts.rows[ix[0]]["pos"], tts.rows[ix[-1]]["pos"]) for ix, q in tts.find(v)] for k, v in parts if k == 'text']
            took, clips = iter(_choose(opts)), []
            for k, v in parts:
                if k == 'var':
                    clips.append({"kind": 'var', "name": v})
                    continue
                hit = next(took)
                if not hit:
                    clips.append({"kind": 'piece', "text": v, "name": '', "why": 'tts'})
                    continue
                for n, i in enumerate(hit[0]):
                    r = tts.rows[i]
                    clips.append({"kind": 'piece', "text": v if len(hit[0]) == 1 else r["text"], "name": r["name"], "tts": r["text"],
                                  "row": r["row"], "sheet": r["sheet"], "sim": hit[1], "joined": n > 0, **({} if r["name"] else {"why": 'name'})})
            ident = (sk["lang"], tuple(('v', c["name"]) if c["kind"] == 'var' else ('p', vp_norm(c["text"]), c["name"]) for c in clips))
            if ident in seen:                                  # в скелете бывают дубли — фраза одна
                seen[ident]["count"] += 1
                continue
            ph = {"id": len(phrases), "lang": sk["lang"], "sheet": sk["sheet"], "cell": addr, "count": 1, "clips": clips,
                  "key": f"{sk['lang']}|" + '|'.join(c["name"] if c["kind"] == 'piece' and c["name"] else vp_norm(c.get("text") or c["name"]) for c in clips)}
            seen[ident] = ph
            phrases.append(ph)
    if not book["skeletons"]:
        warn.append("В листах скелета (столбцы E и G) нет фраз с переменными вида |<название>|.")
    if not book["tts"]:
        warn.append("В книге нет листов «ТТС».")
    phrases.sort(key=lambda p: p["lang"] == 'kz')                # сначала русские, потом казахские; порядок скелета сохраняется
    for i, p in enumerate(phrases):
        p["id"] = i
    return phrases, warn


class VarPhrasesMixin:
    """Окно «Фразы с переменными»."""

    def _vp(self):
        st = self.__dict__.get('_vp_st')
        if st is None:
            st = self._vp_st = {"table": None, "folder": None, "varroot": None, "phrases": [], "warn": [], "sheets": [], "index": {}, "vars": {}, "done": {}, "aud": []}
            try:
                with open(VP_FILE, encoding='utf-8') as f:
                    old = json.load(f)
                st.update({k: old[k] for k in ("table", "folder", "varroot", "vars", "done", "aud") if k in old})
            except (OSError, ValueError):
                pass
            try:                                               # прошлая таблица — сразу на экране
                if st["table"] and os.path.exists(st["table"]):
                    self._vp_load(st["table"])
                else:
                    st["table"] = None
            except Exception:
                st["table"] = None
            if not st["folder"] or not os.path.isdir(st["folder"]):
                st["folder"] = None
            self._vp_scan()
        return st

    def _vp_keep(self):
        st = self._vp()
        try:
            os.makedirs(os.path.dirname(VP_FILE), exist_ok=True)
            with open(VP_FILE + '.tmp', 'w', encoding='utf-8') as f:
                json.dump({k: st[k] for k in ("table", "folder", "varroot", "vars", "done", "aud")}, f, ensure_ascii=False)
            os.replace(VP_FILE + '.tmp', VP_FILE)
        except OSError:
            pass

    def _vp_load(self, path):
        st = self.__dict__['_vp_st']
        book = vp_read(path)
        phrases, warn = vp_build(book)
        st.update(table=path, phrases=phrases, warn=warn,
                  sheets=[{"sheet": s["sheet"], "lang": s["lang"], "tts": 'rows' in s} for s in book["skeletons"] + book["tts"]])
        self._vp_match_vars()

    # ---- папка переменных: подпапка на класс («category_name», «quantity_otmena»), внутри — записи (можно по ru / kz) ----
    def _vp_var_dirs(self):
        """{название подпапки: путь} — подпапки, где есть аудио."""
        root = self.__dict__['_vp_st'].get("varroot")
        if not root or not os.path.isdir(root):
            return {}
        return {d: os.path.join(root, d) for d in sorted(os.listdir(root))
                if not d.startswith(('_', '.')) and os.path.isdir(os.path.join(root, d)) and self._vp_folder_files(os.path.join(root, d))}

    def _vp_match_vars(self, force=False):
        """Переменной фраз — подпапка с тем же названием. Выбранное вручную не меняем (force — папку выбрали заново)."""
        st, plain = self.__dict__['_vp_st'], lambda s: re.sub(r'[\W_]+', '', s.lower())
        dirs = {plain(d): p for d, p in self._vp_var_dirs().items()}
        for name in {c["name"] for p in st["phrases"] for c in p["clips"] if c["kind"] == 'var'}:
            if plain(name) in dirs and (force or not os.path.exists(st["vars"].get(name) or '')):
                st["vars"][name] = dirs[plain(name)]

    def vphr_pick_vars(self):
        """Папка с переменными: внутри — папки классов."""
        path = self._vp_pick(webview.FileDialog.FOLDER)
        if not path:
            return {"error": "cancel"}
        st = self._vp()
        old, st["varroot"] = st["varroot"], os.path.normpath(path)
        if not self._vp_var_dirs():
            st["varroot"] = old
            return {"error": "Внутри нет папок с записями. Выберите общую папку, в которой лежат папки переменных."}
        self._vp_match_vars(force=True)
        self._vp_keep()
        return self.vphr_state()

    def _vp_scan(self):
        """Аудио папки (с подпапками): название без расширения → пути; служебные папки («_до_правок», «_Корзина»…) — мимо."""
        st, index = self.__dict__['_vp_st'], {}
        for root, dirs, files in os.walk(st["folder"]) if st["folder"] else ():
            dirs[:] = sorted(d for d in dirs if not d.startswith(('_', '.')))
            for f in sorted(files):
                stem, ext = os.path.splitext(f)
                if ext.lower() in VP_AUDIO and not f.startswith('.'):
                    index.setdefault(stem.strip().lower(), []).append(os.path.join(root, f))
        st["index"] = index

    def _vp_path(self, name, lang):
        st = self._vp()
        hits = [p for p in st["index"].get(str(name or '').strip().lower(), []) if os.path.exists(p)]
        own = lambda p: listen_lang_of(p, st["folder"])
        hits = [p for p in hits if own(p) in (lang, None)] or hits
        return min(hits, key=lambda p: (own(p) != lang, p.count(os.sep), p)) if hits else None

    def _vp_done_key(self):
        st = self._vp()
        return f"{st['table'] or ''}|{st['folder'] or ''}"

    # ---------------- состояние ----------------
    def vphr_state(self):
        st = self._vp()
        done, out = set(st["done"].get(self._vp_done_key(), [])), []
        for p in st["phrases"]:
            clips = []
            for c in p["clips"]:
                c = dict(c)
                if c["kind"] == 'piece' and c["name"]:
                    c["path"] = self._vp_path(c["name"], p["lang"])
                    if not c["path"]:
                        c["why"] = 'file'
                clips.append(c)
            bad = [c["why"] for c in clips if c.get("why")]
            out.append({**p, "clips": clips, "miss": len(bad), "doubt": any(c.get("sim", 1) < 1 for c in clips), "done": p["key"] in done and not bad})
        nm = lambda x: os.path.basename(os.path.normpath(x)) if x else ''
        names = {}
        for p in out:
            for c in p["clips"]:
                if c["kind"] == 'var':
                    names[c["name"]] = names.get(c["name"], 0) + 1
        smp = {k: v for k, v in st["vars"].items() if k in names and os.path.exists(v)}
        return {"table": nm(st["table"]), "folder": nm(st["folder"]), "files": sum(len(v) for v in st["index"].values()), "phrases": out,
                "warn": st["warn"], "sheets": st["sheets"], "aud": bool(st["aud"]), "varroot": nm(st["varroot"]), "vardirs": list(self._vp_var_dirs()),
                "vars": {k: {"n": n, "sample": nm(smp.get(k)), "values": {lg: [os.path.splitext(os.path.basename(f))[0] for f in self._vp_values(k, lg)]
                                                                          for lg in ('ru', 'kz')}} for k, n in names.items()}}

    def _vp_pick(self, *a, **k):
        got = webview.windows[0].create_file_dialog(*a, **k)
        return None if not got else got if isinstance(got, str) else got[0]

    def vphr_pick_table(self):
        path = self._vp_pick(webview.FileDialog.OPEN, file_types=('Excel (*.xlsx;*.xlsm)', 'Все файлы (*.*)'))
        if not path:
            return {"error": "cancel"}
        self._vp()
        try:
            book = vp_read(path)
        except Exception as e:
            return {"error": f"Не удалось прочитать таблицу: {e}"}
        phrases, warn = vp_build(book)
        if not phrases:
            return {"error": ' '.join(warn) or "Фраз с переменными не нашлось."}
        self._vp_load(path)
        self._vp()["aud"] = []
        self._vp_keep()
        return self.vphr_state()

    def vphr_pick_folder(self):
        path = self._vp_pick(webview.FileDialog.FOLDER)
        if not path:
            return {"error": "cancel"}
        st = self._vp()
        st["folder"], st["aud"] = listen_lang_root(path), []
        self._vp_scan()
        self._vp_keep()
        if not st["index"]:
            return {"error": "В этой папке нет аудиофайлов (.wav, .mp3…).", "state": self.vphr_state()}
        return self.vphr_state()

    def vphr_reload(self):
        """Перечитать таблицу и папку (поправили Excel, добавили записи)."""
        st = self._vp()
        try:
            if st["table"]:
                self._vp_load(st["table"])
        except Exception as e:
            return {"error": f"Не удалось прочитать таблицу: {e}"}
        self._vp_scan()
        return self.vphr_state()

    def vphr_set_var(self, name, what):
        """Пример значения переменной (только для прослушивания): what — 'file' / 'folder' / 'dir:<подпапка папки переменных>' / None — убрать."""
        st = self._vp()
        if what is None:
            st["vars"].pop(name, None)
        elif str(what).startswith('dir:'):
            path = self._vp_var_dirs().get(what[4:])
            if not path:
                return {"error": "Этой папки больше нет."}
            st["vars"][name] = path
        else:
            path = self._vp_pick(webview.FileDialog.FOLDER) if what == 'folder' else \
                self._vp_pick(webview.FileDialog.OPEN, file_types=('Аудио (*.wav;*.mp3;*.m4a;*.ogg;*.flac)', 'Все файлы (*.*)'))
            if not path:
                return {"error": "cancel"}
            if what == 'folder' and not self._vp_folder_files(path):
                return {"error": "В этой папке нет аудиофайлов."}
            st["vars"][name] = path
        self._vp_keep()
        return self.vphr_state()

    @staticmethod
    def _vp_folder_files(path):
        """Аудио папки с подпапками (служебные — мимо), числа по порядку: 2 раньше 10."""
        out = []
        for root, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if not d.startswith(('_', '.'))]
            out += [os.path.join(root, f) for f in files if f.lower().endswith(VP_AUDIO) and not f.startswith('.')]
        return sorted(out, key=lambda p: [(0, int(x), '') if x.isdigit() else (1, 0, x) for x in re.split(r'(\d+)', os.path.basename(p).lower()) if x])

    def _vp_values(self, name, lang):
        """Записи значений переменной для языка фразы: папки ru / kz внутри — своя, без деления — все."""
        path = self._vp()["vars"].get(name)
        if not path or not os.path.exists(path):
            return []
        if not os.path.isdir(path):
            return [path]
        return [f for f in self._vp_folder_files(path) if listen_lang_of(f, path) in (lang, None)]

    def vphr_check(self, k, on=True):
        """Отметка «проверена»."""
        st = self._vp()
        done = st["done"].setdefault(self._vp_done_key(), [])
        key = st["phrases"][int(k)]["key"]
        if on and key not in done:
            done.append(key)
        elif not on and key in done:
            done.remove(key)
        self._vp_keep()
        return {"ok": True}

    # ---------------- волны, прослушивание, правка ----------------
    @staticmethod
    def _vp_peaks(path):
        """(длина мс, пики по VP_BUCKET мс) — мельче, чем в аудите: волну растягивают."""
        seg = AudioSegment.from_file(path).set_sample_width(2)
        x = np.abs(np.frombuffer(seg.raw_data, '<i2').astype(np.float32).reshape(-1, seg.channels)).max(axis=1) / 32768.0
        n = max(1, seg.frame_rate * VP_BUCKET // 1000)
        x = x[:len(x) // n * n].reshape(-1, n).max(axis=1) if len(x) >= n else np.zeros(1, np.float32)
        top = float(x.max())
        return len(seg), [round(float(v), 3) for v in np.minimum(1.0, x * (min(40.0, 0.95 / top) if top > 1e-4 else 1.0))]

    def vphr_var_wave(self, name, lang, n=0):
        """Волна записи значения переменной, которое сейчас звучит."""
        files = self._vp_values(name, lang)
        try:
            dur, peaks = self._vp_peaks(files[int(n or 0) % len(files)])
            return {"dur": dur, "peaks": peaks}
        except Exception:
            return None

    def vphr_waves(self, paths):
        """Волны файлов: {путь: {dur, peaks (по VP_BUCKET мс), ranges, gain, edited, auto: [a, b]}}."""
        out = {}
        for p in paths or []:
            if not p or not os.path.exists(p):
                continue
            r = self.audit_edit_load(p)
            if r.get("error"):
                continue
            r["peaks"] = self._vp_peaks(self._audit_src(p))[1]
            gain, edited = 0.0, False
            try:
                with open(self._listen_meta(p), encoding='utf-8') as f:
                    m = json.load(f)
                if m.get("ranges") and all(0 <= a < b <= r["dur"] for a, b in m["ranges"]):
                    r["ranges"], gain, edited = m["ranges"], float(m.get("gain", 0)), True
            except (OSError, ValueError, TypeError):
                pass
            auto = None
            try:
                seg = AudioSegment.from_file(self._audit_src(p)).set_channels(1).set_sample_width(2)
                a, b, _i = voice_span(np.frombuffer(seg.raw_data, '<i2') / 32768.0, seg.frame_rate)
                auto = [max(0, int(a) - VP_PAD[0]), min(r["dur"], int(b) + VP_PAD[1])]
            except Exception:
                pass
            out[p] = {"dur": r["dur"], "peaks": r["peaks"], "ranges": r["ranges"], "gain": gain, "edited": edited, "auto": auto}
        return out

    def vphr_play(self, k, edits=None, at=0, vals=None, clip=None, until=None):
        """Фраза k целиком: кусочки (с правкой, ещё не сохранённой) и на месте переменной — пример значения или пауза.
        at — с какого места, мс (clip — считая от начала этого клипа), until — до какого (выделенный кусок). vals — {переменная: номер значения}. marks — длины по порядку клипов (нет записи — 0)."""
        with _LISTEN_PLAY_LOCK:                                # звучит только последний запрос (общий счётчик с «Прослушкой»)
            _LISTEN_PLAY["n"] += 1
            my = _LISTEN_PLAY["n"]
        self.player.stop()
        st, edits, segs = self._vp(), edits or {}, []
        if not 0 <= int(k) < len(st["phrases"]):
            return {"error": "Нет такой фразы."}
        ph = st["phrases"][int(k)]
        for c in ph["clips"]:
            if c["kind"] == 'var':
                seg = self._vp_sample(c["name"], ph["lang"], (vals or {}).get(c["name"], 0))
            else:
                path = self._vp_path(c["name"], ph["lang"]) if c["name"] else None
                e = edits.get(path) if path else None
                seg = (self._listen_render(path, e.get("ranges"), e.get("gain", 0)) if e else AudioSegment.from_file(path)) if path else None
            segs.append((c["kind"], seg))
        real = [s for _k, s in segs if s is not None]
        if not any(kind == 'piece' and s is not None for kind, s in segs):
            return {"error": "Нечего играть — нет записей."}
        rate, ch = max(s.frame_rate for s in real), max(s.channels for s in real)
        out, marks = AudioSegment.empty().set_frame_rate(rate).set_channels(ch).set_sample_width(2), []
        for i, (kind, s) in enumerate(segs):
            if s is None:                                      # переменная без примера — пауза; нет записи — пропуск
                s = AudioSegment.silent(VP_PAUSE_MS, frame_rate=rate) if kind == 'var' else AudioSegment.empty()
            join = VP_JOIN_MS if i and len(s) and len(out) else 0
            out += segment_to(AudioSegment.silent(join, frame_rate=rate), rate, ch) + (segment_to(s, rate, ch) if len(s) else AudioSegment.empty())
            marks.append([len(out) - len(s), len(s)])
        at = max(0, min(int(at or 0) + (marks[int(clip)][0] if clip is not None else 0), len(out) - 40))
        end = len(out) if until is None else min(len(out), max(at + 30, int(until) + (marks[int(clip)][0] if clip is not None else 0)))
        dst = os.path.join(tempfile.gettempdir(), f"gvox_listen_{os.getpid()}_{my}.wav")
        out[at:end].export(dst, format='wav')
        if my != _LISTEN_PLAY["n"]:
            self._listen_play_rm(dst)
            return {"error": "skip"}
        self.player.play(dst)
        with _LISTEN_PLAY_LOCK:
            old, _LISTEN_PLAY["file"] = _LISTEN_PLAY["file"], dst
        if old and old != dst:
            self._listen_play_rm(old)
        return {"playing": True, "ms": end, "from": at, "marks": marks}

    def _vp_sample(self, name, lang, n=0):
        files = self._vp_values(name, lang)
        try:
            return AudioSegment.from_file(files[int(n or 0) % len(files)]) if files else None
        except Exception:
            return None

    def vphr_stop(self):
        self.player.stop()
        return {"ok": True}

    def vphr_save(self, k, edits=None):
        """Сохранить правку кусочков фразы (исходники — в «_до_правок/» рядом с файлом) и отметить фразу проверенной."""
        st = self._vp()
        ph = st["phrases"][int(k)]
        mine = {self._vp_path(c["name"], ph["lang"]) for c in ph["clips"] if c["kind"] == 'piece' and c["name"]} - {None}
        saved = []
        for path, e in (edits or {}).items():
            if path not in mine:
                continue
            r = self.listen_edit_save(path, e["ranges"], e.get("gain", 0), 1.0, light=True)
            if r.get("error"):
                return {**r, "error": f"{os.path.basename(path)}: {r['error']}"}
            saved.append(path)
        self.vphr_check(k)
        return {"ok": True, "saved": [os.path.basename(p) for p in saved], "state": self.vphr_state()}

    def vphr_restore(self, path):
        """«Как было»: исходная запись кусочка обратно."""
        r = self.listen_edit_restore(path)
        return {"error": r["error"]} if r.get("error") else {"ok": True, "waves": self.vphr_waves([path])}

    # ---------------- Audacity ----------------
    def _vp_push(self, payload):
        try:
            webview.windows[0].evaluate_js(f"vphrEvent({json.dumps(payload, ensure_ascii=False)})")
        except Exception:
            pass

    def vphr_to_audacity(self, ids=None):
        """Новый чистый проект: дорожка на фразу, кусочки по порядку, на месте переменной — VP_GAP секунд пусто."""
        phr = [p for p in self.vphr_state()["phrases"] if ids is None or p["id"] in ids]
        phr = [p for p in phr if any(c.get("path") for c in p["clips"])]
        if not phr:
            return {"error": "Нет ни одной записи для этих фраз — проверьте папку с аудио."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Откройте его вручную и нажмите ещё раз."}
        self.player.stop()
        a, st = self.audacity, self._vp()
        a.send_command('New:')                                  # открытые проекты не трогаем
        for _ in range(50):
            if self._aud_tracks_n() == 0:
                break
            time.sleep(0.1)
        else:
            return {"error": "Audacity не открыл новый проект (команда «New»). Открытые проекты не тронуты — "
                             "откройте в Audacity «Файл → Создать» и нажмите ещё раз."}
        first = next(c["path"] for c in phr[0]["clips"] if c.get("path"))
        a.send_command(f'SetProject: Rate={AudioSegment.from_file(first).frame_rate}')
        root, laid, missing, end = tempfile.mkdtemp(prefix='gvox_vphr_'), [], [], 0.0
        for n, p in enumerate(phr):
            self._vp_push({"stage": "aud", "i": n + 1, "n": len(phr)})
            stem = next(c["name"] for c in p["clips"] if c.get("path"))
            track = f"{p['lang'].upper()} {p['id'] + 1} · {stem}".replace('"', "'")
            a.send_command('NewMonoTrack:')
            ti = (self._aud_tracks_n() or 1) - 1
            a.send_command(f'SetTrack: Track={ti} Name="{track}"')
            t, files = 0.0, []
            for c in p["clips"]:
                if c["kind"] == 'var':
                    t += VP_GAP
                    continue
                if not c.get("path"):
                    missing.append(c["name"] or c["text"])
                    t += 1.0                                    # записи нет — место видно
                    continue
                if c.get("joined"):
                    t += VP_SPLIT_GAP
                t += self._vp_put(c["path"], c["name"], ti, t, os.path.join(root, f"{n}_{len(files)}"))
                files.append(c["path"])
            laid.append({"track": track, "files": files})
            end = max(end, t)
        a.send_command('SelectAll:')
        a.send_command(f'SelectTime: Start=0 End={end + 0.5:.2f} RelativeTo=ProjectStart')
        a.send_command('ZoomSel:')
        a.send_command('SelectNone:')
        st["aud"] = laid
        self._vp_keep()
        project = self._vp_project(st["folder"])
        a.send_command(f'SaveProject2: Filename="{project.replace(chr(92), "/")}"')
        for _ in range(30):
            if os.path.exists(project):
                break
            time.sleep(0.1)
        else:
            project = None
        try:
            w = self.get_audacity_windows()
            if w:
                self._force_foreground(w[0]['hwnd'])
        except Exception:
            pass
        return {"ok": True, "tracks": len(laid), "clips": sum(len(x["files"]) for x in laid), "missing": missing, "project": project and os.path.basename(project)}

    @staticmethod
    def _vp_project(folder):
        base = os.path.join(folder, 'Фразы с переменными')
        p, n = base + '.aup3', 1
        while os.path.exists(p):
            n += 1
            p = f'{base} {n}.aup3'
        return p

    def _vp_put(self, path, name, ti, t, tmpd):
        """Файл — клипом на дорожку ti с места t (клип называется по файлу). Возвращает длину, с."""
        a, seg = self.audacity, AudioSegment.from_file(path)
        os.makedirs(tmpd)
        f = os.path.join(tmpd, re.sub(r'[\\/:*?"<>|]', '_', name) + '.wav')
        seg.set_channels(1).export(f, format='wav')
        idx, dur = self._aud_import(f), len(seg) / 1000.0
        a.send_command(f'SelectTracks: Track={idx} Mode=Set')
        a.send_command(f'SelectTime: Start=0 End={dur + 1:.3f} RelativeTo=ProjectStart')
        a.send_command('Cut:')
        a.send_command(f'SelectTracks: Track={idx} Mode=Set')
        a.send_command('RemoveTracks:')
        a.send_command(f'SelectTracks: Track={ti} Mode=Set')
        a.send_command(f'SelectTime: Start={t:.3f} End={t:.3f} RelativeTo=ProjectStart')
        a.send_command('Paste:')
        return dur

    def vphr_from_audacity(self):
        """Забрать правки: клипы дорожек по порядку → файлы кусочков. Не изменившиеся не трогаем; прежние — в «_до_правок/<имя>_до_audacity».
        Число клипов не то (кусок разрезан, склеен) — дорожка пропускается, список — в ответе."""
        st = self._vp()
        if not st["aud"]:
            return {"error": "Сначала отправьте фразы в Audacity."}
        tracks, info = self._aud_info('Tracks') or [], self._aud_info('Clips') or []
        names = [str(x.get("name", '')) for x in tracks if isinstance(x, dict)]
        if not any(x["track"] in names for x in st["aud"]):
            return {"error": "В Audacity открыт другой проект — дорожек с фразами там нет."}
        root, changed, skipped, took = tempfile.mkdtemp(prefix='gvox_vphr_back_'), [], [], {}
        self.player.stop()
        for n, x in enumerate(st["aud"]):
            self._vp_push({"stage": "aud", "i": n + 1, "n": len(st["aud"])})
            if x["track"] not in names:
                skipped.append(f"{x['track']} — дорожки нет")
                continue
            ti = names.index(x["track"])
            clips = sorted((float(c["start"]), float(c["end"])) for c in info if isinstance(c, dict) and int(c.get("track", -1)) == ti)
            clips = [c for c in clips if c[1] - c[0] > 0.02]
            if len(clips) != len(x["files"]):
                skipped.append(f"{x['track']} — клипов {len(clips)}, а кусочков {len(x['files'])}")
                continue
            for j, ((c0, c1), path) in enumerate(zip(clips, x["files"])):
                if not os.path.exists(path):
                    skipped.append(f"{os.path.basename(path)} — файла больше нет")
                    continue
                tmp = os.path.join(root, f"{n}_{j}.wav")
                self.audacity.send_command(f'SelectTracks: Track={ti} Mode=Set')
                self.audacity.send_command(f'SelectTime: Start={c0:.4f} End={c1:.4f} RelativeTo=ProjectStart')
                self.audacity.send_command(f'Export2: Filename="{tmp.replace(chr(92), "/")}" NumChannels=1')
                for _ in range(50):
                    if os.path.exists(tmp) and os.path.getsize(tmp) > 44:
                        break
                    time.sleep(0.1)
                else:
                    return {"error": f"Audacity не сохранил клип «{os.path.basename(path)}».", "changed": changed}
                time.sleep(0.05)
                new, old = AudioSegment.from_file(tmp), AudioSegment.from_file(path)
                if self._vp_same(new, old):
                    continue
                if path in took:                                 # общий кусочек двух фраз поправлен на обеих дорожках по-разному
                    if not self._vp_same(new, took[path]):
                        skipped.append(f"{os.path.basename(path)} — поправлен на двух дорожках, взята первая")
                    continue
                try:
                    out, fmt = segment_like(new, old), os.path.splitext(path)[1].lstrip('.').lower()
                    self._listen_keep_original(path, 'до_audacity')
                    self._listen_put_audio(path, lambda f: out.export(f, format='mp4' if fmt == 'm4a' else fmt))
                    for meta in (self._listen_meta(path), self._audit_backup(path) + '.json'):
                        if os.path.exists(meta):
                            os.remove(meta)
                except PermissionError:
                    return {"error": f"Файл «{os.path.basename(path)}» занят — закройте его и повторите.", "changed": changed}
                took[path] = new
                changed.append(os.path.basename(path))
        self.audacity.send_command('SelectNone:')
        return {"ok": True, "changed": changed, "skipped": skipped, "state": self.vphr_state()}

    @staticmethod
    def _vp_same(a, b):
        """Звук тот же (Audacity при выгрузке чуть меняет младшие биты и длину на доли мс)."""
        if abs(len(a) - len(b)) > 5:
            return False
        rate = max(a.frame_rate, b.frame_rate)
        x, y = (np.frombuffer(segment_to(s, rate, 1).raw_data, '<i2').astype(np.float64) for s in (a, b))
        n = min(len(x), len(y))
        if not n:
            return len(x) == len(y)
        return float(np.sqrt(np.mean((x[:n] - y[:n]) ** 2))) <= max(4.0, 0.03 * float(np.sqrt(np.mean(y[:n] ** 2))))
