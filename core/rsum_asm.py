"""Авто-сборка сумм по шаблону первой сборки («Разбор записи сумм» → «Собрать суммы»).

Шаблон — паузы между кусками в первой сборке, которую сделали руками на дорожке «Сборка» в Audacity (читаются клипы
дорожки: `GetInfo Clips`): между парой классов (миллионы → тысячи → сотни → тенге…), после начала и перед концом. Остальные строки
таблицы собираются из кусков (по порядку ячеек строки) с теми же паузами: `<куски>/Сборки/<сумма>.wav`; каждую можно прослушать,
принять или отправить в Audacity на правку. Уже собранные не пересобираются — новые строки добавляются по мере появления кусков."""
import json
import os
import shutil

ASM_DIR = 'Сборки'
ASM_GAP_DEFAULT = 0.15                  # с, если шаблон не прочитан
ASM_TOL = 0.15                          # допуск совпадения длины клипа с куском, с
ASM_ORDER = ('million', 'hundred_thousand', 'hundred', 'thousand', 'tenge')      # порядок кусков в сборке (логика 1: миллионы, сотни, тысячи, тенге)
CAT_MUL = {'million': 1_000_000, 'hundred_thousand': 1000, 'thousand': 1000, 'hundred': 1, 'tenge': 1}


def asm_row_pieces(phrase, files):
    """Куски строки таблицы по порядку ячеек: ([(класс, число, путь)], [чего нет])."""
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


def asm_find_template(clips, seq, start_dur=None, end_dur=None, tol=ASM_TOL):
    """clips — [(начало, конец)] клипов дорожки «Сборка»; seq — [(класс, длительность)] кусков первой строки В ПОРЯДКЕ СБОРКИ.
    Первая сборка — m подряд идущих клипов (по числу кусков в строке) между клипом start и клипом end. Где они: клипов ровно m + 2 —
    это start, куски, end; иначе — рядом с клипом, длина которого как у start (до) или end (после); клипов ровно m — только куски.
    Длины кусков не сверяем — их подрезают при сборке; последний путь — подряд идущие клипы с длинами кусков.
    → {"gaps": {(класс, класс): с}, "start": с | None, "end": с | None, "at": номер первого клипа куска} или None."""
    clips = sorted(clips)
    m = len(seq)
    n = len(clips)
    if m == 0 or n < m:
        return None
    dur = lambda c: c[1] - c[0]
    ok = lambda c, d: d is not None and abs(dur(c) - d) <= tol
    i = None
    if n == m + 2:
        i = 1
    elif start_dur and any(ok(clips[k], start_dur) for k in range(n - m)):
        i = next(k for k in range(n - m) if ok(clips[k], start_dur)) + 1
    elif end_dur and any(ok(clips[k], end_dur) for k in range(m, n)):
        i = next(k for k in range(m, n) if ok(clips[k], end_dur)) - m
    elif n == m:
        i = 0
    err = 0.0
    if i is None:
        best = None
        for k in range(n - m + 1):
            d = sum(abs(dur(c) - sd) for c, (_cl, sd) in zip(clips[k:k + m], seq)) / m
            if best is None or d < best[0] - 0.01:
                best = (d, k)
        if best is None or best[0] > tol:
            return None
        err, i = best
    run = clips[i:i + m]
    out = {"gaps": {(seq[k][0], seq[k + 1][0]): round(run[k + 1][0] - run[k][1], 3) for k in range(m - 1)},
           "start": None, "end": None, "at": i, "err": round(err, 3)}
    if i > 0:
        out["start"] = round(run[0][0] - clips[i - 1][1], 3)
    if i + m < n:
        out["end"] = round(clips[i + m][0] - run[-1][1], 3)
    return out


def asm_gap(tpl, a, b):
    g = (tpl or {}).get("gaps") or {}
    key = (a, b)
    if key in g:
        return g[key]
    vals = list(g.values())
    return sum(vals) / len(vals) if vals else (tpl or {}).get("default", ASM_GAP_DEFAULT)


def asm_render(pieces, tpl, start=None, end=None):
    """Куски + паузы шаблона (отрицательная — наложение) → AudioSegment (+ start / end, если есть)."""
    from pydub import AudioSegment
    from utils.wav_io import segment_to
    segs = []
    if start:
        segs.append(('start', AudioSegment.from_file(start)))
    for cl, _n, p in pieces:
        segs.append((cl, AudioSegment.from_file(p)))
    if end:
        segs.append(('end', AudioSegment.from_file(end)))
    rate = segs[0][1].frame_rate
    segs = [(k, segment_to(s.set_sample_width(2), rate, 1)) for k, s in segs]
    pos, t = [], 0.0
    for k, (cl, s) in enumerate(segs):
        if k:
            prev = segs[k - 1][0]
            if prev == 'start':
                g = (tpl or {}).get("start")
                g = (tpl or {}).get("default", ASM_GAP_DEFAULT) if g is None else g
            elif cl == 'end':
                g = (tpl or {}).get("end")
                g = (tpl or {}).get("default", ASM_GAP_DEFAULT) if g is None else g
            else:
                g = asm_gap(tpl, prev, cl)
            t += g
        t = max(0.0, t)
        pos.append(t)
        t += len(s) / 1000.0
    out = AudioSegment.silent(int(t * 1000) + 50, frame_rate=rate)
    for (cl, s), p in zip(segs, pos):
        out = out.overlay(s, position=int(p * 1000))
    return out


LOOP_GAP = 0.5            # с, пауза между кусками в сборке для ручной срезки (чтобы каждый кусок был своим клипом)
LOOP_EDGE = 0.25          # с, тишина в начале дорожки
LOOP_FILE = 'цикл.json'


def loop_seq(pieces, with_start, with_end):
    """Порядок сборки для ручной срезки: [start] млн, сотни, тысячи, сотни (ДУБЛЬ — тот же кусок, при экспорте пропускается), тенге [end].
    → [{"role": start|piece|dup|end, "cat", "n", "path"}]."""
    seq = [{"role": 'start'}] if with_start else []
    for cl, n, p in pieces:
        seq.append({"role": 'piece', "cat": cl, "n": n, "path": p})
        if cl == 'thousand':
            h = next(((c, k, q) for c, k, q in pieces if c == 'hundred'), None)
            if h:
                seq.append({"role": 'dup', "cat": h[0], "n": h[1], "path": h[2]})
    if with_end:
        seq.append({"role": 'end'})
    return seq


def loop_render(seq, start=None, end=None):
    """Сборка для Audacity одним звуком: куски через LOOP_GAP; → (AudioSegment, [(роль, начало, конец)] в секундах)."""
    from pydub import AudioSegment
    from utils.wav_io import segment_to
    parts = []
    for it in seq:
        p = start if it["role"] == 'start' else end if it["role"] == 'end' else it["path"]
        parts.append((it["role"], AudioSegment.from_file(p)))
    rate = parts[0][1].frame_rate
    audio = AudioSegment.silent(int(LOOP_EDGE * 1000), frame_rate=rate)
    gap = AudioSegment.silent(int(LOOP_GAP * 1000), frame_rate=rate)
    spots = []
    for k, (role, sg) in enumerate(parts):
        if k:
            audio += gap
        a = len(audio)
        audio += segment_to(sg.set_sample_width(2), rate, 1)
        spots.append((role, a / 1000.0, len(audio) / 1000.0))
    return audio, spots


class RsumAsmMixin:
    """Авто-сборка сумм по шаблону первой сборки."""

    def _asm_dir(self):
        st = self._rsum()
        if not st.get("out") or not os.path.isdir(st["out"]):
            return None
        d = os.path.join(st["out"], ASM_DIR)
        os.makedirs(d, exist_ok=True)
        return d

    def _asm_index(self):
        d = self._asm_dir()
        if not d:
            return []
        try:
            with open(os.path.join(d, 'сборки.json'), 'r', encoding='utf-8') as f:
                return json.load(f)
        except (OSError, ValueError):
            return []

    def _asm_save(self, items):
        d = self._asm_dir()
        if d:
            with open(os.path.join(d, 'сборки.json'), 'w', encoding='utf-8') as f:
                json.dump(items, f, ensure_ascii=False, indent=1)

    def _asm_tpl_load(self):
        d = self._asm_dir()
        if not d:
            return None
        try:
            with open(os.path.join(d, 'шаблон.json'), 'r', encoding='utf-8') as f:
                t = json.load(f)
            t["gaps"] = {tuple(k.split('|')): v for k, v in t.get("gaps", {}).items()}
            return t
        except (OSError, ValueError):
            return None

    def rsum_asm_template(self):
        """Читает паузы первой сборки с дорожки «Сборка» открытого проекта Audacity."""
        st = self._rsum()
        files = self._rsum_cat_files()
        tbl = st.get("tdata")
        if not files or not tbl:
            return {"error": "Нужны куски разбора и таблица."}
        first = next((p for p in tbl["phrases"] if asm_row_pieces(p, files)[0] and not asm_row_pieces(p, files)[1]), None)
        if not first:
            return {"error": "Нет ни одной строки таблицы, у которой нарезаны все куски."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Откройте проект с первой сборкой."}
        from pydub import AudioSegment
        pieces = asm_row_pieces(first, files)[0]
        seq = [(cl, len(AudioSegment.from_file(p)) / 1000.0) for cl, _n, p in pieces]
        info = self._aud_info('Tracks') or []
        nm = [str(x.get("name", '')) for x in info if isinstance(x, dict)]
        if 'Сборка' not in nm:
            return {"error": "В открытом проекте Audacity нет дорожки «Сборка»."}
        ti = nm.index('Сборка')
        raw = self._aud_info('Clips') or []
        waves = sum(1 for x in info[:ti] if isinstance(x, dict) and str(x.get("kind", 'wave')).lower() == 'wave')   # номер среди звуковых дорожек
        clips = []
        for want in (ti, waves):                                    # индекс дорожки в клипах — общий или только среди звуковых
            for c in raw:
                try:
                    if int(c.get("track", -1)) == want:
                        clips.append((float(c["start"]), float(c["end"])))
                except (TypeError, ValueError, KeyError, AttributeError):
                    continue
            if clips:
                break
        if not clips:
            return {"error": "На дорожке «Сборка» нет клипов (или эта версия Audacity не отдаёт список клипов)."}
        dur = lambda p: len(AudioSegment.from_file(p)) / 1000.0 if p and os.path.exists(p) else None
        tpl = asm_find_template(clips, seq, dur(st.get("ctx_start")), dur(st.get("ctx_end")))
        if not tpl:
            lens = ', '.join(f'{c[1] - c[0]:.2f}' for c in sorted(clips)[:12])
            return {"error": f"Первую сборку на дорожке «Сборка» не нашёл. В строке таблицы кусков: {len(seq)} "
                             f"({', '.join(cl for cl, _d in seq)}), а на дорожке клипов: {len(clips)} (длины, с: {lens}). "
                             "Нужно: клип start, затем подряд куски одной суммы, затем клип end — других клипов между ними быть не должно."}
        d = self._asm_dir()
        with open(os.path.join(d, 'шаблон.json'), 'w', encoding='utf-8') as f:
            json.dump({**tpl, "gaps": {'|'.join(k): v for k, v in tpl["gaps"].items()}}, f, ensure_ascii=False, indent=1)
        st["asm_tpl"] = tpl
        return {"ok": True, "gaps_ms": {' → '.join(k): round(v * 1000) for k, v in tpl["gaps"].items()},
                "start_ms": None if tpl["start"] is None else round(tpl["start"] * 1000),
                "end_ms": None if tpl["end"] is None else round(tpl["end"] * 1000)}

    def rsum_asm_build(self, gap_ms=None):
        """Собирает суммы по строкам таблицы из готовых кусков (уже собранные пропускает). Нет шаблона — одинаковая пауза gap_ms."""
        st = self._rsum()
        files = self._rsum_cat_files()
        tbl = st.get("tdata")
        d = self._asm_dir()
        if not d or not files or not tbl:
            return {"error": "Нужны куски разбора и таблица."}
        tpl = st.get("asm_tpl") or self._asm_tpl_load()
        if gap_ms is not None and not (tpl and tpl.get("gaps")):
            tpl = {"gaps": {}, "start": gap_ms / 1000.0, "end": gap_ms / 1000.0, "default": gap_ms / 1000.0}
        items = {it["row"]: it for it in self._asm_index()}
        start = st.get("ctx_start") if st.get("ctx_start") and os.path.exists(st["ctx_start"]) else None
        end = st.get("ctx_end") if st.get("ctx_end") and os.path.exists(st["ctx_end"]) else None
        made, waiting = 0, 0
        used_names = {os.path.splitext(it["file"])[0] for it in items.values()}
        for r, ph in enumerate(tbl["phrases"]):
            it = items.get(r)
            if it and os.path.exists(os.path.join(d, it["file"])):
                continue
            pieces, miss = asm_row_pieces(ph, files)
            if not pieces or miss:
                waiting += 1
                continue
            name = str(asm_total(pieces))
            nm, k = name, 2
            while nm in used_names:
                nm, k = f'{name}_{k}', k + 1
            used_names.add(nm)
            try:
                seg = asm_render(pieces, tpl, start, end)
                tmp = os.path.join(d, nm + '.part.wav')
                seg.export(tmp, format='wav')
                os.replace(tmp, os.path.join(d, nm + '.wav'))
            except Exception as e:
                waiting += 1
                continue
            items[r] = {"row": r, "block": ph.get("block", 0), "file": nm + '.wav', "total": asm_total(pieces),
                        "text": ' '.join(c["text"] for c in ph["cells"] if c.get("num", True) and c.get("cat")),
                        "status": 'new'}
            made += 1
        out = [items[k] for k in sorted(items)]
        self._asm_save(out)
        return {"ok": True, "made": made, "waiting": waiting, "items": out, "template": bool(tpl and tpl.get("gaps")), "dir": d}

    def rsum_asm_list(self):
        return {"items": self._asm_index(), "dir": self._asm_dir()}

    def rsum_asm_play(self, i):
        items = self._asm_index()
        d = self._asm_dir()
        if not d or not (0 <= int(i) < len(items)):
            return {"error": "Нет такой сборки."}
        p = os.path.join(d, items[int(i)]["file"])
        if not os.path.exists(p):
            return {"error": "Файл не найден."}
        self.player.stop()
        self.player.play(p)
        return {"playing": True}

    def rsum_asm_mark(self, i, status):
        """status: ok — принята (копия в «Сборки/Готовые»), new — вернуть."""
        items = self._asm_index()
        d = self._asm_dir()
        if not d or not (0 <= int(i) < len(items)):
            return {"error": "Нет такой сборки."}
        it = items[int(i)]
        gd = os.path.join(d, 'Готовые')
        if status == 'ok':
            os.makedirs(gd, exist_ok=True)
            shutil.copy2(os.path.join(d, it["file"]), os.path.join(gd, it["file"]))
        else:
            try:
                os.remove(os.path.join(gd, it["file"]))
            except OSError:
                pass
        it["status"] = 'ok' if status == 'ok' else 'new'
        self._asm_save(items)
        return {"ok": True, "items": items}

    def rsum_asm_fix(self, i):
        """На правку: сборка — новой дорожкой «Правка <сумма>» в открытом проекте Audacity (там же правите и сохраняете)."""
        items = self._asm_index()
        d = self._asm_dir()
        if not d or not (0 <= int(i) < len(items)):
            return {"error": "Нет такой сборки."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает."}
        it = items[int(i)]
        idx = self._aud_import(os.path.join(d, it["file"]))
        self.audacity.send_command(f'SetTrack: Track={idx} Name="Правка {it["total"]}"')
        return {"ok": True, "track": idx}

    # ---------------- ручная срезка по одной сборке: подготовить → срезать в Audacity → экспорт → следующая ----------------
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

    def _loop_clips(self):
        """(индекс дорожки «Сборка», клипы [(начало, конец)] по времени) из открытого проекта Audacity."""
        info = self._aud_info('Tracks') or []
        nm = [str(x.get("name", '')) for x in info if isinstance(x, dict)]
        if 'Сборка' not in nm:
            return None, None, "В открытом проекте Audacity нет дорожки «Сборка» (вторая дорожка проекта)."
        ti = nm.index('Сборка')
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
        st = self._asm_dir() and self._loop_load() or {"done": []}
        tbl = self._rsum().get("tdata")
        return {"row": st.get("row"), "total": st.get("total"), "text": st.get("text"), "pending": bool(st.get("seq")) and st.get("row") is not None
                and st.get("row") not in st.get("done", []), "done": len(st.get("done", [])), "rows": len(tbl["phrases"]) if tbl else 0}

    def rsum_loop_prepare(self):
        """Кладёт на дорожку «Сборка» следующую сборку: start, миллион, сотни, тысячи, сотни (дубль), тенге, end — с паузами, каждый кусок
        отдельным клипом; прежнее содержимое дорожки убирается."""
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
        start = st.get("ctx_start") if st.get("ctx_start") and os.path.exists(st["ctx_start"]) else None
        end = st.get("ctx_end") if st.get("ctx_end") and os.path.exists(st["ctx_end"]) else None
        seq = loop_seq(pieces, bool(start), bool(end))
        seg, spots = loop_render(seq, start, end)
        import tempfile
        tmp = os.path.join(tempfile.mkdtemp(prefix='gvox_rsum_loop_'), 'сборка.wav')
        seg.export(tmp, format='wav')
        a = self.audacity
        ti, clips, end_t = self._loop_clips()
        if ti is None:
            return {"error": end_t}
        if clips:                                                   # прежняя сборка — убрать
            a.send_command(f'SelectTracks: Track={ti} Mode=Set')
            a.send_command(f'SelectTime: Start=0 End={end_t + 1:.3f} RelativeTo=ProjectStart')
            a.send_command('Delete:')
        idx = self._aud_import(tmp)
        a.send_command(f'SetTrack: Track={idx} Name="tmp"')
        for (_r0, _s0, e0), (_r1, s1, _e1) in zip(spots, spots[1:]):
            a.send_command(f'SelectTracks: Track={idx} Mode=Set')
            a.send_command(f'SelectTime: Start={e0 + 0.001:.3f} End={s1 - 0.001:.3f} RelativeTo=ProjectStart')
            a.send_command('SplitDelete:')
        a.send_command(f'SelectTracks: Track={idx} Mode=Set')
        a.send_command(f'SelectTime: Start={spots[0][1]:.3f} End={spots[-1][2]:.3f} RelativeTo=ProjectStart')
        a.send_command('Cut:')
        a.send_command(f'SelectTracks: Track={idx} Mode=Set')
        a.send_command('RemoveTracks:')
        a.send_command(f'SelectTracks: Track={ti} Mode=Set')
        a.send_command(f'SelectTime: Start={spots[0][1]:.3f} End={spots[0][1]:.3f} RelativeTo=ProjectStart')
        a.send_command('Paste:')
        a.send_command('SelectNone:')
        total = asm_total(pieces)
        text = ' '.join(c["text"] for c in st["tdata"]["phrases"][r]["cells"] if c.get("num", True) and c.get("cat"))
        state.update({"row": r, "total": total, "text": text, "seq": seq, "start": bool(start), "end": bool(end)})
        self._loop_save(state)
        return {"ok": True, "row": r, "total": total, "text": text, "pieces": len([x for x in seq if x["role"] == 'piece']),
                "order": [x["role"] if x["role"] in ('start', 'end') else f'{x["cat"]} {x["n"]}' + (' (дубль)' if x["role"] == 'dup' else '') for x in seq]}

    def rsum_loop_export(self):
        """Читает дорожку «Сборка»: клипы по времени → start пропускает, куски (млн, сотни, тысячи, тенге) сохраняет в папки классов
        (прежний файл — в «_до_правок»), дубль сотен и end пропускает; потом готовит следующую сборку."""
        st = self._rsum()
        state = self._loop_load()
        seq = state.get("seq")
        if not seq or state.get("row") is None or state["row"] in state.get("done", []):
            return {"error": "Сначала подготовьте сборку («Собрать следующую сборку»)."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает."}
        ti, clips, _e = self._loop_clips()
        if ti is None:
            return {"error": _e}
        if len(clips) != len(seq):
            return {"error": f"На дорожке «Сборка» клипов: {len(clips)}, а в сборке их должно быть {len(seq)} "
                             f"({', '.join(x['role'] if x['role'] in ('start', 'end') else x['cat'] + (' (дубль)' if x['role'] == 'dup' else '') for x in seq)}). "
                             "Не удаляйте и не склеивайте клипы: лишнее подрежьте, порядок — по времени."}
        import tempfile
        a = self.audacity
        tmpd = tempfile.mkdtemp(prefix='gvox_rsum_exp_')
        saved, out_dir = [], st.get("out")
        for (c0, c1), it in zip(clips, seq):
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
            if out_dir:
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
        nxt = self.rsum_loop_prepare()
        return {"ok": True, "saved": saved, "row": state["row"], "total": state.get("total"), "next": nxt}
