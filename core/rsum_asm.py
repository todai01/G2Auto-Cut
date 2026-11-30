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
    Первая сборка — это клипы между клипом start и клипом end (длины как у файлов start / end; не выбраны — первый и последний клип
    дорожки): их ровно столько, сколько кусков в строке. Куски по длине не сверяем — их могли подрезать при сборке.
    Нет start / end (дорожка без них) — запасной путь: подряд идущие клипы с длинами кусков.
    → {"gaps": {(класс, класс): с}, "start": с | None, "end": с | None, "at": номер первого клипа куска} или None."""
    clips = sorted(clips)
    m = len(seq)
    if m == 0 or len(clips) < m:
        return None
    dur = lambda c: c[1] - c[0]
    ok = lambda c, d: d is not None and abs(dur(c) - d) <= tol
    n = len(clips)
    s = next((k for k in range(n) if ok(clips[k], start_dur)), None) if start_dur else None
    if s is None and n == m + 2 and not start_dur:
        s = 0
    if s is not None:
        e = next((k for k in range(s + 1 + m, n) if ok(clips[k], end_dur)), None) if end_dur else None
        if e is None and s + 1 + m < n and (not end_dur):
            e = s + 1 + m if (s + 1 + m == n - 1 or n == m + 2) else None
        if e is not None and e - s - 1 == m:
            run = clips[s + 1:e]
            return {"gaps": {(seq[k][0], seq[k + 1][0]): round(run[k + 1][0] - run[k][1], 3) for k in range(m - 1)},
                    "start": round(run[0][0] - clips[s][1], 3), "end": round(clips[e][0] - run[-1][1], 3), "at": s + 1,
                    "err": 0.0}
    best = None
    for i in range(n - m + 1):
        d = sum(abs(dur(c) - sd) for c, (_cl, sd) in zip(clips[i:i + m], seq)) / m
        if best is None or d < best[0] - 0.01:
            best = (d, i)
    if best is None or best[0] > tol:
        return None
    i = best[1]
    run = clips[i:i + m]
    out = {"gaps": {(seq[k][0], seq[k + 1][0]): round(run[k + 1][0] - run[k][1], 3) for k in range(m - 1)},
           "start": None, "end": None, "at": i, "err": round(best[0], 3)}
    if start_dur and i > 0 and ok(clips[i - 1], start_dur):
        out["start"] = round(run[0][0] - clips[i - 1][1], 3)
    if end_dur and i + m < n and ok(clips[i + m], end_dur):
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
        clips = []
        for c in raw:
            try:
                if int(c.get("track", -1)) == ti:
                    clips.append((float(c["start"]), float(c["end"])))
            except (TypeError, ValueError, KeyError, AttributeError):
                continue
        if not clips:
            return {"error": "На дорожке «Сборка» нет клипов (или эта версия Audacity не отдаёт список клипов)."}
        dur = lambda p: len(AudioSegment.from_file(p)) / 1000.0 if p and os.path.exists(p) else None
        tpl = asm_find_template(clips, seq, dur(st.get("ctx_start")), dur(st.get("ctx_end")))
        if not tpl:
            return {"error": "Первую сборку на дорожке «Сборка» не нашёл: куски должны идти подряд, как в строке таблицы (длины клипов — как у кусков)."}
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
