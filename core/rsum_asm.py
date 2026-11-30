"""Срезка сумм по одной сборке («Разбор записи сумм» → «Срезка сумм»).

«В Audacity» кладёт на дорожку «Сборка» первую сборку: start, миллион, сотни, тысячи, сотни (дубль), тенге, end — пользователь срезает куски
вручную; «Экспортировать сборку» читает клипы дорожки по времени, сохраняет куски в папки классов (start, дубль и end пропускает) и кладёт
следующую сборку."""
import json
import os
import shutil

ASM_DIR = 'Сборки'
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
    """Срезка сумм по одной сборке."""

    def _asm_dir(self):
        st = self._rsum()
        if not st.get("out") or not os.path.isdir(st["out"]):
            return None
        d = os.path.join(st["out"], ASM_DIR)
        os.makedirs(d, exist_ok=True)
        return d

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
