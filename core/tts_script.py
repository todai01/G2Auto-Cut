"""Студия: книга сценария — листы скелета «<сегмент> рус / каз» + листы «ТТС рус / каз» — одним списком фраз.

Каждая строка ТТС — фраза списка. Что стоит в скелете рядом с |<переменной>| — кусочек фразы с переменной (`kind` 'piece',
цепочка `chain` со своим порядком `seq`), остальное — цельная фраза. Здесь же — прослушивание кусочка внутри всей фразы
с записью значения переменной (`tts_phrase_play`) и папка этих записей (`st["var_root"]`, `st["var_samples"]`)."""
import json
import os
import re
import tempfile

import webview
from pydub import AudioSegment

from core.listen_mode import listen_lang_of
from core.tts_flow import OUT_SPEECH_DB, TTS_DONE_DIR, _common_name, clean_name
from core.tts_sums import tier_kind
from core.var_phrases import (VP_BUCKET, VP_FILE, VP_JOIN_MS, VP_PAUSE_MS, _VAR, VarPhrasesMixin, vp_build, vp_norm, vp_read)
from utils.wav_io import segment_to

SCRIPT_SHEET = 'ТТС'
SCRIPT_VER = 2              # 2: строки-разделители и строки без названия — не фразы; старый разбор перечитывается при открытии проекта
_END = re.compile(r'[.!?…]["»)\s]*$')


def is_script_title(title):
    return bool(re.search(r'ттс|tts', str(title or '').lower()))


def script_sheet(path, sheets=None, note=None):
    """Книга сценария → один лист фраз Студии (RU, потом KZ) или None, если листы ТТС на такие не похожи."""
    book = vp_read(path, sheets)
    rows = [x for s in book["tts"] for x in s["rows"]]
    named = [x for x in rows if x[2] and ' ' not in x[2].strip()]
    if not rows or len(named) < len(rows) * 0.5:
        return None
    for s in book["tts"]:                                          # язык в названии листа не указан — по буквам
        if not s["lang"]:
            s["lang"] = 'kz' if re.search('[әғқңөұүһі]', ' '.join(r[1] for r in s["rows"]).lower()) else 'ru'
    phrases, warn = vp_build(book, note)
    warn = [w for w in warn if 'нет фраз с переменными' not in w]
    units, at, seen, no_name, twice, same, count = [], {}, {}, [], set(), 0, []
    for s in sorted(book["tts"], key=lambda s: s["lang"] == 'kz'):
        first = len(units)
        for row, text, name in s["rows"]:
            name = clean_name(re.sub(r'\.(wav|mp3|m4a|ogg|flac)$', '', name, flags=re.I))
            if not name:
                no_name.append(f"{s['sheet']}, строка {row} — «{text[:40]}{'…' if len(text) > 40 else ''}»")
                continue                                           # без названия — это не аудио
            key = (name.lower(), vp_norm(text))
            if key in seen:                                        # та же строка второй раз
                at[(s["sheet"], row)] = seen[key]
                same += 1
                continue
            if any(k[0] == key[0] for k in seen):
                twice.add(name)
            uid = seen[key] = at[(s["sheet"], row)] = len(units)
            units.append({"id": uid, "kind": 'phrase', "name": name, "text": text, "role": None, "row": row, "vars": [],
                          "var_before": None, "var_after": None, "chain": None, "lang": s["lang"], "inline": None})
        count.append([s["sheet"], len(units) - first])
    chains, miss = [], []

    def add(seq, lang, sheet, cell, own=None):
        parts = [own] if own is not None else [x["unit"] for x in seq if "unit" in x]
        if not parts:
            return
        ch = {"id": len(chains), "parts": parts, "seq": seq, "lang": lang, "sheet": sheet, "cell": cell,
              "name": _common_name([units[i]["name"] for i in parts]), "vars": [x["var"] for x in seq if "var" in x], **({"extra": True} if own is not None else {})}
        chains.append(ch)
        for k, x in enumerate(seq):
            if "unit" not in x or x["unit"] not in parts:
                continue
            u = units[x["unit"]]
            if u["chain"] is not None:                             # кусочек общий для нескольких фраз — роль по первой
                continue
            before = seq[k - 1].get("var") if k else None
            after = seq[k + 1].get("var") if k + 1 < len(seq) else None
            first = not any("unit" in y or "text" in y for y in seq[:k])
            last = not any("unit" in y or "text" in y for y in seq[k + 1:])
            u.update(kind='piece', chain=ch["id"], var_before=before, var_after=after,
                     role='start' if first and (after or not last) else 'end' if last else 'start_2',
                     vars=[v for v in (before, after) if v])

    for p in phrases:
        seq = []
        for c in p["clips"]:
            uid = at.get((c.get("sheet"), c.get("row"))) if c["kind"] == 'piece' else None
            if c["kind"] == 'var':
                seq.append({"var": c["name"]})
            elif uid is None:
                seq.append({"text": c["text"]})
                miss.append({"text": c["text"], "lang": p["lang"], "cell": p["cell"], "sheet": p["sheet"]})
            elif not (seq and seq[-1].get("unit") == uid):
                seq.append({"unit": uid, **({"sim": c["sim"]} if c.get("sim", 1) < 1 else {})})
        add(seq, p["lang"], p["sheet"], p["cell"])

    # Та же фраза с переменной записана в ТТС ещё раз под другими названиями: строки подряд с теми же текстами.
    norm = [vp_norm(u["text"]) for u in units]
    first_of = {}
    for ch in list(chains):
        if any("text" in x for x in ch["seq"]):
            continue
        want = [norm[i] for i in ch["parts"]]
        first_of.setdefault((ch["lang"], want[0]), []).append((want, ch))
    i = 0
    while i < len(units):
        step = 1
        for want, ch in first_of.get((units[i]["lang"], norm[i]), []):
            n = len(want)
            if norm[i:i + n] == want and all(units[j]["kind"] == 'phrase' and units[j]["lang"] == ch["lang"] for j in range(i, min(len(units), i + n))) \
                    and (n > 1 or not _END.search(units[i]["text"])):          # одна строка с точкой на конце — цельная фраза
                ids = iter(range(i, i + n))
                add([{"unit": next(ids)} if "unit" in x else dict(x) for x in ch["seq"]], ch["lang"], ch["sheet"], ch["cell"])
                step = n
                break
        i += step
    # Кусочек, записанный отдельно ещё раз («в пункте» под другим названием), — тоже кусочек: та же фраза с ним внутри.
    where = {}
    for ch in chains:
        for k, x in enumerate(ch["seq"]):
            if "unit" in x:
                where.setdefault((ch["lang"], norm[x["unit"]]), (ch, k))
    for u in units:
        hit = where.get((u["lang"], norm[u["id"]])) if u["kind"] == 'phrase' and not _END.search(u["text"]) else None
        if hit:
            ch, k = hit
            add([{"unit": u["id"]} if j == k else dict(x) for j, x in enumerate(ch["seq"])], ch["lang"], ch["sheet"], ch["cell"], own=u["id"])

    pieces = sum(u["kind"] == 'piece' for u in units)
    if no_name:
        warn.append(f"Без названия, не в счёт: {len(no_name)} ({'; '.join(no_name[:3])}{'…' if len(no_name) > 3 else ''}).")
    whole_var = [(s["sheet"], row, name) for s in book["tts"] for row, text, name in s["rows"] if name and _VAR.search(text)]
    if whole_var:                                                  # в ТТС фразу с переменной не разделили на начало и конец
        warn.append(f"В ТТС не разделено по переменной: {'; '.join(f'{sh}, строка {r} ({n})' for sh, r, n in whole_var[:4])}{'…' if len(whole_var) > 4 else ''}.")
    if same:
        warn.append(f"Одинаковые строки (тот же текст и название) посчитаны один раз: {same}.")
    if twice:
        warn.append(f"Одно название у разных фраз: {', '.join(sorted(twice)[:5])}{'…' if len(twice) > 5 else ''} — файлы перезапишут друг друга.")
    langs = {lg: {"whole": sum(u["kind"] == 'phrase' and u["lang"] == lg for u in units),
                  "pieces": sum(u["kind"] == 'piece' and u["lang"] == lg for u in units),
                  "chains": sum(c["lang"] == lg and not c.get("extra") for c in chains)} for lg in ('ru', 'kz') if any(u["lang"] == lg for u in units)}
    return {"title": SCRIPT_SHEET, "lang": units[0]["lang"], "units": units, "chains": chains, "lines": [], "var_keys": [], "mark_cols": {},
            "head_row": 1, "script": {"ver": SCRIPT_VER, "count": count, "whole": len(units) - pieces, "pieces": pieces, "chains": sum(not c.get("extra") for c in chains), "langs": langs, "warn": warn,
                                      "miss": miss, "skeletons": [s["sheet"] for s in book["skeletons"]], "tts": [s["sheet"] for s in book["tts"]]}}


class TtsScriptMixin:

    # ---------------- записи переменных: папка с подпапкой на класс («category_name», «quantity_otmena») ----------------
    def _scr_names(self):
        names = {}
        for ch in self._tts().get("chains") or []:
            for v in ch.get("vars") or []:
                names[v] = names.get(v, 0) + 1
        return names

    def _scr_dirs(self, root):
        if not root or not os.path.isdir(root):
            return {}
        return {d: os.path.join(root, d) for d in sorted(os.listdir(root))
                if not d.startswith(('_', '.')) and os.path.isdir(os.path.join(root, d)) and VarPhrasesMixin._vp_folder_files(os.path.join(root, d))}

    def _scr_match(self, force=False):
        """Переменной — подпапка с тем же названием; выбранное вручную не меняем (force — папку выбрали заново)."""
        st, plain = self._tts(), lambda s: re.sub(r'[\W_]+', '', s.lower())
        smp = st.setdefault("var_samples", {})
        dirs = {plain(d): p for d, p in self._scr_dirs(st.get("var_root")).items()}
        for name in self._scr_names():
            if str(smp.get(name) or '').startswith('tiers:'):
                continue                                           # «собирать из ярусов» — выбрано вручную
            if plain(name) in dirs and (force or smp.get(name) is None or smp[name] and not os.path.exists(smp[name])):
                smp[name] = dirs[plain(name)]

    def _scr_adopt(self):
        """Папку и примеры уже выбирали (в другом проекте) — берём их сразу."""
        st = self._tts()
        if not st.get("var_root") and not st.get("var_samples"):
            try:
                with open(VP_FILE, encoding='utf-8') as f:
                    old = json.load(f)
                if old.get("varroot") and os.path.isdir(old["varroot"]):
                    st["var_root"] = old["varroot"]
                names = self._scr_names()
                st["var_samples"] = {k: v for k, v in (old.get("vars") or {}).items() if k in names and (os.path.exists(v) or v.startswith('tiers:'))}
            except (OSError, ValueError, AttributeError):
                pass
        self._scr_match()

    def _scr_keep(self):
        """Выбор — в проект и в общую память: следующий проект возьмёт ту же папку."""
        st = self._tts()
        self._tts_save()
        try:
            try:
                with open(VP_FILE, encoding='utf-8') as f:
                    old = json.load(f)
            except (OSError, ValueError):
                old = {}
            old.update(varroot=st.get("var_root") or old.get("varroot"), vars={**(old.get("vars") or {}), **(st.get("var_samples") or {})})
            os.makedirs(os.path.dirname(VP_FILE), exist_ok=True)
            with open(VP_FILE + '.tmp', 'w', encoding='utf-8') as f:
                json.dump(old, f, ensure_ascii=False)
            os.replace(VP_FILE + '.tmp', VP_FILE)
        except OSError:
            pass

    def _scr_files(self, name, lang):
        """Записи значений переменной для языка фразы (папки ru / kz внутри — своя, без деления — все)."""
        path = (self._tts().get("var_samples") or {}).get(name)
        if path and os.path.isfile(path):
            return [path]
        if path and os.path.isdir(path):
            return [f for f in VarPhrasesMixin._vp_folder_files(path) if listen_lang_of(f, path) in (lang, None)]
        return []

    def tts_var_samples(self):
        """{root, dirs, vars: {название: {n — фраз, sample, values: {ru, kz}}}} — что звучит на месте переменных."""
        st, stem = self._tts(), lambda f: os.path.splitext(os.path.basename(f))[0]
        smp = st.get("var_samples") or {}
        return {"root": os.path.basename(os.path.normpath(st["var_root"])) if st.get("var_root") else '', "dirs": list(self._scr_dirs(st.get("var_root"))),
                "vars": {k: {"n": n, "sample": os.path.basename(os.path.normpath(smp[k])) if os.path.exists(smp.get(k) or '') else '',
                             "ready": bool(self._tts_sample_files(k)), "tiers": self._sum_public(k),
                             "values": {lg: [stem(f) for f in self._scr_files(k, lg)] for lg in ('ru', 'kz')}} for k, n in self._scr_names().items()}}

    def _scr_pick(self, *a, **k):
        got = webview.windows[0].create_file_dialog(*a, **k)
        return None if not got else got if isinstance(got, str) else got[0]

    def tts_var_root(self):
        """Общая папка переменных: внутри — папка на каждую."""
        path = self._scr_pick(webview.FileDialog.FOLDER)
        if not path:
            return {"error": "cancel"}
        if not self._scr_dirs(path):
            return {"error": "Внутри нет папок с записями. Выберите общую папку, в которой лежат папки переменных."}
        self._tts()["var_root"] = os.path.normpath(path)
        self._scr_match(force=True)
        self._scr_keep()
        return self.tts_var_samples()

    def tts_var_sample_set(self, name, what):
        """Что звучит на месте переменной: 'dir:<подпапка>' / 'folder' / 'file' / 'tiers' — собирать из ярусов / None — пауза."""
        smp = self._tts().setdefault("var_samples", {})
        if what is None:
            smp[name] = ''                                         # убрали сами — по названию больше не подставляем
        elif what == 'tiers':
            smp[name] = 'tiers:' + (tier_kind(name) or 'sum')
        elif str(what).startswith('dir:'):
            path = self._scr_dirs(self._tts().get("var_root")).get(what[4:])
            if not path:
                return {"error": "Этой папки больше нет."}
            smp[name] = path
        else:
            path = self._scr_pick(webview.FileDialog.FOLDER) if what == 'folder' else \
                self._scr_pick(webview.FileDialog.OPEN, file_types=('Аудио (*.wav;*.mp3;*.m4a;*.ogg;*.flac)', 'Все файлы (*.*)'))
            if not path:
                return {"error": "cancel"}
            if what == 'folder' and not VarPhrasesMixin._vp_folder_files(path):
                return {"error": "В этой папке нет аудиофайлов."}
            smp[name] = path
        self._scr_keep()
        return self.tts_var_samples()

    def _scr_sample(self, name, lang, n=0):
        """Звук значения: выбранная запись, иначе готовые значения листа переменных (сумма, дата). Громкость — как у фраз."""
        if self._sum_kind(name):
            s = self._sum_sound(name, lang, n)
            if s is not None:
                return s
            n = 0
        files = self._scr_files(name, lang)
        files = [files[int(n or 0) % len(files)]] if files else self._tts_sample_files(name)
        out = None
        for f in files:
            try:
                s = AudioSegment.from_file(f)
            except Exception:
                continue
            db = self._tts_speech_db(s)
            if db is not None:
                s = s.apply_gain(min(OUT_SPEECH_DB - db, -1.0 - s.max_dBFS))
            out = s if out is None else out + segment_to(s, out.frame_rate, out.channels)
        return out

    def tts_var_wave(self, name, lang, n=0):
        """Волна значения, которое звучит рядом с кусочком: {dur, peaks} по VP_BUCKET мс — рисуется вплотную к краю дубля."""
        s = self._scr_sample(name, lang, n)
        if s is None:
            return None
        import numpy as np
        x = np.abs(np.array(segment_to(s, 16000, 1).get_array_of_samples(), dtype=np.float64)) / 32768.0
        per = 16 * VP_BUCKET
        x = x[:len(x) // per * per].reshape(-1, per).max(axis=1) if len(x) >= per else x
        top = float(x.max()) if len(x) else 0
        return {"dur": len(s), "bucket": VP_BUCKET, "join": VP_JOIN_MS, "peaks": [round(float(v) * (0.9 / top if top > 1e-4 else 1), 3) for v in x]}

    # ---------------- прослушивание во всей фразе ----------------
    def _tts_saved_file(self, u):
        """Готовый файл фразы; кусочек, сохранённый раньше цельной фразой, лежит в «Проверенные». Нет — None."""
        paths = [self._tts_target(u)]
        if u["kind"] == 'piece' and not u.get("subdir"):
            paths.append(os.path.join(self._tts()["work_dir"], TTS_DONE_DIR, f"{u['name']}.wav"))
        return next((p for p in paths if os.path.exists(p)), None)

    def _scr_unit_sound(self, uid, i=None):
        """Звук кусочка: открытый дубль i (с правкой, громкостью и темпом), иначе сохранённый файл, иначе лучший дубль."""
        st = self._tts()
        take = st["takes"][i] if i is not None else None
        if take is None:
            path = self._tts_saved_file(st["units"][uid])
            if path:
                return AudioSegment.from_file(path)
            mine = [t for t in st["takes"] if t.get("unit") == uid and not t.get("rejected")
                    and os.path.exists(os.path.join(st["work_dir"], t["file"]))]
            take = max(mine, key=lambda t: t.get("score") or 0, default=None)
        if take is None:
            return None
        path = os.path.join(st["work_dir"], take["file"])
        return AudioSegment.from_file(self._tts_preview(path, *self._tts_sound(take))) if os.path.exists(path) else None

    def _scr_seq(self, ch):
        """Порядок фразы: кусочки и переменные. У таблицы с тегами — из отметок start / end и <sum_ru>."""
        if ch.get("seq") or ch.get("values"):
            return ch.get("seq")
        out = []
        for k, uid in enumerate(ch["parts"]):
            u = self._tts()["units"][uid]
            out += ([{"var": u["var_before"]}] if not k and u.get("var_before") else []) + [{"unit": uid}] + ([{"var": u["var_after"]}] if u.get("var_after") else [])
        return out

    def tts_phrase_play(self, chain, uid=None, i=None, vals=None, near=False):
        """Вся фраза с переменной подряд: кусочки и запись значения на месте переменной (нет её — пауза).
        uid / i — открытый кусочек и его дубль; near — только стык: он сам и соседние переменные.
        marks — [начало, длина] в мс по порядку `seq` цепочки (не звучит — длина 0)."""
        st = self._tts()
        ch = next((c for c in st.get("chains") or [] if c["id"] == chain), None)
        seq = self._scr_seq(ch) if ch else None
        if not seq or not st.get("work_dir"):
            return {"playing": False, "error": "Нет такой фразы."}
        self._tts_mark_listened()
        if i is not None and not (0 <= i < len(st["takes"]) and st["takes"][i].get("unit") == uid):
            i = None
        me = next((k for k, x in enumerate(seq) if x.get("unit") == uid), None) if uid is not None else None
        segs = []
        for k, x in enumerate(seq):
            if near and me is not None and not (k == me or abs(k - me) == 1 and "var" in x):
                segs.append(('skip', None))
            elif "var" in x:
                segs.append(('var', self._scr_sample(x["var"], ch.get("lang") or 'ru', (vals or {}).get(x["var"], 0))))
            else:
                segs.append(('piece', self._scr_unit_sound(x["unit"], i if k == me else None) if "unit" in x else None))
        if not any(kind == 'piece' and s is not None for kind, s in segs):
            return {"playing": False, "error": "Нечего играть — у этой фразы ещё нет записей."}
        rate = max(s.frame_rate for _k, s in segs if s is not None)
        out, marks = AudioSegment.empty().set_frame_rate(rate).set_channels(1).set_sample_width(2), []
        for kind, s in segs:
            if s is None:
                s = AudioSegment.silent(0 if kind == 'skip' else VP_PAUSE_MS, frame_rate=rate)
                real = 0
            else:
                s, real = segment_to(s, rate, 1), 1
            if len(s):
                if len(out):
                    out += AudioSegment.silent(VP_JOIN_MS, frame_rate=rate)
                marks.append([len(out), len(s) if real else 0])
                out += s
            else:
                marks.append([len(out), 0])
        return {**self._tts_play_temp(out), "marks": marks, "me": me}

    def _tts_play_temp(self, out):
        """Собранный звук — во временный файл и играть; у каждого запуска файл свой."""
        self._tts_phr_n = getattr(self, '_tts_phr_n', 0) + 1
        old, dst = getattr(self, '_tts_phr_file', None), os.path.join(tempfile.gettempdir(), f"gvox_phr_{os.getpid()}_{self._tts_phr_n}.wav")
        out.export(dst, format='wav')
        self.player.play(dst)
        self._tts_phr_file = dst
        if old:
            try:
                os.remove(old)
            except OSError:
                pass
        return {"playing": True, "duration": len(out) / 1000.0, "env": self._tts_level_env(out), "env_ms": self.LEVEL_FRAME_MS}
