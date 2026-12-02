"""Срезка сумм по одной сборке («Разбор записи сумм» → «В Audacity» / «Сохранить сборку»).

Проект Audacity — три дорожки: 1 «Сырая запись» (исходник), 2 «Сборка» (start и end — место, куда пользователь переносит куски и режет),
3 «Обмен» (программа кладёт сюда сборку строки таблицы и забирает её обратно). Порядок работы:
«В Audacity» → на «Обмене» первая сборка (миллион · сотни · тысячи · сотни (ДУБЛЬ — тот же кусок) · тенге, каждый кусок — свой клип) →
пользователь переносит куски на «Сборку», режет, спускает готовую сборку обратно на «Обмен» → «Сохранить сборку»: клипы «Обмена» по времени —
первый миллион, второй сотни и т.д. (start / дубль / end пропускаются) — куски сохраняются в «Финал/<класс>/<число>.wav» (сырые из разбора не трогаются) →
следующая сборка сама ложится на «Обмен» (и start / end — на «Сборку», если дорожка опустела)."""
import json
import os
import shutil
import tempfile
import time

import webview

ASM_DIR = 'Сборки'
ASM_ORDER = ('million', 'hundred_thousand', 'hundred', 'thousand', 'tenge')      # порядок кусков в сборке (логика 1: миллионы, сотни, тысячи, тенге)
CAT_MUL = {'million': 1_000_000, 'hundred_thousand': 1000, 'thousand': 1000, 'hundred': 1, 'tenge': 1}
TRACK_RAW, TRACK_DESK, TRACK_XCHG = 'Сырая запись', 'Сборка', 'Обмен'
LOOP_GAP = 0.5            # с, пауза между кусками на «Обмене» (чтобы каждый кусок был своим клипом)
DESK_GAP = 3.0            # с, место между start и end на «Сборке»
LOOP_FILE = 'цикл.json'


def asm_row_pieces(phrase, files):
    """Куски строки таблицы по порядку сборки: ([(класс, число, путь)], [чего нет])."""
    got, miss = [], []
    for c in phrase["cells"]:
        cat = c.get("cat")
        if not c.get("num", True) or not cat:
            continue
        cl, n = cat[0], int(cat[1])
        p = (files.get(cl) or {}).get(n)
        (got if p else miss).append((cl, n, p) if p else f'{cl} {n}')
    got.sort(key=lambda x: ASM_ORDER.index(x[0]) if x[0] in ASM_ORDER else 99)          # порядок сборки, а не порядок ячеек таблицы
    return got, miss


def asm_total(pieces):
    return sum(CAT_MUL.get(cl, 1) * n for cl, n, _p in pieces)


def loop_seq(pieces):
    """Порядок сборки на «Обмене»: млн, сотни, тысячи, сотни (ДУБЛЬ — тот же кусок, при сохранении пропускается), тенге.
    → [{"role": piece|dup, "cat", "n", "path"}]."""
    seq = []
    for cl, n, p in pieces:
        seq.append({"role": 'piece', "cat": cl, "n": n, "path": p})
        if cl == 'thousand':
            h = next(((c, k, q) for c, k, q in pieces if c == 'hundred'), None)
            if h:
                seq.append({"role": 'dup', "cat": h[0], "n": h[1], "path": h[2]})
    return seq


def loop_layouts(seq, has_start, has_end):
    """Как могут лежать клипы «Обмена» после работы пользователя: со start / end (спустил всю сборку) или без, с дублем сотен или без.
    → список раскладок (роли по порядку); подходит та, где число клипов совпало."""
    out = []
    for ws, we in ((True, True), (False, False), (True, False), (False, True)):
        if (ws and not has_start) or (we and not has_end):
            continue
        for base in (seq, [x for x in seq if x["role"] != 'dup']):
            out.append(([{"role": 'start'}] if ws else []) + list(base) + ([{"role": 'end'}] if we else []))
    return out


def _pcm(path):
    from pydub import AudioSegment
    return AudioSegment.from_file(path).set_sample_width(2)


def loop_names_nums(names):
    """Названия клипов «Обмена» → числа кусков: «10» → 10, «100.1» (Audacity добавляет .1 к повтору) → 100; start / end пропускаются.
    Хоть один клип без числа в названии — None (узнать сборку по названиям нельзя)."""
    import re
    out = []
    for nm in names or []:
        nm = str(nm or '').strip()
        if nm.lower().split('.')[0] in ('start', 'end'):
            continue
        m = re.fullmatch(r'(\d+)(?:\.\d+)?', nm)
        if not m:
            return None
        out.append(int(m.group(1)))
    return out or None


class RsumAsmMixin:
    """Срезка сумм по одной сборке: сборка на «Обмен» → правка в Audacity → сохранение → следующая."""

    def _asm_st(self):
        """Проект, с которым идёт работа в Audacity: запись, таблица, куски, start / end — как были выбраны при «В Audacity».
        Окно разбора можно переключить на другую запись (другой голос) — «Сохранить сборку» всё равно пишет в «Финал» ПРЕЖНЕГО проекта."""
        pin = getattr(self, '_asm_pin', None)
        return pin if pin else self._rsum()

    def _asm_pin_set(self):
        st = self._rsum()
        self._asm_pin = {k: st.get(k) for k in ("out", "tdata", "audio", "ctx_start", "ctx_end")}
        self._asm_pin["run"] = False

    def _asm_cat_files(self):
        from core.raw_sums import rs_find_sum_dirs, rs_sum_files
        out = self._asm_st().get("out")
        return rs_sum_files(rs_find_sum_dirs(out)) if out and os.path.isdir(out) else {}

    def _asm_files(self):
        """Куски для сборок: поправленный (из «Финала») — вместо сырого, остальные — сырые из разбора. {класс: {число: путь}}."""
        from core.raw_sums import RS_CAT_DIRS, rs_final_dir, rs_final_migrate, rs_sum_files
        files = {c: dict(d) for c, d in self._asm_cat_files().items()}
        out = self._asm_st().get("out")
        if out and os.path.isdir(out):
            rs_final_migrate(out)
            fin = rs_final_dir(out)
            for c, d in rs_sum_files({c: os.path.join(fin, sub) for c, sub in RS_CAT_DIRS.items()}).items():
                files.setdefault(c, {}).update(d)
        return files

    def _asm_items(self, seq):
        """Куски на «Обмен»: поправленные («Финал») — как есть; остальные — черновиком по «стилю правок» (если взят из проекта 1), иначе сырые.
        → [(роль, файл, метка)]; в seq пути остаются прежними (сохранение берёт класс и число, а не путь)."""
        from core.rsum_style import pair_pads, style_load, style_trim, trim_with
        from core.raw_sums import RS_CAT_DIRS, rs_final_dir
        st = self._asm_st()
        sty = style_load()
        fin = os.path.normpath(rs_final_dir(st["out"])) + os.sep if st.get("out") else None
        tmpd = tempfile.mkdtemp(prefix='gvox_rsum_draft_')
        refs = {}
        start_loud = None
        if st.get("ctx_start") and os.path.exists(st["ctx_start"]):
            try:
                from pydub import AudioSegment
                from core.tts_flow import TtsFlowMixin
                start_loud = TtsFlowMixin._loudness(AudioSegment.from_file(st["ctx_start"]))
            except Exception:
                start_loud = None
        items = []
        for k, x in enumerate(seq):
            src = x["path"]
            if not (fin and os.path.normpath(src).startswith(fin)):                 # уже поправленные («Финал») не трогаем
                try:
                    d = None
                    ref = self._asm_ref(x["cat"], x["n"])                            # правило десятков: 52…59 по 51, 62…69 по 61 …
                    target = None
                    if ref:
                        key = (x["cat"], ref[0])
                        if key not in refs:
                            pads = pair_pads(ref[1], ref[2])
                            loud = None
                            try:
                                from pydub import AudioSegment
                                from core.tts_flow import TtsFlowMixin
                                loud = TtsFlowMixin._loudness(AudioSegment.from_file(ref[2]))      # громкость поправленного образца
                            except Exception:
                                pass
                            refs[key] = (pads, loud)
                        pads, target = refs[key]
                        if pads:
                            d = trim_with(src, pads[0], pads[1], os.path.join(tmpd, f'{k}.wav'))
                    if not d and sty:                                                # нет образца — общий стиль (если взят из другого проекта)
                        d = style_trim(src, x["cat"], sty["profile"], os.path.join(tmpd, f'{k}.wav'))
                        target = start_loud
                    if d and target is not None:                                     # громкость — как у образца (или у start): куски сочетаются
                        from core.raw_sums import rs_normalize_file
                        rs_normalize_file(d, target)
                    src = d or src
                except Exception:
                    pass
            items.append((x["role"], src, str(x["n"])))
        return items

    def _asm_ref(self, cat, n):
        """Образец по правилу десятков: (число, сырой файл, файл в «Финале») или None — образца ещё нет (x1 не поправлен) или это x0 / x1."""
        from core.rsum_style import decade_ref
        from core.raw_sums import RS_CAT_DIRS, rs_final_dir
        ref = decade_ref(cat, n)
        out = self._asm_st().get("out")
        if not ref or not out:
            return None
        fin = os.path.join(rs_final_dir(out), RS_CAT_DIRS[cat], f'{ref}.wav')
        raw = os.path.join(out, RS_CAT_DIRS[cat], f'{ref}.wav')
        return (ref, raw, fin) if os.path.exists(fin) and os.path.exists(raw) else None

    def rsum_style_learn(self):
        """Взять стиль правок из проекта 1: выбрать его папку кусков («…_куски»), посчитать отступы от голоса по парам «сырой ↔ Финал»."""
        from core.rsum_style import style_learn, style_save
        picked = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
        if not picked:
            return {"error": "cancel"}
        out = picked if isinstance(picked, str) else picked[0]
        if not os.path.isdir(os.path.join(out, 'Финал')):
            return {"error": "В этой папке нет «Финал» — выберите папку кусков проекта 1 («<запись>_куски»), где вы уже сохраняли сборки."}
        prof = style_learn(out)
        if not prof.get("all") or prof["all"]["n"] < 5:
            return {"error": f"Пар «сырой ↔ Финал» нашлось мало ({prof.get('all', {}).get('n', 0)}). Нужно хотя бы 5 поправленных кусков."}
        style_save(prof, os.path.basename(out))
        return {"ok": True, "source": os.path.basename(out), "profile": prof}

    def rsum_style_toggle(self, on):
        from core.rsum_style import STYLE_FILE
        try:
            with open(STYLE_FILE, 'r', encoding='utf-8') as f:
                d = json.load(f)
            d["on"] = bool(on)
            with open(STYLE_FILE, 'w', encoding='utf-8') as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
        except (OSError, ValueError):
            return {"error": "Стиль ещё не взят."}
        return {"ok": True}

    def _asm_dir(self):
        st = self._asm_st()
        if not st.get("out") or not os.path.isdir(st["out"]):
            return None
        d = os.path.join(st["out"], ASM_DIR)
        os.makedirs(d, exist_ok=True)
        return d

    def _loop_path(self):
        d = self._asm_dir()
        return os.path.join(d, LOOP_FILE) if d else None

    def _loop_load(self):
        try:
            with open(self._loop_path(), 'r', encoding='utf-8') as f:
                return json.load(f)
        except (OSError, ValueError, TypeError):
            return {"done": []}

    def _loop_save(self, d):
        p = self._loop_path()
        if p:
            with open(p, 'w', encoding='utf-8') as f:
                json.dump(d, f, ensure_ascii=False, indent=1)

    def _loop_clips(self, name):
        """(индекс дорожки, клипы [(начало, конец)] по времени, конец дорожки) из открытого проекта Audacity; нет дорожки — (None, None, ошибка)."""
        info = self._aud_info('Tracks') or []
        nm = [str(x.get("name", '')) for x in info if isinstance(x, dict)]
        if name not in nm:
            return None, None, f"В открытом проекте Audacity нет дорожки «{name}». Нажмите «В Audacity»."
        ti = nm.index(name)
        waves = sum(1 for x in info[:ti] if isinstance(x, dict) and str(x.get("kind", 'wave')).lower() == 'wave')
        raw = self._aud_info('Clips') or []
        clips = []
        for want in (ti, waves):
            for c in raw:
                try:
                    if int(c.get("track", -1)) == want:
                        clips.append((float(c["start"]), float(c["end"]), str(c.get("name") or '')))
                except (TypeError, ValueError, KeyError, AttributeError):
                    continue
            if clips:
                break
        clips.sort()
        self._loop_clip_names = [c[2] for c in clips]                    # названия клипов («10», «100.1», «start») — чтобы узнать сборку
        return ti, [(c[0], c[1]) for c in clips], float((info[ti] or {}).get("end") or 0.0)

    def _loop_pick(self, done):
        """Следующая строка таблицы, у которой нарезаны все куски и сборка ещё не сделана: (номер, куски) или (None, сколько ждёт кусков)."""
        st = self._asm_st()
        files = self._asm_files()
        tbl = st.get("tdata")
        waiting = 0
        for r, ph in enumerate(tbl["phrases"] if tbl else []):
            if r in done:
                continue
            pieces, miss = asm_row_pieces(ph, files)
            if pieces and not miss:
                return r, pieces
            waiting += 1
        return None, waiting

    def rsum_loop_state(self):
        """Для панели «Сборки»: сколько строк таблицы, сколько сохранено, сколько ещё можно собрать (куски готовы), что сейчас на «Обмене»
        и что будет следующим."""
        st = self._asm_st()
        tbl = st.get("tdata")
        rows = len(tbl["phrases"]) if tbl else 0
        state = self._loop_load() if self._asm_dir() else {"done": []}
        done = set(state.get("done", []))
        files = self._asm_files() if st.get("out") else {}
        from core.raw_sums import rs_final_dir, rs_saved_set
        saved = rs_saved_set(st["out"]) if st.get("out") else set()
        fin = os.path.normpath(rs_final_dir(st["out"])) if st.get("out") else None
        is_fin = lambda p_: bool(fin and p_ and os.path.normpath(p_).startswith(fin + os.sep))
        chips = lambda seq: [{"n": x["n"], "cat": x["cat"], "dup": x["role"] == 'dup', "saved": is_fin(x.get("path")),
                              "auto": not is_fin(x.get("path")) and bool(self._asm_ref(x["cat"], x["n"]))} for x in seq]
        ready, nxt, waiting = 0, None, []
        for r, ph in enumerate(tbl["phrases"] if tbl else []):
            if r in done:
                continue
            pieces, miss = asm_row_pieces(ph, files)
            if pieces and not miss:
                ready += 1
                if nxt is None and r != state.get("row"):
                    nxt = {"row": r, "total": asm_total(pieces), "chips": chips(loop_seq(pieces))}
            elif len(waiting) < 12:                                   # строки, которые программа пропускает: не хватает кусков
                waiting.append({"row": r, "missing": self._miss_names(miss)})
        cur = None
        if state.get("seq") and state.get("custom"):
            cur = {"row": None, "custom": True, "total": state.get("total"), "text": state.get("text"), "chips": chips(state["seq"])}
        elif state.get("seq") and state.get("row") is not None and state["row"] not in done:
            cur = {"row": state["row"], "total": state.get("total"), "text": state.get("text"), "chips": chips(state["seq"])}
        from core.rsum_style import style_load
        sty = style_load()
        return {"waiting": waiting, "style": {"source": sty["source"], "n": sty["profile"].get("all", {}).get("n", 0),
                          "left": sty["profile"].get("all", {}).get("left"), "right": sty["profile"].get("all", {}).get("right")} if sty else None,
                "project": os.path.basename(st["audio"]) if st.get("audio") else (os.path.basename(st["out"]) if st.get("out") else ''),
                "rows": rows, "done": len(done), "left": max(0, rows - len(done)), "ready": ready, "current": cur, "next": nxt, "saved_n": len(saved),
                "start": bool(st.get("ctx_start")), "end": bool(st.get("ctx_end")), "raw": bool(st.get("audio"))}

    def _loop_lay(self, items, ti, name, gap):
        """Куски — на дорожку: каждый — своим файлом «<метка>.wav» (так клип в Audacity называется по числу: «1», «100», «start»),
        по порядку, через gap секунд. ti — дорожка, на которую кладём; None — первый кусок сам становится дорожкой name.
        items: [(роль, исходный файл, метка)] → (индекс дорожки, [(роль, начало, конец)])."""
        a = self.audacity
        root = tempfile.mkdtemp(prefix='gvox_rsum_loop_')
        t, spots = 0.0, []
        for k, (role, src, label) in enumerate(items):
            seg = _pcm(src)
            d = os.path.join(root, str(k))
            os.makedirs(d)
            f = os.path.join(d, f'{label}.wav')
            seg.export(f, format='wav')
            dur = len(seg) / 1000.0
            idx = self._aud_import(f)
            if ti is None:                                         # первый кусок — сама дорожка
                ti = idx
                a.send_command(f'SetTrack: Track={ti} Name="{name}"')
            else:                                                  # остальные: вырезать с временной дорожки и вставить на свою в нужное время
                a.send_command(f'SelectTracks: Track={idx} Mode=Set')
                a.send_command(f'SelectTime: Start=0 End={dur + 1:.3f} RelativeTo=ProjectStart')
                a.send_command('Cut:')
                a.send_command(f'SelectTracks: Track={idx} Mode=Set')
                a.send_command('RemoveTracks:')
                a.send_command(f'SelectTracks: Track={ti} Mode=Set')
                a.send_command(f'SelectTime: Start={t:.3f} End={t:.3f} RelativeTo=ProjectStart')
                a.send_command('Paste:')
            spots.append((role, t, t + dur))
            t += dur + gap
        a.send_command('SelectNone:')
        return ti, spots

    def _loop_empty(self, name):
        """Дорожка есть и на ней ничего нет: (индекс, True); нет дорожки — (None, False); есть клипы — (индекс, False)."""
        ti, clips, end_t = self._loop_clips(name)
        if ti is None:
            return None, False
        return ti, not clips and end_t < 0.01

    def _loop_desk(self, create=False):
        """start / end на «Сборку»: если дорожка пуста (начало проекта или пользователь спустил всё на «Обмен»); create — дорожки ещё нет, создать."""
        st = self._asm_st()
        items = [(r, st[k], r) for r, k in (('start', 'ctx_start'), ('end', 'ctx_end')) if st.get(k) and os.path.exists(st[k])]
        ti, empty = self._loop_empty(TRACK_DESK)
        if ti is None and not create:
            return False
        if ti is not None and not empty:
            return False
        if not items:
            if ti is None:                                          # start / end нет — пустая дорожка, чтобы «Обмен» остался третьей
                self.audacity.send_command('NewMonoTrack:')
                self.audacity.send_command(f'SetTrack: Track={self._aud_tracks_n() - 1} Name="{TRACK_DESK}"')
            return False
        self._loop_lay(items, ti, TRACK_DESK, DESK_GAP)
        return True

    def _miss_names(self, miss):
        """['million 85', 'thousand 35'] → ['85 млн', '35 тыс'] — чего не хватает у сборки."""
        lab = {'million': 'млн', 'hundred_thousand': 'сот. тыс', 'hundred': 'сотни', 'thousand': 'тыс', 'tenge': 'тенге'}
        out = []
        for m in miss:
            cl, _sp, n = str(m).partition(' ')
            out.append(f'{n} {lab.get(cl, cl)}')
        return out

    def rsum_loop_put(self, row):
        """Положить на «Обмен» сборку № row (с 0) — выбрать самому, если программа дала не ту / пропустила строку."""
        return self.rsum_loop_prepare(desk=True, row=int(row))

    def rsum_loop_prepare(self, create=False, desk=False, row=None):
        """Кладёт на «Обмен» следующую сборку (прежнее содержимое дорожки убирается). create — дорожки «Обмен» ещё нет (новый проект),
        desk — вернуть start / end на «Сборку», если она пуста (после сохранения сборки)."""
        st = self._asm_st()
        d = self._asm_dir()
        if not d or not st.get("tdata"):
            return {"error": "Нужны куски разбора и таблица."}
        state = self._loop_load()
        if row is not None:
            tbl = st["tdata"]
            if not (0 <= row < len(tbl["phrases"])):
                return {"error": f"В таблице нет сборки № {row + 1} (всего {len(tbl['phrases'])})."}
            pieces, miss = asm_row_pieces(tbl["phrases"][row], self._asm_files())
            if miss or not pieces:
                return {"error": f"У сборки № {row + 1} не хватает кусков: {', '.join(self._miss_names(miss)) or 'нет ни одного'}. "
                                 "Такой кусок не нарезан разбором — его придётся взять из исходной записи («Сырая запись») вручную."}
            r = row
        else:
            r, pieces = self._loop_pick(set(state.get("done", [])))
        if r is None:
            return {"finished": True, "done": len(state.get("done", [])), "waiting": pieces,
                    "message": "Все собранные суммы уже обработаны." + (f" Ждут кусков: {pieces}." if pieces else '')}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Откройте проект («В Audacity»)."}
        seq = loop_seq(pieces)
        ti, clips, end_t = self._loop_clips(TRACK_XCHG)
        if ti is None and not create:
            return {"error": end_t}
        a = self.audacity
        if ti is not None and (clips or end_t >= 0.01):                 # прежняя сборка — убрать целиком
            a.send_command(f'SelectTracks: Track={ti} Mode=Set')
            a.send_command(f'SelectTime: Start=0 End={max(end_t, max((c1 for _c0, c1 in clips), default=0)) + 1:.3f} RelativeTo=ProjectStart')
            a.send_command('Delete:')
        ti, _spots = self._loop_lay(self._asm_items(seq), ti, TRACK_XCHG, LOOP_GAP)
        if desk:
            self._loop_desk()
        total = asm_total(pieces)
        text = ' '.join(c["text"] for c in st["tdata"]["phrases"][r]["cells"] if c.get("num", True) and c.get("cat"))
        state.pop("custom", None)
        state.update({"row": r, "total": total, "text": text, "seq": seq})
        self._loop_save(state)
        got = self._loop_clips(TRACK_XCHG)[1]
        out = {"ok": True, "row": r, "total": total, "text": text, "pieces": len([x for x in seq if x["role"] == 'piece']),
               "order": [f'{x["n"]}' + (' (дубль)' if x["role"] == 'dup' else '') for x in seq]}
        if got is not None and got and len(got) != len(seq):              # клипы слились / лишние: Audacity сообщил не столько, сколько положили
            out["warn"] = f"На «Обмене» клипов {len(got)}, а положено {len(seq)}: возможно, часть клипов слилась."
        return out

    def _loop_row_seq(self, r):
        """Сборка строки r таблицы: (seq, сумма, текст) или None, если не все куски нарезаны."""
        st = self._asm_st()
        tbl = st.get("tdata")
        if not tbl or not (0 <= r < len(tbl["phrases"])):
            return None
        pieces, miss = asm_row_pieces(tbl["phrases"][r], self._asm_files())
        if not pieces or miss:
            return None
        text = ' '.join(c["text"] for c in tbl["phrases"][r]["cells"] if c.get("num", True) and c.get("cat"))
        return loop_seq(pieces), asm_total(pieces), text

    def _loop_find_rows(self, nums):
        """Строки таблицы, чья сборка совпадает с числами клипов (с дублем сотен или без); сначала не сделанные."""
        st = self._asm_st()
        tbl = st.get("tdata")
        done = set(self._loop_load().get("done", []))
        hits = []
        for r in range(len(tbl["phrases"]) if tbl else 0):
            got = self._loop_row_seq(r)
            if not got:
                continue
            full = [x["n"] for x in got[0]]
            bare = [x["n"] for x in got[0] if x["role"] != 'dup']
            if nums in (full, bare):
                hits.append(r)
        return sorted(hits, key=lambda r: (r in done, r))

    def rsum_loop_undo(self):
        """Отменить последнее «Сохранить сборку»: файлы кусков — как были до него, строка снова не сделана, защита снята с тех, кого она добавила."""
        st = self._asm_st()
        out = st.get("out")
        state = self._loop_load()
        u = state.get("undo")
        if not out or not u:
            return {"error": "Отменять нечего."}
        undo_dir = os.path.join(self._asm_dir(), 'отмена')
        restored = 0
        for f in u.get("files", []):
            dst = os.path.join(out, f["rel"])
            src = os.path.join(undo_dir, f["rel"])
            if f.get("had") and os.path.exists(src):
                shutil.copy2(src, dst + '.part')
                os.replace(dst + '.part', dst)
                restored += 1
            elif not f.get("had") and os.path.exists(dst):
                os.remove(dst)
        if u.get("row") is not None and u["row"] in state.get("done", []):
            state["done"].remove(u["row"])
        state.pop("undo", None)
        self._loop_save(state)
        out = {"ok": True, "restored": restored, "row": u.get("row")}
        if u.get("row") is not None:                                  # отменённая сборка снова на «Обмене» (иначе на дорожке оставалась следующая)
            try:
                r = self.rsum_loop_prepare(row=u["row"])
                out["relaid"] = bool(r.get("ok"))
                if r.get("error"):
                    out["warn"] = r["error"]
            except Exception as e:
                out["warn"] = str(e)
        return out

    def _loop_log(self, text):
        """Журнал «Сохранить сборку» (`<куски>/Сборки/журнал.txt`): что прочитано из Audacity и чем кончилось — для разбора, если «ничего не происходит»."""
        try:
            d = self._asm_dir()
            if d:
                with open(os.path.join(d, 'журнал.txt'), 'a', encoding='utf-8') as f:
                    f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + text + '\n')
        except OSError:
            pass

    def rsum_loop_export(self, row=None, confirm=False):
        """Обёртка: любая ошибка — понятным сообщением (а не молчанием), всё — в журнал."""
        import traceback
        try:
            r = self._rsum_loop_export(row, confirm)
        except Exception as e:
            self._loop_log('ОШИБКА ' + traceback.format_exc().replace('\n', ' | '))
            return {"error": f"Не получилось сохранить сборку: {e}. Подробности — в «Сборки/журнал.txt» в папке кусков."}
        names = getattr(self, '_loop_clip_names', None)
        self._loop_log(f"row={row} confirm={confirm} клипы={names} → " + json.dumps(
            {k: r.get(k) for k in ('ok', 'error', 'confirm', 'ask', 'row', 'saved') if k in r}, ensure_ascii=False, default=str))
        return r

    def _rsum_loop_export(self, row=None, confirm=False):
        """Читает «Обмен»: клипы по времени → куски (млн, сотни, тысячи, тенге) сохраняет в «Финал/<класс>/<число>.wav» (сырые не трогаются);
        start, дубль сотен и end пропускает; потом кладёт следующую сборку. КАКАЯ это сборка — по названиям клипов («10», «100», «1»…):
        пользователь мог собрать на «Обмене» не ту строку, что клала программа. Названий нет — спрашиваем (confirm / row — номер строки с 0)."""
        st = self._asm_st()
        state = self._loop_load()
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает."}
        ti, clips, _e = self._loop_clips(TRACK_XCHG)
        if ti is None:
            return {"error": _e}
        if not clips:
            return {"error": "На дорожке «Обмен» нет клипов — спустите туда готовую сборку."}
        custom = bool(state.get("custom")) and row is None
        nums = loop_names_nums(getattr(self, '_loop_clip_names', []))
        if row is not None:                                               # пользователь сам указал строку
            got = self._loop_row_seq(int(row))
            if not got:
                return {"error": f"У строки {int(row) + 1} таблицы ещё не все куски нарезаны."}
            state.update({"row": int(row), "seq": got[0], "total": got[1], "text": got[2]})
            state.pop("custom", None)
            custom = False
        elif custom:
            pass
        elif nums is not None:                                            # узнаём сборку по названиям клипов
            seq0 = state.get("seq") or []
            same = nums in ([x["n"] for x in seq0], [x["n"] for x in seq0 if x["role"] != 'dup']) and state.get("row") is not None
            if not same:
                rows = self._loop_find_rows(nums)
                if not rows:
                    return {"error": f"На «Обмене» клипы {' · '.join(map(str, nums))} — такой сборки нет среди строк таблицы с нарезанными кусками. "
                                     "Проверьте порядок клипов или названия.", "ask": True}
                got = self._loop_row_seq(rows[0])
                state.update({"row": rows[0], "seq": got[0], "total": got[1], "text": got[2]})
        else:                                                             # названий нет — подтверждение строки
            if state.get("row") is None or not state.get("seq"):
                return {"error": "Не знаю, какая сборка на «Обмене». Укажите номер строки.", "ask": True}
            if not confirm:
                return {"confirm": {"row": state["row"], "total": state.get("total"), "text": state.get("text"),
                                    "order": [f'{x["n"]}' + (' (дубль)' if x["role"] == 'dup' else '') for x in state["seq"]]}}
        seq = state.get("seq")
        if not seq:
            return {"error": "Сборка не подготовлена: нажмите «В Audacity» — первая сборка ляжет на дорожку «Обмен»."}
        has = lambda k: bool(st.get(k) and os.path.exists(st[k]))
        layout = next((lay for lay in loop_layouts(seq, has("ctx_start"), has("ctx_end")) if len(lay) == len(clips)), None)
        if layout is None:
            names = ', '.join(f'{x["cat"]} {x["n"]}' for x in seq if x["role"] == 'piece')
            return {"error": f"На дорожке «Обмен» клипов: {len(clips)}, а нужно {len([x for x in seq if x['role'] == 'piece'])}"
                             f"{' (+ дубль сотен)' if any(x['role'] == 'dup' for x in seq) else ''}: {names}. "
                             "Не склеивайте и не удаляйте клипы: порядок — по времени, сверху вниз по порядку сборки."}
        a = self.audacity
        tmpd = tempfile.mkdtemp(prefix='gvox_rsum_exp_')
        saved, out_dir = [], st.get("out")
        undo_dir = os.path.join(self._asm_dir(), 'отмена') if out_dir else None
        if undo_dir:                                                      # для «Отменить последнее сохранение»: прежние файлы этой сборки
            shutil.rmtree(undo_dir, ignore_errors=True)
            os.makedirs(undo_dir, exist_ok=True)
        from core.raw_sums import RS_CAT_DIRS, rs_final_dir
        undo = {"row": None if custom else state.get("row"), "files": []}
        for (c0, c1), it in zip(clips, layout):
            if it["role"] != 'piece':
                continue
            tmp = os.path.join(tmpd, f'{it["cat"]}_{it["n"]}.wav')
            a.send_command(f'SelectTracks: Track={ti} Mode=Set')
            a.send_command(f'SelectTime: Start={c0:.3f} End={c1:.3f} RelativeTo=ProjectStart')
            a.send_command(f'Export2: Filename="{tmp.replace(chr(92), "/")}" NumChannels=1')
            ready = False
            for _ in range(50):
                if os.path.exists(tmp) and os.path.getsize(tmp) > 44:
                    ready = True
                    break
                time.sleep(0.1)
            if not ready:
                return {"error": f"Audacity не сохранил клип «{it['cat']} {it['n']}» (команда Export2). Сохранено до этого места: {len(saved)}.",
                        "saved": saved}
            dst = os.path.join(rs_final_dir(out_dir), RS_CAT_DIRS[it["cat"]], f'{it["n"]}.wav') if out_dir else it["path"]   # в «Финал», сырой не трогаем
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if undo_dir:
                rel = os.path.relpath(dst, out_dir)
                had = os.path.exists(dst)
                if had:
                    os.makedirs(os.path.dirname(os.path.join(undo_dir, rel)), exist_ok=True)
                    shutil.copy2(dst, os.path.join(undo_dir, rel))
                undo["files"].append({"rel": rel, "had": had})
            shutil.copy2(tmp, dst + '.part')
            os.replace(dst + '.part', dst)
            saved.append({"cat": it["cat"], "n": it["n"]})
        a.send_command('SelectNone:')
        if custom:                                                       # сборка из конструктора: строки таблицы не отмечаются
            state.pop("custom", None)
            state["seq"] = None
        elif state["row"] not in state.setdefault("done", []):
            state["done"].append(state["row"])
        state["undo"] = undo
        self._loop_save(state)
        nxt = self.rsum_loop_prepare(desk=True)
        return {"ok": True, "saved": saved, "row": state.get("row"), "custom": custom, "total": state.get("total"), "text": state.get("text"), "next": nxt}


CTOR_SLOTS = (('million', 'млн'), ('hundred', 'сотни'), ('thousand', 'тыс'), ('hundred', 'сотни'), ('tenge', 'тенге'))   # порядок суммы: 1 млн · сто · одна тыс · сто · одна тенге


def ctor_total(parts):
    """Сумма конструктора: [(класс, число) | None] по слотам CTOR_SLOTS → число."""
    vals = [(p or (None, 0))[1] for p in parts] + [0] * 5
    m, h1, t, h2, tg = vals[:5]
    return m * 1_000_000 + (h1 + t) * 1000 + h2 + tg


class RsumCtorMixin:
    """Конструктор сумм в «Разборе записи сумм»: любая сумма из нарезанных кусков — послушать, кубик (случайная), на «Обмен» в Audacity
    и «Сохранить сборку» оттуда (как обычная сборка, только строка таблицы не отмечается)."""

    def _ctor_files(self):
        """Только поправленные куски — из «Финала» (то, что сохранено через «Сохранить сборку»): {класс: {число: путь}}."""
        from core.raw_sums import RS_CAT_DIRS, rs_final_dir, rs_final_migrate, rs_sum_files
        out = self._asm_st().get("out")
        if not out or not os.path.isdir(out):
            return {}
        rs_final_migrate(out)
        return rs_sum_files({c: os.path.join(rs_final_dir(out), sub) for c, sub in RS_CAT_DIRS.items()})

    def _ctor_parts(self, parts):
        files = self._ctor_files()
        out, miss = [], []
        for k, (cat, _lab) in enumerate(CTOR_SLOTS):
            v = (parts or [None] * 5)[k] if k < len(parts or []) else None
            if v in (None, '', '—'):
                out.append(None)
                continue
            n = int(v)
            p = (files.get(cat) or {}).get(n)
            if not p:
                miss.append(f'{n} ({_lab}) — ещё не поправлен')
            out.append((cat, n, p))
        return out, miss

    def rsum_ctor_options(self):
        files = self._ctor_files()
        return {"slots": [{"cat": c, "label": l, "nums": sorted(files.get(c) or {}, key=lambda n: (n == 0, n))} for c, l in CTOR_SLOTS]}

    def rsum_ctor_random(self):
        """Случайная сумма из того, что нарезано (у каждого слота — любое число своего класса)."""
        import random
        opts = self.rsum_ctor_options()["slots"]
        parts = [random.choice(o["nums"]) if o["nums"] else None for o in opts]
        if not any(p is not None for p in parts):
            return {"error": "Поправленных кусков ещё нет — конструктор работает с тем, что сохранено через «Сохранить сборку»."}
        return {"parts": parts, "total": ctor_total([(o["cat"], p) if p is not None else None for o, p in zip(opts, parts)])}

    def rsum_ctor_play(self, parts):
        """Послушать сумму: start · куски · end (короткие паузы), частота — как у первого куска."""
        from pydub import AudioSegment
        from utils.wav_io import segment_to
        got, miss = self._ctor_parts(parts)
        if miss:
            return {"error": "Нет кусков: " + ', '.join(miss)}
        st = self._asm_st()
        paths = [st.get("ctx_start")] + [x[2] for x in got if x] + [st.get("ctx_end")]
        paths = [p for p in paths if p and os.path.exists(p)]
        if not any(x for x in got):
            return {"error": "Выберите хотя бы одно число."}
        segs = [_pcm(p) for p in paths]
        rate = next(sg.frame_rate for p, sg in zip(paths, segs) if p in [x[2] for x in got if x])
        gap = AudioSegment.silent(60, frame_rate=rate)
        audio = AudioSegment.silent(0, frame_rate=rate)
        for k, sg in enumerate(segs):
            audio += (gap if k else AudioSegment.empty()) + segment_to(sg, rate, 1)
        tmp = os.path.join(tempfile.gettempdir(), f'gvox_rsum_ctor_{os.getpid()}.wav')
        audio.export(tmp, format='wav')
        self.player.stop()
        self.player.play(tmp)
        return {"ok": True, "total": ctor_total([(x[0], x[1]) if x else None for x in got]), "dur": len(audio) / 1000.0}

    def rsum_ctor_to_audacity(self, parts):
        """Сумму конструктора — на «Обмен» (прежнее содержимое уберётся); дальше — правка и «Сохранить сборку»."""
        full, miss = self._ctor_parts(parts)
        if miss:
            return {"error": "Нет кусков: " + ', '.join(miss)}
        got = [x for x in full if x]
        if not got:
            return {"error": "Выберите хотя бы одно число."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Сначала «В Audacity» — откроется проект с дорожкой «Обмен»."}
        ti, clips, end_t = self._loop_clips(TRACK_XCHG)
        if ti is None:
            return {"error": "В открытом проекте нет дорожки «Обмен» — сначала нажмите «В Audacity»."}
        seen, seq = set(), []
        for cl, n, p in got:
            seq.append({"role": 'dup' if (cl, n) in seen else 'piece', "cat": cl, "n": n, "path": p})
            seen.add((cl, n))
        a = self.audacity
        if clips or end_t >= 0.01:
            a.send_command(f'SelectTracks: Track={ti} Mode=Set')
            a.send_command(f'SelectTime: Start=0 End={max(end_t, max((c1 for _c0, c1 in clips), default=0)) + 1:.3f} RelativeTo=ProjectStart')
            a.send_command('Delete:')
        self._loop_lay(self._asm_items(seq), ti, TRACK_XCHG, LOOP_GAP)
        self._loop_desk()
        state = self._loop_load()
        total = ctor_total([(x[0], x[1]) if x else None for x in full])
        state.update({"custom": True, "seq": seq, "total": total, "text": 'конструктор'})
        self._loop_save(state)
        return {"ok": True, "total": total, "order": [f'{x["n"]}' + (' (дубль)' if x["role"] == 'dup' else '') for x in seq]}
