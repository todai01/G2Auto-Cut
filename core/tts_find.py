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
