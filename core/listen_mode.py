"""«Прослушка переменных»: готовая папка с записями значений (имена и т.п.),
начальная и конечная фраза, таблица названий. Для строки таблицы ищем запись
по имени (не по порядку), слушаем её между концом начала и началом
продолжения — как в суфлёре, правим (края, вырез, громкость, темп) и при
необходимости синтезируем заново через сервис синтеза (готовый голос).

Правка пишется в исходный файл; исходник — один раз в «_до_правок/» рядом
(как в аудите), его можно вернуть."""
import json
import os
import re
import shutil
import tempfile
import threading
import time
import unicodedata
from collections import OrderedDict

import webview
from pydub import AudioSegment

from core.voice_trim import voice_span
from utils.wav_io import segment_like, segment_to
from core.tts_synth import _SynthWorker, clean_wav, synth_collect, preset_pick, SYNTH_PRESET_SEL, SYNTH_SEL, SYNTH_LANG_INDEX, SYNTH_PRESET_VOICES

LISTEN_EXTS = ('.wav', '.mp3', '.ogg', '.flac', '.m4a')
LISTEN_SKIP_DIRS = {'_до_правок', '_синтез'}
LISTEN_SYNTH_DIR = '_синтез'
_LISTEN_PLAY_LOCK = threading.Lock()
_LISTEN_PLAY = {"n": 0, "file": None}      # номер последнего запроса «играть» и его временный файл
LISTEN_TPL_FILE = '.gvox_listen_tpl.json'       # шаблон срезки — в папке записей
LISTEN_FLAG_FILE = '.gvox_listen_flags.json'    # «исправить потом» — названия строк
LISTEN_LANG_DIRS = {'ru': 'ru', 'rus': 'ru', 'рус': 'ru', 'русский': 'ru',
                    'kz': 'kz', 'kk': 'kz', 'kaz': 'kz', 'каз': 'kz', 'қаз': 'kz', 'казахский': 'kz'}
LISTEN_HEADER_WORDS = {'имя', 'имена', 'name', 'names', 'переменная', 'переменные', 'значение', 'значения',
                       'фио', 'название', 'названия'}


def listen_norm(name):
    """Имя для поиска: без регистра, ё=е, без пробелов/знаков/расширения."""
    s = os.path.splitext(str(name or '').strip())[0] if re.search(r'\.(wav|mp3|ogg|flac|m4a)$', str(name or ''), re.I) \
        else str(name or '').strip()
    s = unicodedata.normalize('NFC', s).replace('İ', 'i').replace('ı', 'i')       # турецкие İ / ı / I — одна буква для поиска
    return re.sub(r'[\W_]+', '', s.lower().replace('ё', 'е'))


def listen_tr_title(name):
    """Турецкое имя для синтеза: «AYTUNÇ» → «Aytunç», «KADIR» → «Kadır» (I → ı, İ → i), «ÖZKAN KIRANÇ» → «Özkan Kıranç».
    Смешанный регистр («McDonald») не трогаем."""
    s = str(name or '')
    if not (s.isupper() or s.islower()):
        return s

    def word(m):
        w = m.group(0)
        head = {'i': 'İ', 'ı': 'I'}.get(w[0], w[0].upper())
        return head + w[1:].replace('I', 'ı').replace('İ', 'i').lower()
    return re.sub(r"[^\s\-'’]+", word, s)


def listen_is_turkish(names):
    """Турецкие имена: латиница с буквами, которых нет в других языках сервиса (ğ ş ı İ), кириллицы почти нет."""
    names = [str(n) for n in names if n]
    if not names:
        return False
    cyr = sum(1 for n in names if re.search(r'[а-яёәғқңөұүһі]', n.lower()))
    if cyr > len(names) * 0.2:
        return False
    return sum(1 for n in names if re.search('[ğşıİĞŞ]', n)) >= min(3, len(names))


_NUM_WORDS = {}
for _n, _ws in enumerate((
        'ноль нуль нөл', 'один одна одно одну бір', 'два две екі', 'три үш', 'четыре төрт', 'пять бес', 'шесть алты', 'семь жеті',
        'восемь сегіз', 'девять тоғыз', 'десять он', 'одиннадцать', 'двенадцать', 'тринадцать', 'четырнадцать', 'пятнадцать',
        'шестнадцать', 'семнадцать', 'восемнадцать', 'девятнадцать')):
    _NUM_WORDS.update({w: _n for w in _ws.split()})
for _n, _ws in zip(range(20, 100, 10), ('двадцать жиырма', 'тридцать отыз', 'сорок қырық', 'пятьдесят елу', 'шестьдесят алпыс',
                                        'семьдесят жетпіс', 'восемьдесят сексен', 'девяносто тоқсан')):
    _NUM_WORDS.update({w: _n for w in _ws.split()})
_NUM_WORDS.update({'сто': 100, 'двести': 200, 'триста': 300, 'четыреста': 400, 'пятьсот': 500, 'шестьсот': 600,
                   'семьсот': 700, 'восемьсот': 800, 'девятьсот': 900})
_NUM_THOUSAND = {'тысяча', 'тысячи', 'тысяч', 'тысячу', 'мың'}


def listen_num(name):
    """Число в названии: «одно опоздание» → 1, «двадцать два опоздания» → 22, «бір кешігу» → 1, «3 опоздания» → 3.
    Остальные слова пропускаем. Чисел нет — None."""
    total = cur = 0
    found = False
    for tok in re.findall(r'\w+', str(name or '').lower().replace('ё', 'е')):
        if tok.isdigit():
            cur, found = cur + int(tok), True
        elif tok in _NUM_WORDS:
            cur, found = cur + _NUM_WORDS[tok], True
        elif tok == 'жүз':
            cur, found = (cur or 1) * 100, True
        elif tok in _NUM_THOUSAND:
            total, cur, found = total + (cur or 1) * 1000, 0, True
    return str(total + cur) if found else None


def listen_num_name(name):
    """Число вместо названия — только для названий без латиницы («одно опоздание», «бір рет»):
    у марок («AUDI 80», «BMW X5») цифры — часть названия, файл называется как марка."""
    return None if re.search(r'[A-Za-z]', str(name or '')) else listen_num(name)


def listen_keys(name):
    """Ключи поиска записи: имя как есть, затем число из названия («одно опоздание» → «1»)."""
    n = listen_num_name(name)
    return [listen_norm(name)] + ([n] if n else [])


def listen_stem(name):
    """Имя файла для строки: число, если оно есть в названии, иначе само название."""
    return listen_num_name(name) or re.sub(r'[\\/:*?"<>|]+', '_', str(name or '')).strip()


def listen_lang_of(path, base):
    """Язык по подпапке внутри base: …/ru/… → ru, …/kz/… → kz; иначе None."""
    try:
        parts = os.path.relpath(path, base).split(os.sep)[:-1]
    except ValueError:
        return None
    for d in parts:
        if d.lower() in LISTEN_LANG_DIRS:
            return LISTEN_LANG_DIRS[d.lower()]
    for d in parts:                                      # «ru_mark», «Фразы_kz» — язык словом в имени папки
        lg = listen_dir_lang(d)
        if lg:
            return lg
    return None


def listen_dir_lang(name):
    """Язык папки по имени: «ru», «kz», «ru_mark», «Фразы_kz»; «uni_mark» и прочие — None (общая для обоих)."""
    n = str(name or '').lower()
    if n in LISTEN_LANG_DIRS:
        return LISTEN_LANG_DIRS[n]
    langs = {LISTEN_LANG_DIRS[t] for t in re.split(r'[\W_]+', n) if t in LISTEN_LANG_DIRS}
    return langs.pop() if len(langs) == 1 else None


def listen_lang_root(path):
    """Выбрали саму папку языка (…/raw_var/ru) — берём родителя, если рядом есть и другой язык:
    тогда тумблер RU / KZ находит и kz."""
    path = os.path.normpath(path)
    lang = listen_dir_lang(os.path.basename(path))
    parent = os.path.dirname(path)
    if lang and parent and os.path.isdir(parent):
        try:
            sib = [d for d in os.listdir(parent) if os.path.isdir(os.path.join(parent, d))
                   and listen_dir_lang(d) not in (None, lang)]
        except OSError:
            sib = []
        if sib:
            return parent
    return path


class ListenMixin:
    LISTEN_CTX_MS = 2500          # сколько конца начала и начала продолжения звучит рядом с переменной
    LISTEN_CACHE = 24             # сколько декодированных записей / волн держать в памяти
    LISTEN_LEAD_MS = 40           # без шаблона: тишины до голоса
    LISTEN_TAIL_MS = 60           # и после

    def _ls(self):
        """Состояние Прослушки текущего режима. Два независимых сеанса: «var» — переменные (начало + имя + конец),
        «phrase» — полные фразы (текст из таблицы + запись); у каждого своя папка, таблица и позиция."""
        mode = getattr(self, '_listen_mode_name', 'var')
        sessions = self.__dict__.setdefault('_listen_sessions', {})
        ls = sessions.get(mode)
        if ls is None:
            ls = sessions[mode] = {"mode": mode, "folder": None, "index": {}, "start": None, "end": None, "table": None,
                                   "rows": [], "pos": 0, "lang": "ru", "short": True, "norm": True, "auto_on": True, "synth": {},
                                   "phr_folder": None, "phrases": [], "pick": {"ru": {}, "kz": {}}, "lang_dirs": {},
                                   "tr": False, "grid": None, "grid_meta": None}
        return ls

    def listen_mode(self, mode=None):
        """Режим Прослушки: 'var' — переменные, 'phrase' — полные фразы. Каждый помнит свою папку и таблицу."""
        if mode in ('var', 'phrase'):
            self.player.stop()
            self._listen_mode_name = mode
        return self.listen_state()

    # ---------------- папка, фразы, таблица ----------------
    def _listen_scan(self):
        ls = self._ls()
        index, lang_dirs = {}, {}
        for root, dirs, files in os.walk(ls["folder"] or ''):
            dirs[:] = [d for d in dirs if d not in LISTEN_SKIP_DIRS and not d.startswith('_дубли') and not d.endswith('_финал')]
            lg = listen_lang_of(os.path.join(root, '_'), ls["folder"])
            if lg and lg not in lang_dirs and LISTEN_LANG_DIRS.get(os.path.basename(root).lower(), lg) == lg:
                lang_dirs[lg] = root
            for f in sorted(files):
                if f.lower().endswith(LISTEN_EXTS):
                    index.setdefault(listen_norm(f), []).append(os.path.join(root, f))
        ls["index"], ls["lang_dirs"] = index, lang_dirs
        self._listen_match()

    def _listen_hits(self, name, lang=None):
        """Записи строки: по имени, нет — по числу из названия. Папка разделена на ru / kz — только свой язык."""
        ls = self._ls()
        for key in listen_keys(name):
            hits = ls["index"].get(key, [])
            if lang:
                hits = [h for h in hits if listen_lang_of(h, ls["folder"]) in (lang, None)]
                hits.sort(key=lambda h: listen_lang_of(h, ls["folder"]) != lang)   # своя папка языка — раньше общей
            if hits:
                return hits
        return []

    def listen_setup_assembly(self, phr_dir, start, end, folder):
        """«Сборка переменной» из Студии: начало и конец — отмеченные файлы из «Фразы_Переменные»,
        записи значений — выбранная папка; строки — файлы этой папки (таблицу можно загрузить потом)."""
        self._listen_mode_name = 'var'
        r = self._listen_load_phrases(phr_dir)
        if r.get("error"):
            return r
        ls = self._ls()
        for lang in ('ru', 'kz'):                          # пара одна на оба языка
            ls["pick"][lang] = {k: v for k, v in (("start", start), ("end", end)) if v}
        self._listen_apply_pick()
        self._listen_set_folder(folder)
        if not ls["index"]:
            return {"error": "В папке переменных нет аудиофайлов (.wav, .mp3…)."}
        natural = lambda x: [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', x)]
        names = sorted({os.path.splitext(os.path.basename(p))[0] for paths in ls["index"].values() for p in paths}, key=natural)
        ls["table"], ls["table_names"] = None, {"ru": names, "kz": names}
        ls["grid"], ls["grid_meta"], ls["tr"] = None, None, listen_is_turkish(names)
        ls["rows"], ls["pos"], ls["synth"] = [], 0, {}
        self._listen_match()
        return self.listen_state()

    def _listen_base(self):
        """Таблица целиком: [(название RU, название KZ)] — общий порядок строк."""
        names = self._ls().get("table_names") or {}
        ru = names.get("ru") or []
        kz = names.get("kz") or ru
        return [(ru[k], kz[k] if k < len(kz) else ru[k]) for k in range(len(ru))]

    def _listen_kind(self, ru, kz):
        """'uni' — универсал: в названии нет цифр и записей в папках ru / kz нет (лежит в общей или её нет совсем);
        'lang' — своя у каждого языка. Папка не разделена на ru / kz — делить не на что (всё 'lang')."""
        ls = self._ls()
        if not ls["lang_dirs"] or ls["mode"] == 'phrase' or ls.get("tr"):      # фразы и турецкие имена — универсалов нет
            return 'lang'
        if any(re.search(r'\d', x) or listen_num(x) for x in (ru, kz)):
            return 'lang'
        for x in (ru, kz):
            for key in listen_keys(x):
                if any(listen_lang_of(h, ls["folder"]) in ('ru', 'kz') for h in ls["index"].get(key, [])):
                    return 'lang'
        return 'uni'

    def _listen_match(self):
        """Строки текущего вида (RU / KZ — без универсалов, УНИВ — только они) и их записи.
        Текущая строка (по номеру в таблице) остаётся, если есть в новом виде — название при смене языка не теряется."""
        ls = self._ls()
        base = self._listen_base()
        if not base:
            return
        old = ls["rows"]
        cur = old[ls["pos"]].get("base") if old and 0 <= ls["pos"] < len(old) else None
        old_synth = {r.get("base"): ls["synth"][i] for i, r in enumerate(old) if i in ls["synth"]}
        lang, split = ls["lang"], bool(ls["lang_dirs"]) and not ls.get("tr")
        meta = ls.get("grid_meta") or []
        kinds = ls["kinds"] = [self._listen_kind(ru, kz) for ru, kz in base]
        rows, synth = [], {}
        for k, (ru, kz) in enumerate(base):
            if split and (kinds[k] == 'uni') != (lang == 'uni'):
                continue
            name = kz if lang == 'kz' else ru
            hits = self._listen_hits(name, lang if split and lang != 'uni' else None)
            if k in old_synth:
                synth[len(rows)] = old_synth[k]
            texts = ls.get("texts") or {}
            text = (texts.get('kz' if lang == 'kz' else 'ru') or [])
            rows.append({"name": name, "path": hits[0] if hits else None, "dups": max(0, len(hits) - 1), "base": k,
                         "text": text[k] if k < len(text) else None,
                         "gr": meta[k][0] if k < len(meta) else None, "gc": meta[k][1] if k < len(meta) else None})
        ls["rows"], ls["synth"] = rows, synth
        ls["pos"] = next((i for i, r in enumerate(rows) if r["base"] == cur), min(ls["pos"], max(0, len(rows) - 1)))

    def listen_totals(self):
        """Счётчик по всей таблице: проверено / строк — по RU, KZ, универсалам и вместе."""
        ls = self._ls()
        base, split = self._listen_base(), bool(ls["lang_dirs"]) and not ls.get("tr")
        kinds = ls.get("kinds") or ['lang'] * len(base)
        out = {"ru": [0, 0, 0], "kz": [0, 0, 0], "uni": [0, 0, 0]}       # проверено, найдено, строк
        for k, (ru, kz) in enumerate(base):
            views = ('uni',) if kinds[k] == 'uni' and split else ('ru',) if ls.get("tr") else ('ru', 'kz')
            for v in views:
                hits = self._listen_hits(kz if v == 'kz' else ru, v if split and v != 'uni' else None)
                p = hits[0] if hits else None
                o = out[v]
                o[2] += 1
                if p:
                    o[1] += 1
                    if os.path.exists(self._listen_meta(p)):
                        o[0] += 1
        out["all"] = [sum(out[v][i] for v in ('ru', 'kz', 'uni')) for i in range(3)]
        return out

    def listen_pick_folder(self):
        picked = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
        if not picked:
            return {"error": "cancel"}
        self._listen_set_folder(picked if isinstance(picked, str) else picked[0])
        ls = self._ls()
        if not ls["index"]:
            return {"error": "В этой папке нет аудиофайлов (.wav, .mp3…).", "state": self.listen_state()}
        return self.listen_state()

    def listen_pick_output(self):
        """Режим «записей нет, только таблица»: папка, куда лягут синтезированные имена (может быть пустой / новой).
        Аудио в ней не требуется; синтез сохраняется как обычная запись («<имя>.wav») и дальше правится как запись."""
        picked = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
        if not picked:
            return {"error": "cancel"}
        path = picked if isinstance(picked, str) else picked[0]
        if not os.path.isdir(path):
            return {"error": "Папка не найдена."}
        self._listen_set_folder(path)
        self._ls()["qmark"] = True                  # имена синтезируются с «?» (флажок можно снять на панели синтеза)
        self._ls()["autosynth"] = True              # и сами, по мере прослушки (флажок «авто-синтез» на панели синтеза)
        return self.listen_state()

    def _listen_set_folder(self, path):
        ls = self._ls()
        ls["folder"] = listen_lang_root(path)
        ls["tpl"], ls["flags"] = None, set()
        try:
            with open(os.path.join(ls["folder"], LISTEN_TPL_FILE), 'r', encoding='utf-8') as f:
                ls["tpl"] = json.load(f)
        except (OSError, ValueError):
            pass
        try:
            with open(os.path.join(ls["folder"], LISTEN_FLAG_FILE), 'r', encoding='utf-8') as f:
                ls["flags"] = set(json.load(f))
        except (OSError, ValueError, TypeError):
            pass
        self._listen_scan()

    # Начало и конец — из папки кусочков («Фразы_Переменные», внутри ru / kz):
    # пара своя для каждого языка, тумблер RU / KZ переключает и её.
    def listen_pick_phrases(self):
        picked = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
        if not picked:
            return {"error": "cancel"}
        r = self._listen_load_phrases(picked if isinstance(picked, str) else picked[0])
        return r if r.get("error") else self.listen_state()

    def _listen_load_phrases(self, path):
        ls = self._ls()
        base = listen_lang_root(path)
        items = []
        for root, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in LISTEN_SKIP_DIRS)
            for f in sorted(files):
                if f.lower().endswith(LISTEN_EXTS):
                    p = os.path.join(root, f)
                    items.append({"path": p, "name": os.path.splitext(f)[0],
                                  "rel": os.path.relpath(p, base).replace(os.sep, '/'), "lang": listen_lang_of(p, base)})
        if not items:
            return {"error": "В этой папке нет аудиофайлов (.wav, .mp3…).", "state": self.listen_state()}
        ls["phr_folder"], ls["phrases"] = base, items
        keep = {p["path"] for p in items}
        for lang in ls["pick"]:
            ls["pick"][lang] = {w: v for w, v in ls["pick"][lang].items() if v in keep}
        self._listen_apply_pick()
        return {"ok": True}

    def listen_set_phrase(self, which, path, lang=None):
        """Отметить кусочек как начало / конец (path=None — снять) для языка lang."""
        ls = self._ls()
        lang = lang if lang in ('ru', 'kz') else ('ru' if ls["lang"] == 'uni' else ls["lang"])
        if which not in ('start', 'end'):
            return {"error": "Не то поле."}
        if path:
            for w in ('start', 'end'):                         # один кусок — не и начало, и конец
                if ls["pick"][lang].get(w) == path:
                    ls["pick"][lang].pop(w)
            ls["pick"][lang][which] = path
        else:
            ls["pick"][lang].pop(which, None)
        if path:                                               # то же по имени в папке другого языка — сразу (если там ещё не выбрано)
            other = 'kz' if lang == 'ru' else 'ru'
            me = next((x for x in ls["phrases"] if x["path"] == path), None)
            twin = next((x for x in ls["phrases"] if me and x["lang"] == other and listen_norm(x["name"]) == listen_norm(me["name"])), None)
            if twin and which not in ls["pick"][other] and ls["pick"][other].get("start" if which == "end" else "end") != twin["path"]:
                ls["pick"][other][which] = twin["path"]
        self._listen_apply_pick()
        return self.listen_state()

    def listen_phrase_play(self, path):
        if not path or not os.path.exists(path):
            return {"error": "Файл не найден."}
        self.player.stop()
        self.player.play(path)
        return {"playing": True, "duration": len(AudioSegment.from_file(path)) / 1000.0}

    def _listen_apply_pick(self):
        ls = self._ls()
        cur = ls["pick"].get('ru' if ls["lang"] == 'uni' else ls["lang"], {})
        ls["start"], ls["end"] = cur.get("start"), cur.get("end")

    def listen_pick_table(self):
        picked = webview.windows[0].create_file_dialog(
            webview.FileDialog.OPEN, file_types=('Excel (*.xlsx)', 'Все файлы (*.*)'))
        if not picked:
            return {"error": "cancel"}
        return self._listen_load_table(picked if isinstance(picked, str) else picked[0])

    def _listen_load_table(self, path):
        ls = self._ls()
        texts, skipped, grid = None, 0, None
        try:
            if ls["mode"] == 'phrase':
                by_lang, texts, col, skipped = self._listen_read_phrases(path)
            else:
                grid = self._listen_read_grid(path)
                if grid:                                                  # несколько столбцов с именами — по строкам, слева направо
                    by_lang = {"ru": grid["names"], "kz": grid["names"]}
                    col = ' · '.join(grid["labels"])
                else:
                    by_lang, col = self._listen_read_table(path)
        except Exception as e:
            return {"error": f"Не удалось прочитать таблицу: {e}"}
        if not by_lang or not by_lang.get("ru"):
            return {"error": "В таблице не нашлось фраз с названиями файлов." if ls["mode"] == 'phrase'
                    else "В таблице не нашлось названий."}
        ls["table"], ls["table_names"], ls["texts"] = path, by_lang, texts
        ls["grid"] = {"heads": grid["heads"], "labels": grid["labels"], "n": len(grid["heads"])} if grid else None
        ls["grid_meta"] = grid["meta"] if grid else None
        ls["tr"] = ls["mode"] != 'phrase' and listen_is_turkish(by_lang["ru"])
        if ls["tr"] and not ls.get("voice"):                              # турецкие имена — турецкий голос сервиса по умолчанию
            tv = next(((i, l) for i, l in SYNTH_PRESET_VOICES if 'турец' in l.lower()), None)
            if tv:
                ls["voice"] = {"index": tv[0], "label": tv[1]}
        ls["rows"], ls["pos"], ls["synth"] = [], 0, {}
        self._listen_match()
        return {**self.listen_state(), "column": col, "skipped": skipped, "dups": grid["dups"] if grid else 0}

    def _listen_read_grid(self, path):
        """Таблица с несколькими столбцами имён («<firstname>», «<surname>», «<patronymic>» …): имена идут по строкам —
        слева направо, потом следующая строка. Повтор имени (в любом столбце) остаётся один раз — первым. Это только для
        турецких имён: у остальных таблиц берётся один столбец, как раньше. Нет такой шапки — None.
        → {"names", "meta": [(строка листа, номер столбца)], "heads", "labels", "dups"}"""
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for ws in wb.worksheets:
                grid = [list(r) for r in ws.iter_rows(values_only=True)]
                for hi, row in enumerate(grid[:3]):
                    heads = [(c, str(v).strip()) for c, v in enumerate(row) if v is not None and str(v).strip()]
                    if len(heads) < 2 or not all(re.fullmatch(r'<[^<>]+>', h) for _c, h in heads) \
                            or any(self._listen_col_lang(h, []) for _c, h in heads):
                        continue
                    items = []
                    for r in range(hi + 1, len(grid)):
                        for gc, (c, _h) in enumerate(heads):
                            v = grid[r][c] if c < len(grid[r]) else None
                            v = str(v).strip() if v is not None else ''
                            if v and not v.isdigit():
                                items.append((v, r + 1, gc))
                    if not listen_is_turkish([v for v, _r, _c in items]):
                        continue
                    seen, names, meta, dups = set(), [], [], 0
                    for v, r, gc in items:
                        key = listen_norm(v)
                        if not key or key in seen:
                            dups += 1
                            continue
                        seen.add(key)
                        names.append(v)
                        meta.append((r, gc))
                    names_ru = {'firstname': 'Имя', 'surname': 'Фамилия', 'patronymic': 'Отчество', 'lastname': 'Фамилия',
                                'middlename': 'Отчество', 'name': 'Имя'}
                    tags = [h.strip('<> ').lower() for _c, h in heads]
                    return {"names": names, "meta": meta, "heads": [h for _c, h in heads], "dups": dups,
                            "labels": [names_ru.get(t, t) for t in tags]}
        finally:
            wb.close()
        return None

    # ---------------- разбивка имён между сотрудниками ----------------
    LISTEN_PART_TABLE, LISTEN_PART_META = 'имена.xlsx', 'часть.json'

    def listen_split_info(self):
        """Сколько имён в загруженной таблице и сколько человек предлагаем (≈ по 400 имён на человека)."""
        n = len(self._listen_base())
        if not n:
            return {"error": "Таблица с именами не загружена."}
        return {"total": n, "suggest": max(1, min(n, -(-n // 400)))}

    @staticmethod
    def listen_split_sizes(total, people):
        """Поровну: остаток по одному — первым частям."""
        people = max(1, min(int(people), max(1, total)))
        base, extra = divmod(total, people)
        return [base + (1 if i < extra else 0) for i in range(people)]

    def listen_split_make(self, people):
        """people — имена тех, кто будет работать (по порядку частей). Выбирается папка, внутри — по папке на человека
        «01_Имя»: своя таблица имён («имена.xlsx») и «часть.json»; рядом — общая «Разбивка.xlsx». Сами аудио не создаются."""
        import time as _t
        import openpyxl
        base = self._listen_base()
        if not base:
            return {"error": "Таблица с именами не загружена."}
        who = [str(p or '').strip() for p in (people or [])]
        if not who or any(not w for w in who):
            return {"error": "Впишите имя каждого, кто будет работать."}
        picked = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
        if not picked:
            return {"error": "cancel"}
        root = picked if isinstance(picked, str) else picked[0]
        sizes = self.listen_split_sizes(len(base), len(who))
        if len(sizes) != len(who):
            return {"error": f"Людей больше, чем имён ({len(base)})."}
        bilingual = any(ru != kz for ru, kz in base)
        parts, pos = [], 0
        for i, (nm, size) in enumerate(zip(who, sizes), 1):
            safe = re.sub(r'[\\/:*?"<>|]+', '_', nm).strip(' .') or str(i)
            folder = os.path.join(root, f"{i:02d}_{safe}")
            if os.path.exists(os.path.join(folder, self.LISTEN_PART_TABLE)):
                return {"error": f"В «{os.path.basename(folder)}» уже есть часть — выберите другую папку или удалите старую."}
            os.makedirs(folder, exist_ok=True)
            chunk = base[pos:pos + size]
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = 'Имена'
            gmeta, grid = self._ls().get("grid_meta"), self._ls().get("grid")
            if grid and gmeta:                                   # таблица в несколько столбцов: каждое имя — в своём столбце, строки сохраняются
                ws.append(grid["heads"])
                cur, line = None, None
                for (ru, _kz), (gr, gc) in zip(chunk, gmeta[pos:pos + size]):
                    if gr != cur:
                        if line:
                            ws.append(line)
                        cur, line = gr, [None] * grid["n"]
                    line[gc] = ru
                if line:
                    ws.append(line)
            else:
                ws.append(['ru', 'kz'] if bilingual else ['Имя'])
                for ru, kz in chunk:
                    ws.append([ru, kz] if bilingual else [ru])
            tmp = os.path.join(folder, self.LISTEN_PART_TABLE + '.part.xlsx')
            wb.save(tmp)
            os.replace(tmp, os.path.join(folder, self.LISTEN_PART_TABLE))
            meta = {"who": nm, "part": i, "of": len(who), "n": size, "from": pos + 1, "to": pos + size, "total": len(base),
                    "created": _t.strftime('%Y-%m-%d %H:%M')}
            with open(os.path.join(folder, self.LISTEN_PART_META), 'w', encoding='utf-8') as f:
                json.dump(meta, f, ensure_ascii=False, indent=1)
            parts.append({**meta, "folder": folder})
            pos += size
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'Разбивка'
        ws.append(['Часть', 'Кто', 'Имён', 'С №', 'По №', 'Папка'])
        for p_ in parts:
            ws.append([p_["part"], p_["who"], p_["n"], p_["from"], p_["to"], os.path.basename(p_["folder"])])
        wb.save(os.path.join(root, 'Разбивка.xlsx'))
        return {"ok": True, "root": root, "parts": parts}

    def listen_open_part(self):
        """Сотрудник открывает свою часть: папку «01_Имя» из разбивки — таблица и папка результата берутся из неё."""
        picked = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
        if not picked:
            return {"error": "cancel"}
        folder = picked if isinstance(picked, str) else picked[0]
        table = os.path.join(folder, self.LISTEN_PART_TABLE)
        if not os.path.isfile(table):
            return {"error": "В этой папке нет «имена.xlsx» — выберите папку своей части (например, «01_Иван»), которую сделала разбивка."}
        meta = {}
        try:
            with open(os.path.join(folder, self.LISTEN_PART_META), 'r', encoding='utf-8') as f:
                meta = json.load(f)
        except (OSError, ValueError):
            pass
        r = self._listen_load_table(table)
        if r.get("error"):
            return r
        self._listen_set_folder(folder)
        ls = self._ls()
        ls["qmark"], ls["autosynth"] = True, True
        return {**self.listen_state(), "part": meta, "column": r.get("column")}

    def _listen_read_phrases(self, path):
        """Таблица фраз: на листе с шапкой <phrase> / <name_phrase> (и _ru / _kz) — текст и название файла; без шапки —
        колонка A текст, B название файла (как в Студии). Возвращает ({"ru": названия, "kz": названия},
        {"ru": тексты, "kz": тексты}, подпись листа, сколько строк без названия или без текста пропущено)."""
        import openpyxl
        from core.tts_flow import _tag, _text_tag, _name_tag, _AUTO_HEAD_WORDS
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        best = None
        sfx = lambda t: {'ru': 'ru', 'kz': 'kz', 'kk': 'kz'}.get(t.rsplit('_', 1)[-1])      # None — общая колонка
        for ws in wb.worksheets:
            grid = [list(r) for r in ws.iter_rows(values_only=True)]
            cols, first = {"text": {}, "name": {}}, 0
            for i, row in enumerate(grid):
                tags = [_tag(v) for v in row]
                if any(t and (_text_tag(t) or _name_tag(t)) for t in tags):
                    for c, t in enumerate(tags):
                        if t and _text_tag(t):
                            cols["text"].setdefault(sfx(t), c)
                        elif t and _name_tag(t):
                            cols["name"].setdefault(sfx(t), c)
                    first = i + 1
                    break
            if not (cols["text"] and cols["name"]):
                cols = {"text": {None: 0}, "name": {None: 1}}                               # без шапки: A — текст, B — название
                a0 = str(grid[0][0] if grid and grid[0] and grid[0][0] is not None else '').strip().lower() if grid else ''
                first = 1 if a0 in _AUTO_HEAD_WORDS else 0
            cell = lambda r, c: str(r[c]).strip() if c is not None and c < len(r) and r[c] is not None else ''
            pick = lambda d, lang: d.get(lang, d.get(None, next(iter(d.values()), None)))
            data, skipped = [], 0
            for row in grid[first:]:
                nm = {l: cell(row, pick(cols["name"], l)) for l in ('ru', 'kz')}
                tx = {l: cell(row, cols["text"].get(l, cols["text"].get(None))) for l in ('ru', 'kz')}
                if not any(nm.values()) and not any(tx.values()):
                    continue                                                                 # пустая строка
                nm = {l: nm[l] or nm['ru' if l == 'kz' else 'kz'] for l in nm}               # название одно на оба языка
                if not nm['ru'] or not any(tx.values()):
                    skipped += 1
                    continue
                data.append((nm, tx))
            if data and (best is None or len(data) > len(best[0])):
                best = (data, ws.title, skipped)
        wb.close()
        if not best:
            return {}, {}, None, 0
        data, title, skipped = best
        names = {l: [d[0][l] for d in data] for l in ('ru', 'kz')}
        texts = {l: [d[1][l] for d in data] for l in ('ru', 'kz')}
        return names, texts, title, skipped

    @staticmethod
    def _listen_col_lang(head, vals):
        """Язык колонки: по шапке (<kz_late>, «KZ», «рус»…), иначе по тексту (казахские буквы — kz)."""
        for tok in re.split(r'[\W_]+', (head or '').lower()):
            if tok in LISTEN_LANG_DIRS:
                return LISTEN_LANG_DIRS[tok]
        vals = [v for v in vals if v]
        if not vals:
            return None
        kz = sum(1 for v in vals if re.search(r'[әғқңөұүһі]', v.lower()))
        if kz >= max(1, len(vals) * 0.3):
            return 'kz'
        ru = sum(1 for v in vals if re.search(r'[а-яё]', v.lower()))
        return 'ru' if ru >= len(vals) * 0.5 else None

    def _listen_read_table(self, path):
        """Названия из таблицы: колонка, где больше всего совпадений с папкой (если папки ещё нет —
        первая заполненная); шапку («Имя», «<name>») пропускаем. Есть колонки на двух языках
        (бір рет / одно опоздание) — запоминаем обе: тумблер RU / KZ показывает свою.
        Возвращает ({"ru": [...], "kz": [...]}, подпись колонки)."""
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        index = self._ls()["index"]
        cands = []
        for ws in wb.worksheets:
            grid = [list(r) for r in ws.iter_rows(values_only=True)]
            ncol = max((len(r) for r in grid), default=0)
            for c in range(ncol):
                col = {i: str(r[c]).strip() for i, r in enumerate(grid)
                       if c < len(r) and r[c] is not None and str(r[c]).strip()}
                if not col:
                    continue
                first = min(col)
                head = None
                h = col[first]
                if h.lower().strip('<> ') in LISTEN_HEADER_WORDS or re.fullmatch(r'<.*>', h) \
                        or h.lower().strip('<> ') in LISTEN_LANG_DIRS:
                    head = col.pop(first)
                if not col:
                    continue
                vals = list(col.values())
                score = (sum(1 for v in vals if any(k in index for k in listen_keys(v))), len(vals))
                cands.append({"sheet": ws.title, "c": c, "col": col, "score": score,
                              "lang": self._listen_col_lang(head, vals),
                              "label": f"{ws.title} · колонка {chr(65 + c) if c < 26 else c + 1}"})
        wb.close()
        if not cands:
            return {}, None
        best = max(cands, key=lambda x: x["score"])
        same = [x for x in cands if x["sheet"] == best["sheet"]]
        rows = sorted(best["col"])
        out = {}
        for lang in ('ru', 'kz'):
            if best["lang"] in (lang, None) and not any(x["lang"] == lang and x["score"] > best["score"] for x in same):
                own = best if best["lang"] == lang else None
            else:
                own = None
            own = own or max((x for x in same if x["lang"] == lang), key=lambda x: x["score"], default=None) or best
            out[lang] = [own["col"].get(i) or best["col"][i] for i in rows]
        labels = sorted({x["label"] for x in (best, *[x for x in same if x["lang"] in ('ru', 'kz')])})
        return out, ' / '.join(labels) if len(labels) > 1 else best["label"]

    # ---------------- кэш: декодированный звук и волны (ключ — путь + время + размер) ----------------
    def _listen_cache_get(self, kind, key, make):
        cache = getattr(self, '_listen_cache', None)
        if cache is None:
            cache = self._listen_cache = OrderedDict()
            self._listen_cache_lock = threading.Lock()
        k = (kind,) + key
        with self._listen_cache_lock:
            if k in cache:
                cache.move_to_end(k)
                return cache[k]
        val = make()
        with self._listen_cache_lock:
            cache[k] = val
            while len(cache) > self.LISTEN_CACHE:
                cache.popitem(last=False)
        return val

    @staticmethod
    def _listen_stamp(*paths):
        out = []
        for p in paths:
            try:
                st = os.stat(p)
                out.append((p, st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns))
            except (OSError, TypeError):
                out.append((p, None, None))
        return tuple(out)

    def _listen_seg(self, path):
        return self._listen_cache_get('seg', self._listen_stamp(path), lambda: AudioSegment.from_file(path))

    def _listen_prefetch(self, k):
        """Следующая строка — заранее: звук и волна уже в кэше, когда до неё дойдут."""
        ls = self._ls()
        if not (0 <= k < len(ls["rows"])) or not ls["rows"][k]["path"]:
            return
        path = ls["rows"][k]["path"]

        def run():
            try:
                self._listen_seg(path)
                self.listen_edit_load(path)
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()

    # ---------------- «исправить потом» ----------------
    def _listen_flags_save(self):
        ls = self._ls()
        if ls["folder"]:
            try:
                with open(os.path.join(ls["folder"], LISTEN_FLAG_FILE), 'w', encoding='utf-8') as f:
                    json.dump(sorted(ls.setdefault("flags", set())), f, ensure_ascii=False)
            except OSError:
                pass

    def listen_flag(self, k, on=True):
        """Пометить строку «исправить потом» (или снять пометку)."""
        ls = self._ls()
        k = int(k)
        if not (0 <= k < len(ls["rows"])):
            return {"error": "Нет такой строки."}
        flags = ls.setdefault("flags", set())
        key = listen_norm(ls["rows"][k]["name"])
        (flags.add if on else flags.discard)(key)
        self._listen_flags_save()
        return {"row": self._listen_row(k), "flagged": self._listen_flagged()}

    def _listen_flagged(self):
        ls = self._ls()
        flags = ls.get("flags") or set()
        return sum(1 for r in ls["rows"] if listen_norm(r["name"]) in flags)

    def _listen_unflag_path(self, path):
        ls = self._ls()
        flags = ls.get("flags") or set()
        hit = [listen_norm(r["name"]) for r in ls["rows"] if r["path"] == path and listen_norm(r["name"]) in flags]
        if hit:
            flags.difference_update(hit)
            self._listen_flags_save()

    def _listen_row(self, k):
        ls = self._ls()
        r = ls["rows"][k]
        return {"name": r["name"], "text": r.get("text"), "base": r.get("base", k), "file": os.path.basename(r["path"]) if r["path"] else None, "path": r["path"],
                "dir": os.path.relpath(os.path.dirname(r["path"]), ls["folder"]).replace(os.sep, '/')
                if r["path"] and ls["folder"] and os.path.dirname(r["path"]) != os.path.normpath(ls["folder"]) else None,
                "uni": bool(r["path"]) and bool(ls["lang_dirs"]) and listen_lang_of(r["path"], ls["folder"]) is None,
                "dups": r["dups"], "edited": bool(r["path"]) and os.path.exists(self._audit_backup(r["path"])),
                "done": bool(r["path"]) and os.path.exists(self._listen_meta(r["path"])),     # прошла через «Сохранить»
                "flag": listen_norm(r["name"]) in (ls.get("flags") or ()),                    # «исправить потом»
                "synth": ls["synth"].get(k, {}).get("status"), "gr": r.get("gr"), "gc": r.get("gc"),
                "say": self._listen_say(r["name"])}

    def _listen_say(self, name):
        """Что отдавать синтезу: турецкие имена — обычным регистром («Aytunç»), остальное — как в таблице."""
        return listen_tr_title(name) if self._ls().get("tr") else name

    def _listen_synth_lang(self, lang=None):
        ls = self._ls()
        if ls.get("tr"):
            return 'tr'
        return lang if lang in ('ru', 'kz') else ('ru' if ls["lang"] == 'uni' else ls["lang"])

    def listen_go(self, pos, play=True):
        """Переход на строку одним вызовом: сразу играет цепочку, отдаёт волну
        правки и только эту строку (не всё состояние)."""
        ls = self._ls()
        if not ls["rows"]:
            return {"error": "Таблица не загружена."}
        ls["pos"] = k = max(0, min(int(pos), len(ls["rows"]) - 1))
        ls["go"] = gen = ls.get("go", 0) + 1
        try:
            self._listen_autosynth(k)                       # нет записи — синтез этого имени и двух следующих, сразу
        except Exception:
            pass
        path = ls["rows"][k]["path"]
        out = {"pos": k, "row": self._listen_row(k)}
        part = None
        if path:
            out["edit"] = e = self.listen_edit_load(path)
            part = {"path": path}
            auto = e.get("auto")                               # ещё не правили — звучит уже срезанная
            if auto:
                part.update(ranges=auto["ranges"], gain=auto["gain"], tempo=auto["tempo"])
        if play:
            out["play"] = self.listen_play(part, _gen=gen)
        self._listen_prefetch(k + 1)
        return out

    def listen_state(self):
        ls = self._ls()
        rows = ls["rows"]
        nm = lambda p: os.path.basename(p) if p else None
        return {
            "mode": ls["mode"],
            "folder": ls["folder"], "folder_name": nm(ls["folder"]), "files": sum(len(v) for v in ls["index"].values()),
            "start": nm(ls["start"]), "end": nm(ls["end"]), "start_path": ls["start"], "end_path": ls["end"],
            "table": nm(ls["table"]), "pos": min(ls["pos"], max(0, len(rows) - 1)), "lang": ls["lang"],
            "short": ls["short"], "norm": ls.get("norm", True), "auto_on": ls.get("auto_on", True), "ctx_ms": ls.get("ctx_ms") or self.LISTEN_CTX_MS,
            "phr_folder_name": nm(ls["phr_folder"]), "phrases": ls["phrases"], "pick": ls["pick"],
            "split": bool(ls["lang_dirs"]) and not ls.get("tr"), "tr": bool(ls.get("tr")), "grid": ls.get("grid"),
            "tpl": {"from": ls["tpl"]["from"]} if ls.get("tpl") else None, "voice": ls.get("voice"),
            "sample": (lambda s: {"name": os.path.basename(s["path"]), "text": s["text"]} if s else None)(self._listen_sample()),
            "qmark": bool(ls.get("qmark")), "autosynth": bool(ls.get("autosynth")), "variants": self._listen_variants_state(), "synth_busy": sum(1 for s in ls["synth"].values() if s.get("status") == 'busy'),
            "flagged": self._listen_flagged(),
            "rows": [self._listen_row(k) for k in range(len(rows))],
            "found": sum(1 for r in rows if r["path"]),
        }

    def listen_set(self, pos=None, lang=None, short=None, ctx_ms=None, norm=None, auto_on=None):
        ls = self._ls()
        if auto_on is not None:
            ls["auto_on"] = bool(auto_on)
        if norm is not None:
            ls["norm"] = bool(norm)
        if ctx_ms:
            ls["ctx_ms"] = max(500, min(5000, int(ctx_ms)))
        if pos is not None and ls["rows"]:
            ls["pos"] = max(0, min(int(pos), len(ls["rows"]) - 1))
        if lang in ('ru', 'kz', 'uni') and lang != ls["lang"]:
            if lang == 'uni' and (not ls["lang_dirs"] or ls["mode"] == 'phrase'):
                return self.listen_state()
            ls["lang"] = lang
            self._listen_apply_pick()
            self._listen_match()
        if short is not None:
            ls["short"] = bool(short)
        return self.listen_state()

    # ---------------- правка файла: куски + громкость + темп ----------------
    @staticmethod
    def _listen_meta(path):
        return os.path.join(os.path.dirname(path), '_до_правок', os.path.basename(path) + '.listen.json')

    def listen_edit_load(self, path):
        """Волна для правки (в координатах исходника) и сохранённая правка."""
        if not path or not os.path.exists(path):
            return {"error": "Файл не найден."}
        backup = self._audit_backup(path)
        key = self._listen_stamp(path, backup, backup + '.json')
        r = self._listen_cache_get('edit', key, lambda: self.audit_edit_load(path))
        if r.get("error"):
            return r
        r = dict(r)
        r.update(gain=0.0, tempo=1.0, edited=False)
        try:
            with open(self._listen_meta(path), 'r', encoding='utf-8') as f:
                m = json.load(f)
            if all(0 <= a < b <= r["dur"] for a, b in m.get("ranges") or []) and m.get("ranges"):
                r.update(ranges=m["ranges"], gain=float(m.get("gain", 0)), tempo=float(m.get("tempo", 1)), edited=True)
        except (OSError, ValueError, TypeError):
            pass
        if not r["edited"] and self._ls().get("auto_on", True):     # ещё не правили — срезка по голосу (если авто включено)
            try:
                r["auto"] = self.listen_auto(path)
            except Exception:
                pass
        return r

    # ---------------- автосрезка и шаблон (как в суфлёре) ----------------
    def _listen_voice(self, path):
        """Голос в исходнике: (v0, v1, info) — см. voice_trim.voice_span."""
        from utils.audio_player import _read_audio
        src = self._audit_src(path)
        return self._listen_cache_get('voice', self._listen_stamp(src), lambda: voice_span(*_read_audio(src)))

    def listen_auto(self, path):
        """Срезка по голосу: вдох и шум по краям — прочь, тишины до / после —
        по шаблону (нет шаблона — LISTEN_LEAD_MS / LISTEN_TAIL_MS), громкость
        и темп — как в шаблоне."""
        ls = self._ls()
        tpl = ls.get("tpl")
        v0, v1, info = self._listen_voice(path)
        dur = len(self._listen_seg(self._audit_src(path)))
        lead = tpl["lead"] if tpl else self.LISTEN_LEAD_MS
        tail = tpl["tail"] if tpl else self.LISTEN_TAIL_MS
        a, b = max(0, v0 - lead), min(dur, v1 + tail)
        gain, tempo = 0.0, 1.0
        ref = self._listen_ref_loud() if ls.get("norm", True) else None
        if tpl:
            tempo = float(tpl.get("tempo", 1.0))
        if ref is not None:                                    # громкость — по фразам (начало / конец), а не по шаблону
            loud = self._loudness(self._listen_seg(self._audit_src(path))[a:b])
            if loud is not None:
                gain = float(max(-15, min(15, round(ref - loud))))
        elif tpl:
            if tpl.get("loud") is not None:
                loud = self._loudness(self._listen_seg(self._audit_src(path))[a:b])
                if loud is not None:
                    gain = float(max(-12, min(12, round(tpl["loud"] - loud))))
        return {"ranges": [[int(a), int(b)]], "gain": gain, "tempo": tempo, "by_tpl": tpl["from"] if tpl else None,
                "breath": info.get("breath", 0), "noise": info.get("noise", 0),
                "cut": int(a + max(0, dur - b))}

    def _listen_ref_loud(self):
        """Громкость фраз из «Фразы_Переменные» (начало и конец, их голос — без пауз): к ней выравниваются имена."""
        ls = self._ls()
        vals = []
        for p in (ls.get("start"), ls.get("end")):
            if not p or not os.path.exists(p):
                continue
            key = self._listen_stamp(p)
            hit = (ls.setdefault("ref_cache", {})).get(p)
            if hit and hit[0] == key:
                if hit[1] is not None:
                    vals.append(hit[1])
                continue
            try:
                v0, v1, _ = self._listen_voice(p)
                loud = self._loudness(self._listen_seg(self._audit_src(p))[v0:v1])
            except Exception:
                loud = None
            ls["ref_cache"][p] = (key, loud)
            if loud is not None:
                vals.append(loud)
        return round(sum(vals) / len(vals), 1) if vals else None

    def listen_tpl_set(self, path, ranges, gain=0.0, tempo=1.0, name=None):
        """«Шаблон из этой записи»: сколько тишины до / после голоса, громкость,
        темп — по ним режутся остальные записи."""
        ls = self._ls()
        if not path or not os.path.exists(path) or not ranges:
            return {"error": "Нет записи."}
        v0, v1, _ = self._listen_voice(path)
        seg = self._listen_render(path, ranges, gain, tempo)
        tpl = {"from": name or os.path.splitext(os.path.basename(path))[0],
               "lead": int(max(0, v0 - ranges[0][0])), "tail": int(max(0, ranges[-1][1] - v1)),
               "tempo": float(tempo), "loud": self._loudness(seg)}
        ls["tpl"] = tpl
        if ls["folder"]:
            try:
                with open(os.path.join(ls["folder"], LISTEN_TPL_FILE), 'w', encoding='utf-8') as f:
                    json.dump(tpl, f, ensure_ascii=False)
            except OSError:
                pass
        return {"ok": True, "tpl": {"from": tpl["from"]}}

    def listen_tpl_clear(self):
        ls = self._ls()
        ls["tpl"] = None
        try:
            os.remove(os.path.join(ls["folder"] or '', LISTEN_TPL_FILE))
        except OSError:
            pass
        return self.listen_state()

    def _listen_render(self, path, ranges=None, gain=0.0, tempo=1.0, src=None):
        """Звук файла с правкой → AudioSegment (исходник — «до правок», если правился)."""
        src = src or self._audit_src(path)
        seg = AudioSegment.from_file(src)
        if ranges:
            parts = [seg[int(a):int(b)] for a, b in ranges if int(b) > int(a)]
            if parts:
                seg = sum(parts[1:], parts[0])
        gain, tempo = float(gain or 0), float(tempo or 1)
        if abs(gain) > 0.05:
            seg = seg.apply_gain(gain)
        if abs(tempo - 1) > 0.005:
            tmp_in = os.path.join(tempfile.gettempdir(), f"gvox_listen_t_{os.getpid()}_{threading.get_ident()}.wav")
            tmp_out = tmp_in.replace('.wav', '_o.wav')
            seg.export(tmp_in, format='wav')
            AudioSegment.from_file(tmp_in).export(tmp_out, format='wav', parameters=['-filter:a', f'atempo={tempo:.4f}'])
            seg = AudioSegment.from_file(tmp_out)
        return seg

    def _listen_part(self, part):
        """Кусок цепочки: {path, ranges?, gain?, tempo?} — правка ещё может быть не сохранена."""
        p = part.get("path")
        if not p or not os.path.exists(p):
            return None
        if part.get("ranges") is None and not part.get("gain") and not part.get("tempo"):
            return self._listen_seg(p)                           # без правки — файл как есть (из кэша)
        return self._listen_render(p, part.get("ranges"), part.get("gain", 0), part.get("tempo", 1))

    def listen_play(self, var=None, start=None, end=None, only=None, _gen=None, seek_kind=None, seek_ms=0):
        """Конец начала + переменная + начало продолжения (кратко — по LISTEN_CTX_MS),
        или один кусок (only). Возвращает длительность и где начинается каждый кусок.
        seek_kind / seek_ms — начать с места внутри куска (клик по дорожке): seek_ms — от начала куска
        после правки (до срезки «кратко»). Длительность и marks — всей цепочки, from — откуда звучит."""
        with _LISTEN_PLAY_LOCK:                                # свой номер: звучит только последний запрос
            _LISTEN_PLAY["n"] += 1
            my = _LISTEN_PLAY["n"]
        self.player.stop()
        ls = self._ls()
        start = start or ({"path": ls["start"]} if ls["start"] else None)
        end = end or ({"path": ls["end"]} if ls["end"] else None)
        chain = [("start", start), ("var", var), ("end", end)]
        if only:
            chain = [c for c in chain if c[0] == only]
        segs, marks = [], []
        ctx = ls.get("ctx_ms") or self.LISTEN_CTX_MS
        at = None                                              # где в цепочке кусок, с которого начать
        for kind, part in chain:
            seg = self._listen_part(part) if part else None
            if seg is None:
                continue
            cut = 0
            if not only and ls["short"]:
                if kind == "start" and len(seg) > ctx:
                    cut = len(seg) - ctx
                    seg = seg[-ctx:].fade_in(8)                # срез посреди звука — без щелчка
                elif kind == "end" and len(seg) > ctx:
                    seg = seg[:ctx].fade_out(8)
            if kind == seek_kind:
                at = (sum(m["ms"] for m in marks), max(0, int(seek_ms or 0) - cut), len(seg))
            segs.append(seg)
            marks.append({"kind": kind, "ms": len(seg)})
        if not segs:
            return {"error": "Нечего играть — нет записи."}
        rate = max(s.frame_rate for s in segs)
        ch = max(s.channels for s in segs)
        out = AudioSegment.empty().set_frame_rate(rate).set_channels(ch).set_sample_width(2)
        for s in segs:
            out += segment_to(s, rate, ch)                     # частота — без «робота» (не set_frame_rate)
        off = 0
        if at:
            off = at[0] + min(at[1], max(0, at[2] - 40))
            off = min(off, max(0, len(out) - 40))
        play = out[off:] if off > 0 else out
        if _gen is not None and ls.get("go") != _gen:
            return {"error": "skip"}                          # уже перешли на другую строку
        if my != _LISTEN_PLAY["n"]:
            return {"error": "skip"}                          # пока собирали — пришёл новый запрос
        dst = os.path.join(tempfile.gettempdir(), f"gvox_listen_{os.getpid()}_{my}.wav")
        play.export(dst, format='wav')
        if (_gen is not None and ls.get("go") != _gen) or my != _LISTEN_PLAY["n"]:
            self._listen_play_rm(dst)
            return {"error": "skip"}
        self.player.play(dst)
        with _LISTEN_PLAY_LOCK:
            old, _LISTEN_PLAY["file"] = _LISTEN_PLAY["file"], dst
        if old and old != dst:
            self._listen_play_rm(old)                         # прежний файл уже не играет — убрать
        return {"playing": True, "duration": len(out) / 1000.0, "from": off, "marks": marks}

    @staticmethod
    def _listen_play_rm(path):
        try:
            os.remove(path)
        except OSError:
            pass

    def listen_stop(self):
        self.player.stop()
        return {"ok": True}

    def listen_edit_save(self, path, ranges, gain=0.0, tempo=1.0, as_var=False, light=False):
        """Записать правку (от исходника — без накопления), исходник — в «_до_правок/»."""
        if not path or not os.path.exists(path):
            return {"error": "Файл не найден."}
        self.player.stop()
        backup = self._audit_backup(path)
        try:
            if not os.path.exists(backup):
                os.makedirs(os.path.dirname(backup), exist_ok=True)
                shutil.copy2(path, backup)
            seg = self._listen_render(path, ranges, gain, tempo, src=backup)
            fmt = os.path.splitext(path)[1].lstrip('.').lower() or 'wav'
            src0 = AudioSegment.from_file(backup)                 # формат — как у исходника
            out = segment_like(seg, src0)
            self._listen_put_audio(path, lambda t: out.export(t, format='mp4' if fmt == 'm4a' else fmt))
            with open(self._listen_meta(path), 'w', encoding='utf-8') as f:
                json.dump({"ranges": [[int(a), int(b)] for a, b in ranges], "gain": float(gain), "tempo": float(tempo)}, f)
        except PermissionError:
            return {"error": "Файл занят (открыт в другой программе) — закройте и повторите."}
        except Exception as e:
            return {"error": f"Не удалось сохранить: {e}"}
        tpl_new = None
        if as_var and not self._ls().get("tpl"):              # первая сохранённая запись — шаблон
            r = self.listen_tpl_set(path, ranges, gain, tempo)
            tpl_new = (r.get("tpl") or {}).get("from")
        self._listen_unflag_path(path)
        if light:                                             # автопрогон: без всего состояния — быстрее
            return {"ok": True, "ms": len(seg), "tpl_new": tpl_new, "tpl": {"from": self._ls()["tpl"]["from"]} if self._ls().get("tpl") else None}
        return {"ok": True, "ms": len(seg), "tpl_new": tpl_new, "state": self.listen_state()}

    def listen_export(self, mode='done'):
        """Финальная папка для сдачи: только аудио (раскладка ru / kz — как в папке
        записей), без «_до_правок», «_синтез» и служебных файлов. mode: done —
        только сохранённые, all — все найденные. Что не готово — списком рядом."""
        ls = self._ls()
        if not ls["folder"] or not ls["rows"]:
            return {"error": "Сначала откройте папку записей и таблицу."}
        picked = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
        if not picked:
            return {"error": "cancel"}
        parent = picked if isinstance(picked, str) else picked[0]
        base = os.path.basename(os.path.normpath(ls["folder"])) + '_финал'
        dest, n = os.path.join(parent, base), 2
        while os.path.exists(dest):
            dest, n = os.path.join(parent, f"{base}_{n}"), n + 1
        flags = ls.get("flags") or set()
        take, todo, flagged, missing, seen = [], [], [], [], set()
        # папка разделена на ru / kz — собираем оба языка (поиск как в _listen_match, без смены общего языка)
        langs = sorted(ls["lang_dirs"]) if ls["lang_dirs"] else [None]
        rows = []
        for lang in langs:
            tag = f" ({lang})" if lang else ''
            for ru, kz in self._listen_base():
                nm = kz if lang == 'kz' else ru
                hits = self._listen_hits(nm, lang)
                rows.append((nm + tag, listen_norm(nm), hits[0] if hits else None))
        for name, key, p in rows:
            if not p:
                missing.append(name)
                continue
            if key in flags:
                flagged.append(name)
                if mode != 'all':
                    continue
            if p in seen:
                continue
            seen.add(p)
            if mode != 'all' and not os.path.exists(self._listen_meta(p)):
                todo.append(name)
                continue
            take.append(p)
        if not take:
            return {"error": "Нечего собирать — нет сохранённых записей."}
        self.player.stop()
        copied, failed = 0, []
        for p in take:
            try:
                rel = os.path.relpath(p, ls["folder"])
                if rel.startswith('..'):
                    rel = os.path.basename(p)
                out = os.path.join(dest, rel)
                os.makedirs(os.path.dirname(out), exist_ok=True)
                shutil.copy2(p, out)
                copied += 1
            except OSError as e:
                failed.append(f"{os.path.basename(p)}: {e}")
        report = None
        if todo or flagged or missing or failed:
            report = dest + '_не_готово.txt'
            parts = [("Не проверены (жёлтые)", todo), ("Помечены «исправить»", flagged),
                     ("Нет записи", sorted(set(missing))), ("Не скопировались", failed)]
            with open(report, 'w', encoding='utf-8') as f:
                for title, items in parts:
                    if items:
                        f.write(f"{title} — {len(items)}:\n" + "\n".join(items) + "\n\n")
        flagged = sorted(set(flagged))
        return {"ok": True, "dest": dest, "copied": copied, "todo": len(todo), "flagged": len(flagged),
                "missing": len(set(missing)), "failed": len(failed), "report": report}

    def listen_mark_done(self, path, light=False):
        """Запись хороша как есть — отметить проверенной, файл не трогаем."""
        if not path or not os.path.exists(path):
            return {"error": "Файл не найден."}
        meta = self._listen_meta(path)
        if not os.path.exists(meta):
            os.makedirs(os.path.dirname(meta), exist_ok=True)
            dur = len(self._listen_seg(self._audit_src(path)))
            with open(meta, 'w', encoding='utf-8') as f:
                json.dump({"ranges": [[0, dur]], "gain": 0.0, "tempo": 1.0}, f)
        self._listen_unflag_path(path)
        return {"ok": True} if light else {"ok": True, "state": self.listen_state()}

    def listen_edit_restore(self, path):
        """Отменить сохранение: исходник обратно (если правилась), отметка «проверена» — прочь."""
        try:
            os.remove(self._listen_meta(path))
        except OSError:
            pass
        if os.path.exists(self._audit_backup(path)):
            r = self.audit_edit_restore(path)
            if r.get("error"):
                return r
        return {**self.listen_edit_load(path), "state": self.listen_state()}

    # ---------------- синтез (готовый голос сервиса) ----------------
    def _listen_worker(self):
        w = getattr(self, '_listen_synth_worker', None)
        if w is None or not w.is_alive():
            w = self._listen_synth_worker = _SynthWorker(self)
            w.tab = 'preset'
            w.start()
        return w

    def _listen_push(self, payload):
        try:
            webview.windows[0].evaluate_js(f"listenEvent({json.dumps(payload, ensure_ascii=False)})")
        except Exception:
            pass

    @staticmethod
    def _listen_tab(page, tab):
        """Вкладка сервиса: 'preset' — готовые голоса (#preset-voice), 'clone' — по образцу (эталон + его текст)."""
        if tab == 'preset':
            active = 'section.panel.active ' + SYNTH_PRESET_SEL["voice"]
            if not page.locator(active).count():
                page.click(SYNTH_PRESET_SEL["tab"])
                page.wait_for_selector(active, state="visible", timeout=10000)
        else:
            page.click(SYNTH_SEL["clone_tab"])
            page.wait_for_selector(SYNTH_SEL["etalon_file"], state="attached", timeout=10000)
        page.wait_for_timeout(250)

    # ---- с каким голосом: список — с самого сервиса, или образец — запись на экране ----
    def listen_voices(self, refresh=False):
        """Голоса сервиса: имена из списка #preset-voice (открывается браузер, несколько секунд)."""
        ls = self._ls()
        voices, err = None if refresh else self.__dict__.get('_listen_voices'), None
        if voices is None:
            done, box = threading.Event(), {}

            def job(worker):
                try:
                    page = worker.page_ready()
                    self._listen_tab(page, 'preset')
                    page.wait_for_selector(SYNTH_PRESET_SEL["voice"] + ' > option', state='attached', timeout=20000)
                    for _ in range(40):                  # список догружается: сначала там «…»
                        names = page.eval_on_selector_all(SYNTH_PRESET_SEL["voice"] + ' > option',
                                                          'os => os.map(o => (o.textContent || "").trim())')
                        if [n for n in names if n and n != '…']:
                            break
                        page.wait_for_timeout(250)
                    box["v"] = page.eval_on_selector_all(SYNTH_PRESET_SEL["voice"] + ' > option',
                                                         'os => os.map(o => (o.textContent || o.value || "").trim())')
                except Exception as e:
                    box["e"] = str(e)
                finally:
                    done.set()
            self._listen_worker().add(job, front=True)
            done.wait(60)
            names = [n for n in box.get("v") or [] if n and n != '…']
            if names:
                voices = self._listen_voices = [{"index": i, "label": n} for i, n in enumerate(names)]
            else:
                err = box.get("e") or "сервис не ответил"
                voices = []
        return {"voices": voices, "voice": ls.get("voice"), "error": err}

    def listen_set_voice(self, index, label=None):
        """index ≥ 0 — готовый голос сервиса; -1 — по образцу: запись на экране + её название как текст образца;
        -2 — свой образец: загруженный файл + его транскрипция (`listen_set_sample`)."""
        ls = self._ls()
        index = int(index)
        if index == -2:
            smp = self._listen_sample()
            if not smp:
                return {"error": "Сначала загрузите образец голоса и его транскрипцию."}
            ls["voice"] = {"index": -2, "label": f"образец «{os.path.basename(smp['path'])}»"}
        else:
            ls["voice"] = {"index": -1, "label": "по образцу — запись на экране"} if index < 0 else \
                {"index": index, "label": str(label or f"голос {index + 1}")}
        return self.listen_state()

    # ---- свой образец голоса: файл + транскрипция (для сервиса синтеза), хранится между запусками ----
    LISTEN_SAMPLE_FILE = os.path.join(os.path.expanduser('~'), '.gvox', 'listen_sample.json')

    def _listen_sample(self):
        smp = self.__dict__.get('_listen_smp')
        if smp is None:
            try:
                with open(self.LISTEN_SAMPLE_FILE, 'r', encoding='utf-8') as f:
                    smp = json.load(f)
            except (OSError, ValueError):
                smp = {}
            self._listen_smp = smp
        return smp if smp.get("path") and os.path.exists(smp["path"]) and str(smp.get("text") or '').strip() else None

    def listen_pick_sample(self):
        """Выбрать аудиофайл образца голоса (транскрипцию — `listen_set_sample`)."""
        picked = webview.windows[0].create_file_dialog(
            webview.FileDialog.OPEN, file_types=('Аудио (*.wav;*.mp3;*.ogg;*.flac;*.m4a)', 'Все файлы (*.*)'))
        if not picked:
            return {"error": "cancel"}
        return {"path": picked if isinstance(picked, str) else picked[0]}

    def listen_set_sample(self, path, text):
        """Образец голоса для синтеза: файл и что в нём сказано (транскрипция). Выбирается голосом «свой образец»."""
        path, text = str(path or ''), ' '.join(str(text or '').split())
        if not path or not os.path.exists(path):
            return {"error": "Файл образца не найден."}
        if not text:
            return {"error": "Нужна транскрипция образца — что именно в нём сказано."}
        self._listen_smp = {"path": path, "text": text}
        try:
            os.makedirs(os.path.dirname(self.LISTEN_SAMPLE_FILE), exist_ok=True)
            with open(self.LISTEN_SAMPLE_FILE, 'w', encoding='utf-8') as f:
                json.dump(self._listen_smp, f, ensure_ascii=False)
        except OSError:
            pass
        return self.listen_set_voice(-2)

    def listen_set_qmark(self, on):
        """«?» в конце имени при синтезе («Гизат?») — интонация вопроса нужна сервису."""
        self._ls()["qmark"] = bool(on)
        return self.listen_state()

    def _listen_etalon(self, k, ref=None):
        """Эталон для клонирования голоса: (файл, его текст, ошибка). Предустановленный голос сервиса — эталона нет (None)."""
        ls = self._ls()
        v = ls.get("voice") or {"index": SYNTH_PRESET_SEL["voice_index"], "label": None}
        row = ls["rows"][k] if 0 <= k < len(ls["rows"]) else {"path": None, "name": '', "text": None}
        if v["index"] == -2:                                # свой образец: загруженный файл + его транскрипция
            smp = self._listen_sample()
            if not smp:
                return None, None, "Образец голоса не задан — выберите голос «свой образец» и загрузите файл с транскрипцией."
            etalon = os.path.join(tempfile.gettempdir(), "gvox_listen_sample.wav")
            try:
                AudioSegment.from_file(smp["path"]).export(etalon, format="wav")
            except Exception as e:
                return None, None, f"Образец не читается: {e}"
            return etalon, smp["text"], None
        if v["index"] < 0:                                  # образец — то, что сейчас на экране (с правкой)
            ref = ref or ({"path": row["path"]} if row["path"] else None)
            if not ref or not ref.get("path") or not os.path.exists(ref["path"]):
                return None, None, "Для синтеза по образцу нужна запись на экране — у этой строки её нет. Выберите голос сервиса."
            etalon = os.path.join(tempfile.gettempdir(), f"gvox_listen_ref_{k}.wav")
            try:
                self._listen_render(ref["path"], ref.get("ranges"), float(ref.get("gain") or 0), float(ref.get("tempo") or 1)).export(etalon, format="wav")
            except Exception as e:
                return None, None, f"Образец не собрался: {e}"
            return etalon, row.get("text") or row["name"], None
        return None, None, None

    def _listen_synth_page(self, page, v, etalon, etalon_text, text, lang, raw):
        """Один синтез в браузере сервиса: заполнить, нажать «Синтезировать», скачать в raw. Возвращает название голоса."""
        if etalon:                                          # по образцу: эталон + его текст + что сказать
            sel = SYNTH_SEL
            self._listen_tab(page, 'clone')
            page.select_option(sel["lang"], index=SYNTH_LANG_INDEX.get(lang, 0))
            page.set_input_files(sel["etalon_file"], etalon)
            page.fill(sel["etalon_text"], etalon_text)
            page.fill(sel["text"], text)
            synth_collect(page, sel["submit"], raw)
            return "по образцу"
        sel = SYNTH_PRESET_SEL
        self._listen_tab(page, 'preset')
        voice = lambda: preset_pick(page, sel["voice"], v["index"])
        # Сервис сбрасывает голос (после «Синтезировать», при догрузке списка) — голос и язык выставляем
        # перед каждым синтезом с проверкой, голос — ещё раз сразу после нажатия, и только потом скачиваем.
        page.fill(sel["text"], text)
        preset_pick(page, sel["lang"], SYNTH_LANG_INDEX.get(lang, 0))
        vname = voice()
        synth_collect(page, sel["submit"], raw, after_click=voice)
        return vname

    # ---- «N вариантов» для веб-сервиса выбора: каждое имя синтезируется N раз → вариант_1 / вариант_2 / … ----
    LISTEN_VARIANT_DIR, LISTEN_CTX_DIR = 'вариант_{}', '_контекст'

    def listen_variants_start(self, n=3, lang=None, pause=2.0):
        """Все имена таблицы — по N раз (каждый синтез сервиса немного отличается), файлы по папкам «вариант_1…N» в папке результата.
        Громкость — по начальной фразе, файлы целые. Можно остановить и запустить снова: готовые файлы пропускаются.
        Рядом — «имена.json» (порядок имён) и «_контекст/» с начальной / конечной фразой для веб-сервиса."""
        import time as _t
        ls = self._ls()
        n = max(1, min(int(n or 3), 9))
        if not ls["rows"]:
            return {"error": "Таблица с именами не загружена."}
        if not ls["folder"] or not os.path.isdir(ls["folder"]):
            return {"error": "Выберите папку результата."}
        if not ls.get("voice"):
            return {"error": "Выберите голос синтеза (свой образец или голос сервиса)."}
        if ls["voice"]["index"] == -1:
            return {"error": "Для вариантов нужен свой образец (с транскрипцией) или голос сервиса: «по образцу — запись на экране» не подходит."}
        if ls.get("variants", {}).get("running"):
            return {"error": "Синтез вариантов уже идёт."}
        etalon, etalon_text, err = self._listen_etalon(0)
        if err:
            return {"error": err}
        lang = self._listen_synth_lang(lang)
        root = ls["folder"]
        v = ls["voice"]
        names = [r["name"] for r in ls["rows"]]
        says = [self._listen_say(nm) for nm in names]
        stems = [listen_stem(nm) or f'строка_{i + 1}' for i, nm in enumerate(names)]
        ctx = os.path.join(root, self.LISTEN_CTX_DIR)
        os.makedirs(ctx, exist_ok=True)
        for key, nm in (("start", 'start'), ("end", 'end')):
            src = ls.get(key)
            if src and os.path.exists(src):
                shutil.copyfile(src, os.path.join(ctx, nm + os.path.splitext(src)[1].lower()))
        for i in range(1, n + 1):
            os.makedirs(os.path.join(root, self.LISTEN_VARIANT_DIR.format(i)), exist_ok=True)
        with open(os.path.join(root, 'имена.json'), 'w', encoding='utf-8') as f:
            json.dump({"names": names, "stems": stems, "variants": n, "lang": lang, "qmark": bool(ls.get("qmark")),
                       "voice": v.get("label"), "created": _t.strftime('%Y-%m-%d %H:%M')}, f, ensure_ascii=False, indent=1)
        path_of = lambda i, vi: os.path.join(root, self.LISTEN_VARIANT_DIR.format(vi), f"{stems[i]}.wav")
        todo = [i for i in range(len(names)) if not all(os.path.exists(path_of(i, vi)) for vi in range(1, n + 1))]
        st = ls["variants"] = {"n": n, "total": len(names) * n, "stop": False, "errors": [], "current": None,
                               "pending": len(todo), "running": bool(todo), "started": _t.time(),
                               "done": sum(1 for i in range(len(names)) for vi in range(1, n + 1) if os.path.exists(path_of(i, vi)))}
        st["done0"] = st["done"]
        st["pause"] = max(0.0, float(pause))

        def rest(sec):
            """Пауза между отправками в сервис (чтобы не завалить его); «Стоп» прерывает ожидание."""
            import time as _tm
            end = _tm.time() + sec
            while _tm.time() < end and not st["stop"]:
                _tm.sleep(min(0.25, max(0.0, end - _tm.time())))

        def finish_one():
            st["pending"] -= 1
            if st["pending"] <= 0:
                st["running"] = False
                st["current"] = None

        def push():
            self._listen_push({"stage": "variants", "variants": self._listen_variants_state()})

        for i in todo:
            def job(worker, i=i):
                try:
                    if st["stop"]:
                        return
                    page = worker.page_ready()
                    text = says[i] if not ls.get("qmark") or says[i].endswith('?') else says[i].rstrip('.!,;: ') + '?'
                    for vi in range(1, n + 1):
                        dst = path_of(i, vi)
                        failed = False
                        if st["stop"]:
                            break
                        if os.path.exists(dst):
                            continue
                        st["current"] = f"{names[i]} · вариант {vi}"
                        raw = dst + '.download'
                        try:
                            self._listen_synth_page(page, v, etalon, etalon_text, text, lang, raw)
                            clean_wav(raw, dst + '.part.wav')
                            self._listen_level(dst + '.part.wav', ls["start"])
                            os.replace(dst + '.part.wav', dst)                     # целый файл появляется сразу
                            st["done"] += 1
                        except Exception as e:
                            st["errors"].append({"name": names[i], "v": vi, "error": str(e)[:200]})
                            failed = True
                        finally:
                            for tmp in (raw, dst + '.part.wav'):
                                try:
                                    os.remove(tmp)
                                except OSError:
                                    pass
                        push()
                        if st["pause"]:
                            rest(st["pause"] * (5 if failed else 1))        # после ошибки — дольше
                finally:
                    finish_one()
                    if not st["running"]:
                        push()
            job.k = None
            self._listen_worker().add(job)
        if not todo:
            push()
        return {"ok": True, "state": self.listen_state()}

    def listen_variants_stop(self):
        """Остановить: ещё не начатые имена снимаются, идущее доделывается (готовые варианты остаются)."""
        st = self._ls().get("variants")
        if st and st.get("running"):
            st["stop"] = True
            dropped = len(self._listen_worker().clear())
            st["pending"] = max(0, st["pending"] - dropped)
            if st["pending"] <= 0:
                st["running"], st["current"] = False, None
        return {"ok": True, "state": self.listen_state()}

    def _listen_variants_state(self):
        st = self._ls().get("variants")
        if not st:
            return None
        import time as _t
        done_now = st["done"] - st.get("done0", 0)
        el = _t.time() - st.get("started", _t.time())
        eta = round((st["total"] - st["done"]) * el / done_now) if st.get("running") and done_now >= 3 and el > 0 else None
        return {"n": st["n"], "total": st["total"], "done": st["done"], "running": st["running"], "stop": st["stop"],
                "current": st["current"], "errors": st["errors"][-20:], "errors_n": len(st["errors"]), "eta_s": eta}

    def listen_synth(self, k, text, lang=None, take=False, ref=None, front=False):
        """Синтез строки k в фоне. take — готовый сразу поставить вместо записи
        (на дорожку: правка и прослушка — уже по нему)."""
        ls = self._ls()
        if not (0 <= int(k) < len(ls["rows"])):
            return {"error": "Нет такой строки."}
        k, text = int(k), str(text or '').strip()
        if not text:
            return {"error": "Пустой текст."}
        lang = self._listen_synth_lang(lang)
        row = ls["rows"][k]
        out_dir = os.path.join(ls["folder"] or tempfile.gettempdir(), LISTEN_SYNTH_DIR)
        os.makedirs(out_dir, exist_ok=True)
        safe = listen_stem(row["name"]) or f'строка_{k + 1}'
        dst = os.path.join(out_dir, f"{safe}.wav")
        v = ls.get("voice") or {"index": SYNTH_PRESET_SEL["voice_index"], "label": None}
        if ls.get("qmark") and not text.endswith('?'):
            text = text.rstrip('.!,;: ') + '?'
        etalon, etalon_text, err = self._listen_etalon(k, ref)
        if err:
            return {"error": err}
        ls["synth"][k] = {"status": "busy", "file": dst, "text": text, "lang": lang}

        def job(worker):
            try:
                page = worker.page_ready()
                raw = os.path.splitext(dst)[0] + '.download'
                vname = self._listen_synth_page(page, v, etalon, etalon_text, text, lang, raw)
                try:
                    clean_wav(raw, dst)
                finally:
                    try:
                        os.remove(raw)
                    except OSError:
                        pass
                self._listen_level(dst, ls["start"] or row["path"])      # громкость — по начальной фразе
                ls["synth"][k]["status"] = "ready"
                if take:
                    r = self.listen_synth_take(k, stop=False)
                    if r.get("error"):
                        raise RuntimeError(r["error"])
                self._listen_push({"stage": "synth", "k": k, "ok": True, "voice": vname, "taken": bool(take),
                                   "state": self.listen_state()})
            except Exception as e:
                ls["synth"].setdefault(k, {"file": dst, "text": text, "lang": lang})["status"] = "error"
                self._listen_push({"stage": "synth", "k": k, "ok": False, "error": str(e), "state": self.listen_state()})
        job.k = k                                           # «Стоп» снимает ещё не начатые по номеру строки
        self._listen_worker().add(job, front=front)
        return {"queued": True, "state": self.listen_state()}

    def _listen_level(self, dst, ref):
        """Синтез: файл остаётся ПОЛНЫМ (ничего не режем — глухой звук на конце, «Гизат», не пропадёт); срезка тишины и вдохов —
        только отметка автосрезки на дорожке (`listen_auto`), которую можно двигать или выключить. Громкость и формат — как у
        начальной фразы (или прежней записи переменной)."""
        try:
            seg = AudioSegment.from_file(dst)
            if ref and os.path.exists(ref):
                r = AudioSegment.from_file(ref)
                a, b = self._loudness(seg), self._loudness(r)
                if a is not None and b is not None:
                    seg = seg.apply_gain(max(-15.0, min(15.0, b - a)))
                seg = segment_like(seg, r)
            seg.export(dst, format='wav')
        except Exception:
            pass

    def _listen_autosynth(self, k, ahead=2):
        """Автосинтез: строка k (сразу, впереди очереди) и ещё `ahead` следующих без записи — синтезируются сами и встают
        на место записи; к переходу на них синтез уже готов, сборка (начало → имя → конец) звучит сразу."""
        ls = self._ls()
        if not ls.get("autosynth") or not ls.get("voice") or not ls["rows"]:
            return 0
        n = 0
        for j in range(max(0, k), min(len(ls["rows"]), k + 1 + ahead)):
            row = ls["rows"][j]
            if row["path"] or (ls["synth"].get(j) or {}).get("status") in ('busy', 'ready'):
                continue
            text = (row.get("text") if ls["mode"] == 'phrase' else None) or self._listen_say(row["name"])
            r = self.listen_synth(j, text, None, take=True, front=(j == k))
            if r.get("error"):
                break
            n += 1
        return n

    def listen_set_autosynth(self, on):
        """Автосинтез имён без записи: текущего и двух следующих (включается сам в режиме «Только таблица»)."""
        self._ls()["autosynth"] = bool(on)
        self._listen_autosynth(self._ls()["pos"])
        return self.listen_state()

    def listen_autosynth_kick(self):
        """Запустить автосинтез для текущей строки (после выбора голоса / открытия таблицы)."""
        self._listen_autosynth(self._ls()["pos"])
        return self.listen_state()

    def listen_synth_all(self, lang=None):
        """Синтез всех строк без записи (на текущем языке) — по очереди, каждый сам встаёт на место записи."""
        ls = self._ls()
        n = 0
        for k, row in enumerate(ls["rows"]):
            if row["path"] or (ls["synth"].get(k) or {}).get("status") in ('busy', 'ready'):
                continue
            text = (row.get("text") if ls["mode"] == 'phrase' else None) or self._listen_say(row["name"])
            r = self.listen_synth(k, text, lang, take=True)
            if r.get("error"):
                return {"error": r["error"], "queued": n, "state": self.listen_state()}
            n += 1
        return {"queued": n, "state": self.listen_state()}

    def listen_synth_stop(self):
        """Остановить очередь синтеза: ещё не начатые — снимаются, идущий доделывается."""
        ls = self._ls()
        jobs = self._listen_worker().clear()
        for j in jobs:
            k = getattr(j, 'k', None)
            if k is not None and (ls["synth"].get(k) or {}).get("status") == 'busy':
                ls["synth"].pop(k, None)
        cur = getattr(self._listen_worker(), 'current', None)
        return {"dropped": len(jobs), "running": cur is not None, "state": self.listen_state()}

    def listen_synth_play(self, k):
        s = self._ls()["synth"].get(int(k))
        if not s or s.get("status") != "ready":
            return {"error": "Синтеза для этой строки ещё нет."}
        return self.listen_play(var={"path": s["file"]})

    def listen_synth_take(self, k, stop=True):
        """Синтез → вместо записи переменной. Синтез становится исходником для правки
        (на рабочем столе — он), прежняя запись — «_до_правок/<имя>_до_синтеза»."""
        ls = self._ls()
        k = int(k)
        s = ls["synth"].get(k)
        if not s or s.get("status") != "ready" or not os.path.exists(s["file"]):
            return {"error": "Синтеза для этой строки ещё нет."}
        if stop:
            self.player.stop()
        row = ls["rows"][k]
        path = row["path"]
        if not path:
            safe = listen_stem(row["name"]) or f'строка_{k + 1}'
            path = os.path.join(ls["lang_dirs"].get(s.get("lang") or ls["lang"]) or ls["folder"] or os.path.dirname(s["file"]),
                                f"{safe}.wav")
        else:
            self._listen_keep_original(path, 'до_синтеза')     # самый первый исходник — его и храним
        ext = os.path.splitext(path)[1].lower()
        self._listen_put_audio(path, (lambda tmp: shutil.copyfile(s["file"], tmp)) if ext == '.wav' else
                               (lambda tmp: AudioSegment.from_file(s["file"]).export(tmp, format=ext.lstrip('.'))))
        for meta in (self._listen_meta(path), self._audit_backup(path) + '.json'):
            try:
                os.remove(meta)
            except OSError:
                pass
        ls["synth"].pop(k, None)
        self._listen_scan()
        return {"ok": True, "path": path, "state": self.listen_state()}

    # ---------------- безопасные операции с файлами ----------------
    @staticmethod
    def _listen_move_batch(moves):
        """Переместить файлы [(откуда, куда)] по порядку; нет исходника — шаг пропускается.
        Заранее проверяем, что ни один файл не будет перезаписан (если только его место не освободит
        более ранний шаг этой же пачки). Сбой посередине — всё сделанное возвращается назад.
        Возвращает None или текст ошибки (ничего не тронуто)."""
        norm = lambda p: os.path.normcase(os.path.abspath(p))
        taken, freed, plan = set(), set(), []
        here = lambda p: norm(p) in taken or (os.path.exists(p) and norm(p) not in freed)
        for src, dst in moves:
            if not here(src):
                continue
            if here(dst):
                return f"«{os.path.basename(dst)}» уже есть в «{os.path.basename(os.path.dirname(dst))}» — его не перезаписываю."
            plan.append((src, dst))
            freed.add(norm(src)); taken.discard(norm(src))
            taken.add(norm(dst)); freed.discard(norm(dst))
        done = []
        try:
            for src, dst in plan:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                os.replace(src, dst)
                done.append((src, dst))
        except OSError as e:
            for src, dst in reversed(done):                     # откат — как было до операции
                try:
                    os.replace(dst, src)
                except OSError:
                    pass
            return f"Не удалось переместить «{os.path.basename(src)}»: {e}. Всё возвращено как было."
        return None

    def _listen_put_audio(self, path, write):
        """Записать звук на место path без риска битого файла: сначала во временный файл рядом
        (в «_до_правок», его не сканируют), потом одной заменой. write(tmp) — пишет звук в tmp."""
        tmp_dir = os.path.dirname(self._audit_backup(path))
        os.makedirs(tmp_dir, exist_ok=True)
        stem, ext = os.path.splitext(os.path.basename(path))
        tmp = os.path.join(tmp_dir, f".tmp_{stem}_{os.getpid()}{ext}")
        try:
            write(tmp)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def _listen_keep_original(self, path, tag):
        """Перед заменой записи: самый первый исходник — в «_до_правок/<имя>_<tag>», если его там ещё нет
        (повторная замена не затирает оригинал; следующие — «_<tag>_2», «_3»…). Ничего не удаляется."""
        backup = self._audit_backup(path)
        stem, ext = os.path.splitext(backup)
        keep = f"{stem}_{tag}{ext}"
        os.makedirs(os.path.dirname(backup), exist_ok=True)
        if os.path.exists(keep):                                  # оригинал уже сохранён раньше — его не трогаем,
            if os.path.exists(backup):                            # промежуточный исходник — рядом с номером, не удаляем
                n = 2
                while os.path.exists(f"{stem}_{tag}_{n}{ext}"):
                    n += 1
                os.replace(backup, f"{stem}_{tag}_{n}{ext}")
        elif os.path.exists(backup):
            os.replace(backup, keep)
        elif os.path.exists(path):
            shutil.copy2(path, keep)
        return keep

    # ---------------- запись не того названия: поменять местами ----------------
    def _listen_sidecars(self, path):
        """Файл записи и всё, что к нему привязано: исходник в «_до_правок», правка, метка «сохранено»."""
        b = self._audit_backup(path)
        stem, ext = os.path.splitext(b)
        return [path, b, b + '.json', self._listen_meta(path), f"{stem}_до_синтеза{ext}", f"{stem}_до_audacity{ext}"]

    def listen_swap(self, k, other):
        """Запись строки k на самом деле — другая марка / имя (строка other): записи меняются
        местами (файлы переименовываются вместе с исходниками и правками). У other записи нет —
        запись строки k уходит под её название, у k записи не остаётся."""
        ls = self._ls()
        k, other = int(k), int(other)
        if not (0 <= k < len(ls["rows"]) and 0 <= other < len(ls["rows"])) or k == other:
            return {"error": "Выберите другую строку."}
        a, b = ls["rows"][k], ls["rows"][other]
        if not a["path"] and not b["path"]:
            return {"error": "У обеих строк нет записи."}
        self.player.stop()

        def renamed(path, row):                                 # тот же файл, та же папка — имя другой строки
            return os.path.join(os.path.dirname(path), (listen_stem(row["name"]) or 'запись') + os.path.splitext(path)[1])
        plan = {}                                               # откуда → куда (файл записи)
        if a["path"]:
            plan[a["path"]] = renamed(a["path"], b)
        if b["path"]:
            plan[b["path"]] = renamed(b["path"], a)
        norm = lambda p: os.path.normcase(os.path.abspath(p))
        srcs = {norm(p) for p in plan}
        for src, dst in plan.items():
            if os.path.exists(dst) and norm(dst) not in srcs:
                return {"error": f"В папке «{os.path.basename(os.path.dirname(dst))}» уже есть «{os.path.basename(dst)}» — "
                                 f"сначала разберитесь с ним."}
        moves = []                                              # через временные имена: A→tmp, B→A, tmp→B
        temps = {src: src + '.swap' for src in plan}
        for src in plan:
            moves += list(zip(self._listen_sidecars(src), self._listen_sidecars(temps[src])))
        for src, dst in plan.items():
            moves += list(zip(self._listen_sidecars(temps[src]), self._listen_sidecars(dst)))
        err = self._listen_move_batch(moves)                   # всё или ничего; чужие файлы не перезаписываются
        if err:
            return {"error": err}
        cache = getattr(self, '_listen_cache', None)
        if cache is not None:
            with self._listen_cache_lock:
                cache.clear()
        self._listen_scan()
        return {"ok": True, "a": a["name"], "b": b["name"], "state": self.listen_state()}

    # ---------------- универсалы: марки без цифр — в общую папку для обоих языков ----------------
    @staticmethod
    def _listen_uni_name(lang_dir_name):
        """ru_mark → uni_mark, ru → uni, Марки_ru → Марки_uni."""
        parts = re.split(r'([\W_]+)', lang_dir_name)
        out = ['uni' if p.lower() in LISTEN_LANG_DIRS else p for p in parts]
        name = ''.join(out)
        return name if name != lang_dir_name else lang_dir_name + '_uni'

    def _listen_uni_plan(self):
        ls = self._ls()
        dirs = ls.get("lang_dirs") or {}
        if not ls["folder"] or not dirs:
            return None, "Нужна папка с подпапками ru и kz (например, ru_mark и kz_mark)."
        first = dirs.get('ru') or dirs.get('kz')
        dst_dir = os.path.join(os.path.dirname(first), self._listen_uni_name(os.path.basename(first)))
        moves, taken = [], {}                                   # taken: имя → кто уже идёт в общую папку
        skip = 0
        for lang in ('ru', 'kz'):
            src = dirs.get(lang)
            if not src or os.path.normpath(src) == os.path.normpath(dst_dir):
                continue
            for f in sorted(os.listdir(src)):
                p = os.path.join(src, f)
                stem, ext = os.path.splitext(f)
                if not os.path.isfile(p) or ext.lower() not in LISTEN_EXTS or re.search(r'\d', stem):
                    continue
                key = f.lower()
                if os.path.exists(os.path.join(dst_dir, f)) or key in taken:
                    # уже есть общая запись с таким именем: эта (другого языка) уходит в «_дубли_<язык>» — не пропадает
                    moves.append((p, os.path.join(dst_dir, f'_дубли_{lang}', f), lang, True))
                    skip += 1
                else:
                    taken[key] = lang
                    moves.append((p, os.path.join(dst_dir, f), lang, False))
        return {"dirs": dirs, "dst": dst_dir, "moves": moves, "dups": skip}, None

    def listen_uni_info(self):
        """Сколько записей без цифр («универсалы») лежит в папках ru и kz и куда они уйдут."""
        plan, err = self._listen_uni_plan()
        if err:
            return {"error": err}
        rel = lambda p: os.path.relpath(p, self._ls()["folder"]).replace(os.sep, '/')
        by = lambda lg: [m for m in plan["moves"] if m[2] == lg]
        return {"n": len(plan["moves"]), "ru": len(by('ru')), "kz": len(by('kz')), "dst": rel(plan["dst"]),
                "src": ' и '.join(rel(d) for d in plan["dirs"].values()),
                "examples": [os.path.splitext(os.path.basename(m[0]))[0] for m in plan["moves"][:8]], "dups": plan["dups"]}

    def listen_uni_move(self):
        """Перенести универсалы из ru и kz в общую папку (uni_mark) — вместе с «_до_правок» и правками;
        в исходной папке их не остаётся. Одно имя в обеих — в общую идёт ru, kz-копия уходит в «_дубли_kz»."""
        plan, err = self._listen_uni_plan()
        if err:
            return {"error": err}
        self.player.stop()
        moved, failed = 0, []
        for a, b, _lang, _dup in plan["moves"]:
            err = self._listen_move_batch(list(zip(self._listen_sidecars(a), self._listen_sidecars(b))))
            if err:
                failed.append(f"{os.path.basename(a)}: {err}")
            else:
                moved += 1
        cache = getattr(self, '_listen_cache', None)
        if cache is not None:
            with self._listen_cache_lock:
                cache.clear()
        self._listen_scan()
        return {"moved": moved, "failed": failed[:10], "dups": plan["dups"],
                "dst": os.path.basename(plan["dst"]), "state": self.listen_state()}

    # ---------------- общая таблица: что где есть ----------------
    def listen_overview(self):
        """Таблица целиком: у каждой строки — есть ли запись в RU и в KZ, из какой папки (универсал — общая)."""
        ls = self._ls()
        split = bool(ls["lang_dirs"])
        kinds = ls.get("kinds") or []
        rows = []
        for k, (ru, kz) in enumerate(self._listen_base()):
            row = {"k": k, "kind": kinds[k] if k < len(kinds) else 'lang', "flag": listen_norm(ru) in (ls.get("flags") or ())}
            for lang, nm in (('ru', ru), ('kz', kz)):
                hits = self._listen_hits(nm, lang if split else None)
                p = hits[0] if hits else None
                row[lang] = {"name": nm, "file": os.path.basename(p) if p else None,
                             "dir": os.path.relpath(os.path.dirname(p), ls["folder"]).replace(os.sep, '/')
                             if p and os.path.normpath(os.path.dirname(p)) != os.path.normpath(ls["folder"]) else None,
                             "uni": bool(p) and split and listen_lang_of(p, ls["folder"]) is None,
                             "done": bool(p) and os.path.exists(self._listen_meta(p))}
            rows.append(row)
        cur = ls["rows"][ls["pos"]].get("base") if ls["rows"] and 0 <= ls["pos"] < len(ls["rows"]) else None
        return {"rows": rows, "pos": cur, "split": split,
                "miss_ru": sum(1 for x in rows if not x["ru"]["file"]), "miss_kz": sum(1 for x in rows if not x["kz"]["file"])}

    # ---------------- Audacity: туда и обратно ----------------
    def listen_to_audacity(self, part):
        """Запись на экране (с текущей правкой) — в Audacity: чистый проект, одна дорожка."""
        path = (part or {}).get("path")
        if not path or not os.path.exists(path):
            return {"error": "Нет записи на экране — отправлять нечего."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Откройте его вручную и нажмите ещё раз."}
        self.player.stop()
        try:
            seg = self._listen_render(path, part.get("ranges"), part.get("gain") or 0, part.get("tempo") or 1)
            tmp = os.path.join(tempfile.gettempdir(), f"gvox_listen_to_aud_{os.getpid()}.wav")
            seg.export(tmp, format='wav')
        except Exception as e:
            return {"error": f"Не получилось подготовить звук: {e}"}
        a = self.audacity
        a.send_command('SelectAll:')
        a.send_command('RemoveTracks:')
        a.send_command(f'Import2: Filename="{tmp}"'.replace('\\', '/'))
        a.send_command('SelectAll:')
        a.send_command('ZoomSel:')
        a.send_command('SelectNone:')
        self._listen_aud = path
        return {"ok": True}

    def listen_from_audacity(self, path):
        """Забрать правку из Audacity (всё, что на дорожках) в файл записи. Прежняя запись — в
        «_до_правок/<имя>_до_audacity», новая становится исходником для дальнейшей правки."""
        if not path or getattr(self, '_listen_aud', None) != path:
            return {"error": "В Audacity сейчас другая запись — сначала отправьте эту."}
        if not os.path.exists(path):
            return {"error": "Файл не найден."}
        tmp = os.path.join(tempfile.gettempdir(), f"gvox_listen_from_aud_{os.getpid()}.wav").replace('\\', '/')
        if os.path.exists(tmp):
            os.remove(tmp)
        a = self.audacity
        a.send_command('SelectAll:')
        a.send_command(f'Export2: Filename="{tmp}" NumChannels=1')
        for _ in range(30):
            if os.path.exists(tmp) and os.path.getsize(tmp) > 44:
                break
            time.sleep(0.1)
        else:
            return {"error": "Audacity не сохранил файл — он открыт и отвечает?"}
        time.sleep(0.2)
        self.player.stop()
        try:
            seg = AudioSegment.from_file(tmp)
            src0 = AudioSegment.from_file(self._audit_src(path))
            backup = self._audit_backup(path)
            fmt = os.path.splitext(path)[1].lstrip('.').lower() or 'wav'
            out = segment_like(seg, src0)
            self._listen_keep_original(path, 'до_audacity')
            self._listen_put_audio(path, lambda t: out.export(t, format='mp4' if fmt == 'm4a' else fmt))
            for meta in (self._listen_meta(path), backup + '.json'):
                try:
                    os.remove(meta)
                except OSError:
                    pass
        except PermissionError:
            return {"error": "Файл занят (открыт в другой программе) — закройте и повторите."}
        except Exception as e:
            return {"error": f"Не удалось сохранить: {e}"}
        cache = getattr(self, '_listen_cache', None)
        if cache is not None:
            with self._listen_cache_lock:
                cache.clear()
        return {"ok": True, "ms": len(seg), "state": self.listen_state()}

    def listen_synth_drop(self, k):
        s = self._ls()["synth"].pop(int(k), None)
        if s:
            try:
                os.remove(s["file"])
            except OSError:
                pass
        return self.listen_state()
