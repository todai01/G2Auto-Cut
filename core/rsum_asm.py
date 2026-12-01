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
LOOP_EDGE = 0.25          # с, тишина в начале дорожки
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


def loop_render(seq):
    """Сборка для Audacity одним звуком: куски через LOOP_GAP; → (AudioSegment, [(роль, начало, конец)] в секундах)."""
    from utils.wav_io import segment_to
    from pydub import AudioSegment
    parts = [(it["role"], _pcm(it["path"])) for it in seq]
    rate = parts[0][1].frame_rate
    audio = AudioSegment.silent(int(LOOP_EDGE * 1000), frame_rate=rate)
    gap = AudioSegment.silent(int(LOOP_GAP * 1000), frame_rate=rate)
    spots = []
    for k, (role, sg) in enumerate(parts):
        if k:
            audio += gap
        a = len(audio)
        audio += segment_to(sg, rate, 1)
        spots.append((role, a / 1000.0, len(audio) / 1000.0))
    return audio, spots


def desk_render(start, end, rate=None):
    """«Сборка»: start, DESK_GAP тишины, end (что выбрано) → (AudioSegment, [(роль, начало, конец)]) или None."""
    from utils.wav_io import segment_to
    from pydub import AudioSegment
    parts = [(r, _pcm(p)) for r, p in (('start', start), ('end', end)) if p and os.path.exists(p)]
    if not parts:
        return None
    rate = rate or parts[0][1].frame_rate
    audio = AudioSegment.silent(int(LOOP_EDGE * 1000), frame_rate=rate)
    spots = []
    for k, (role, sg) in enumerate(parts):
        if k:
            audio += AudioSegment.silent(int(DESK_GAP * 1000), frame_rate=rate)
        a = len(audio)
        audio += segment_to(sg, rate, 1)
        spots.append((role, a / 1000.0, len(audio) / 1000.0))
    return audio, spots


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

    def _loop_lay(self, audio, spots, ti, name):
        """Звук одним файлом → на дорожку ti: импорт, паузы вырезаются с сохранением места (каждый кусок — свой клип), перенос на ti."""
        a = self.audacity
        tmp = os.path.join(tempfile.mkdtemp(prefix='gvox_rsum_loop_'), 'сборка.wav')
        audio.export(tmp, format='wav')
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
        return ti

    def _loop_desk(self):
        """start / end на «Сборку» — если дорожка пуста (в начале проекта или когда пользователь спустил всё на «Обмен»)."""
        st = self._rsum()
        start = st.get("ctx_start") if st.get("ctx_start") and os.path.exists(st["ctx_start"]) else None
        end = st.get("ctx_end") if st.get("ctx_end") and os.path.exists(st["ctx_end"]) else None
        if not (start or end):
            return False
        ti, clips, _e = self._loop_clips(TRACK_DESK)
        if ti is None or clips:
            return False
        r = desk_render(start, end)
        if r is None:
            return False
        self._loop_lay(r[0], r[1], ti, TRACK_DESK)
        return True

    def rsum_loop_prepare(self):
        """Кладёт на «Обмен» следующую сборку (прежнее содержимое дорожки убирается), на «Сборку» — start / end, если она пуста."""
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
        audio, spots = loop_render(seq)
        ti, clips, end_t = self._loop_clips(TRACK_XCHG)
        if ti is None:
            return {"error": end_t}
        if clips:                                                   # прежняя сборка — убрать
            a = self.audacity
            a.send_command(f'SelectTracks: Track={ti} Mode=Set')
            a.send_command(f'SelectTime: Start=0 End={end_t + 1:.3f} RelativeTo=ProjectStart')
            a.send_command('Delete:')
        self._loop_lay(audio, spots, ti, TRACK_XCHG)
        self._loop_desk()
        total = asm_total(pieces)
        text = ' '.join(c["text"] for c in st["tdata"]["phrases"][r]["cells"] if c.get("num", True) and c.get("cat"))
        state.update({"row": r, "total": total, "text": text, "seq": seq})
        self._loop_save(state)
        return {"ok": True, "row": r, "total": total, "text": text, "pieces": len([x for x in seq if x["role"] == 'piece']),
                "order": [f'{x["cat"]} {x["n"]}' + (' (дубль)' if x["role"] == 'dup' else '') for x in seq]}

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
        nxt = self.rsum_loop_prepare()
        return {"ok": True, "saved": saved, "row": state["row"], "total": state.get("total"), "text": state.get("text"), "next": nxt}
