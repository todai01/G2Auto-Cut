"""Срезка сумм по одной сборке («Разбор записи сумм» → «В Audacity» / «Сохранить сборку»).

Проект Audacity — три дорожки: 1 «Сырая запись» (исходник), 2 «Сборка» (start и end — место, куда пользователь переносит куски и режет),
3 «Обмен» (программа кладёт сюда сборку строки таблицы и забирает её обратно). Порядок работы:
«В Audacity» → на «Обмене» первая сборка (миллион · сотни · тысячи · сотни (ДУБЛЬ — тот же кусок) · тенге, каждый кусок — свой клип) →
пользователь переносит куски на «Сборку», режет, спускает готовую сборку обратно на «Обмен» → «Сохранить сборку»: клипы «Обмена» по времени —
первый миллион, второй сотни и т.д. (start / дубль / end пропускаются) — куски сохраняются в папки классов (прежний — в «_до_правок») →
следующая сборка сама ложится на «Обмен» (и start / end — на «Сборку», если дорожка опустела)."""
import json
import os
import shutil
import tempfile
import time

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


class RsumAsmMixin:
    """Срезка сумм по одной сборке: сборка на «Обмен» → правка в Audacity → сохранение → следующая."""

    def _asm_dir(self):
        st = self._rsum()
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
                        clips.append((float(c["start"]), float(c["end"])))
                except (TypeError, ValueError, KeyError, AttributeError):
                    continue
            if clips:
                break
        return ti, sorted(clips), float((info[ti] or {}).get("end") or 0.0)

    def _loop_pick(self, done):
        """Следующая строка таблицы, у которой нарезаны все куски и сборка ещё не сделана: (номер, куски) или (None, сколько ждёт кусков)."""
        st = self._rsum()
        files = self._rsum_cat_files()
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
        st = self._rsum()
        tbl = st.get("tdata")
        rows = len(tbl["phrases"]) if tbl else 0
        state = self._loop_load() if self._asm_dir() else {"done": []}
        done = set(state.get("done", []))
        files = self._rsum_cat_files() if st.get("out") else {}
        chips = lambda seq: [{"n": x["n"], "cat": x["cat"], "dup": x["role"] == 'dup'} for x in seq]
        ready, nxt = 0, None
        for r, ph in enumerate(tbl["phrases"] if tbl else []):
            if r in done:
                continue
            pieces, miss = asm_row_pieces(ph, files)
            if pieces and not miss:
                ready += 1
                if nxt is None and r != state.get("row"):
                    nxt = {"row": r, "total": asm_total(pieces), "chips": chips(loop_seq(pieces))}
        cur = None
        if state.get("seq") and state.get("row") is not None and state["row"] not in done:
            cur = {"row": state["row"], "total": state.get("total"), "text": state.get("text"), "chips": chips(state["seq"])}
        return {"rows": rows, "done": len(done), "left": max(0, rows - len(done)), "ready": ready, "current": cur, "next": nxt,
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
        st = self._rsum()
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

    def rsum_loop_prepare(self, create=False, desk=False):
        """Кладёт на «Обмен» следующую сборку (прежнее содержимое дорожки убирается). create — дорожки «Обмен» ещё нет (новый проект),
        desk — вернуть start / end на «Сборку», если она пуста (после сохранения сборки)."""
        st = self._rsum()
        d = self._asm_dir()
        if not d or not st.get("tdata"):
            return {"error": "Нужны куски разбора и таблица."}
        state = self._loop_load()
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
        ti, _spots = self._loop_lay([(x["role"], x["path"], str(x["n"])) for x in seq], ti, TRACK_XCHG, LOOP_GAP)
        if desk:
            self._loop_desk()
        total = asm_total(pieces)
        text = ' '.join(c["text"] for c in st["tdata"]["phrases"][r]["cells"] if c.get("num", True) and c.get("cat"))
        state.update({"row": r, "total": total, "text": text, "seq": seq})
        self._loop_save(state)
        got = self._loop_clips(TRACK_XCHG)[1]
        out = {"ok": True, "row": r, "total": total, "text": text, "pieces": len([x for x in seq if x["role"] == 'piece']),
               "order": [f'{x["n"]}' + (' (дубль)' if x["role"] == 'dup' else '') for x in seq]}
        if got is not None and got and len(got) != len(seq):              # клипы слились / лишние: Audacity сообщил не столько, сколько положили
            out["warn"] = f"На «Обмене» клипов {len(got)}, а положено {len(seq)}: возможно, часть клипов слилась."
        return out

    def rsum_loop_export(self):
        """Читает «Обмен»: клипы по времени → куски (млн, сотни, тысячи, тенге) сохраняет в папки классов (прежний файл — в «_до_правок»);
        start, дубль сотен и end пропускает; потом кладёт следующую сборку."""
        st = self._rsum()
        state = self._loop_load()
        seq = state.get("seq")
        if not seq or state.get("row") is None or state["row"] in state.get("done", []):
            return {"error": "Сборка не подготовлена: нажмите «В Audacity» — первая сборка ляжет на дорожку «Обмен»."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает."}
        ti, clips, _e = self._loop_clips(TRACK_XCHG)
        if ti is None:
            return {"error": _e}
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
            dst = it["path"]
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if out_dir and os.path.exists(dst):
                bak = os.path.join(out_dir, '_до_правок', os.path.basename(os.path.dirname(dst)), os.path.basename(dst))
                if not os.path.exists(bak):
                    os.makedirs(os.path.dirname(bak), exist_ok=True)
                    shutil.copy2(dst, bak)
            shutil.copy2(tmp, dst + '.part')
            os.replace(dst + '.part', dst)
            saved.append({"cat": it["cat"], "n": it["n"]})
        a.send_command('SelectNone:')
        state.setdefault("done", []).append(state["row"])
        self._loop_save(state)
        nxt = self.rsum_loop_prepare(desk=True)
        return {"ok": True, "saved": saved, "row": state["row"], "total": state.get("total"), "text": state.get("text"), "next": nxt}
