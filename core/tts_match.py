"""Студия: второй, мягкий проход сверки записи с таблицей — жёлтые «проверить» вместо красных «нет записи».

Первый проход (`align_stream`) берёт только уверенное: начало и конец фразы на месте, совпадение от 0,75. Здесь — фразы,
которые он не нашёл: ищем их в речи, оставшейся без фразы. На своём месте (между соседними найденными — диктор читает по
порядку) хватает и слабого сходства. Всё найденное — «doubt»: решает человек."""
import re
from bisect import bisect_left
from difflib import SequenceMatcher

from core.auto_check import _lat_to_cyr, _norm, _ratio

SOFT_ANY = 0.62            # похоже, но не на своём месте
SOFT_PLACE = 0.45          # на своём месте между соседними фразами
SOFT_ONLY = 0.33           # на своём месте потерялась ровно одна фраза, и речи там примерно столько же
SOFT_SHORT = (0.80, 0.62)  # то же для фраз из 1–3 слов
GAP_WORDS = 300            # промежуток между соседними длиннее — перебираем только по общим словам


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


def align_soft(words, units, found):
    """words — [(слово, начало, конец, № куска)], found — первый проход → дополнительные находки в том же виде.
    Занятые слова не трогаем, фразу ищем один раз, повторов не ищем."""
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
    heads = {}
    for x, w in enumerate(wn):
        if not busy[x] and len(w) > 3:
            heads.setdefault(w[:4], []).append(x)
    chain = _anchors(found)
    nums = [c[0] for c in chain]
    ids = [m[0] for m in miss]
    cands = []
    for uid, t, tw in miss:
        n, k, flat = len(tw), bisect_left(nums, uid), t.replace(' ', '')
        lo, hi = chain[k - 1][2] if k else 0, chain[k][1] if k < len(chain) else len(wn)
        free = [x for x in range(lo, hi) if not busy[x]] if chain else []
        lone = 0 < k < len(chain) and sum(nums[k - 1] < m < nums[k] for m in ids) == 1
        any_, place = (SOFT_ANY, SOFT_PLACE) if n > 3 else SOFT_SHORT
        starts = set(free) if len(free) <= GAP_WORDS else set()
        for q, w in enumerate(tw):                           # по общим словам — по всей записи
            starts.update(x - q + d for x in heads.get(w[:4], ()) for d in (-1, 0, 1)) if len(w) > 3 else None
        sizes = sorted({max(1, n + d) for d in (-(n // 3), -(n // 6), -1, 0, 1, n // 6, n // 3)})
        in_place = lambda i, j: bool(chain) and lo <= i and j <= hi
        soft = SOFT_ONLY if lone and n > 3 and 0.6 <= len(free) / n <= 1.7 else place
        # сначала окно обычной длины в каждом месте, потом разная длина — только в лучших местах
        rough = []
        for i in starts:
            if 0 <= i < len(wn) and not busy[i]:
                j = min(i + n, run_end[i])
                sm = SequenceMatcher(None, ''.join(wn[i:j]).replace(' ', ''), flat, autojunk=False)
                need = (soft if in_place(i, j) else any_) - 0.12
                if sm.real_quick_ratio() >= need and sm.quick_ratio() >= need:
                    sc = sm.ratio()
                    if sc >= need:
                        rough.append((sc + (0.1 if in_place(i, j) else 0), i))
        best = []
        for _s, i in sorted(rough, reverse=True)[:12]:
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
