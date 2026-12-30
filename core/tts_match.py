"""Студия: второй, мягкий проход сверки записи с таблицей — жёлтые «проверить» вместо красных «нет записи».

Первый проход (`align_stream`) берёт только уверенное: начало и конец фразы на месте, совпадение от 0,75. Здесь — фразы,
которые он не нашёл: ищем их в речи, оставшейся без фразы. На своём месте (между соседними найденными — диктор читает по
порядку) хватает и слабого сходства. Всё найденное — «doubt»: решает человек."""
import re
from bisect import bisect_left

import numpy as np

from core.auto_check import _lat_to_cyr, _norm, _ratio

SOFT_ANY = 0.62            # похоже, но не на своём месте
SOFT_PLACE = 0.45          # на своём месте между соседними фразами
SOFT_ONLY = 0.33           # на своём месте потерялась ровно одна фраза, и речи там примерно столько же
SOFT_SHORT = (0.80, 0.62)  # то же для фраз из 1–3 слов
TRY_SIZES = 5              # в скольких из них примеряем окна разной длины
TRY_PLACES = 14            # сколько лучших мест проверяем точно (отбор — по общим парам букв, быстро)


def spoken_text(text, lang=None):
    """Текст фразы словами: «20 минут» → «двадцать минут» — распознавание и таблица пишут числа по-разному."""
    text = str(text or '')
    if not re.search(r'\d', text):
        return text
    from core.tts_live import spell_digits
    return ' '.join(w[0].strip() for w in spell_digits([(' ' + w, 0.0, 0.0) for w in text.split()], lang or 'ru'))


def _anchors(found):
    """Найденные по порядку: самая длинная цепочка, где растут и место в записи, и номер фразы → [(номер, i, j)]."""
    seq = sorted(((f["i"], f["j"], f["unit"]) for f in found))
    tails, ends, back = [], [], []
    for n, (_i, _j, u) in enumerate(seq):
        k = bisect_left(tails, u)
        back.append(ends[k - 1] if k else None)
        if k == len(tails):
            tails.append(u)
            ends.append(n)
        else:
            tails[k], ends[k] = u, n
    out, n = [], ends[-1] if ends else None
    while n is not None:
        out.append((seq[n][2], seq[n][0], seq[n][1]))
        n = back[n]
    return out[::-1]


class _Pairs:
    """Быстрый отбор мест: сколько пар букв фразы есть в окне потока (нарастающие суммы — все окна разом)."""

    def __init__(self, wn):
        self.at = np.zeros(len(wn) + 1, dtype=np.int64)       # начало слова в сплошной строке без пробелов
        flat = [w.replace(' ', '') for w in wn]
        self.at[1:] = np.cumsum([len(w) for w in flat])
        c = np.array([ord(ch) & 63 for ch in ''.join(flat)] or [0], dtype=np.int64)
        self.pairs = c[:-1] * 64 + c[1:] if len(c) > 1 else np.zeros(1, dtype=np.int64)

    def score(self, text, starts, n):
        """Доля пар букв фразы в окнах из n слов с каждого места starts."""
        c = np.array([ord(ch) & 63 for ch in text], dtype=np.int64)
        if len(c) < 2:
            return np.ones(len(starts))
        known = np.zeros(4096, dtype=np.int64)
        known[c[:-1] * 64 + c[1:]] = 1
        total = np.concatenate(([0], np.cumsum(known[self.pairs])))
        a = np.minimum(self.at[starts], len(total) - 1)
        b = np.clip(self.at[np.minimum(starts + n, len(self.at) - 1)] - 1, a, len(total) - 1)
        return (total[b] - total[a]) / max(1, len(c) - 1)


def align_soft(words, units, found, note=None):
    """words — [(слово, начало, конец, № куска)], found — первый проход → дополнительные находки в том же виде.
    Занятые слова не трогаем, фразу ищем один раз, повторов не ищем. note(сделано, всего) — ход."""
    have = {f["unit"] for f in found}
    miss = []
    for u in units:
        t = _lat_to_cyr(_norm(spoken_text(u["text"], u.get("lang")))) if u["id"] not in have else ''
        if t:
            miss.append((u["id"], t, t.split()))
    if not miss or not words:
        return []
    wn = [_lat_to_cyr(_norm(w[0])) for w in words]
    busy = [False] * len(wn)
    for f in found:
        for x in range(f["i"], f["j"]):
            busy[x] = True
    run_end, e = [0] * len(wn), len(wn)                      # до какого слова можно тянуть окно, не задев занятое
    for x in range(len(wn) - 1, -1, -1):
        if busy[x]:
            e = x
        run_end[x] = e
    index, room = _Pairs(wn), np.array([not b for b in busy])
    chain = _anchors(found)
    nums = [c[0] for c in chain]
    ids = [m[0] for m in miss]
    cands = []
    for step, (uid, t, tw) in enumerate(miss):
        if note:
            note(step, len(miss))
        n, k, flat = len(tw), bisect_left(nums, uid), t.replace(' ', '')
        lo, hi = chain[k - 1][2] if k else 0, chain[k][1] if k < len(chain) else len(wn)
        free = [x for x in range(lo, hi) if not busy[x]] if chain else []
        lone = 0 < k < len(chain) and sum(nums[k - 1] < m < nums[k] for m in ids) == 1
        any_, place = (SOFT_ANY, SOFT_PLACE) if n > 3 else SOFT_SHORT
        sizes = sorted({max(1, n + d) for d in (-(n // 3), -(n // 6), -1, 0, 1, n // 6, n // 3)})
        in_place = lambda i, j: bool(chain) and lo <= i and j <= hi
        soft = SOFT_ONLY if lone and n > 3 and 0.6 <= len(free) / n <= 1.7 else place
        # лучшие места — на своём участке и по всей записи; точное сравнение — только для них
        every = np.flatnonzero(room)
        near = [np.array(free, dtype=np.int64)] if free else []
        rough = []
        for zone, least in [(z, 0.12) for z in near] + [(every, 0.35)]:
            if not len(zone):
                continue
            q = index.score(flat, zone, n)
            top = np.argsort(-q, kind='stable')[:TRY_PLACES * 3]
            rough += [(q[x], int(zone[x])) for x in top if q[x] >= least]
        picked = {}
        for _q, i in rough:
            if i not in picked:
                j = min(i + n, run_end[i])
                picked[i] = _ratio(' '.join(wn[i:j]), t) + (0.1 if in_place(i, j) else 0)
        rough = [(sc, i) for i, sc in picked.items() if sc >= SOFT_ONLY - 0.12]
        best = []
        for _s, i in sorted(rough, reverse=True)[:TRY_SIZES]:
            for size in sizes:
                j = i + size
                if j > run_end[i]:
                    break
                sc, here = _ratio(' '.join(wn[i:j]), t), in_place(i, j)
                if sc >= (soft if here else any_):
                    best.append((sc + (0.1 if here else 0), sc, uid, i, j))
        cands += sorted(best, reverse=True)[:40]
    out, done = [], set()
    for _w, sc, uid, i, j in sorted(cands, key=lambda c: (-c[0], c[2])):
        if uid in done or any(busy[i:j]):
            continue
        # распознано криво — границы тоже примерные: пара лишних слов до паузы, скорее всего, той же фразы
        spare = max(2, (j - i) // 4)
        while i > 0 and not busy[i - 1] and words[i - 1][3] == words[i][3] and spare:
            i, spare = i - 1, spare - 1
        while j < len(wn) and not busy[j] and words[j][3] == words[j - 1][3] and spare:
            j, spare = j + 1, spare - 1
        done.add(uid)
        for x in range(i, j):
            busy[x] = True
        out.append({"unit": uid, "score": round(sc, 3), "i": i, "j": j, "status": 'doubt'})
    return out


class TtsMatchMixin:

    def tts_rematch(self):
        """Уже распознанный проект: фразы «нет записи» — подобрать среди дублей без фразы (по услышанному тексту).
        Распознавать заново не нужно, остальные дубли не меняются. Подобранное — «проверить»."""
        from core.tts_flow import align_stream, text_lang
        if self._tts_job_error():
            return self._tts_job_error()
        st = self._tts()
        units = st["units"]
        have = {t["unit"] for t in st["takes"] if t.get("unit") is not None and not t.get("rejected")}
        need = [u for u in units if u["kind"] in ('phrase', 'piece') and u.get("role") != 'var' and u["id"] not in have
                and not (st.get("work_dir") and self._tts_saved_file(u))]
        order = sorted((t for t in st["takes"] if not t.get("rejected") and t.get("heard") and not t.get("synth")),
                       key=lambda t: (str(t.get("raw") or ''), t.get("start_ms") or 0))
        got = 0
        for lg in sorted({self._tts_unit_lang(u["id"]) for u in need}):
            words, known, loose = [], [], {}
            for t in order:
                tl = self._tts_take_lang(t) or text_lang(t["heard"]) or lg
                if tl != lg:
                    continue
                a = len(words)
                words += [(w, 0.0, 0.0, len(loose) + len(known)) for w in spoken_text(t["heard"], lg).split()]
                if t.get("unit") is None:
                    loose[(a, len(words))] = t
                else:
                    known.append({"unit": t["unit"], "i": a, "j": len(words)})
            mine = [u for u in need if self._tts_unit_lang(u["id"]) == lg]
            for (a, b), t in loose.items():                   # целый дубль — уверенно
                f = next((f for f in align_stream(words[a:b], mine) if (f["j"] - f["i"]) >= 0.6 * (b - a)), None)
                if f and f["unit"] not in have:
                    t.update(unit=f["unit"], score=f["score"], status='doubt', rematch=True)
                    have.add(f["unit"])
                    known.append({"unit": f["unit"], "i": a, "j": b})
                    got += 1
            mine = [u for u in mine if u["id"] not in have]
            for f in align_soft(words, mine, known):
                hit = next((t for (a, b), t in loose.items() if t.get("unit") is None
                            and min(b, f["j"]) - max(a, f["i"]) >= 0.6 * max(b - a, f["j"] - f["i"])), None)
                if hit:
                    hit.update(unit=f["unit"], score=f["score"], status='doubt', rematch=True)
                    have.add(f["unit"])
                    got += 1
        if got:
            self._tts_save()
        return {**self.tts_state(), "matched": got}
