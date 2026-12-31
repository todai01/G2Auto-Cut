"""Студия → «Суммы» → «Синтез»: ярусы суммы синтезируются по одному, экран и правка — как в Прослушке «только таблица».

Работа идёт по ярусам: миллионы → сотни → тысячи → тенге → сотни тысяч (`STAGES`). Каждый слушается внутри суммы:
перед ним — начальная фраза и ПЕРВЫЕ готовые значения прежних ярусов, после — первое значение следующего
(миллионы: фраза → [миллион] → «сто»; сотни: фраза «один миллион» → [сотни] → «одна тысяча»). Чего для этого ещё нет —
синтезируется само первым (`_lsum_context`). Голос — начальная фраза и её текст.

Ярус языка — свой сеанс Прослушки (`_listen_sessions['sum_ru_million']`, `ls["mode"]` = 'sum'), строки — числа словами.
Файлы — как после разбора: `<папка>/1 - 100 млн/5.wav`; «Сохранить» кладёт копию в «Финал» (`_lsum_final`) — дальше её берут
фразы с `sum`, «Сборка» и «Аудит». Настройки — в проекте: `st["sum_synth"][язык]` = {start, end, out, tail}."""
import hashlib
import os
import shutil

import webview
from pydub import AudioSegment

from core.num_words import synth_text
from core.raw_sums import RS_CAT_DIRS, rs_final_dir, rs_find_sum_dirs, rs_sum_files
from core.rsum_audit import AUD_STD, aud_words
from core.tts_sums import tier_kind
from utils.wav_io import segment_to

# ярус → (подпись, что звучит до него, что после; 'end' — конечная фраза)
STAGES = {
    'million': ('1–100 млн', (), 'hundred'),
    'hundred': ('100–900', ('million',), 'thousand'),
    'thousand': ('1–99 тыс', ('million', 'hundred'), 'hundred'),
    'tenge': ('1–100 тенге', ('million', 'hundred', 'thousand', 'hundred'), 'end'),
    'hundred_thousand': ('100–900 тыс', ('million',), 'tenge'),
}
CTX_DIR = '_контекст'


def _md5(path):
    try:
        with open(path, 'rb') as f:
            return hashlib.md5(f.read()).hexdigest()
    except OSError:
        return None


def sum_words(cat, n, lang='ru'):
    """51 тысяча → «пятьдесят одна тысяча» / «елу бір мың»."""
    return aud_words(cat, n) if lang == 'ru' else synth_text(cat, n, 'kz')


class ListenSumsMixin:

    # ---------------- настройки ----------------
    def _lsum_cfg(self, lang):
        cfg = self._tts().setdefault("sum_synth", {}).setdefault(lang, {})
        if not cfg.get("out"):
            st = self._tts()
            now = ((st.get("rsum") or {}).get('sum') or {}).get("out") if lang == 'ru' else (st.get("sum_dirs") or {}).get('sum_kz')
            if now and os.path.isdir(now):                         # куски уже есть (нарезаны) — досинтезируем недостающие туда же
                cfg["out"] = now
            elif st.get("work_dir"):
                cfg["out"] = os.path.join(st["work_dir"], 'Суммы', 'Синтез' if lang == 'ru' else 'Синтез_kz')
        return cfg

    def _lsum_phrase(self, p):
        """Начальная / конечная фраза: {uid, name, text} из таблицы или {path, text} файлом → звук или None."""
        if not p:
            return None
        try:
            if p.get("path"):
                return AudioSegment.from_file(p["path"]) if os.path.exists(p["path"]) else None
            u = next((u for u in self._tts().get("units") or [] if u["name"] == p["name"]), None)
            return self._scr_unit_sound(u["id"]) if u else None
        except Exception:
            return None

    def _lsum_options(self, lang):
        """Фразы таблицы с суммой: кусочек перед переменной и после неё (сохранены или есть дубль)."""
        st, out = self._tts(), []
        has = {t["unit"] for t in st.get("takes") or [] if t.get("unit") is not None and not t.get("rejected")}
        for ch in st.get("chains") or []:
            seq = self._scr_seq(ch) or []
            if (ch.get("lang") or 'ru') != lang or ch.get("extra"):
                continue
            for k, x in enumerate(seq):
                if "var" not in x or tier_kind(x["var"]) != 'sum' or not k or "unit" not in seq[k - 1]:
                    continue
                pick = lambda i: st["units"][seq[i]["unit"]] if 0 <= i < len(seq) and "unit" in seq[i] else None
                ok = lambda u: bool(u) and (u["id"] in has or bool(self._tts_saved_file(u)))
                a, b = pick(k - 1), pick(k + 1)
                if a and not any(o["name"] == a["name"] for o in out):
                    out.append({"name": a["name"], "text": a["text"], "ready": ok(a), "end": {"name": b["name"], "text": b["text"], "ready": ok(b)} if b else None})
        return sorted(out, key=lambda o: not o["ready"])

    def lsum_state(self, lang=None):
        """Для экрана: настройки языка, фразы таблицы с суммой, ярусы — сколько сохранено."""
        lang = lang if lang in ('ru', 'kz') else getattr(self, '_lsum_at', ('ru', None))[0]
        cfg = self._lsum_cfg(lang)
        show = lambda p: {"name": os.path.basename(p["path"]) if p.get("path") else p["name"], "text": p.get("text") or '', "ok": self._lsum_phrase(p) is not None} if p else None
        stages = []
        for cat, (label, _b, _a) in STAGES.items():
            files, fin = self._lsum_files(lang, cat), self._lsum_fin(lang, cat)
            nums = list(AUD_STD[cat])
            stages.append({"cat": cat, "label": label, "n": len(nums), "done": sum(n in fin for n in nums), "have": sum(n in files or n in fin for n in nums)})
        return {"lang": lang, "start": show(cfg.get("start")), "end": show(cfg.get("end")), "out": cfg.get("out") or '',
                "out_name": os.path.basename(os.path.normpath(cfg["out"])) if cfg.get("out") else '',
                "phrases": self._lsum_options(lang), "stages": stages, "cat": cfg.get("cat"), "around": self._lsum_around(lang, cfg.get("cat"))}

    def lsum_set(self, lang, what, value=None, text=None):
        """what: 'start' / 'end' — фраза таблицы (value — её название; конец подставляется сам) или файл (value='file', text — что в нём сказано;
        'pick' — только выбрать файл), 'out' — папка кусков, 'end' без value — убрать."""
        cfg = self._lsum_cfg(lang)
        if what == 'out':
            path = self._scr_pick(webview.FileDialog.FOLDER)
            if not path:
                return {"error": "cancel"}
            cfg["out"] = os.path.normpath(path)
        elif value == 'pick':
            path = self._scr_pick(webview.FileDialog.OPEN, file_types=('Аудио (*.wav;*.mp3;*.m4a;*.ogg;*.flac)', 'Все файлы (*.*)'))
            return {"path": path} if path else {"error": "cancel"}
        elif value and os.path.isfile(value):
            text = ' '.join(str(text or '').split())
            if what == 'start' and not text:
                return {"error": "Напишите, что сказано в начальной фразе: по ней сервис берёт голос."}
            cfg[what] = {"path": value, "text": text}
        elif value:
            o = next((o for o in self._lsum_options(lang) if (o if what == 'start' else o["end"] or {}).get("name") == value), None)
            if not o or not (o if what == 'start' else o["end"])["ready"]:
                return {"error": "У этой фразы ещё нет записи."}
            cfg[what] = {k: (o if what == 'start' else o["end"])[k] for k in ("name", "text")}
            if what == 'start':
                cfg["end"] = {k: o["end"][k] for k in ("name", "text")} if o["end"] and o["end"]["ready"] else None
        else:
            cfg[what] = None
        self._tts_save()
        return self.lsum_state(lang)

    # ---------------- файлы яруса ----------------
    def _lsum_dir(self, lang, cat):
        """Папка яруса: та, что уже есть в кусках, иначе — как у разбора."""
        out = self._lsum_cfg(lang).get("out") or ''
        return os.path.normpath((rs_find_sum_dirs(out, lang=lang).get(cat) if os.path.isdir(out) else None) or os.path.join(out, RS_CAT_DIRS[cat]))

    def _lsum_files(self, lang, cat):
        return rs_sum_files({cat: self._lsum_dir(lang, cat)}).get(cat, {})

    def _lsum_fin(self, lang, cat):
        out = self._lsum_cfg(lang).get("out")
        return rs_sum_files({cat: os.path.join(rs_final_dir(out), RS_CAT_DIRS[cat])}).get(cat, {}) if out else {}

    def _lsum_path(self, folder, stem):
        """Какой файл числа показать: поправленный здесь (или новее «Финала») — сам он, иначе из «Финала»."""
        raw, fin = os.path.join(folder, f'{stem}.wav'), self._lsum_final_of(os.path.join(folder, f'{stem}.wav'))
        if os.path.exists(raw) and (os.path.exists(self._listen_meta(raw)) or not fin or not os.path.exists(fin) or os.path.getmtime(raw) > os.path.getmtime(fin)):
            return raw
        return fin if fin and os.path.exists(fin) else None

    def _lsum_final_of(self, path):
        """Место в «Финале» для файла яруса; не ярус суммы — None (Прослушка фамилий сюда не попадает)."""
        d = self.__dict__.get('_lsum_dirs', {}).get(os.path.dirname(path))
        return os.path.join(d, os.path.basename(path)) if d else None

    def _lsum_final(self, path, on=True):
        """«Сохранить» яруса — копия в «Финал» (прежний чужой файл — в «_до_правок» рядом); on=False — отменили сохранение."""
        fin = self._lsum_final_of(path)
        if not fin:
            return
        keep = os.path.join(os.path.dirname(fin), '_до_правок', os.path.splitext(os.path.basename(fin))[0] + '_до_синтеза.wav')
        mark = self._listen_meta(path) + '.sum'                    # md5 нашей копии: чужой файл «Финала» (правка в Audacity) не затираем и не удаляем
        try:
            with open(mark, encoding='utf-8') as f:
                mine = f.read() == _md5(fin)
        except OSError:
            mine = False
        if on:
            os.makedirs(os.path.dirname(keep), exist_ok=True)
            if os.path.exists(fin) and not mine:
                n, dst = 2, keep
                while os.path.exists(dst):
                    n, dst = n + 1, f"{os.path.splitext(keep)[0]}_{n}.wav"
                shutil.copy2(fin, dst)
            tmp = os.path.join(os.path.dirname(keep), f'.tmp_{os.path.basename(fin)}')
            shutil.copyfile(path, tmp)
            os.replace(tmp, fin)
            with open(mark, 'w', encoding='utf-8') as f:
                f.write(_md5(fin))
        elif mine:
            os.remove(mark)
            if os.path.exists(keep):
                os.replace(keep, fin)
            else:
                os.remove(fin)

    # ---------------- контекст: что звучит до и после ----------------
    def _lsum_first(self, lang, cat):
        """Первое готовое значение яруса: сохранённое, нет — любое уже синтезированное. (число, путь, сохранено) или None."""
        for d, ok in ((self._lsum_fin(lang, cat), True), (self._lsum_files(lang, cat), False)):
            n = min((n for n in d if n in AUD_STD[cat]), default=None)
            if n is not None:
                return n, d[n], ok
        return None

    def _lsum_around(self, lang, cat):
        """Текст вокруг яруса — для строки над списком: {before, after}."""
        if cat not in STAGES:
            return None
        cfg = self._lsum_cfg(lang)
        word = lambda c: sum_words(c, (self._lsum_first(lang, c) or (min(AUD_STD[c]),))[0], lang)
        _l, before, after = STAGES[cat]
        return {"before": ' '.join([(cfg.get("start") or {}).get("text") or ''] + [word(c) for c in before]).strip(),
                "after": ((cfg.get("end") or {}).get("text") or '') if after == 'end' else word(after)}

    def _lsum_piece(self, lang, cat):
        got = self._lsum_first(lang, cat)
        if not got:
            return None
        _n, path, ok = got
        seg = AudioSegment.from_file(path)
        if not ok:                                                 # ещё не поправлен — края по голосу, как на дорожке
            v0, v1, _i = self._listen_voice(path)
            seg = seg[max(0, v0 - self.LISTEN_LEAD_MS):v1 + self.LISTEN_TAIL_MS]
        return seg

    def _lsum_context(self, lang, cat):
        """Начало и конец яруса — файлами `_контекст/<ярус>_начало|_конец.wav`. Возвращает ярусы, которых для них ещё нет."""
        cfg, ls = self._lsum_cfg(lang), self._listen_sessions[f'sum_{lang}_{cat}']
        _l, before, after = STAGES[cat]
        folder = os.path.join(cfg["out"], CTX_DIR)
        os.makedirs(folder, exist_ok=True)
        voice = os.path.join(folder, 'голос.wav')
        start = self._lsum_phrase(cfg.get("start"))

        def put(name, parts):
            parts = [p for p in parts if p is not None]
            path = os.path.join(folder, name)
            if not parts:
                return None
            out = segment_to(parts[0], parts[0].frame_rate, 1).set_sample_width(2)
            for p in parts[1:]:
                out += segment_to(p, out.frame_rate, 1)
            out.export(path + '.tmp', format='wav')
            with open(path + '.tmp', 'rb') as f:
                new = f.read()
            old = None
            if os.path.exists(path):
                with open(path, 'rb') as f:
                    old = f.read()
            if old == new:                                         # то же самое — волны и громкость не пересчитываем
                os.remove(path + '.tmp')
            else:
                os.replace(path + '.tmp', path)
            return path

        put('голос.wav', [start])
        own = cfg.get("voice")                                     # голос выбран отдельно («голос ✎» → «Свой образец»), иначе — начальная фраза
        ls["sample"] = own if own and os.path.exists(own["path"]) else {"path": voice, "text": cfg["start"]["text"]}
        ls["start"] = put(f'{cat}_начало.wav', [start] + [self._lsum_piece(lang, c) for c in before])
        ls["end"] = put(f'{cat}_конец.wav', [self._lsum_phrase(cfg.get("end")) if after == 'end' else self._lsum_piece(lang, after)])
        ls["pick"] = {lg: {"start": ls["start"], "end": ls["end"]} for lg in ('ru', 'kz')}
        need = list(dict.fromkeys(before + (() if after == 'end' else (after,))))
        return [c for c in need if self._lsum_first(lang, c) is None]

    # ---------------- сеанс ----------------
    def _lsum_session(self, lang, cat):
        key, cfg = f'sum_{lang}_{cat}', self._lsum_cfg(lang)
        sessions = self.__dict__.setdefault('_listen_sessions', {})
        folder = self._lsum_dir(lang, cat)
        os.makedirs(folder, exist_ok=True)
        self.__dict__.setdefault('_lsum_dirs', {})[folder] = os.path.join(rs_final_dir(cfg["out"]), RS_CAT_DIRS[cat])
        ls = sessions.get(key)
        if ls is None or ls["folder"] != folder:
            names = [sum_words(cat, n, lang) for n in AUD_STD[cat]]
            ls = sessions[key] = {"mode": 'sum', "folder": folder, "index": {}, "start": None, "end": None, "table": None, "rows": [], "pos": 0, "lang": lang,
                                  "short": True, "norm": True, "auto_on": True, "synth": {}, "phr_folder": None, "phrases": [], "pick": {"ru": {}, "kz": {}},
                                  "lang_dirs": {}, "autosynth": True, "voice": {"index": -2, "label": 'начальная фраза'},
                                  "table_names": {"ru": names, "kz": names}, "stems": {w: str(n) for w, n in zip(names, AUD_STD[cat])}, "sum": (lang, cat),
                                  "tail": (cfg.get("tail") or {}).get(cat, '.' if cat == 'tenge' and not cfg.get("end") else ',')}
            with self._listen_as(ls):
                self._listen_set_folder(folder)
        else:
            with self._listen_as(ls):
                self._listen_scan()
        return ls

    def lsum_open(self, lang='ru', cat=None):
        """Открыть ярус (нет cat — первый, где не всё сохранено): сеанс, контекст, недостающее для контекста — в синтез, авто-синтез."""
        cfg = self._lsum_cfg(lang)
        if self._lsum_phrase(cfg.get("start")) is None:
            return {"error": "Выберите начальную фразу: по ней берётся голос и слышно, как встаёт сумма."}
        if not cfg.get("out"):
            return {"error": "Выберите папку, куда складывать куски."}
        if cat not in STAGES:
            cat = next((c for c in STAGES if len(self._lsum_fin(lang, c)) < len(AUD_STD[c])), 'million')
        os.makedirs(cfg["out"], exist_ok=True)
        self.player.stop()
        if not str(getattr(self, '_listen_mode_name', 'var')).startswith('sum_'):
            self._listen_before = getattr(self, '_listen_mode_name', 'var')
        ls = self._lsum_session(lang, cat)
        cfg["cat"], self._lsum_at = cat, (lang, cat)
        self._listen_mode_name = f'sum_{lang}_{cat}'
        st = self._tts()                                           # эти куски — и есть суммы проекта: их берут фразы, «Сборка», «Аудит»
        if lang == 'kz':
            st.setdefault("sum_dirs", {})['sum_kz'] = cfg["out"]
        elif self._rsum().get("kind", 'sum') != 'date' and not self._rsum()["run"]:
            self._rsum()["out"] = cfg["out"]
            st.setdefault("rsum", {}).setdefault("sum", {})["out"] = cfg["out"]
        else:
            st.setdefault("rsum", {}).setdefault("sum", {})["out"] = cfg["out"]
        todo = next((k for k, r in enumerate(ls["rows"]) if not self._listen_row(k)["done"]), None)
        if self._listen_row(ls["pos"])["done"] and todo is not None:
            ls["pos"] = todo
        for c in self._lsum_context(lang, cat):                    # «сто» после миллионов, «один миллион» перед сотнями…
            other = self._lsum_session(lang, c)
            other["sample"], other["start"] = ls["sample"], other["start"] or ls["start"]      # голос и громкость — те же
            with self._listen_as(other):
                if (other["synth"].get(0) or {}).get("status") != 'busy':
                    self.listen_synth(0, other["rows"][0]["name"], None, take=True)
        self._listen_autosynth(ls["pos"])
        self._tts_save()
        return {"state": self.listen_state(), "sum": self.lsum_state(lang)}

    def lsum_close(self):
        """Ушли с синтеза — Прослушка снова на своём прежнем сеансе (идущий синтез доделывается и ложится в свой ярус)."""
        if str(getattr(self, '_listen_mode_name', 'var')).startswith('sum_'):
            self.player.stop()
            self._listen_mode_name = getattr(self, '_listen_before', 'var')
        return self.listen_state()

    def _lsum_done(self, ls):
        """Синтез лёг в другой ярус: если на экране ярус, которому он нужен рядом, — его начало / конец собираются заново."""
        now = self._listen_sessions.get(getattr(self, '_listen_mode_name', 'var'))
        if now is ls or not now or now["mode"] != 'sum' or ls["mode"] != 'sum' or now["sum"][0] != ls["sum"][0]:
            return
        self._lsum_context(*now["sum"])
        self._listen_push({"stage": "sumctx", "state": self.listen_state(), "sum": self.lsum_state(now["sum"][0])})

    def _lsum_tail(self, ls):
        lang, cat = ls["sum"]
        self._lsum_cfg(lang).setdefault("tail", {})[cat] = ls["tail"]
        self._tts_save()
