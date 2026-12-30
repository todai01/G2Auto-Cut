"""Студия: фраза таблицы, которую распознавание не нашло («нет записи»), — найти руками в исходной записи.

Диктор читает по порядку, поэтому «Найти в исходнике» кладёт в чистый проект исходную запись (моно) С НАЧАЛА ПОСЛЕДНЕЙ
СРЕЗАННОЙ фразы перед этой и до конца; ничего не выделено. Пользователь выделяет фразу на дорожке → «Вставить
выделенное»: она становится новым дублем на ленте, а её место в исходнике запоминается (`src`) — следующий поиск
начнётся уже с неё."""
import os
import shutil
import tempfile
import time
from bisect import bisect_left
from collections import Counter

from pydub import AudioSegment

from core.tts_flow import TTS_CHUNKS_DIR, TTS_RECORDS_DIR
from utils.wav_io import export_like, segment_to, wav_layout, wav_render, wav_slice

FIND_FULL_TOL_MS = 150      # забрали столько же, сколько отправили, — значит, ничего не выделили и не вырезали
FIND_LEAD_MS = 500          # запас перед началом последней срезанной фразы
FIND_PAD_MS = 2000          # запас исходника слева и справа от выделенного: дубль — ровно выделенное, края можно вытянуть
FIND_NEAR = 12              # по скольким соседним фразам решаем, в какой записи искать


class TtsFindMixin:

    def _find_main_raw(self):
        """Исходная запись, из которой нарезана лента (самая частая у дублей)."""
        st = self._tts()
        raws = Counter(t.get("raw") for t in st["takes"]
                       if t.get("raw") and not t.get("rejected") and os.path.exists(t["raw"]))
        return raws.most_common(1)[0][0] if raws else None

    def _find_place(self, t):
        """(исходная запись, начало, конец в мс) дубля; правили в Audacity / найден руками — по запомненному `src`."""
        if t.get("src"):
            return tuple(t["src"])
        if not t.get("raw") or t.get("audacity") or t.get("found_manual") or t.get("synth"):
            return None
        rg = self._tts_take_ranges(t) or [tuple(self._tts_orig(t))]
        return t["raw"], min(r[0] for r in rg), max(r[1] for r in rg)

    def _find_prev(self, uid):
        """(исходная запись, начало последней срезанной фразы перед uid, её номер) — номер None: перед ней ничего нет.

        Дубль, стоящий в записи не по порядку таблицы (узнан не там), не в счёт: берётся самая длинная цепочка, где
        и номера фраз, и время растут."""
        st = self._tts()
        norm = lambda p: os.path.normcase(os.path.abspath(p))
        lang = self._tts_unit_lang(uid)
        placed = []
        for t in st["takes"]:
            u = t.get("unit")
            if u is None or u == uid or t.get("rejected") or self._tts_unit_lang(u) != lang:
                continue
            c = self._find_place(t)
            if c and os.path.exists(c[0]):
                placed.append((u, c[1], c[0]))
        if not placed:
            return self._find_main_raw(), 0, None
        near = sorted(placed, key=lambda x: abs(x[0] - uid))[:FIND_NEAR]
        key = Counter(norm(x[2]) for x in near).most_common(1)[0][0]
        raw = next(x[2] for x in near if norm(x[2]) == key)
        # одна фраза — не больше одного раза в цепочке: повторы идут по убыванию времени
        seq = sorted(((u, a) for u, a, r in placed if norm(r) == key), key=lambda x: (x[0], -x[1]))
        tails, ends, back = [], [], []
        for i, (_u, a) in enumerate(seq):
            k = bisect_left(tails, a)
            back.append(ends[k - 1] if k else None)
            if k == len(tails):
                tails.append(a)
                ends.append(i)
            else:
                tails[k], ends[k] = a, i
        i = ends[-1]
        while i is not None:
            if seq[i][0] < uid:
                return raw, seq[i][1], seq[i][0]
            i = back[i]
        return raw, 0, None

    def _find_locate(self, f, seg):
        """Где забранное лежит в исходнике (начало, конец в мс, сходство): тот же звук ищется кусками по 2 мин. Нет — None."""
        try:
            import numpy as np
            from core.rsum_style import locate
            from utils.wav_io import segment_to
            rate = 8000
            arr = lambda sg: np.array(segment_to(sg.set_sample_width(2).set_channels(1), rate, 1)
                                      .get_array_of_samples(), dtype=np.float64) / 32768.0
            fin, ms = arr(seg), len(seg)
            lay = wav_layout(f["raw"])
            if not lay:
                return None
            total = int(lay[2] / lay[3] * 1000 / lay[4])
            tmp = os.path.join(tempfile.gettempdir(), f"gvox_find_loc_{os.getpid()}.wav")
            best, a = None, int(f.get("cut") or 0)
            step = 120000
            while a < total:
                if not wav_slice(f["raw"], tmp, a, min(total, a + step + ms + 1000)):
                    break
                hit = locate(arr(AudioSegment.from_file(tmp)), fin)
                if hit and (best is None or hit[1] > best[1]):
                    best = (a + int(hit[0] * 1000 / rate), hit[1])
                    if hit[1] > 0.95:
                        break
                a += step
            if os.path.exists(tmp):
                os.remove(tmp)
            return (best[0], best[0] + ms, best[1]) if best and best[1] >= 0.6 else None
        except Exception:
            return None

    def _find_padded(self, f, seg, pos, dst):
        """Исходник нового дубля: запас слева + выделенное + запас справа из той же записи → сколько мс запаса слева.

        Внутри выделенного могли что-то вырезать — тогда целиком его в записи нет, и края ищутся отдельно: по началу
        и по концу. Место не нашлось — без запаса, как раньше."""
        ms, a, b = len(seg), None, None
        if pos and pos[2] >= 0.95:
            a, b = pos[0], pos[1]
        elif ms > 1200:
            head, tail = self._find_locate(f, seg[:500]), self._find_locate(f, seg[-500:])
            if head and head[2] >= 0.95:
                a = head[0]
            if tail and tail[2] >= 0.95:
                b = tail[1]
            if a is not None and b is not None and not 0 < b - a < ms + 60000:      # совпало с другим местом записи
                a = b = None
        tmp = os.path.join(tempfile.gettempdir(), f"gvox_find_mid_{os.getpid()}.wav")
        export_like(seg, tmp, f["raw"])
        left = min(a, FIND_PAD_MS) if a is not None else 0
        pieces = ([("audio", f["raw"], a - left, a)] if left else []) + [("audio", tmp, 0, ms)] + \
                 ([("audio", f["raw"], b, b + FIND_PAD_MS)] if b is not None else [])
        try:
            done = len(pieces) > 1 and wav_render(dst, pieces)
        except Exception:
            done = False
        if not done and len(pieces) > 1:                     # Audacity отдал другую частоту — запас приводится к ней
            out, side = AudioSegment.empty(), os.path.join(tempfile.gettempdir(), f"gvox_find_side_{os.getpid()}.wav")
            try:
                for _k, src, x, y in pieces:
                    if src == tmp:
                        s = seg
                    else:
                        s = AudioSegment.from_file(side) if wav_slice(src, side, x, y) else AudioSegment.from_file(src)[x:y]
                        s = segment_to(s, seg.frame_rate, seg.channels).set_sample_width(seg.sample_width)
                    if src != tmp and not len(out):
                        left = len(s)
                    out = s if not len(out) else out + s
                export_like(out, dst, f["raw"])
                done = True
            except Exception:
                done = False
        if not done:
            shutil.copy2(tmp, dst)
            left = 0
        os.remove(tmp)
        return left

    def tts_rec_map(self, i=None, uid=None):
        """Полоска исходной записи под волной: где в ней лежит дубль `i` (или где искать фразу `uid` без записи).

        {name, total, spans: [[начало, конец, сохранён, дубль]], cur: [начало, конец], after: имя предыдущей фразы}, мс."""
        st = self._tts()
        norm = lambda p: os.path.normcase(os.path.abspath(p))
        gap, after = None, ''
        if uid is not None:
            if not (0 <= uid < len(st["units"])):
                return None
            raw, start, prev = self._find_prev(uid)
        else:
            place = self._find_place(st["takes"][i]) if i is not None and 0 <= i < len(st["takes"]) else None
            raw = place[0] if place else None
        if not raw or not os.path.exists(raw):
            return None
        key, spans = norm(raw), []
        for k, t in enumerate(st["takes"]):
            c = None if t.get("rejected") else self._find_place(t)
            if c and norm(c[0]) == key:
                spans.append([int(c[1]), int(c[2]), bool(t.get("approved")), k, t.get("unit")])
        stat = os.stat(raw)
        cache = self.__dict__.setdefault("_rec_len", {})
        sig = (stat.st_size, stat.st_mtime_ns)
        if cache.get(key, (None,))[0] != sig:
            cache[key] = (sig, self._tts_raw_length(raw))
        total = cache[key][1]
        if uid is not None:
            a = 0
            if prev is not None:
                a = max((s[1] for s in spans if s[4] == prev and s[0] == start), default=int(start))
                after = st["units"][prev]["name"]
            gap = [a, min([s[0] for s in spans if s[0] >= a] + [total])]
        else:
            gap = [int(place[1]), int(place[2])]
        return {"name": os.path.basename(raw), "total": total, "cur": gap, "after": after,
                "spans": sorted(s[:4] for s in spans)}

    def tts_find_missing(self, uid):
        """Исходная запись (моно) с последней срезанной фразы перед этой и до конца — в Audacity, чистый проект."""
        st = self._tts()
        if not (0 <= uid < len(st["units"])):
            return {"error": "Нет такой фразы."}
        raw, start, prev = self._find_prev(uid)
        if not raw:
            return {"error": "Нет исходной записи: лента не нарезана из файла."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Откройте его вручную и нажмите ещё раз."}
        src = os.path.abspath(self._tts_mono_source(raw))    # моно (стерео-исходник → «<имя>_моно.wav»)
        cut = max(0, start - FIND_LEAD_MS) if prev is not None else 0
        dst = src
        if cut:
            dst = os.path.join(tempfile.gettempdir(), f"gvox_find_{os.getpid()}_{time.time_ns()}.wav")
            old, self._tts_find_tmp = getattr(self, '_tts_find_tmp', None), dst
            if old and os.path.exists(old):
                try:
                    os.remove(old)
                except OSError:
                    pass                                     # ещё занят Audacity
            if not wav_slice(src, dst, cut, 10 ** 10):
                AudioSegment.from_file(src)[cut:].export(dst, format="wav")
        sent = len(AudioSegment.from_file(dst))
        aud = self.audacity
        aud.send_command('SelectAll:')
        aud.send_command('RemoveTracks:')
        aud.send_command(f'Import2: Filename="{dst.replace(chr(92), "/")}"')
        aud.send_command('SelectNone:')
        self._tts_find = {"uid": uid, "raw": src, "main": raw, "sent": sent, "file": dst, "cut": cut}
        st["find_src"] = dict(self._tts_find)               # переживает перезапуск: запись в Audacity та же
        self._tts_save()
        return {"status": "ok", "name": st["units"][uid]["name"], "whole_s": round(sent / 1000.0, 1),
                "from_s": round(cut / 1000.0, 1), "prev": st["units"][prev]["name"] if prev is not None else ''}

    FIND_AFTER_MS = 15000       # после дубля смотрим ещё столько — там обычно повтор диктора
    FIND_BEFORE_MS = 1500

    def tts_find_in_source(self, i):
        """Дубль нашёлся, но не тот (диктор поправился и повторил — правильный повтор срезан): вся исходная запись
        (моно) в Audacity, выделено и приближено место дубля и продолжение после него — до следующей найденной фразы
        (не меньше 5 с, не больше 30 с), иначе 15 с. Дальше — «Забрать выделенное» (`tts_find_take`) новым повтором."""
        st = self._tts()
        if not (0 <= i < len(st["takes"])):
            return {"error": "Нет такого дубля."}
        t = st["takes"][i]
        if t.get("unit") is None:
            return {"error": "Дубль без фразы — сначала выберите фразу (F)."}
        place = self._find_place(t)                          # и у поправленного в Audacity / забранного руками
        raw = place[0] if place and os.path.exists(place[0]) else None
        main = raw or self._find_main_raw()
        if not main:
            return {"error": "Нет исходной записи: лента не нарезана из файла."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Откройте его вручную и нажмите ещё раз."}
        src = os.path.abspath(self._tts_mono_source(main))
        sent = len(AudioSegment.from_file(src))
        aud = self.audacity
        aud.send_command('SelectAll:')
        aud.send_command('RemoveTracks:')
        aud.send_command(f'Import2: Filename="{src.replace(chr(92), "/")}"')
        self._tts_find = {"uid": t["unit"], "raw": src, "main": main, "sent": sent, "file": src, "cut": 0}
        st["find_src"] = dict(self._tts_find)
        self._tts_save()
        out = {"status": "ok", "name": st["units"][t["unit"]]["name"], "whole_s": round(sent / 1000.0, 1), "located": False}
        if raw:
            a, b = place[1], place[2]
            nxt = [self._find_place(o) for o in st["takes"]
                   if o is not t and not o.get("rejected") and o.get("unit") is not None]
            nxt = [x[1] for x in nxt if x and x[0] == raw]
            nxt = [x for x in nxt if x > b + 300]
            end = min(min(nxt) + 1000, b + 30000) if nxt else b + self.FIND_AFTER_MS
            end = min(sent, max(end, b + 5000))
            a0 = max(0, a - self.FIND_BEFORE_MS)
            aud.send_command('SelectTracks: Track=0 Mode=Set')
            aud.send_command(f'SelectTime: Start={a0 / 1000.0:.3f} End={end / 1000.0:.3f} RelativeTo=ProjectStart')
            aud.send_command('ZoomSel:')
            out.update(located=True, from_s=round(a0 / 1000.0, 1), to_s=round(end / 1000.0, 1),
                       take_s=[round(a / 1000.0, 1), round(b / 1000.0, 1)])
            self._tts_find["sel"] = end - a0
        else:
            aud.send_command('SelectNone:')
        return out

    def _find_forget(self):
        """В Audacity ушло другое (дубль, сборка) — исходной записи там больше нет."""
        self._tts_find = None
        self._tts().pop("find_src", None)

    def _find_grab(self):
        """Выделенное на дорожке исходника → (что отправляли, звук, файл) или {"error"}."""
        # исходник отправляется в Audacity один раз — дальше любую фразу выделяют там же и забирают
        f = getattr(self, '_tts_find', None) or self._tts().get("find_src") or {}
        if not f.get("raw"):
            return {"error": "В Audacity нет исходной записи. Откройте её: «Audacity ▾ → Найти в исходнике» или, "
                             "для красной карточки, «Найти в исходнике» на её дорожке."}
        tmp = os.path.join(tempfile.gettempdir(), f"gvox_find_take_{os.getpid()}.wav")
        if os.path.exists(tmp):
            os.remove(tmp)
        aud = self.audacity
        aud.send_command(f'Export2: Filename="{tmp.replace(chr(92), "/")}" NumChannels=1')   # ничего не выделено — вся дорожка
        for _ in range(50):
            if os.path.exists(tmp) and os.path.getsize(tmp) > 44:
                break
            time.sleep(0.1)
        else:
            return {"error": "Audacity не сохранил звук (Export2)."}
        time.sleep(0.2)
        seg = AudioSegment.from_file(tmp)
        if len(seg) < 200:
            return {"error": "Забралось слишком мало — выделите фразу в Audacity."}
        if f.get("sel") and abs(len(seg) - f["sel"]) <= FIND_FULL_TOL_MS:
            return {"error": "Забрался весь подсвеченный участок. Выделите в Audacity только саму фразу и нажмите ещё раз."}
        if abs(len(seg) - f.get("sent", -10 ** 9)) <= FIND_FULL_TOL_MS:
            return {"error": "Ничего не выделено — забралась вся запись. Выделите фразу на дорожке в Audacity и нажмите ещё раз."}
        return f, seg, tmp

    def tts_find_replace(self, i):
        """«Заменить выделенным»: звук дубля i — выделенное на дорожке исходника. Прежний звук — копией в «_Корзина»;
        сохранённый файл в «Проверенных» не трогается до «Сохранить»."""
        st = self._tts()
        if not (0 <= i < len(st["takes"])):
            return {"error": "Нет такого дубля."}
        got = self._find_grab()
        if isinstance(got, dict):
            return got
        f, seg, tmp = got
        t = st["takes"][i]
        old = os.path.join(st["work_dir"], t["file"])
        if os.path.exists(old):
            keep = os.path.join(tempfile.gettempdir(), f"{os.path.splitext(os.path.basename(old))[0]}_до_замены.wav")
            shutil.copy2(old, keep)
            self._tts_trash(keep)
        pos = self._find_locate(f, seg)
        self._tts_aud_saved = None
        self._tts_take_apply_audio(i, tmp)
        for k in ("gain_db", "tempo", "ptt", "ptt_raw", "synth", "synth_of", "src"):    # всё это — про прежний звук
            t.pop(k, None)
        ms = t["ms"]
        left = self._find_padded(f, seg, pos, t["raw"])      # запас по краям: дубль — выделенное, край можно вытянуть
        t["orig"], t["start_ms"] = [left, left + ms], left
        if pos:
            t["src"] = [f.get("main") or f["raw"], *pos[:2]]
        t.update(heard='', score=1.0, status="manual", found_manual=True, approved=False, rejected=False)
        st["index"] = i
        self._tts_save()
        return {**self.tts_state(), "index": i, "ms": len(seg)}

    def tts_find_take(self, uid):
        """«Забрать выделенное»: выделенное на дорожке исходника — новым дублем фразы uid на ленте."""
        st = self._tts()
        if not (0 <= uid < len(st["units"])):
            return {"error": "Нет такой фразы."}
        got = self._find_grab()
        if isinstance(got, dict):
            return got
        f, seg, _tmp = got
        wd = st["work_dir"]
        n = max([t.get("chunk", 0) for t in st["takes"]] + [0]) + 1
        os.makedirs(os.path.join(wd, TTS_CHUNKS_DIR), exist_ok=True)
        rel = os.path.join(TTS_CHUNKS_DIR, f"{n:04d}.wav")
        export_like(seg, os.path.join(wd, rel), f["raw"])
        src = os.path.join(wd, TTS_RECORDS_DIR, f"Найдено_{n:04d}_{time.time_ns()}.wav")
        os.makedirs(os.path.dirname(src), exist_ok=True)
        ms = len(seg)
        pos = self._find_locate(f, seg)                      # место в исходнике — следующий поиск начнётся отсюда
        left = self._find_padded(f, seg, pos, src)           # запас по краям: дубль — выделенное, край можно вытянуть
        st["takes"].append({**({"src": [f.get("main") or f["raw"], *pos[:2]]} if pos else {}), "file": rel, "start_ms": left, "ms": ms, "orig": [left, left + ms], "raw": src, "heard": '',
                            "listened": False, "chunk": n, "unit": uid, "score": 1.0, "status": "manual",
                            "found_manual": True})
        st["index"] = len(st["takes"]) - 1
        self._tts_save()
        return {**self.tts_state(), "index": st["index"], "ms": ms}
