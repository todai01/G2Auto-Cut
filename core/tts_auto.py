"""Студия, «Принять уверенные»: фразы, где сомневаться не в чем, подрезаются по образцу и сохраняются сами (метка «авто»).

Уверенная — распозналась слово в слово, у фразы один дубль и рядом нет похожей попытки, края не срезаны, внутри нет длинной
паузы и перегруза. Одного процента совпадения мало: без «не» длинная фраза совпадает на 98%, поэтому сверка — по словам.
Образец — уже сохранённые вами фразы: сколько тишины оставлено до голоса и после (медиана)."""
import difflib
import os
from collections import Counter

import numpy as np
from pydub import AudioSegment

from core.auto_check import _lat_to_cyr, _norm

AUTO_MIN_SAMPLES = 3        # столько фраз нужно сохранить самому, чтобы было с чего взять подрезку
AUTO_MIN_EDITED = 5         # подрезанных руками столько — образец только по ним
AUTO_LAST_SAMPLES = 40
AUTO_MAX_PAD_MS = 600
AUTO_EDGE_MS = 30           # голос ближе к краю дубля — край срезан
AUTO_PAUSE_MS = 1500        # пауза внутри фразы длиннее — запинка
AUTO_NEAR_MS = 20000        # похожая неузнанная попытка ближе — диктор мог поправиться
AUTO_SOFT_RATIO = 0.80      # «мягче»: неточное слово должно быть похоже хотя бы настолько
_NEG = {'не', 'ни', 'нет', 'без'}


def _num_words():
    from core.num_words import ru_words
    out = set()
    for n in [*range(0, 101), *range(100, 1000, 100), 1000, 2000, 5000, 10 ** 6, 2 * 10 ** 6, 5 * 10 ** 6]:
        out.update(_lat_to_cyr(_norm(ru_words(n))).split())
    return out


_NUM = None


def auto_words(text, lang):
    """Слова для сверки: без регистра и знаков, латиница — кириллицей, числа — словами."""
    from core.tts_live import spell_digits
    ws = spell_digits([(w, 0, 0) for w in (text or '').replace('-', ' ').split()], lang)
    return _lat_to_cyr(_norm(' '.join(w[0] for w in ws))).split()


def auto_match(heard, text, lang='ru'):
    """'strict' — слово в слово; 'soft' — все слова на месте, но до одного из десяти услышано неточно (отрицания и числа — точно;
    в казахском отрицание внутри слова, поэтому только слово в слово); None — расходится."""
    global _NUM
    h, t = auto_words(heard, lang), auto_words(text, lang)
    if not h or not t:
        return None
    bad = 0
    for op, a0, a1, b0, b1 in difflib.SequenceMatcher(None, h, t, autojunk=False).get_opcodes():
        if op == 'equal' or (op == 'replace' and ''.join(h[a0:a1]) == ''.join(t[b0:b1])):     # «онлайн заказ» = «онлайнзаказ»
            continue
        if op != 'replace' or a1 - a0 != b1 - b0 or lang != 'ru':
            return None
        if _NUM is None:
            _NUM = _num_words()
        for x, y in zip(h[a0:a1], t[b0:b1]):
            if {x, y} & (_NEG | _NUM) or x == 'не' + y or y == 'не' + x \
                    or difflib.SequenceMatcher(None, x, y).ratio() < AUTO_SOFT_RATIO:
                return None
            bad += 1
    if not bad:
        return 'strict'
    return 'soft' if bad <= max(1, len(t) // 10) else None


def auto_audio(path):
    """Звук дубля: {"dur", "v0", "v1" (голос, мс), "pause" — самая длинная тишина внутри, "clip" — есть перегруз}."""
    from core.voice_trim import voice_span
    from utils.wav_io import segment_to
    seg = AudioSegment.from_file(path)
    seg = seg.set_channels(1) if seg.channels != 1 else seg
    x = np.array(seg.get_array_of_samples(), dtype=np.float64) / float(1 << (8 * seg.sample_width - 1))
    hot = (np.abs(x) >= 0.995).astype(int)
    clip = len(hot) >= 4 and bool((np.convolve(hot, np.ones(4, int), 'valid') == 4).any())
    rate = 8000
    y = np.array(segment_to(seg.set_sample_width(2), rate, 1).get_array_of_samples(), dtype=np.float64) / 32768.0
    v0, v1, _info = voice_span(y, rate)
    hop = rate // 100
    n = len(y) // hop
    db = 10 * np.log10((y[:n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-12) if n else np.zeros(0)
    pause = run = 0
    if n:
        thr = max(np.percentile(db, 10) + 6, np.percentile(db, 99) - 40)
        for q in db[v0 // 10:v1 // 10] < thr:
            run = run + 10 if q else 0
            pause = max(pause, run)
    return {"dur": len(seg), "v0": v0, "v1": v1, "pause": pause, "clip": clip}


class TtsAutoMixin:

    def _auto_samples(self):
        """Отступы от голоса у фраз, сохранённых вами (не «авто»): [(слева, справа)], последние — в конце."""
        st = self._tts()
        edited, plain = [], []
        for t in st["takes"]:
            uid = t.get("unit")
            if not t.get("approved") or t.get("auto_ok") or t.get("synth") or uid is None or uid >= len(st["units"]) \
                    or st["units"][uid]["kind"] != 'phrase' or st["units"][uid].get("tiers") \
                    or len(t.get("clips") or []) > 1 or abs(self._tts_sound(t)[1] - 1) > 0.01:
                continue
            own = t.get("edit") or t.get("clips") or t.get("audacity") or t.get("found_manual")
            (edited if own else plain).append(t)
        use = edited if len(edited) >= AUTO_MIN_EDITED else [t for t in st["takes"] if any(t is x for x in edited + plain)]
        out = []
        for t in use[-AUTO_LAST_SAMPLES:]:
            try:
                s = auto_audio(os.path.join(st["work_dir"], t["file"]))
            except Exception:
                continue
            if s["v0"] == 0 and s["v1"] >= s["dur"]:            # голос от тишины не отличить — не образец
                continue
            left, right = s["v0"], s["dur"] - s["v1"]
            if left <= AUTO_MAX_PAD_MS and right <= AUTO_MAX_PAD_MS:
                out.append((left, right))
        return out

    def _auto_near_try(self, t, text, lang):
        """Рядом в той же записи неузнанный кусок с теми же словами — диктор, похоже, читал фразу ещё раз."""
        want = auto_words(text, lang)
        a, b = self._tts_orig(t)
        for o in self._tts()["takes"]:
            if o is t or o.get("unit") is not None or o.get("rejected") or o.get("raw") != t.get("raw"):
                continue
            oa, ob = self._tts_orig(o)
            if max(oa - b, a - ob) > AUTO_NEAR_MS:
                continue
            got = auto_words(o.get("heard"), lang)
            same = sum(m.size for m in difflib.SequenceMatcher(None, got, want, autojunk=False).get_matching_blocks())
            if same >= 3 and same >= 0.6 * len(got):
                return True
        return False

    def _auto_check_take(self, t, unit, repeats):
        """('strict' | 'soft', звук) — уверенная; (None, причина) — послушайте сами."""
        st = self._tts()
        lang = self._tts_unit_lang(unit["id"])
        if repeats > 1:
            return None, 'есть повторы — выбирать вам'
        if t.get("edit") or t.get("clips") or t.get("audacity") or t.get("gain_db") or t.get("tempo") \
                or t.get("found_manual") or t.get("synth") or t.get("reuse") or t.get("status") not in ('ok', 'doubt'):
            return None, 'вы их уже правили или нашли вручную'
        level = auto_match(t.get("heard"), unit["text"], lang)
        if not level:
            return None, 'услышано не то, что в таблице'
        if self._auto_near_try(t, unit["text"], lang):
            return None, 'рядом похожая попытка — диктор мог поправиться'
        if not t.get("raw") or not os.path.exists(t["raw"]):
            return None, 'нет исходной записи'
        try:
            s = auto_audio(os.path.join(st["work_dir"], t["file"]))
        except Exception:
            return None, 'файл дубля не читается'
        if s["v0"] < AUTO_EDGE_MS or s["dur"] - s["v1"] < AUTO_EDGE_MS:
            return None, 'голос у самого края — может быть срезан'
        if s["pause"] > AUTO_PAUSE_MS:
            return None, 'длинная пауза внутри'
        if s["clip"]:
            return None, 'перегруз'
        return level, s

    def _auto_scan(self):
        """([(дубль, уровень, звук)], причины остальных) — по фразам таблицы, которые найдены и ещё не сохранены."""
        st = self._tts()
        saved = {u["id"] for u in self.tts_state()["units"] if u["saved"]}
        by = {}
        for t in st["takes"]:
            if t.get("unit") is not None and t["unit"] < len(st["units"]) and not t.get("rejected"):
                by.setdefault(t["unit"], []).append(t)
        good, why = [], Counter()
        for uid in sorted(by):
            u = st["units"][uid]
            if uid in saved or u["kind"] != 'phrase' or u.get("tiers"):
                continue
            level, info = self._auto_check_take(by[uid][0], u, len(by[uid]))
            if level:
                good.append((by[uid][0], level, info))
            else:
                why[info] += 1
        return good, why

    def _auto_ready(self):
        st = self._tts()
        if not st.get("work_dir") or not st["takes"]:
            return {"error": "На ленте нет дублей."}
        if getattr(self, '_tts_rec', None):
            return {"error": "Идёт запись — сначала остановите её (R)."}
        pads = self._auto_samples()
        if len(pads) < AUTO_MIN_SAMPLES:
            return {"error": f"Сначала подрежьте и сохраните сами хотя бы {AUTO_MIN_SAMPLES} фразы — по ним программа поймёт, "
                             f"сколько тишины оставлять (сейчас {len(pads)})."}
        return {"left": int(np.median([p[0] for p in pads])), "right": int(np.median([p[1] for p in pads])), "n": len(pads)}

    def tts_auto_plan(self):
        """Что можно принять — ничего не меняя."""
        pads = self._auto_ready()
        now = len(self._auto_marked())
        if pads.get("error"):
            return {**pads, "auto": now}
        good, why = self._auto_scan()
        return {"strict": sum(1 for g in good if g[1] == 'strict'), "soft": len(good), "why": why.most_common(), "pads": pads, "auto": now}

    def tts_auto_accept(self, soft=False):
        """Подрезать по образцу и сохранить уверенные. Каждая — как обычное «Сохранить», с меткой `auto_ok`."""
        if getattr(self, '_tts_auto_busy', False):
            return {"error": "Уже принимаю."}
        self._tts_auto_busy = True
        try:
            pads = self._auto_ready()
            if pads.get("error"):
                return pads
            st = self._tts()
            keep = st["takes"][st["index"]] if st.get("index", 0) < len(st["takes"]) else None
            good, _why = self._auto_scan()
            done, failed = 0, 0
            for t, level, s in good:
                i = next((k for k, x in enumerate(st["takes"]) if x is t), None)
                if (level == 'soft' and not soft) or i is None or os.path.exists(self._tts_target(st["units"][t["unit"]])):
                    continue
                a0 = self._tts_orig(t)[0]
                a, b = a0 + max(0, s["v0"] - pads["left"]), a0 + min(s["dur"], s["v1"] + pads["right"])
                try:
                    if self._tts_cut_take(t, a, b, []).get("error"):
                        failed += 1
                        continue
                    self._tts_approve_take(i)
                except Exception as e:
                    from core.auto_check import _crash_note
                    _crash_note(f'авто: дубль {t.get("chunk")} не сохранился: {e}')
                    failed += 1
                    continue
                t["auto_ok"] = [a, b]
                done += 1
                self._tts_save()
            if keep is not None:
                st["index"] = next((k for k, x in enumerate(st["takes"]) if x is keep), 0)
            self._tts_save()
            return {**self.tts_state(), "accepted": done, "failed": failed}
        finally:
            self._tts_auto_busy = False

    def _auto_marked(self):
        return [t for t in self._tts()["takes"] if t.get("auto_ok") and t.get("approved")]

    def tts_auto_undo(self):
        """Отменить автопринятие: файлы непроверенных «авто» — в «_Корзина», дубли — как нарезаны программой."""
        st = self._tts()
        n = 0
        for t in self._auto_marked():
            ed = t.get("edit") or {}
            mine = not t.get("clips") and not t.get("audacity") and [ed.get("a"), ed.get("b")] == list(t["auto_ok"]) and not ed.get("cuts")
            self.tts_unapprove(t["unit"])
            if mine:                                             # поправили руками после — правку не трогаем
                self._tts_reset_file(next(k for k, x in enumerate(st["takes"]) if x is t))
            n += 1
        self._tts_save()
        return {**self.tts_state(), "undone": n}
