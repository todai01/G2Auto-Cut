"""Студия: суммы и даты внутри фраз. Переменная вида `sum` — не одна запись, а сборка из ярусов: миллионы · сотни · тысячи · сотни ·
тенге (дата — день · месяц · год). Куски — из «Разбора записи сумм» (в Студии — раздел «Суммы»): поправленные («Финал»), нет — сырые.

`tts_sums_open` — раздел «Суммы»: какая запись, таблица и папка кусков выбраны, помнит проект (`st["rsum"][вид]`).
Значение такой переменной — список чисел по слотам (`[1, 100, 1, 100, 1]` — «1 101 101»); номер — готовая комбинация `sum_nth`."""
import os
import re

import webview
from pydub import AudioSegment

from core.raw_sums import RS_DATE_CATS, RS_FINAL_DIR, rs_final_dirs, rs_final_migrate, rs_find_sum_dirs, rs_prev_out, rs_sum_files
from core.rsum_asm import CTOR_SLOTS
from core.tts_flow import OUT_SPEECH_DB, TTS_VALUES_DIR
from core.var_phrases import VP_JOIN_MS
from utils.wav_io import segment_to

TIERS = 'tiers:'                                 # st["var_samples"][имя] = 'tiers:sum' — «собирать из ярусов» выбрано вручную
KEEP = ("audio", "table", "out", "ctx_start", "ctx_end")
_SUM = re.compile(r'(^|[\W_])(sum|summ|summa|сумма?|amount)([\W_\d]|$)', re.I)
_DATE = re.compile(r'(^|[\W_])(date|data|дата)([\W_\d]|$)', re.I)
DATE_LABELS = {'day': 'день', 'month': 'месяц', 'year': 'год'}


def tier_kind(name):
    """Переменная собирается из ярусов? По названию: `sum`, `summa_dolga`, `sum_ru` → 'sum', `date_end` → 'date', прочие — None."""
    return 'sum' if _SUM.search(name) else 'date' if _DATE.search(name) else None


def tier_folder(folder, lang):
    """Папка кусков → {класс: {число: путь}}, {класс: {числа из «Финала»}}, есть ли деление «сырое / Финал». Внутри может быть ru / kz."""
    if not folder or not os.path.isdir(folder):
        return {}, {}, False
    own = os.path.join(folder, lang)
    folder = own if os.path.isdir(own) else folder
    rs_final_migrate(folder)
    files = {c: dict(d) for c, d in rs_sum_files(rs_find_sum_dirs(folder, lang=lang)).items()}
    fin = rs_sum_files(rs_final_dirs(folder))
    for c, d in fin.items():
        files.setdefault(c, {}).update(d)
    parsed = os.path.isdir(os.path.join(folder, RS_FINAL_DIR)) or os.path.exists(os.path.join(folder, 'разбор.json'))
    return files, {c: set(d) for c, d in fin.items()}, parsed


def tier_slots(kind, files):
    """[(класс, подпись)] — слоты конструктора, для которых вообще есть куски своего вида."""
    if kind == 'sum':
        return list(CTOR_SLOTS) if any(c in files for c, _l in CTOR_SLOTS) or 'hundred_thousand' in files else []
    out = []
    for cl in RS_DATE_CATS:
        key = next((c for c in files if c.endswith('|' + cl)), None)
        if key:
            out.append((key, DATE_LABELS[cl]))
    return out


def sum_nth(slots, n):
    """n-я готовая комбинация: в каждом слоте n-е число класса («1 101 101», «2 202 202»…), ноль — только если больше ничего нет."""
    out = []
    for s in slots:
        nums = [x for x in s["nums"] if x] or s["nums"]
        out.append(nums[int(n or 0) % len(nums)] if nums else None)
    return out


class TtsSumsMixin:

    # ---------------- раздел «Суммы» ----------------
    def _sums_keep(self):
        """Что выбрано в разделе «Суммы» — в проект Студии (пишем, только если поменялось)."""
        st, rs = self._tts(), self._rsum()
        if not st.get("work_dir") or getattr(self, '_sums_wd', None) != st["work_dir"]:
            return
        now = {k: rs.get(k) for k in KEEP}
        keep, kind = st.setdefault("rsum", {}), rs.get("kind") or 'sum'
        if any(now.values()) and keep.get(kind) != now or keep.get("kind") != kind:
            if any(now.values()):
                keep[kind] = now
            keep["kind"] = kind
            self._tts_save()

    def tts_sums_open(self, kind=None):
        """Вход в раздел «Суммы» (kind — переключили «Суммы / Даты»): возвращает выбранное в проекте раньше."""
        st, rs = self._tts(), self._rsum()
        keep = st.get("rsum") or {}
        kind = kind if kind in ('sum', 'date') else keep.get("kind") or rs.get("kind") or 'sum'
        same = getattr(self, '_sums_wd', None) == st.get("work_dir")
        if rs["run"]:                                              # разбор идёт — ничего под ним не меняем
            return {**self.rsum_state(), "busy": kind != (rs.get("kind") or 'sum')}
        if same:
            self._sums_keep()
        if not same or kind != (rs.get("kind") or 'sum'):
            old = (st.get("rsum") or {}).get(kind)
            if old or kind != (rs.get("kind") or 'sum'):
                rs.update({k: None for k in KEEP}, tdata=None, result=None, msg='', info={}, started=None, ended=None, stage=None)
                rs.pop("paused", None)
            rs["kind"] = kind
            old = {k: v if v and os.path.exists(v) else None for k, v in (old or {}).items()}
            if old.get("table"):
                self.rsum_load_table(old["table"])
            rs.update(old)
            rs["out"] = old.get("out") or rs.get("out") or rs_prev_out(rs.get("audio"))
        self._sums_wd = st.get("work_dir")
        self._sums_keep()
        return self.rsum_state()

    def tts_sums_keep(self):
        self._sums_keep()
        return True

    # ---------------- переменная из ярусов ----------------
    def _sum_kind(self, name):
        """'sum' / 'date' — переменная собирается из ярусов; None — обычная (своя запись или папка записей)."""
        own = (self._tts().get("var_samples") or {}).get(name)
        if str(own or '').startswith(TIERS):
            return own[len(TIERS):]
        kind = tier_kind(name)
        if own and os.path.exists(own):                            # выбрана своя папка: из ярусов, только если внутри классы
            files = {}
            if os.path.isdir(own):
                files = next((f for f in (tier_folder(own, lg)[0] for lg in ('ru', 'kz')) if f), {})
            return next((k for k in ('sum', 'date') if tier_slots(k, files)), None) if files else None
        return None if own == '' else kind

    def _sum_folders(self, name, kind, lang):
        """Где искать куски, по порядку: своя папка переменной · папка языка · раздел «Суммы» (RU) · «Значения» проекта."""
        st = self._tts()
        own = (st.get("var_samples") or {}).get(name) or ''
        out = [own] if own and not own.startswith(TIERS) and os.path.isdir(own) else []
        out.append((st.get("sum_dirs") or {}).get(f'{kind}_{lang}'))
        if lang == 'ru':
            out.append(((st.get("rsum") or {}).get(kind) or {}).get("out"))
        if st.get("work_dir"):
            vals = os.path.join(st["work_dir"], TTS_VALUES_DIR)
            out += [os.path.join(vals, name), os.path.join(vals, f'{kind}_{lang}')]
        return [p for p in out if p and os.path.isdir(p)]

    def _sum_info(self, name, lang):
        """{kind, folder, files, slots} — из чего собирается значение; кусков нет — slots пуст."""
        kind = self._sum_kind(name)
        if not kind:
            return None
        for p in self._sum_folders(name, kind, lang):
            files, fin, parsed = tier_folder(p, lang)
            slots = tier_slots(kind, files)
            if slots:
                out = []
                for c, lab in slots:
                    nums = sorted(files.get(c) or {}, key=lambda n: (n == 0, n))
                    out.append({"cat": c, "label": lab, "nums": nums, "raw": [n for n in nums if n not in fin.get(c, ())] if parsed else []})
                cats = {c for c, _l in slots} | ({'hundred_thousand'} if kind == 'sum' else set())
                have = sum(len(files.get(c) or {}) for c in cats)
                return {"kind": kind, "folder": p, "files": files, "slots": out, "have": have,
                        "ready": sum(len(fin.get(c, ())) for c in cats) if parsed else have}
        return {"kind": kind, "folder": None, "files": {}, "slots": [], "have": 0, "ready": 0}

    def _sum_public(self, name):
        """Для экрана: слоты и готовность по языкам (без путей)."""
        out = {}
        for lg in ('ru', 'kz'):
            i = self._sum_info(name, lg)
            if not i:
                return None
            out["kind"] = i["kind"]
            out[lg] = {"slots": i["slots"], "have": i["have"], "ready": i["ready"], "folder": os.path.basename(os.path.normpath(i["folder"])) if i["folder"] else ''}
        return out

    def _sum_seq(self, info, parts):
        """Слоты → [(класс, число)] в порядке звучания: «сотни» без тысяч за ними — кусок «сто тысяч», а не «сто»."""
        parts = list(parts) + [None] * len(info["slots"])
        got = [(s["cat"], int(v)) if v not in (None, '') else None for s, v in zip(info["slots"], parts)]
        if info["kind"] == 'sum' and got[1] and not got[2]:
            got[1] = ('hundred_thousand', got[1][1])
        return [x for x in got if x]

    def _sum_sound(self, name, lang, value):
        """Звук собранного значения: куски подряд через ту же паузу, что и вся фраза. Чего-то нет — звучит остальное."""
        info = self._sum_info(name, lang)
        if not info or not info["slots"]:
            return None
        parts = value if isinstance(value, (list, tuple)) else sum_nth(info["slots"], value)
        out = None
        for cat, n in self._sum_seq(info, parts):
            path = (info["files"].get(cat) or {}).get(n)
            try:
                s = AudioSegment.from_file(path) if path else None
            except Exception:
                s = None
            if s is None:
                continue
            out = segment_to(s, s.frame_rate, 1) if out is None else \
                out + AudioSegment.silent(VP_JOIN_MS, frame_rate=out.frame_rate) + segment_to(s, out.frame_rate, 1)
        db = self._tts_speech_db(out) if out is not None else None
        return out if db is None else out.apply_gain(min(OUT_SPEECH_DB - db, -1.0 - out.max_dBFS))

    def tts_sum_folder(self, name, lang):
        """Папка готовых кусков этого языка (например, казахские суммы): «1 - 100 млн», «100 - 900»… или «million_kz»…"""
        kind = self._sum_kind(name) or 'sum'
        path = self._scr_pick(webview.FileDialog.FOLDER)
        if not path:
            return {"error": "cancel"}
        if not tier_slots(kind, tier_folder(path, lang)[0]):
            return {"error": "В этой папке нет папок дат («Дни», «Месяцы», «Годы»)." if kind == 'date' else
                    "В этой папке нет кусков сумм: нужны папки «1 - 100 млн», «100 - 900», «1 - 99 тыс», «100 - 900 тыс», «1 - 100 тенге» с файлами-числами."}
        self._tts().setdefault("sum_dirs", {})[f'{kind}_{lang}'] = os.path.normpath(path)
        self._scr_keep()
        return self.tts_var_samples()

    def tts_sum_play(self, name, lang, value):
        """Одно собранное значение — послушать отдельно от фразы."""
        s = self._sum_sound(name, lang, value)
        if s is None:
            return {"playing": False, "error": "Для этой суммы нет кусков."}
        self._tts_mark_listened()
        return self._tts_play_temp(s)
