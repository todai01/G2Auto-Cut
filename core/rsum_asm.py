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
L2_CAT = 'hundred_thousand'                       # логика 2: «сотни тысяч» — 100…900 тыс; слева и справа фиксированные «1 млн» и «1 тенге»
L2_NUMS = tuple(range(100, 1000, 100))
L2_LEFT, L2_RIGHT = ('million', 1), ('tenge', 1)


def asm_row_pieces(phrase, files):
    """Куски строки таблицы по порядку сборки: ([(класс, число, путь)], [чего нет])."""
    from core.raw_sums import RS_DATE_CATS, rs_date_key
    got, miss = [], []
    for c in phrase["cells"]:
        cat = c.get("cat")
        if not c.get("num", True) or not cat:
            continue
        cl, n = cat[0], int(cat[1])
        if cl in RS_DATE_CATS:                         # дата: класс с блоком таблицы — «DATE_FIRST|day»
            cl = rs_date_key(c.get("group"), cl)
        p = (files.get(cl) or {}).get(n)
        (got if p else miss).append((cl, n, p) if p else f'{cl} {n}')
    got.sort(key=lambda x: ASM_ORDER.index(x[0]) if x[0] in ASM_ORDER else 99)          # порядок сборки, а не порядок ячеек таблицы
    return got, miss


def l2_is_row(phrase):
    """Строка таблицы только про «сотни тысяч» (одно число 100…900 тыс, без млн / тысяч / тенге) — её ведёт логика 2, а не логика 1.
    Обычная строка, где «сто тысяч» — часть суммы (50 млн … сто тысяч …), остаётся в логике 1."""
    cats = [c.get("cat") for c in phrase.get("cells", []) if c.get("num", True) and c.get("cat")]
    return bool(cats) and all(c[0] == L2_CAT for c in cats)


def l2_total(n):
    return L2_LEFT[1] * 1_000_000 + n * 1000 + L2_RIGHT[1]


def l2_text(n):
    from core.num_words import ru_words
    return f'один миллион {ru_words(n)} тысяч одна тенге'


def l2_pieces(n, files):
    """Сборка логики 2: [(класс, число, путь)] — 1 млн · n тыс · 1 тенге — и чего нет."""
    got, miss = [], []
    for cl, k in (L2_LEFT, (L2_CAT, n), L2_RIGHT):
        p = (files.get(cl) or {}).get(k)
        (got if p else miss).append((cl, k, p) if p else f'{cl} {k}')
    return got, miss


def asm_total(pieces):
    """Сумма сборки как звучит: сотни читаются дважды, если есть тысячи («сто одна тысяча сто») — сотни тысяч и сотни."""
    cats = {cl for cl, _n, _p in pieces}
    if any('|' in cl for cl in cats):                  # дата — не сумма: показывается текстом строки
        return None
    total = sum(CAT_MUL.get(cl, 1) * n for cl, n, _p in pieces)
    if 'thousand' in cats and 'hundred' in cats:
        total += 1000 * next(n for cl, n, _p in pieces if cl == 'hundred')
    return total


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
        from core.raw_sums import rs_final_dirs, rs_final_migrate, rs_sum_files
        files = {c: dict(d) for c, d in self._asm_cat_files().items()}
        out = self._asm_st().get("out")
        if out and os.path.isdir(out):
            rs_final_migrate(out)
            for c, d in rs_sum_files(rs_final_dirs(out)).items():
                files.setdefault(c, {}).update(d)
        return files

    def _asm_items(self, seq):
        """Куски на «Обмен»: поправленные («Финал») — как есть; остальные — подрезаны и выровнены по громкости по ПРЕДЫДУЩЕМУ поправленному куску
        того же класса (`_asm_refs`: ближайший меньший номер, уже сохранённый в «Финале»; эталон меняется после каждого сохранения), нет пары —
        по общему «стилю правок» (если взят из проекта 1), иначе сырые. → [(роль, файл, метка)]; в seq пути остаются прежними."""
        from core.rsum_style import pair_pads, style_load, style_trim, trim_with
        from core.raw_sums import rs_final_dir, rs_normalize_file
        st = self._asm_st()
        sty = style_load()
        fin = os.path.normpath(rs_final_dir(st["out"])) + os.sep if st.get("out") else None
        tmpd = tempfile.mkdtemp(prefix='gvox_rsum_draft_')
        pairs = {}                                                              # (класс, номер образца) → (отступы, громкость образца)
        loud_of = {}

        def loud(path):
            if path not in loud_of:
                try:
                    from pydub import AudioSegment
                    from core.tts_flow import TtsFlowMixin
                    loud_of[path] = TtsFlowMixin._loudness(AudioSegment.from_file(path))
                except Exception:
                    loud_of[path] = None
            return loud_of[path]

        start_loud = loud(st["ctx_start"]) if st.get("ctx_start") and os.path.exists(st["ctx_start"]) else None
        items = []
        self._asm_ext_last = set()
        self._asm_trim_last = set()
        for k, x in enumerate(seq):
            src = x["path"]
            if not (fin and os.path.normpath(src).startswith(fin)):                 # уже поправленные («Финал») не трогаем
                try:
                    ext = self._asm_extend(x["cat"], x["n"], src, os.path.join(tmpd, f'{k}_ext.wav'))
                    if ext:                                                          # кусок обрезан разбором — из записи с запасом, без подрезки
                        prev = self._asm_prev_fin(x["cat"], x["n"])
                        if prev and loud(prev) is not None:
                            rs_normalize_file(ext, loud(prev))
                        self._asm_ext_last.add((x["cat"], x["n"]))
                        items.append((x["role"], ext, str(x["n"])))
                        continue
                except Exception:
                    pass
                try:
                    d = None
                    target = None
                    pads_ok = False
                    for rn, rraw, rfin in self._asm_refs(x["cat"], x["n"]):           # предыдущие поправленные того же класса: ближайший, у кого пара совпала
                        if (x["cat"], rn) not in pairs:
                            pairs[(x["cat"], rn)] = (pair_pads(rraw, rfin), loud(rfin))
                        pads, target = pairs[(x["cat"], rn)]
                        if pads:
                            d = trim_with(src, pads[0], pads[1], os.path.join(tmpd, f'{k}.wav'))
                            if not d:                                           # по образцу резать нечего — кусок как есть (копия: громкость правим в ней)
                                d = os.path.join(tmpd, f'{k}.wav')
                                shutil.copy2(src, d)
                            pads_ok = True
                            break
                        target = None
                    if not d and sty:                                                # нет пары — общий стиль (если взят из другого проекта)
                        d = style_trim(src, x["cat"], sty["profile"], os.path.join(tmpd, f'{k}.wav'))
                        target = start_loud
                    prev = self._asm_prev_fin(x["cat"], x["n"])                      # громкость — всё равно по предыдущему поправленному куску (пара не нужна)
                    if prev and loud(prev) is not None:
                        target = loud(prev)
                        if not d:                                                    # резать нечем — копия, чтобы поправить громкость, не трогая сырой
                            d = os.path.join(tmpd, f'{k}.wav')
                            shutil.copy2(src, d)
                    if d and target is not None:
                        rs_normalize_file(d, target)
                    if d and pads_ok:
                        self._asm_trim_last.add((x["cat"], x["n"]))
                    src = d or src
                except Exception:
                    pass
            items.append((x["role"], src, str(x["n"])))
        return items

    # ---- обрезанные разбором куски: «тысячи» / «тенге» на конце потерялись — взять из записи с запасом ----
    EXT_BEFORE, EXT_AFTER = 0.30, 0.90          # с: сколько записи прихватить вокруг границ разбора

    def _asm_spans(self):
        """{«1 - 99 тыс/52.wav»: (начало, конец) в записи} — из разбор.json папки кусков (основные куски)."""
        out = self._asm_st().get("out")
        p = os.path.join(out, 'разбор.json') if out else None
        if not p or not os.path.exists(p):
            return {}
        key = (p, os.path.getmtime(p))
        if getattr(self, '_asm_spans_c', (None,))[0] != key:
            spans, rows = {}, {}
            try:
                with open(p, 'r', encoding='utf-8') as f:
                    for pc in json.load(f).get("pieces", []):
                        if pc.get("role") != 'main' or pc.get("start") is None:
                            continue
                        if pc.get("file"):
                            spans[os.path.normpath(pc["file"]).replace('\\', '/').lower()] = (float(pc["start"]), float(pc["end"]))
                        if pc.get("num", True) and pc.get("cat"):             # строка таблицы: от первого числа до последнего
                            k = (int(pc["block"]), int(pc["row"]))
                            a0, b0 = rows.get(k, (float(pc["start"]), float(pc["end"])))
                            rows[k] = (min(a0, float(pc["start"])), max(b0, float(pc["end"])))
            except (OSError, ValueError, TypeError, KeyError):
                spans, rows = {}, {}
            self._asm_spans_c = (key, spans)
            self._asm_rows_c = rows
        return self._asm_spans_c[1]

    def _asm_row_spans(self):
        """{(блок, строка таблицы): (начало первого числа, конец последнего) в записи} — из разбор.json."""
        self._asm_spans()
        return getattr(self, '_asm_rows_c', {}) if getattr(self, '_asm_spans_c', (None,))[0] else {}

    def _raw_row_ok(self, row):
        """Кусок записи для сборки row вырезать можно: есть время строки в разбор.json и запись длиннее его начала."""
        st = self._asm_st()
        tbl = st.get("tdata")
        if not tbl or row is None or not (0 <= row < len(tbl["phrases"])):
            return False
        ph = tbl["phrases"][row]
        span = self._asm_row_spans().get((int(ph["block"]), int(ph["row"])))
        rec = self._asm_rec() if span else None
        return bool(span and rec is not None and span[0] * 1000 < len(rec) - 200)

    ROW_PAD = 1.0                               # с: запас записи до и после сборки на дорожке «Сырая запись»

    def _raw_put(self, row=None, n=None):
        """Дорожка 1 «Сырая запись» — только кусок записи текущей сборки: от первого числа до последнего с запасом ROW_PAD
        (клип «№17»). row — строка таблицы (логика 1), n — число сотен тысяч (логика 2). Нет времени / записи — дорожка не меняется. → bool."""
        st = self._asm_st()
        tbl = st.get("tdata")
        if not tbl:
            return False
        if row is None and n is not None:                                    # логика 2: строка таблицы «N тысяч»
            row = next((r for r, ph in enumerate(tbl["phrases"]) if l2_is_row(ph)
                        and any((c.get("cat") or [None, None])[1] == n for c in ph["cells"])), None)
        if row is None or not (0 <= row < len(tbl["phrases"])):
            return False
        ph = tbl["phrases"][row]
        span = self._asm_row_spans().get((int(ph["block"]), int(ph["row"])))
        rec = self._asm_rec() if span else None
        if not span or rec is None:
            return False
        a = max(0, int((span[0] - self.ROW_PAD) * 1000))
        b = min(len(rec), int((span[1] + self.ROW_PAD) * 1000))
        if b - a < 200:
            return False
        ti, clips, end_t = self._loop_clips(TRACK_RAW)
        if ti is None:
            return False
        d = tempfile.mkdtemp(prefix='gvox_rsum_raw_')
        f = os.path.join(d, f'№{row + 1}.wav')
        rec[a:b].export(f, format='wav')
        cut = self.audacity
        if clips or end_t >= 0.01:                                           # прежний кусок — убрать
            cut.send_command(f'SelectTracks: Track={ti} Mode=Set')
            cut.send_command(f'SelectTime: Start=0 End={max(end_t, max((c1 for _c0, c1 in clips), default=0)) + 1:.3f} RelativeTo=ProjectStart')
            cut.send_command('Delete:')
        self._loop_lay([('raw', f, f'№{row + 1}')], ti, TRACK_RAW, 0)
        return True

    def _asm_rec(self):
        """Исходная запись (pydub) — с кэшем: она длинная, грузим один раз."""
        a = self._asm_st().get("audio")
        if not a or not os.path.exists(a):
            return None
        key = (a, os.path.getmtime(a))
        if getattr(self, '_asm_rec_c', (None,))[0] != key:
            from pydub import AudioSegment
            self._asm_rec_c = (key, AudioSegment.from_file(a))
        return self._asm_rec_c[1]

    @staticmethod
    def _vowels(text):
        return max(1, sum(ch in 'аеёиоуыэюя' for ch in str(text).lower()))

    def _asm_suspect(self, cat, n, src):
        """Похоже, разбор обрезал кусок: голос упирается в начало / конец файла или голоса заметно меньше, чем нужно на эти слова
        (сравнение с предыдущим поправленным куском класса по числу гласных). → причина или None."""
        from core.rsum_style import _mono
        from core.voice_trim import voice_span
        from core.rsum_audit import aud_words
        rate = 8000
        x = _mono(src, rate)
        v0, v1, _i = voice_span(x, rate)
        if v1 - v0 < 80:
            return 'нет голоса'
        import numpy as np
        w = int(rate * 0.03)                                                 # громкость последних / первых 30 мс против голоса куска
        body = x[int(v0 * rate / 1000):int(v1 * rate / 1000)]
        ref = float(np.sqrt(np.mean(body ** 2))) if len(body) else 0.0
        rms = lambda seg: float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0
        if ref > 0 and len(x) > 3 * w:
            if rms(x[-w:]) > 0.3 * ref:
                return 'конец'
            if rms(x[:w]) > 0.3 * ref:
                return 'начало'
        for c, fp in self._asm_fin_nums(cat, n)[:1]:
            y = _mono(fp, rate)
            p0, p1, _j = voice_span(y, rate)
            want = (p1 - p0) * self._vowels(aud_words(cat, n)) / self._vowels(aud_words(cat, c))
            if want > 300 and (v1 - v0) < 0.72 * want:
                return 'коротко'
        return None

    def _asm_extend(self, cat, n, src, dst):
        """Обрезанный кусок → тот же кусок из исходной записи с запасом (EXT_BEFORE / EXT_AFTER), чтобы потерянное «тысячи» / «тенге» было на «Обмене»;
        лишнее подрезается в Audacity. Не обрезан / нет записи или времени — None."""
        from core.raw_sums import RS_CAT_DIRS, rs_cat_dir
        span = self._asm_spans().get(f'{rs_cat_dir(cat)}/{n}.wav'.replace('\\', '/').lower())
        if not span or not self._asm_suspect(cat, n, src):
            return None
        rec = self._asm_rec()
        if rec is None:
            return None
        a = max(0, int((span[0] - self.EXT_BEFORE) * 1000))
        b = min(len(rec), int((span[1] + self.EXT_AFTER) * 1000))
        if b - a < 200:
            return None
        rec[a:b].export(dst, format='wav')
        return dst

    def _asm_fin_nums(self, cat, n):
        """Номера поправленных кусков класса в «Финале» по близости к n: сначала ближайшие меньшие (прошлая сборка), потом большие. [(номер, путь)]."""
        from core.raw_sums import RS_CAT_DIRS, rs_cat_dir, rs_final_dir, rs_sum_files
        out = self._asm_st().get("out")
        if not out:
            return []
        got = rs_sum_files({cat: os.path.join(rs_final_dir(out), rs_cat_dir(cat))}).get(cat) or {}
        lower = sorted((c for c in got if c < n), reverse=True)
        higher = sorted(c for c in got if c > n)
        return [(c, got[c]) for c in lower + higher]

    def _asm_prev_fin(self, cat, n):
        """Предыдущий поправленный кусок класса (ближайший меньший, нет — ближайший больший) или None."""
        c = self._asm_fin_nums(cat, n)
        return c[0][1] if c else None

    def _asm_refs(self, cat, n, limit=4):
        """Образцы для куска (класс, n): [(число, сырой файл, поправленный файл)] — предыдущие поправленные в «Финале» (у кого есть и сырой),
        ближайший первым. Эталон всегда прошлый: после сохранения 11 образец для 12 — 11, пропустили 11 — берётся 10."""
        from core.raw_sums import RS_CAT_DIRS, rs_cat_dir
        out = self._asm_st().get("out")
        res = []
        for c, fp in self._asm_fin_nums(cat, n):
            raw = os.path.join(out, rs_cat_dir(cat), f'{c}.wav')
            if os.path.exists(raw):
                res.append((c, raw, fp))
                if len(res) >= limit:
                    break
        return res

    def _asm_ref(self, cat, n):
        """Первый образец (число, сырой, Финал) или None — прежнего поправленного куска этого класса ещё нет."""
        r = self._asm_refs(cat, n, 1)
        return r[0] if r else None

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
        skipped = set(self._loop_load().get("skipped", []))             # пропущенные вручную («Пропустить») не предлагаются
        waiting = 0
        for r, ph in enumerate(tbl["phrases"] if tbl else []):
            if r in done or r in skipped or l2_is_row(ph):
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
        state = self._loop_load() if self._asm_dir() else {"done": []}
        if state.get("logic") == 2:
            return self._l2_state(state)
        l1 = [r for r, ph in enumerate(tbl["phrases"]) if not l2_is_row(ph)] if tbl else []        # строки «сотни тысяч» ведёт логика 2
        rows = len(l1)
        done = set(state.get("done", []))
        skipped = set(state.get("skipped", [])) - done                  # пропущены вручную (нет сборки в записи и т. п.)
        files = self._asm_files() if st.get("out") else {}
        from core.raw_sums import rs_saved_set
        saved = rs_saved_set(st["out"]) if st.get("out") else set()
        chips = self._asm_chips
        ready, nxt, waiting = 0, None, []
        for r, ph in enumerate(tbl["phrases"] if tbl else []):
            if r in done or r in skipped or l2_is_row(ph):
                continue
            pieces, miss = asm_row_pieces(ph, files)
            if pieces and not miss:
                ready += 1
                if nxt is None and r != state.get("row"):
                    nxt = {"row": r, "total": asm_total(pieces), "chips": chips(loop_seq(pieces)),
                           "text": ' '.join(c["text"] for c in ph["cells"] if c.get("num", True) and c.get("cat"))}
            elif len(waiting) < 12:                                   # строки, которые программа пропускает: не хватает кусков
                waiting.append({"row": r, "missing": self._miss_names(miss)})
        cur = None
        if state.get("seq") and state.get("custom"):
            cur = {"row": None, "custom": True, "total": state.get("total"), "text": state.get("text"), "chips": chips(state["seq"])}
        elif state.get("seq") and state.get("row") is not None and state["row"] not in done and state["row"] not in skipped:
            cur = {"row": state["row"], "total": state.get("total"), "text": state.get("text"), "chips": chips(state["seq"])}
        from core.rsum_style import style_load
        sty = style_load()
        return {"logic": 1, "waiting": waiting, "style": {"source": sty["source"], "n": sty["profile"].get("all", {}).get("n", 0),
                          "left": sty["profile"].get("all", {}).get("left"), "right": sty["profile"].get("all", {}).get("right")} if sty else None,
                "project": os.path.basename(st["audio"]) if st.get("audio") else (os.path.basename(st["out"]) if st.get("out") else ''),
                "rows": rows, "done": len(done & set(l1)), "left": max(0, rows - len(done & set(l1)) - len(skipped & set(l1))), "ready": ready, "current": cur, "next": nxt, "saved_n": len(saved),
                "skipped": sorted(skipped & set(l1)),
                "start": bool(st.get("ctx_start")), "end": bool(st.get("ctx_end")), "raw": bool(st.get("audio"))}

    def _asm_chips(self, seq):
        """Куски сборки для панели: число, класс, дубль, «поправлен» (лежит в «Финале»), «подрезан автоматически» (есть образец)."""
        from core.raw_sums import rs_final_dir
        out = self._asm_st().get("out")
        fin = os.path.normpath(rs_final_dir(out)) if out else None
        is_fin = lambda p_: bool(fin and p_ and os.path.normpath(p_).startswith(fin + os.sep))
        ext = getattr(self, '_asm_ext_last', set())
        return [{"n": x["n"], "cat": x["cat"], "dup": x["role"] == 'dup', "saved": is_fin(x.get("path")),
                 "ext": (x["cat"], x["n"]) in ext and not is_fin(x.get("path")),
                 "auto": not is_fin(x.get("path")) and bool(self._asm_ref(x["cat"], x["n"]))} for x in seq]

    # ---------------------------------------------------------------- логика 2: сотни тысяч (1 млн · N тыс · 1 тенге)
    def _loop_logic(self):
        return 2 if (self._loop_load().get("logic") == 2 if self._asm_dir() else False) else 1

    def rsum_loop_logic(self, logic):
        """Переключатель логик: 1 — обычные сборки по таблице; 2 — «сотни тысяч»: на «Обмене» 1 млн · N тыс · 1 тенге, меняется только средний клип (N = 100…900)."""
        if not self._asm_dir():
            return {"error": "Нужны куски разбора."}
        state = self._loop_load()
        state["logic"] = 2 if int(logic) == 2 else 1
        self._loop_save(state)
        return {"ok": True, "logic": state["logic"]}

    def _l2_saved(self):
        """Какие из 100…900 тыс уже поправлены и лежат в «Финале»."""
        from core.raw_sums import RS_CAT_DIRS, rs_cat_dir, rs_final_dir, rs_sum_files
        out = self._asm_st().get("out")
        if not out:
            return set()
        got = rs_sum_files({L2_CAT: os.path.join(rs_final_dir(out), rs_cat_dir(L2_CAT))}).get(L2_CAT) or {}
        return {n for n in got if n in L2_NUMS}

    def _l2_pick(self, skip=()):
        """Следующее число из 100…900 тыс, которое ещё не поправлено и у которого есть все куски: (n, куски) или (None, сколько ждёт кусков)."""
        saved, files, waiting = self._l2_saved(), self._asm_files(), 0
        skip = set(skip) | set(self._loop_load().get("skipped2", []))
        for n in L2_NUMS:
            if n in saved or n in skip:
                continue
            pieces, miss = l2_pieces(n, files)
            if not miss:
                return n, pieces
            waiting += 1
        return None, waiting

    def _l2_state(self, state):
        st = self._asm_st()
        saved, files = self._l2_saved(), (self._asm_files() if st.get("out") else {})
        skipped = set(state.get("skipped2", [])) - saved
        cur_l2 = state.get("l2") or {}
        cur_n = cur_l2.get("n") if cur_l2.get("seq") and cur_l2.get("n") not in saved and cur_l2.get("n") not in skipped else None
        ready, nxt, waiting = 0, None, []
        for n in L2_NUMS:
            if n in saved or n in skipped:
                continue
            pieces, miss = l2_pieces(n, files)
            if not miss:
                ready += 1
                if nxt is None and n != cur_n:
                    nxt = {"row": None, "n": n, "total": l2_total(n), "chips": self._asm_chips(loop_seq(pieces))}
            else:
                waiting.append({"row": None, "n": n, "missing": self._miss_names(miss)})
        cur = {"row": None, "n": cur_n, "total": cur_l2.get("total"), "text": cur_l2.get("text"), "chips": self._asm_chips(cur_l2["seq"])} if cur_n else None
        if state.get("seq") and state.get("custom"):
            cur = {"row": None, "custom": True, "total": state.get("total"), "text": state.get("text"), "chips": self._asm_chips(state["seq"])}
        from core.rsum_style import style_load
        sty = style_load()
        return {"logic": 2, "waiting": waiting, "style": {"source": sty["source"], "n": sty["profile"].get("all", {}).get("n", 0),
                          "left": sty["profile"].get("all", {}).get("left"), "right": sty["profile"].get("all", {}).get("right")} if sty else None,
                "project": os.path.basename(st["audio"]) if st.get("audio") else (os.path.basename(st["out"]) if st.get("out") else ''),
                "rows": len(L2_NUMS), "done": len(saved), "left": len(L2_NUMS) - len(saved) - len(skipped), "ready": ready, "current": cur, "next": nxt,
                "skipped": sorted(skipped),
                "saved_n": len(saved), "start": bool(st.get("ctx_start")), "end": bool(st.get("ctx_end")), "raw": bool(st.get("audio")),
                "l2_ref": 100 in saved}

    def _l2_prepare(self, create=False, desk=False, n=None):
        """Логика 2: на «Обмен» — 1 млн · N тыс · 1 тенге (N — следующее неподправленное из 100…900 или заданное). Крайние клипы — те же готовые
        файлы, меняется только средний; он подрезан по образцу 100 тыс (если она в «Финале») и по громкости равен ей."""
        st = self._asm_st()
        if not self._asm_dir():
            return {"error": "Нужны куски разбора."}
        state = self._loop_load()
        files = self._asm_files()
        if n is not None:
            n = int(n)
            if n not in L2_NUMS:
                return {"error": f"В логике 2 числа — {L2_NUMS[0]}…{L2_NUMS[-1]} тысяч по сотне (100, 200 … 900), а не {n}."}
            pieces, miss = l2_pieces(n, files)
            if miss:
                return {"error": f"Для {n} тыс не хватает кусков: {', '.join(self._miss_names(miss))}. "
                                 "«1 млн» и «1 тенге» — из «Финала» или из разбора, «N тыс» — из разбора («100 - 900 тыс»)."}
        else:
            n, pieces = self._l2_pick()
            if n is None:
                return {"finished": True, "done": len(self._l2_saved()), "waiting": pieces,
                        "message": "Все сотни тысяч (100…900) уже поправлены." if not pieces else
                                   f"Ждут кусков: {pieces} (нужны «1 млн», «1 тенге» и «N тыс» в «100 - 900 тыс»)."}
        r = self._xchg_put(loop_seq(pieces), create, desk)
        if r.get("error"):
            return r
        seq = loop_seq(pieces)
        try:
            self._raw_put(n=n)
        except Exception:
            pass
        if n in state.get("skipped2", []):
            state["skipped2"].remove(n)
        state.pop("custom", None)
        state["l2"] = {"n": n, "total": l2_total(n), "text": l2_text(n), "seq": seq}
        self._loop_save(state)
        out = {"ok": True, "row": None, "n": n, "total": l2_total(n), "text": l2_text(n), "pieces": 3,
               "order": [str(x["n"]) for x in seq], "logic": 2}
        out.update({k: v for k, v in r.items() if k == "warn"})
        return out

    def _l2_export(self, n=None):
        """Логика 2: из клипов «Обмена» сохраняется ТОЛЬКО средний (N тыс) → «Финал/100 - 900 тыс/N.wav»; крайние — «1 млн» и «1 тенге» — не трогаются.
        N — по названию среднего клипа («300», «300.1»), иначе та сборка, что положила программа (или n, если его указали)."""
        import re
        from core.raw_sums import RS_CAT_DIRS, rs_cat_dir, rs_final_dir
        st = self._asm_st()
        state = self._loop_load()
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает."}
        ti, clips, _e = self._loop_clips(TRACK_XCHG)
        if ti is None:
            return {"error": _e}
        if not clips:
            return {"error": "На дорожке «Обмен» нет клипов — спустите туда готовую сборку."}
        names = list(getattr(self, '_loop_clip_names', []) or [])
        known = len(names) == len(clips) and all(x for x in names)
        body = [k for k in range(len(clips)) if not (known and names[k].lower().split('.')[0] in ('start', 'end'))] if known else list(range(len(clips)))
        if known and len(body) in (1, 3):
            mid = body[1] if len(body) == 3 else body[0]
        elif not known:                                       # названий нет — по числу клипов (со start / end или без)
            has = lambda k: bool(st.get(k) and os.path.exists(st[k]))
            mid = None
            for ws, we in ((True, True), (False, False), (True, False), (False, True)):
                if (ws and not has("ctx_start")) or (we and not has("ctx_end")):
                    continue
                if len(clips) == 3 + ws + we:
                    mid = ws + 1
                    break
            if mid is None and len(clips) == 1:
                mid = 0
        else:
            mid = None
        if mid is None:
            return {"error": f"На дорожке «Обмен» клипов: {len(clips)}. В логике 2 нужно три — «1 млн · N тыс · 1 тенге» (можно со start / end) — "
                             "или один средний. Не склеивайте клипы и не удаляйте крайние."}
        cur = (state.get("l2") or {}).get("n")
        if n is None and known:
            m = re.fullmatch(r'(\d+)(?:\.\d+)?', names[mid].strip())
            if m and int(m.group(1)) in L2_NUMS:
                n = int(m.group(1))
        if n is None:
            n = cur
        if n is None or int(n) not in L2_NUMS:
            return {"error": "Не знаю, какое число (100…900 тыс) в среднем клипе. Укажите число.", "ask": True}
        n = int(n)
        c0, c1, tmpd = clips[mid][0], clips[mid][1], tempfile.mkdtemp(prefix='gvox_rsum_exp_')
        out_dir = st.get("out")
        a = self.audacity
        tmp = os.path.join(tmpd, f'{L2_CAT}_{n}.wav')
        a.send_command(f'SelectTracks: Track={ti} Mode=Set')
        a.send_command(f'SelectTime: Start={c0:.3f} End={c1:.3f} RelativeTo=ProjectStart')
        a.send_command(f'Export2: Filename="{tmp.replace(chr(92), "/")}" NumChannels=1')
        for _ in range(50):
            if os.path.exists(tmp) and os.path.getsize(tmp) > 44:
                break
            time.sleep(0.1)
        else:
            return {"error": f"Audacity не сохранил клип «{n} тыс» (команда Export2)."}
        dst = os.path.join(rs_final_dir(out_dir), rs_cat_dir(L2_CAT), f'{n}.wav')
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        undo = {"row": None, "n": n, "files": []}
        undo_dir = os.path.join(self._asm_dir(), 'отмена')
        shutil.rmtree(undo_dir, ignore_errors=True)
        os.makedirs(undo_dir, exist_ok=True)
        rel = os.path.relpath(dst, out_dir)
        had = os.path.exists(dst)
        if had:
            os.makedirs(os.path.dirname(os.path.join(undo_dir, rel)), exist_ok=True)
            shutil.copy2(dst, os.path.join(undo_dir, rel))
        undo["files"].append({"rel": rel, "had": had})
        shutil.copy2(tmp, dst + '.part')
        os.replace(dst + '.part', dst)
        a.send_command('SelectNone:')
        l2 = state.get("l2") or {}
        if n in state.get("skipped2", []):
            state["skipped2"].remove(n)
        state["undo"] = undo
        l2["seq"] = None
        state["l2"] = l2
        self._loop_save(state)
        nxt = self._l2_prepare(desk=True)
        return {"ok": True, "saved": [{"cat": L2_CAT, "n": n}], "row": None, "n": n, "logic": 2, "total": l2_total(n), "text": l2_text(n), "next": nxt}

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

    # ---- «Принять всё подрезанное»: оставшиеся сборки — сразу в «Финал» без Audacity; проверка — во вкладке «Аудит» ----
    AUTO_FILE = 'авто.json'

    def _auto_load(self):
        try:
            with open(os.path.join(self._asm_dir(), self.AUTO_FILE), 'r', encoding='utf-8') as f:
                d = json.load(f)
            return {"pieces": [tuple(x) for x in d.get("pieces", [])], "rows": d.get("rows", []), "rows2": d.get("rows2", [])}
        except (OSError, ValueError, TypeError):
            return {"pieces": [], "rows": [], "rows2": []}

    def _auto_save(self, d):
        with open(os.path.join(self._asm_dir(), self.AUTO_FILE), 'w', encoding='utf-8') as f:
            json.dump({"pieces": [list(x) for x in d["pieces"]], "rows": d["rows"], "rows2": d["rows2"]}, f, ensure_ascii=False, indent=1)

    def rsum_loop_accept_all(self):
        """Все оставшиеся сборки текущей логики (по порядку) — без Audacity: куски, подрезанные по предыдущему поправленному, сохраняются
        в «Финал» и сборка отмечается сделанной. Каждый сохранённый кусок сразу становится образцом для следующего. Не принимаются (остаются
        для Audacity) сборки, где хоть один ещё не поправленный кусок не подрезан по образцу (первый в классе / пара не совпала) или обрезан
        разбором (⚠). Принятые помечаются «авто» (`Сборки/авто.json`): их слушают в «Аудите», плохой возвращают X (`rsum_audit_reject`)."""
        from core.raw_sums import RS_CAT_DIRS, rs_cat_dir, rs_final_dir
        st = self._asm_st()
        if not self._asm_dir() or not st.get("out"):
            return {"error": "Нужны куски разбора."}
        out = st["out"]
        state = self._loop_load()
        l2 = state.get("logic") == 2
        files = self._asm_files()
        jobs = []                                                            # (ключ, куски)
        if l2:
            saved, skip = self._l2_saved(), set(state.get("skipped2", []))
            for n in L2_NUMS:
                if n not in saved and n not in skip:
                    pieces, miss = l2_pieces(n, files)
                    if not miss:
                        jobs.append((n, pieces))
        else:
            tbl = st.get("tdata") or {"phrases": []}
            done, skip = set(state.get("done", [])), set(state.get("skipped", []))
            for r, ph in enumerate(tbl["phrases"]):
                if r in done or r in skip or l2_is_row(ph):
                    continue
                pieces, miss = asm_row_pieces(ph, files)
                if pieces and not miss:
                    jobs.append((r, pieces))
        auto = self._auto_load()
        fin_root = os.path.normpath(rs_final_dir(out)) + os.sep
        accepted, left = [], []
        for key, _p0 in jobs:
            files = self._asm_files()                                        # «Финал» мог пополниться прошлым шагом — образцы свежие
            pieces = (l2_pieces(key, files) if l2 else asm_row_pieces(st["tdata"]["phrases"][key], files))[0]
            seq = [x for x in loop_seq(pieces) if x["role"] == 'piece']
            if l2:
                seq = [x for x in seq if x["cat"] == L2_CAT]                 # в логике 2 сохраняется только средний
            todo = [x for x in seq if not os.path.normpath(x["path"]).startswith(fin_root)]
            items = self._asm_items(todo) if todo else []
            bad = [x for x in todo if (x["cat"], x["n"]) in self._asm_ext_last or (x["cat"], x["n"]) not in self._asm_trim_last]
            if bad:
                left.append({"row": None if l2 else key, "n": key if l2 else None,
                             "why": ', '.join(self._miss_names([f'{x["cat"]} {x["n"]}'])[0]
                                              + (' ⚠' if (x["cat"], x["n"]) in self._asm_ext_last else '') for x in bad)})
                continue
            for x, (_role, src, _lab) in zip(todo, items):
                dst = os.path.join(rs_final_dir(out), rs_cat_dir(x["cat"]), f'{x["n"]}.wav')
                if os.path.exists(dst):
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst + '.part')
                os.replace(dst + '.part', dst)
                if (x["cat"], x["n"]) not in auto["pieces"]:
                    auto["pieces"].append((x["cat"], x["n"]))
            if l2:
                auto["rows2"].append(key)
            else:
                state.setdefault("done", []).append(key)
                auto["rows"].append(key)
            accepted.append(key)
        self._loop_save(state)
        self._auto_save(auto)
        self._loop_log(f"принять всё: принято {len(accepted)}, осталось для Audacity {len(left)}")
        return {"ok": True, "accepted": len(accepted), "pieces": len(auto["pieces"]), "left": left, "logic": 2 if l2 else 1}

    def rsum_loop_accept_undo(self):
        """Отменить «Принять всё подрезанное»: файлы «авто» убираются из «Финала», их сборки снова не сделаны."""
        from core.raw_sums import RS_CAT_DIRS, rs_cat_dir, rs_final_dir
        st = self._asm_st()
        if not self._asm_dir():
            return {"error": "Нужны куски разбора."}
        auto = self._auto_load()
        n = 0
        for cat, num in auto["pieces"]:
            f = os.path.join(rs_final_dir(st["out"]), rs_cat_dir(cat), f'{num}.wav')
            if os.path.exists(f):
                os.remove(f)
                n += 1
        state = self._loop_load()
        state["done"] = [r for r in state.get("done", []) if r not in set(auto["rows"])]
        self._loop_save(state)
        self._auto_save({"pieces": [], "rows": [], "rows2": []})
        return {"ok": True, "removed": n, "rows": len(auto["rows"]) + len(auto["rows2"])}

    def rsum_audit_reject(self, cat, n):
        """«Аудит», X: автопринятый кусок звучит плохо — убрать из «Финала» (вернётся сырой), его сборки снова не сделаны → придут на «Обмен»."""
        from core.raw_sums import RS_CAT_DIRS, rs_cat_dir, rs_final_dir
        st = self._asm_st()
        if not self._asm_dir():
            return {"error": "Нужны куски разбора."}
        auto = self._auto_load()
        key = (str(cat), int(n))
        if key not in auto["pieces"]:
            return {"error": "Этот кусок поправлен вручную (не «авто») — его не трогаю. Поправьте через «выбрать сборку №…»."}
        f = os.path.join(rs_final_dir(st["out"]), rs_cat_dir(key[0]), f'{key[1]}.wav')
        if os.path.exists(f):
            os.remove(f)
        auto["pieces"].remove(key)
        state = self._loop_load()
        rows = []
        tbl = st.get("tdata") or {"phrases": []}
        for r, ph in enumerate(tbl["phrases"]):                              # сборки с этим куском — снова не сделаны
            if any(c.get("cat") and (c["cat"][0], int(c["cat"][1])) == key for c in ph["cells"]) and r in state.get("done", []):
                state["done"].remove(r)
                rows.append(r)
        if key[0] == L2_CAT and key[1] in auto["rows2"]:
            auto["rows2"].remove(key[1])
        auto["rows"] = [r for r in auto["rows"] if r not in rows]
        self._loop_save(state)
        self._auto_save(auto)
        return {"ok": True, "rows": rows}

    def _auto_pieces(self):
        return set(self._auto_load()["pieces"]) if self._asm_dir() else set()

    def rsum_loop_skip(self, row=None):
        """«Пропустить»: сборки нет в записи (диктор не прочитал, не нашлась) — отметить пропущенной и работать со следующей.
        Пропускается та, что сейчас на «Обмене» (или заданная row; в логике 2 — число N), нет её — следующая по списку; на «Обмен» ложится следующая.
        Пропущенная не считается сделанной и не предлагается, вернуть — `rsum_loop_unskip`."""
        if not self._asm_dir():
            return {"error": "Нужны куски разбора."}
        state = self._loop_load()
        l2 = state.get("logic") == 2
        key = "skipped2" if l2 else "skipped"
        if row is not None:
            target = int(row)
        elif l2:
            cur = state.get("l2") or {}
            target = cur.get("n") if cur.get("seq") and cur.get("n") not in self._l2_saved() else self._l2_pick()[0]
        else:
            cur_row = state.get("row")
            if state.get("seq") and not state.get("custom") and cur_row is not None and cur_row not in state.get("done", []) and cur_row not in state.get("skipped", []):
                target = cur_row
            else:
                target = self._loop_pick(set(state.get("done", [])))[0]
        if target is None:
            return {"error": "Пропускать нечего: следующей сборки нет."}
        had_cur = (l2 and (state.get("l2") or {}).get("n") == target and (state.get("l2") or {}).get("seq")) or \
                  (not l2 and state.get("row") == target and state.get("seq"))
        lst = state.setdefault(key, [])
        if target not in lst:
            lst.append(target)
        self._loop_save(state)
        out = {"ok": True, "skipped": target, "logic": 2 if l2 else 1}
        if had_cur:                                                          # прежняя сборка лежит на «Обмене» — заменить следующей
            nxt = self.rsum_loop_prepare(desk=True)
            out["next"] = nxt
        return out

    def rsum_loop_unskip(self):
        """Вернуть все пропущенные сборки в работу (текущей логики)."""
        if not self._asm_dir():
            return {"error": "Нужны куски разбора."}
        state = self._loop_load()
        key = "skipped2" if state.get("logic") == 2 else "skipped"
        n = len(state.get(key, []))
        state[key] = []
        self._loop_save(state)
        return {"ok": True, "returned": n}

    def rsum_loop_put(self, row):
        """Положить на «Обмен» сборку № row (с 0) — выбрать самому, если программа дала не ту / пропустила строку."""
        return self.rsum_loop_prepare(desk=True, row=int(row))

    def _xchg_put(self, seq, create=False, desk=False):
        """Куски seq — на «Обмен» (прежнее содержимое дорожки убирается); desk — вернуть start / end на «Сборку», если она пуста.
        → {} или {"error"} / {"warn"} (клипов вышло не столько, сколько положили)."""
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Откройте проект («В Audacity»)."}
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
        got = self._loop_clips(TRACK_XCHG)[1]
        if got is not None and got and len(got) != len(seq):              # клипы слились / лишние: Audacity сообщил не столько, сколько положили
            return {"warn": f"На «Обмене» клипов {len(got)}, а положено {len(seq)}: возможно, часть клипов слилась."}
        return {}

    def rsum_loop_prepare(self, create=False, desk=False, row=None):
        """Кладёт на «Обмен» следующую сборку (прежнее содержимое дорожки убирается). create — дорожки «Обмен» ещё нет (новый проект),
        desk — вернуть start / end на «Сборку», если она пуста (после сохранения сборки). В логике 2 row — число тысяч (100…900)."""
        st = self._asm_st()
        d = self._asm_dir()
        if not d:
            return {"error": "Нужны куски разбора и таблица."}
        if self._loop_logic() == 2:
            return self._l2_prepare(create, desk, row)
        if not st.get("tdata"):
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
        seq = loop_seq(pieces)
        put = self._xchg_put(seq, create, desk)
        if put.get("error"):
            return put
        try:
            self._raw_put(row=r)                                         # «Сырая запись» — кусок записи этой сборки
        except Exception:
            pass
        if r in state.get("skipped", []):                                # выбрали сами — уже не «пропущена»
            state["skipped"].remove(r)
        total = asm_total(pieces)
        text = ' '.join(c["text"] for c in st["tdata"]["phrases"][r]["cells"] if c.get("num", True) and c.get("cat"))
        state.pop("custom", None)
        state.update({"row": r, "total": total, "text": text, "seq": seq})
        self._loop_save(state)
        out = {"ok": True, "row": r, "total": total, "text": text, "pieces": len([x for x in seq if x["role"] == 'piece']),
               "order": [f'{x["n"]}' + (' (дубль)' if x["role"] == 'dup' else '') for x in seq]}
        if put.get("warn"):
            out["warn"] = put["warn"]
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
        out = {"ok": True, "restored": restored, "row": u.get("row"), "n": u.get("n")}
        if u.get("n") is not None:                                    # логика 2: отменённое число снова на «Обмене»
            try:
                r = self._l2_prepare(n=u["n"])
                out["relaid"] = bool(r.get("ok"))
                if r.get("error"):
                    out["warn"] = r["error"]
            except Exception as e:
                out["warn"] = str(e)
            return out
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

    def rsum_loop_export(self, row=None, confirm=False, next_k=None):
        """Обёртка: любая ошибка — понятным сообщением (а не молчанием), всё — в журнал."""
        import traceback
        try:
            r = self._rsum_loop_export(row, confirm, next_k)
        except Exception as e:
            self._loop_log('ОШИБКА ' + traceback.format_exc().replace('\n', ' | '))
            return {"error": f"Не получилось сохранить сборку: {e}. Подробности — в «Сборки/журнал.txt» в папке кусков."}
        names = getattr(self, '_loop_clip_names', None)
        self._loop_log(f"row={row} confirm={confirm} клипы={names} → " + json.dumps(
            {k: r.get(k) for k in ('ok', 'error', 'confirm', 'ask', 'row', 'saved') if k in r}, ensure_ascii=False, default=str))
        return r

    def _rsum_loop_export(self, row=None, confirm=False, next_k=None):
        """Читает «Обмен»: клипы по времени → куски (млн, сотни, тысячи, тенге) сохраняет в «Финал/<класс>/<число>.wav» (сырые не трогаются);
        start, дубль сотен и end пропускает; потом кладёт следующую сборку. КАКАЯ это сборка — по названиям клипов («10», «100», «1»…):
        пользователь мог собрать на «Обмене» не ту строку, что клала программа. Названий нет — сохраняем ту, что положила программа (без подтверждения); row — явный номер строки с 0."""
        st = self._asm_st()
        state = self._loop_load()
        if state.get("logic") == 2 and not (state.get("custom") and row is None):      # логика 2 (сумма из конструктора идёт по-старому)
            return self._l2_export(row)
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
        else:                                                             # названий нет (старый Audacity) — берём ту сборку, что положила программа, без вопросов
            if state.get("row") is None or not state.get("seq"):
                return {"error": "Не знаю, какая сборка на «Обмене». Укажите номер строки.", "ask": True}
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
        from core.raw_sums import RS_CAT_DIRS, rs_cat_dir, rs_final_dir
        undo = {"row": None if custom else state.get("row"), "files": []}
        for (c0, c1), it in zip(clips, layout):
            if it["role"] != 'piece':
                continue
            tmp = os.path.join(tmpd, f'{len(saved):02d}_{it["n"]}.wav')        # без класса в имени: «DATE_FIRST|day» — недопустимое имя в Windows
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
            dst = os.path.join(rs_final_dir(out_dir), rs_cat_dir(it["cat"]), f'{it["n"]}.wav') if out_dir else it["path"]   # в «Финал», сырой не трогаем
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
        if not custom and state.get("row") in state.get("skipped", []):
            state["skipped"].remove(state["row"])
        state["undo"] = undo
        self._loop_save(state)
        nxt = self._next_listened(next_k) if next_k is not None and not custom else None
        if nxt is None:
            nxt = self.rsum_loop_prepare(desk=True)
        return {"ok": True, "saved": saved, "row": state.get("row"), "custom": custom, "total": state.get("total"), "text": state.get("text"), "next": nxt}


CTOR_SLOTS = (('million', 'млн'), ('hundred', 'сотни'), ('thousand', 'тыс'), ('hundred', 'сотни'), ('tenge', 'тенге'))   # порядок суммы: 1 млн · сто · одна тыс · сто · одна тенге


def ctor_total(parts):
    """Сумма конструктора: [(класс, число) | None] по слотам CTOR_SLOTS → число."""
    vals = [(p or (None, 0))[1] for p in parts] + [0] * 5
    m, h1, t, h2, tg = vals[:5]
    return m * 1_000_000 + (h1 + t) * 1000 + h2 + tg


class RsumCtorMixin:
    """Конструктор в «Разборе записи переменных»: суммы — млн · сотни · тыс · сотни · тенге; даты — день · месяц · год выбранного блока
    таблицы (DATE_FIRST / DATE_END). Любая комбинация из поправленных кусков — послушать, кубик (случайная), на «Обмен» в Audacity
    и «Сохранить сборку» оттуда (как обычная сборка, только строка таблицы не отмечается)."""

    DATE_SLOTS = (('day', 'день'), ('month', 'месяц'), ('year', 'год'))

    def _ctor_final(self):
        """Поправленные куски — из «Финала» (то, что сохранено через «Сохранить сборку»): {класс: {число: путь}}."""
        from core.raw_sums import rs_final_dirs, rs_final_migrate, rs_sum_files
        out = self._asm_st().get("out")
        if not out or not os.path.isdir(out):
            return {}
        rs_final_migrate(out)
        return rs_sum_files(rs_final_dirs(out))

    def _ctor_files(self):
        """Куски конструктора: суммы — только из «Финала»; даты — «Финал» поверх сырых (сырой / синтезированный кусок можно
        собрать с любым месяцем и отправить на «Обмен»; поправленный — всегда из «Финала»). Подмена `_ctor_override` — только на время
        укладки «✦ Синтез» на «Обмен» (в прослушку синтез поверх готового не попадает). {класс: {число: путь}}."""
        files = self._asm_files() if self._ctor_is_date() else self._ctor_final()
        files = {c: dict(d) for c, d in files.items()}
        for (c, n), p in (getattr(self, '_ctor_override', None) or {}).items():
            if os.path.exists(p):
                files.setdefault(c, {})[n] = p
        return files

    def _ctor_need(self, cat):
        """Числа класса cat по таблице (для дат — чтобы в списке был и недостающий кусок: его можно синтезировать)."""
        from core.rsum_audit import aud_expected
        return aud_expected(self._asm_st().get("tdata")).get(cat, set())

    def _ctor_is_date(self):
        return self._rsum().get("kind") == 'date'

    def _ctor_groups(self):
        """Блоки дат: из таблицы (по порядку) и из «Финала»."""
        from core.raw_sums import RS_DATE_CATS, rs_safe_name
        tbl = self._asm_st().get("tdata") or {}
        groups = []
        for ph in tbl.get("phrases", []):
            for c in ph.get("cells", []):
                if c.get("cat") and c["cat"][0] in RS_DATE_CATS:
                    g = rs_safe_name(c.get("group") or 'Даты')
                    if g not in groups:
                        groups.append(g)
        for k in self._ctor_files():
            if '|' in k and k.split('|')[0] not in groups:
                groups.append(k.split('|')[0])
        return groups

    def _ctor_slots(self):
        """[(класс, подпись)] слотов конструктора: суммы — CTOR_SLOTS; даты — день · месяц (· год, если у блока есть годы)."""
        if not self._ctor_is_date():
            return list(CTOR_SLOTS)
        groups = self._ctor_groups()
        g = getattr(self, '_ctor_group', None)
        if g not in groups:
            g = self._ctor_group = groups[0] if groups else 'Даты'
        files = self._ctor_files()
        tbl = self._asm_st().get("tdata") or {}
        has_year = bool(files.get(f'{g}|year')) or any(
            c.get("cat") and c["cat"][0] == 'year' and (c.get("group") or 'Даты') == g
            for ph in tbl.get("phrases", []) for c in ph.get("cells", []))
        dm = self._ctor_dm_group() or g                    # день и месяц — общие для всех блоков (DATE_END = DATE_FIRST + год)
        return [(f'{dm if cl != "year" else g}|{cl}', lab) for cl, lab in self.DATE_SLOTS if cl != 'year' or has_year]

    def _ctor_dm_group(self):
        """Блок, чьи дни и месяцы общие для всех блоков дат (первый в таблице с днём / месяцем)."""
        tbl = self._asm_st().get("tdata") or {}
        for ph in tbl.get("phrases", []):
            for c in ph.get("cells", []):
                if c.get("cat") and c["cat"][0] in ('day', 'month'):
                    return c.get("group")
        return None

    def _ctor_total(self, got):
        """Сумма (число) или для дат — None и текст словами («первого января две тысячи двадцать шестого года»)."""
        items = [x for x in got if x]
        if any('|' in x[0] for x in items):
            from core.rsum_audit import aud_words
            return None, ' '.join(aud_words(x[0], x[1]) for x in items)
        vals = [(x[0], x[1]) if x else None for x in got]
        return ctor_total(vals), None

    def _ctor_parts(self, parts):
        files = self._ctor_files()
        out, miss = [], []
        for k, (cat, _lab) in enumerate(self._ctor_slots()):
            v = (parts or [])[k] if k < len(parts or []) else None
            if v in (None, '', '—'):
                out.append(None)
                continue
            n = int(v)
            p = (files.get(cat) or {}).get(n)
            if not p:
                miss.append(f'{n} ({_lab}) — нет записи, «✦ Синтез»' if '|' in cat else f'{n} ({_lab}) — ещё не поправлен')
            out.append((cat, n, p))
        return out, miss

    def rsum_ctor_options(self, group=None):
        from core.rsum_audit import aud_words
        if group:
            self._ctor_group = str(group)
        files = self._ctor_files()
        fin = self._ctor_final()
        slots = []
        for c, l in self._ctor_slots():
            have = set(files.get(c) or {})
            if '|' in c:                                      # даты: и сырые, и недостающие по таблице (их — «✦ Синтез»)
                nums = sorted(have | self._ctor_need(c))
                slot = {"cat": c, "label": l, "nums": nums,
                        "raw": [n for n in nums if n in have and n not in (fin.get(c) or {})],
                        "miss": [n for n in nums if n not in have],
                        "words": {str(n): aud_words(c, n) for n in nums}}
            else:
                slot = {"cat": c, "label": l, "nums": sorted(have, key=lambda n: (n == 0, n))}
            slots.append(slot)
        date = self._ctor_is_date()
        return {"kind": 'date' if date else 'sum', "groups": self._ctor_groups() if date else [],
                "group": getattr(self, '_ctor_group', None) if date else None, "slots": slots}

    def rsum_ctor_random(self):
        """Случайная сумма / дата из того, что поправлено (у каждого слота — любое число своего класса)."""
        import random
        opts = self.rsum_ctor_options()["slots"]
        pool = [[n for n in o["nums"] if n not in set(o.get("miss") or [])] for o in opts]
        parts = [random.choice(p) if p else None for p in pool]
        if not any(p is not None for p in parts):
            return {"error": "Поправленных кусков ещё нет — конструктор работает с тем, что сохранено через «Сохранить сборку»."}
        total, text = self._ctor_total([(o["cat"], p) if p is not None else None for o, p in zip(opts, parts)])
        return {"parts": parts, "total": total, "text": text}

    def _play_files(self, seq):
        """Файлы для прослушки — ТЕ ЖЕ, что лягут на «Обмен» (`_asm_items`: подрезка и громкость по предыдущему поправленному,
        обрезанные разбором — из записи с запасом), а не сырые куски. Отметки ✂ / ⚠ панели сборок при этом не меняются.
        → (список файлов по seq, папки черновиков — удалить после склейки)."""
        keep = (getattr(self, '_asm_ext_last', set()), getattr(self, '_asm_trim_last', set()))
        try:
            items = self._asm_items(seq)
        except Exception:
            items = [(x["role"], x["path"], str(x["n"])) for x in seq]
        finally:
            self._asm_ext_last, self._asm_trim_last = keep
        tmp = {os.path.dirname(f) for _r, f, _l in items if os.path.basename(os.path.dirname(f)).startswith('gvox_rsum_draft_')}
        return [f for _r, f, _l in items], tmp

    def _xchg_take(self, seq):
        """Сборка seq лежит сейчас на «Обмене» в Audacity → её ТЕКУЩИЙ звук оттуда (с правками, ещё не сохранёнными):
        КАЖДЫЙ клип «Обмена» отдельно (Export2 по его границам), моно, во временные файлы — паузы между клипами,
        которые программа ставит при укладке, не звучат: куски склеиваются так же, как файлы (60 мс).
        → (список путей по порядку клипов, есть ли start / end среди клипов) или (None, False).
        Audacity не запущен / на «Обмене» другая сборка / пусто — None (играем файлы как раньше)."""
        out = []
        try:
            state = self._loop_load()
            want = [(x["cat"], int(x["n"])) for x in seq if x.get("role") == 'piece']
            on = None
            for cand in (state.get("seq"), (state.get("l2") or {}).get("seq")):
                if cand and [(x["cat"], int(x["n"])) for x in cand if x.get("role") == 'piece'] == want:
                    on = cand
                    break
            if not on or not getattr(self, 'audacity', None):
                return None, False
            ti, clips, _end = self._loop_clips(TRACK_XCHG)
            if ti is None or not clips:
                return None, False
            names = [str(n).lower() for n in (getattr(self, '_loop_clip_names', None) or [])]
            has_ctx = any(n.startswith(('start', 'end')) for n in names)
            a = self.audacity
            base = os.path.join(tempfile.gettempdir(), f'gvox_rsum_xchg_{os.getpid()}_{time.time_ns()}')
            for j, (c0, c1) in enumerate(clips):
                if c1 - c0 < 0.01:
                    continue
                tmp = f'{base}_{j:02d}.wav'
                a.send_command(f'SelectTracks: Track={ti} Mode=Set')
                a.send_command(f'SelectTime: Start={c0:.3f} End={c1:.3f} RelativeTo=ProjectStart')
                a.send_command(f'Export2: Filename="{tmp.replace(chr(92), "/")}" NumChannels=1')
                for _ in range(50):
                    if os.path.exists(tmp) and os.path.getsize(tmp) > 44:
                        time.sleep(0.05)
                        out.append(tmp)
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError('нет выгрузки клипа')
            if out:
                return out, has_ctx
        except Exception:
            pass
        for f in out:
            try:
                os.remove(f)
            except OSError:
                pass
        return None, False

    @staticmethod
    def _drop_dirs(dirs):
        for d in dirs:
            shutil.rmtree(d, ignore_errors=True)

    def rsum_ctor_play(self, parts, start_ms=-1, end_ms=-1):
        """Послушать сумму: start · куски · end (короткие паузы), частота — как у первого куска."""
        from pydub import AudioSegment
        from utils.wav_io import segment_to
        got, miss = self._ctor_parts(parts)
        if miss:
            return {"error": "Нет кусков: " + ', '.join(miss)}
        st = self._asm_st()
        if not any(x for x in got):
            return {"error": "Выберите хотя бы одно число."}
        seen, seq = set(), []
        for x in got:
            if x:
                seq.append({"role": 'dup' if (x[0], x[1]) in seen else 'piece', "cat": x[0], "n": x[1], "path": x[2]})
                seen.add((x[0], x[1]))
        xchg, has_ctx = self._xchg_take(seq)                  # эта сборка уже на «Обмене» — звучит то, что там сейчас (с правками в Audacity)
        if xchg:
            segs = [_pcm(f) for f in xchg]                     # каждый клип «Обмена» отдельно — без пауз укладки
            for f in xchg:
                os.remove(f)
            if has_ctx:
                start_ms = end_ms = 0                          # start / end уже на дорожке — второй раз не добавляем
        else:
            files, drafts = self._play_files(seq)             # то, что ляжет на «Обмен», а не сырые куски
            segs = [_pcm(f) for f in files]
            self._drop_dirs(drafts)
        rate = segs[0].frame_rate
        for key, ms, tail, at in (("ctx_start", start_ms, True, 0), ("ctx_end", end_ms, False, None)):
            p = st.get(key)
            if p and os.path.exists(p):
                c = self._ctx_cut(_pcm(p), ms, tail)
                if c is not None and len(c):
                    segs.insert(0, c) if at == 0 else segs.append(c)
        gap = AudioSegment.silent(60, frame_rate=rate)
        audio = AudioSegment.silent(0, frame_rate=rate)
        for k, sg in enumerate(segs):
            audio += (gap if k else AudioSegment.empty()) + segment_to(sg, rate, 1)
        tmp = os.path.join(tempfile.gettempdir(), f'gvox_rsum_ctor_{os.getpid()}.wav')
        audio.export(tmp, format='wav')
        self.player.stop()
        self.player.play(tmp)
        total, text = self._ctor_total(got)
        return {"ok": True, "total": total, "text": text, "dur": len(audio) / 1000.0, "xchg": bool(xchg)}

    @staticmethod
    def _ctx_cut(seg, ms, tail):
        """start / end для прослушивания: ms < 0 — целиком, 0 — без него, иначе последние (start) / первые (end) ms."""
        if ms is None or ms < 0:
            return seg
        if ms == 0:
            return None
        return seg[-int(ms):] if tail else seg[:int(ms)]

    def rsum_ctor_play_row(self, k, start_ms=-1, end_ms=-1):
        """«Все сборки по порядку»: k-я сборка логики 1 (с 0; строки «сотни тысяч» не входят) — start · куски (из «Финала», нет — сырые;
        сотни — дублем после тысяч) · end. → номер строки, сумма, длина; кусков нет — {"skip"} (плеер идёт дальше)."""
        from pydub import AudioSegment
        from utils.wav_io import segment_to
        from core.raw_sums import rs_final_dir
        st = self._asm_st()
        tbl = st.get("tdata")
        if not tbl:
            return {"error": "Нет таблицы."}
        rows = [r for r, ph in enumerate(tbl["phrases"]) if not l2_is_row(ph)]
        k = int(k)
        if not (0 <= k < len(rows)):
            return {"end": True, "of": len(rows)}
        r = rows[k]
        pieces, miss = asm_row_pieces(tbl["phrases"][r], self._asm_files())
        out = {"k": k, "of": len(rows), "row": r}
        if miss or not pieces:
            out.update({"skip": True, "missing": self._miss_names(miss)})
            return out
        seq = loop_seq(pieces)
        fin = os.path.normpath(rs_final_dir(st["out"])) + os.sep if st.get("out") else ''
        raw_n = len({(x["cat"], x["n"]) for x in seq if not os.path.normpath(x["path"]).startswith(fin)})
        xchg, has_ctx = self._xchg_take(seq)                  # эта сборка на «Обмене» — звучит её текущий вид из Audacity
        if xchg:
            segs = [_pcm(f) for f in xchg]                     # каждый клип «Обмена» отдельно — без пауз укладки
            for f in xchg:
                os.remove(f)
            if has_ctx:
                start_ms = end_ms = 0
        else:
            files, drafts = self._play_files(seq)             # как на «Обмене»: с автоподрезкой по шаблону
            segs = [_pcm(f) for f in files]
            self._drop_dirs(drafts)
        rate = segs[0].frame_rate                             # частота — как у первого куска (не у start)
        for key, ms, tail, at in (("ctx_start", start_ms, True, 0), ("ctx_end", end_ms, False, None)):
            p = st.get(key)
            if p and os.path.exists(p):
                c = self._ctx_cut(_pcm(p), ms, tail)
                if c is not None and len(c):
                    segs.insert(0, c) if at == 0 else segs.append(c)
        gap = AudioSegment.silent(60, frame_rate=rate)
        audio = AudioSegment.silent(0, frame_rate=rate)
        for i, sg in enumerate(segs):
            audio += (gap if i else AudioSegment.empty()) + segment_to(sg, rate, 1)
        tmp = os.path.join(tempfile.gettempdir(), f'gvox_rsum_row_{os.getpid()}_{k % 2}.wav')
        audio.export(tmp, format='wav')
        self.player.stop()
        self.player.play(tmp)
        text = ' '.join(c["text"] for c in tbl["phrases"][r]["cells"] if c.get("num", True) and c.get("cat"))
        by = {cl: n for cl, n, _p in pieces}
        dg = next((cl.split('|')[0] for cl in by if cl.endswith('|year')), None) or \
            next((cl.split('|')[0] for cl in by if '|' in cl), None)          # блок строки — по году (дни / месяцы общие)
        if dg:                                            # дата: слоты конструктора — блок этой строки
            self._ctor_group = dg
            parts = [by.get(c) for c, _l in self._ctor_slots()]
            out["group"] = dg
        else:
            parts = [by.get('million'), by.get('hundred'), by.get('thousand'), by.get('hundred') if 'thousand' in by else None, by.get('tenge')]
        out.update({"ok": True, "total": asm_total(pieces), "text": text, "dur": len(audio) / 1000.0, "raw": raw_n, "parts": parts,
                    "xchg": bool(xchg)})
        return out

    def _rows_l1(self):
        tbl = self._asm_st().get("tdata")
        return [r for r, ph in enumerate(tbl["phrases"]) if not l2_is_row(ph)] if tbl else []

    def _next_listened(self, k):
        """«Сохранить и следующая» в конструкторе: на «Обмен» — сборка № k по порядку прослушивания (первая с кусками начиная с k), а не
        первая несделанная. → ответ rsum_loop_prepare с "k" или None (дальше сборок нет)."""
        rows = self._rows_l1()
        for kk in range(max(0, int(k)), len(rows)):
            if self._loop_row_seq(rows[kk]):
                r = self.rsum_loop_prepare(desk=True, row=rows[kk])
                if r.get("ok"):
                    r["k"] = kk
                return r
        return None

    def rsum_ctor_stop(self):
        try:
            self.player.stop()
        except Exception:
            pass
        return {"ok": True}

    def rsum_ctor_synth(self, parts, k, to_xchg=True):
        """«✦ Синтез» у слота даты: кусок слота k (его число из parts) — синтезом голосом образца (начальная фраза + расшифровка,
        `rsum_synth_sample`); нет образца — {"error": "need_sample"}. Куска не было — файл ложится к сырым кускам (как у «Синтезировать
        недостающие»), был — синтез только во временном файле (сырой не трогается) и подменяет кусок в конструкторе. Потом, если to_xchg, —
        вся дата конструктора на «Обмен» (`rsum_ctor_to_audacity`)."""
        from core.raw_sums import rs_cat_dir
        from core.rsum_audit import aud_words
        from core.rsum_synth import rsum_synth_mark, rsum_synth_one
        slots = self._ctor_slots()
        k = int(k)
        if not (0 <= k < len(slots)) or '|' not in slots[k][0]:
            return {"error": "Синтез — только для кусков дат."}
        v = (parts or [])[k] if k < len(parts or []) else None
        if v in (None, '', '—'):
            return {"error": "Выберите число в слоте."}
        cat, n = slots[k][0], int(v)
        smp = self.rsum_synth_sample()
        if not smp.get("path") or not smp.get("text"):
            return {"error": "need_sample"}
        out = self._asm_st().get("out")
        if not out or not os.path.isdir(out):
            return {"error": "Нет папки кусков."}
        files = self._ctor_files()
        have = (files.get(cat) or {}).get(n)
        like = have or next(iter((files.get(cat) or {}).values()), None)
        if have:
            dst = os.path.join(tempfile.gettempdir(), f'gvox_rsum_ctor_syn_{os.getpid()}_{time.time_ns()}', rs_cat_dir(cat), f'{n}.wav')
        else:
            dst = os.path.join(out, rs_cat_dir(cat), f'{n}.wav')
        from core.rsum_synth import rsum_date_words
        chosen = {}
        for kk, (c, _l) in enumerate(slots):
            vv = (parts or [])[kk] if kk < len(parts or []) else None
            if vv not in (None, '', '—'):
                chosen[c] = int(vv)
        info = {}
        say = rsum_date_words(self._asm_st().get("tdata"), cat, n, chosen)      # «четырнадцатого», «января» → «… четырнадцатого. января.»
        err = rsum_synth_one(self, smp["path"], smp["text"], say, dst, like, smp.get("ctx", 3), info)
        if err:
            return {"error": err}
        if have:
            pass                                            # синтез поверх готового — только на «Обмен», не в прослушку
        else:
            rsum_synth_mark(out, cat, n)
        res = {"ok": True, "synth": True, "cat": cat, "n": n, "words": aud_words(cat, n), "new": not have,
               "said": info.get("text")}
        if to_xchg:
            # подмена — ОДИН раз, только для этой укладки на «Обмен»: «Слушать» / кубик / «Все сборки» играют «Финал»
            self._ctor_override = {(cat, n): dst} if have else {}
            try:
                r = self.rsum_ctor_to_audacity(parts)
            finally:
                self._ctor_override = {}
            if r.get("error"):
                return {**res, "xchg_error": r["error"]}
            res.update({"xchg": True, "text": r.get("text"), "order": r.get("order")})
        return res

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
        total, text = self._ctor_total(full)
        state.update({"custom": True, "seq": seq, "total": total, "text": text or 'конструктор'})
        self._loop_save(state)
        return {"ok": True, "total": total, "text": text, "order": [f'{x["n"]}' + (' (дубль)' if x["role"] == 'dup' else '') for x in seq]}
