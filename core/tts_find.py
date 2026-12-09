"""Студия: фраза таблицы, которую распознавание не нашло («нет записи»), — найти руками в исходной записи.

Диктор читает по порядку, поэтому искать надо после предыдущей найденной фразы. «Найти в записи» кладёт в Audacity
исходную запись (моно) С НАЧАЛА ПРЕДЫДУЩЕЙ найденной фразы и до конца; участок от конца предыдущей (минус `FIND_PAD_MS`)
до начала следующей (плюс запас) выделен и приближен — там и искать. Выделение можно поправить. В Audacity выделяете фразу (или удаляете всё лишнее) →
«Забрать из Audacity»: выделенное (или вся дорожка) становится новым дублем этой фразы на ленте и открывается в «Сборке»."""
import os
import shutil
import tempfile
import time
from collections import Counter

from pydub import AudioSegment

from core.tts_flow import TTS_CHUNKS_DIR, TTS_RECORDS_DIR
from utils.wav_io import export_like, wav_slice

FIND_PAD_MS = 2000          # запас до конца предыдущей фразы
FIND_LEAD_MS = 500          # запас перед началом предыдущей фразы (слева запись обрезается)
FIND_FULL_TOL_MS = 150      # забрали столько же, сколько отправили, — значит, ничего не выделили и не вырезали


class TtsFindMixin:

    def _find_main_raw(self):
        """Исходная запись, из которой нарезана лента (самая частая у дублей)."""
        st = self._tts()
        raws = Counter(t.get("raw") for t in st["takes"]
                       if t.get("raw") and not t.get("rejected") and os.path.exists(t["raw"]))
        return raws.most_common(1)[0][0] if raws else None

    def _find_coords(self, t, same):
        """(начало, конец) дубля в исходной записи, мс; дубль поправлен в Audacity / найден руками — по сохранённым `src`."""
        norm = lambda p: os.path.normcase(os.path.abspath(p)) if p else ''
        if t.get("src"):
            r, a, b = t["src"]
            return (a, b) if norm(r) in same else None
        if norm(t.get("raw")) not in same:
            return None
        ranges = self._tts_take_ranges(t) or [tuple(self._tts_orig(t))]
        return min(r[0] for r in ranges), max(r[1] for r in ranges)

    def _find_locate(self, f, seg):
        """Где забранный из Audacity кусок лежит в исходнике (мс) — по корреляции около участка поиска; не нашли — None."""
        try:
            import numpy as np
            from core.rsum_style import locate
            from utils.wav_io import segment_to
            rate = 8000
            w0 = max(0, f["a"] - 120000)
            w1 = min(f["sent"], f["a"] + f["sel"] + 120000)
            win = AudioSegment.from_file(f["file"])[w0:w1]
            arr = lambda sg: np.array(segment_to(sg.set_sample_width(2).set_channels(1), rate, 1)
                                      .get_array_of_samples(), dtype=np.float64) / 32768.0
            hit = locate(arr(win), arr(seg))
            if not hit or hit[1] < 0.6:
                return None
            a = f["cut"] + w0 + int(hit[0] * 1000 / rate)
            return a, a + len(seg)
        except Exception:
            return None

    def _find_bounds(self, uid, raw):
        """(конец предыдущей найденной фразы, начало следующей, их названия) в мс исходника."""
        st = self._tts()
        prev_end = next_start = None
        self._find_prev_start = None
        prev_name = next_name = ''
        same = {os.path.normcase(os.path.abspath(p)) for p in (raw, self._tts_mono_source(raw)) if p}
        for t in st["takes"]:
            u = t.get("unit")
            if u is None or t.get("rejected"):
                continue
            c = self._find_coords(t, same)
            if not c:
                continue
            a, b = c
            if u < uid and (prev_end is None or b > prev_end):
                prev_end, prev_name = b, st["units"][u]["name"]
                self._find_prev_start = a                  # начало предыдущей найденной — отсюда режем слева
            if u > uid and (next_start is None or a < next_start):
                next_start, next_name = a, st["units"][u]["name"]
        return prev_end, next_start, prev_name, next_name

    def tts_find_missing(self, uid):
        """Исходник с конца предыдущей найденной фразы — в Audacity (чистый проект); участок до следующей найденной выделен."""
        st = self._tts()
        if not (0 <= uid < len(st["units"])):
            return {"error": "Нет такой фразы."}
        raw = self._find_main_raw()
        if not raw:
            return {"error": "Нет исходной записи: лента не нарезана из файла."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Откройте его вручную и нажмите ещё раз."}
        prev_end, next_start, prev_name, next_name = self._find_bounds(uid, raw)
        src = self._tts_mono_source(raw)                     # моно (стерео-исходник → «<имя>_моно.wav»)
        total = len(AudioSegment.from_file(src))
        # слева режем до начала ПРЕДЫДУЩЕЙ найденной фразы (с небольшим запасом), справа — до конца записи
        cut = max(0, (self._find_prev_start or 0) - FIND_LEAD_MS) if prev_end is not None else 0
        name = st["units"][uid]["name"]
        tmpd = os.path.join(tempfile.gettempdir(), f"gvox_find_{os.getpid()}")
        shutil.rmtree(tmpd, ignore_errors=True)
        os.makedirs(tmpd, exist_ok=True)
        dst = os.path.join(tmpd, f"искать_{name}.wav")
        if not wav_slice(src, dst, cut, 10 ** 10):
            AudioSegment.from_file(src)[cut:].export(dst, format="wav")
        sent = len(AudioSegment.from_file(dst))
        aud = self.audacity
        aud.send_command('SelectAll:')
        aud.send_command('RemoveTracks:')
        aud.send_command(f'Import2: Filename="{os.path.abspath(dst).replace(chr(92), "/")}"')
        # участок поиска — от конца предыдущей найденной (− запас) до начала следующей (+ запас): выделен и приближен
        a = max(0, (prev_end or 0) - FIND_PAD_MS) - cut
        b = min(sent, ((next_start + FIND_PAD_MS) - cut) if next_start is not None else a + 60000)
        a = max(0, a)
        aud.send_command('SelectTracks: Track=0 Mode=Set')
        aud.send_command(f'SelectTime: Start={a / 1000.0:.3f} End={max(a + 1000, b) / 1000.0:.3f} RelativeTo=ProjectStart')
        aud.send_command('ZoomSel:')
        self._tts_find = {"uid": uid, "raw": src, "a": a, "sent": sent, "sel": max(a + 1000, b) - a,
                          "file": dst, "cut": cut}
        return {"status": "ok", "from_ms": a + cut, "to_ms": b + cut, "cut_ms": cut, "total_s": round(total / 1000.0, 1), "prev": prev_name, "next": next_name,
                "gap_s": round((b - a) / 1000.0, 1), "whole_s": round(sent / 1000.0, 1), "name": name}

    def tts_find_take(self, uid):
        """«Забрать из Audacity»: выделенное (или всё, что осталось на дорожке) — новым дублем фразы uid на ленте."""
        st = self._tts()
        f = getattr(self, '_tts_find', None) or {}
        if f.get("uid") != uid:
            return {"error": "В Audacity сейчас не эта фраза — сначала «Найти в записи»."}
        tmp = os.path.join(tempfile.gettempdir(), f"gvox_find_take_{os.getpid()}.wav")
        if os.path.exists(tmp):
            os.remove(tmp)
        aud = self.audacity
        aud.send_command(f'Export2: Filename="{tmp.replace(chr(92), "/")}" NumChannels=1')   # выделенное; ничего не выделено — вся дорожка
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
        if abs(len(seg) - f.get("sent", -10 ** 9)) <= FIND_FULL_TOL_MS:
            return {"error": "Забралась вся запись. Выделите в Audacity только фразу (или удалите всё лишнее) и нажмите ещё раз."}
        if abs(len(seg) - f.get("sel", -10 ** 9)) <= FIND_FULL_TOL_MS:
            return {"error": "Забрался весь участок поиска. Выделите в Audacity только саму фразу и нажмите ещё раз."}
        wd = st["work_dir"]
        n = max([t.get("chunk", 0) for t in st["takes"]] + [0]) + 1
        os.makedirs(os.path.join(wd, TTS_CHUNKS_DIR), exist_ok=True)
        rel = os.path.join(TTS_CHUNKS_DIR, f"{n:04d}.wav")
        export_like(seg, os.path.join(wd, rel), f["raw"])
        src = os.path.join(wd, TTS_RECORDS_DIR, f"Найдено_{n:04d}_{time.time_ns()}.wav")
        os.makedirs(os.path.dirname(src), exist_ok=True)
        shutil.copy2(os.path.join(wd, rel), src)
        ms = len(seg)
        pos = self._find_locate(f, seg)                       # координаты в исходнике — для поиска следующих «нет записи»
        st["takes"].append({**({"src": [f["raw"], pos[0], pos[1]]} if pos else {}),"file": rel, "start_ms": 0, "ms": ms, "orig": [0, ms], "raw": src, "heard": '',
                            "listened": False, "chunk": n, "unit": uid, "score": 1.0, "status": "manual",
                            "found_manual": True})
        st["index"] = len(st["takes"]) - 1
        self._tts_save()
        return {**self.tts_state(), "index": st["index"], "ms": ms}
