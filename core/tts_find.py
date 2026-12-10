"""Студия: фраза таблицы, которую распознавание не нашло («нет записи»), — найти руками в исходной записи.

«Найти в записи» кладёт в Audacity (чистый проект) ВСЮ исходную запись в моно, ничего не выделяя. Пользователь выделяет
фразу на дорожке → «Забрать из Audacity»: выделенное становится новым дублем этой фразы на ленте и открывается в «Сборке»
(ничего не выделено — забралась вся запись — ошибка)."""
import os
import shutil
import tempfile
import time
from collections import Counter

from pydub import AudioSegment

from core.tts_flow import TTS_CHUNKS_DIR, TTS_RECORDS_DIR
from utils.wav_io import export_like

FIND_FULL_TOL_MS = 150      # забрали столько же, сколько отправили, — значит, ничего не выделили и не вырезали


class TtsFindMixin:

    def _find_main_raw(self):
        """Исходная запись, из которой нарезана лента (самая частая у дублей)."""
        st = self._tts()
        raws = Counter(t.get("raw") for t in st["takes"]
                       if t.get("raw") and not t.get("rejected") and os.path.exists(t["raw"]))
        return raws.most_common(1)[0][0] if raws else None

    def tts_find_missing(self, uid):
        """Вся исходная запись (моно) — в Audacity, чистый проект; фразу выделяет пользователь."""
        st = self._tts()
        if not (0 <= uid < len(st["units"])):
            return {"error": "Нет такой фразы."}
        raw = self._find_main_raw()
        if not raw:
            return {"error": "Нет исходной записи: лента не нарезана из файла."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Откройте его вручную и нажмите ещё раз."}
        src = self._tts_mono_source(raw)                     # моно (стерео-исходник → «<имя>_моно.wav»)
        name = st["units"][uid]["name"]
        # вся исходная запись как есть: пользователь сам выделяет фразу на дорожке
        dst = os.path.abspath(src)
        sent = len(AudioSegment.from_file(dst))
        aud = self.audacity
        aud.send_command('SelectAll:')
        aud.send_command('RemoveTracks:')
        aud.send_command(f'Import2: Filename="{dst.replace(chr(92), "/")}"')
        aud.send_command('SelectNone:')
        self._tts_find = {"uid": uid, "raw": src, "sent": sent, "file": dst, "cut": 0}
        st["find_src"] = dict(self._tts_find)               # переживает перезапуск: запись в Audacity та же
        self._tts_save()
        return {"status": "ok", "name": name, "whole_s": round(sent / 1000.0, 1)}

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
        raw = t.get("raw") if t.get("raw") and os.path.exists(t["raw"]) and not t.get("audacity") \
            and not t.get("found_manual") and not t.get("synth") else None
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
        self._tts_find = {"uid": t["unit"], "raw": src, "sent": sent, "file": src, "cut": 0}
        st["find_src"] = dict(self._tts_find)
        self._tts_save()
        out = {"status": "ok", "name": st["units"][t["unit"]]["name"], "whole_s": round(sent / 1000.0, 1), "located": False}
        if raw:
            rg = self._tts_take_ranges(t) or [tuple(self._tts_orig(t))]
            a, b = min(x[0] for x in rg), max(x[1] for x in rg)
            nxt = [min(y[0] for y in (self._tts_take_ranges(o) or [tuple(self._tts_orig(o))]))
                   for o in st["takes"] if o is not t and o.get("raw") == raw and not o.get("rejected") and o.get("unit") is not None]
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

    def tts_find_take(self, uid):
        """«Забрать из Audacity»: выделенное (или всё, что осталось на дорожке) — новым дублем фразы uid на ленте."""
        st = self._tts()
        # исходник отправляется в Audacity один раз — дальше любую фразу «нет записи» выделяют там же и забирают
        f = getattr(self, '_tts_find', None) or st.get("find_src") or {}
        if not f.get("raw"):
            return {"error": "Сначала «Найти в записи» — исходная запись откроется в Audacity (один раз для всех фраз)."}
        if not (0 <= uid < len(st["units"])):
            return {"error": "Нет такой фразы."}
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
        if f.get("sel") and abs(len(seg) - f["sel"]) <= FIND_FULL_TOL_MS:
            return {"error": "Забрался весь подсвеченный участок. Выделите в Audacity только правильный повтор фразы и нажмите ещё раз."}
        if abs(len(seg) - f.get("sent", -10 ** 9)) <= FIND_FULL_TOL_MS:
            return {"error": "Ничего не выделено — забралась вся запись. Выделите фразу на дорожке в Audacity и нажмите ещё раз."}
        wd = st["work_dir"]
        n = max([t.get("chunk", 0) for t in st["takes"]] + [0]) + 1
        os.makedirs(os.path.join(wd, TTS_CHUNKS_DIR), exist_ok=True)
        rel = os.path.join(TTS_CHUNKS_DIR, f"{n:04d}.wav")
        export_like(seg, os.path.join(wd, rel), f["raw"])
        src = os.path.join(wd, TTS_RECORDS_DIR, f"Найдено_{n:04d}_{time.time_ns()}.wav")
        os.makedirs(os.path.dirname(src), exist_ok=True)
        shutil.copy2(os.path.join(wd, rel), src)
        ms = len(seg)
        st["takes"].append({"file": rel, "start_ms": 0, "ms": ms, "orig": [0, ms], "raw": src, "heard": '',
                            "listened": False, "chunk": n, "unit": uid, "score": 1.0, "status": "manual",
                            "found_manual": True})
        st["index"] = len(st["takes"]) - 1
        self._tts_save()
        return {**self.tts_state(), "index": st["index"], "ms": ms}
