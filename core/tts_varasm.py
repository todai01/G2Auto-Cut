"""«Сборка» Студии, режим «Фраза с переменной»: начало (дубль) · переменная · конец (дубль).

Начало и конец — два отдельных дубля с ленты (слоты). Переменная только для прослушки:
её значение выгружается из сервиса переменных (отдельный сайт — база имён, сумм и дат,
страница Gradio) через Playwright: голос → текст → язык → эмоция → «Generate Audio» →
<audio>. Нет значения в сервисе / сервис недоступен — файл переменной выбирают сами.
Сохраняются только начало и конец — финальными файлами в «Проверенные» (прежний файл — в корзину)."""
import os
import random
import tempfile
import threading
import time

import webview
from pydub import AudioSegment

from core.tts_flow import TTS_CHUNKS_DIR, TTS_DONE_DIR, TTS_RECORDS_DIR, clean_name

VARSVC_URL = os.environ.get('GVOX_VARSVC_URL', 'http://ia-app5-lp3:5678')
VARSVC_VOICES = ['kamila_r']                          # голоса сервиса переменных (первый — по умолчанию)
VARSVC_SEL = {
    "voice": '#component-1 input',
    "text": '#component-2 textarea, #component-2 input',
    "lang": '#component-3 input',
    "emotion": '#component-4 input',
    "submit": '#component-5',
    "status": '#component-6 textarea, #component-6 input',
    "audio": '#component-7 audio',
}
VARSVC_LANG = {'ru': 'RUS', 'kz': 'KAZ'}
VARSVC_TIMEOUT_S = 120
VAR_KINDS = ('name', 'sum', 'date')
VAR_GAP_MS = 60                                       # пауза между кусками при прослушке
VA_TRACK = 'Фраза с переменной'                     # дорожка в Audacity
VAR_CACHE = os.path.join(os.path.expanduser('~'), '.gvox', 'var_cache')

_JS_B64 = """async (src) => {
    const r = await fetch(src); const b = new Uint8Array(await r.arrayBuffer());
    let s = ''; for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
    return btoa(s);
}"""


def var_random_sum(rng=random):
    """Сумма как в логике 1: N млн · (сотни + 1–99) тыс · (те же сотни + 1–99) тенге → «1101101»."""
    m = rng.randint(1, 100)
    h = rng.choice(range(100, 1000, 100))
    return str(m * 1_000_000 + (h + rng.randint(1, 99)) * 1000 + h + rng.randint(1, 99))


def var_random_date(rng=random):
    """Случайная дата ДД.ММ.ГГГГ, год не позже 2025."""
    y = rng.randint(2000, 2025)
    mo = rng.randint(1, 12)
    days = [31, 29 if y % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mo - 1]
    return f"{rng.randint(1, days):02d}.{mo:02d}.{y}"


def var_value_ok(kind, value):
    value = (value or '').strip()
    if kind == 'sum':
        return value.isdigit() and 0 < int(value) < 10 ** 12
    if kind == 'date':
        try:
            d, m, y = (int(x) for x in value.split('.'))
            return 1 <= d <= 31 and 1 <= m <= 12 and 1900 <= y <= 2025
        except ValueError:
            return False
    return bool(value)


_RU_MONTHS_GEN = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа',
                  'сентября', 'октября', 'ноября', 'декабря')
_KZ_MONTHS = ('қаңтар', 'ақпан', 'наурыз', 'сәуір', 'мамыр', 'маусым', 'шілде', 'тамыз',
              'қыркүйек', 'қазан', 'қараша', 'желтоқсан')


def var_pretty(kind, value, lang='ru'):
    """Как показать значение: (крупно, мелко). Сумма — «8 763 718 ₸» + прописью, дата — «5 марта 2020»."""
    from core.num_words import kz_words, ru_words
    value = (value or '').strip()
    if kind == 'sum' and value.isdigit():
        n = int(value)
        big = f"{n:,}".replace(',', ' ') + ' ₸'
        words = kz_words(n) + ' теңге' if lang == 'kz' else ru_words(n) + ' тенге'
        return big, words
    if kind == 'date':
        try:
            d, m, y = (int(x) for x in value.split('.'))
            if lang == 'kz':
                return f"{y} ж. {d} {_KZ_MONTHS[m - 1]}", value
            return f"{d} {_RU_MONTHS_GEN[m - 1]} {y} г.", value
        except (ValueError, IndexError):
            pass
    return value, ''


class _VarService:
    """Один браузер с открытой страницей сервиса переменных. Playwright (sync) живёт в ОДНОМ
    потоке — тот, что его запустил; вызовы из JS идут каждый в своём потоке, поэтому все
    действия с браузером выполняет свой поток, а fetch() только ставит задание и ждёт."""

    def __init__(self):
        import queue
        self.q = queue.Queue()
        self.pw = self.browser = self.page = None
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while True:
            fn, box, done = self.q.get()
            try:
                box["result"] = fn()
            except BaseException as e:            # noqa: BLE001 — отдаём вызывающему
                box["error"] = e
            finally:
                done.set()

    def _call(self, fn, timeout):
        box, done = {}, threading.Event()
        self.q.put((fn, box, done))
        if not done.wait(timeout):
            raise RuntimeError("Сервис переменных не ответил вовремя.")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def close(self):
        for obj in (self.browser, self.pw):
            try:
                if obj is self.pw and obj is not None:
                    obj.stop()
                elif obj is not None:
                    obj.close()
            except Exception:
                pass
        self.pw = self.browser = self.page = None

    def _snap(self):
        """Снимок страницы при сбое — ~/.gvox/varsvc_last.png (показать, что видел браузер)."""
        try:
            path = os.path.join(os.path.expanduser('~'), '.gvox', 'varsvc_last.png')
            os.makedirs(os.path.dirname(path), exist_ok=True)
            self.page.screenshot(path=path, full_page=True)
            return path
        except Exception:
            return ''

    def _page(self):
        if self.page is not None:
            try:
                self.page.title()
                return self.page
            except Exception:
                self.close()
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise RuntimeError("Для сервиса переменных нужен модуль Playwright (pip install playwright).")
        self.pw = sync_playwright().start()
        # Окно за краем экрана: Chrome считает его «закрытым» и замораживает отрисовку и таймеры —
        # страница Gradio остаётся белой. Эти флаги запрещают заморозку.
        args = ["--window-position=-32000,-32000", "--window-size=1400,1000", "--mute-audio",
                "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                "--disable-background-timer-throttling", "--disable-features=CalculateNativeWinOcclusion"]
        if os.environ.get('GVOX_VARSVC_SHOW'):            # отладка: окно на экране
            args = [a for a in args if not a.startswith('--window-position')]
        last = None
        exe = os.environ.get('GVOX_BROWSER')
        for channel in (("exe",) if exe else ()) + ("chrome", "msedge", None):
            try:
                kw = {"headless": False, "args": args}
                if channel == "exe":
                    kw["executable_path"] = exe
                elif channel:
                    kw["channel"] = channel
                self.browser = self.pw.chromium.launch(**kw)
                break
            except Exception as e:
                last = e
        if self.browser is None:
            self.close()
            raise RuntimeError(f"Не удалось открыть браузер (Chrome / Edge): {last}")
        self.page = self.browser.new_page()
        try:
            self.page.goto(VARSVC_URL, timeout=60000, wait_until='domcontentloaded')
            self.page.wait_for_selector(VARSVC_SEL["submit"], state='visible', timeout=60000)
            from core.browser_hide import hide_browser_taskbar
            hide_browser_taskbar(self.page, f"gvox-vars-{os.getpid()}")
        except Exception as e:
            snap = self._snap()
            self.close()
            raise RuntimeError(f"Сервис переменных не открылся ({VARSVC_URL}): {str(e).splitlines()[0]}"
                               + (f"\nСнимок страницы: {snap}" if snap else '')
                               + "\nМожно выбрать файл переменной самому.")
        return self.page

    @staticmethod
    def _pick(page, sel, value):
        """Выпадающий список Gradio: ввести значение и нажать Enter."""
        box = page.locator(sel).first
        box.click()
        box.fill('')
        box.type(value, delay=20)
        page.keyboard.press('Enter')
        page.wait_for_timeout(250)

    def fetch(self, voice, text, lang, dst):
        def job():
            page = self._page()
            try:
                return self._fetch(page, voice, text, lang, dst)
            except LookupError:
                raise
            except Exception as e:
                snap = self._snap()
                self.close()                              # в следующий раз — с чистой страницы
                raise RuntimeError(f"{str(e).splitlines()[0] if str(e) else e!r}" + (f"\nСнимок страницы: {snap}" if snap else ''))
        return self._call(job, VARSVC_TIMEOUT_S + 150)

    def _fetch(self, page, voice, text, lang, dst):
        before = page.evaluate(f"() => {{ const a = document.querySelector('{VARSVC_SEL['audio']}'); return a ? (a.currentSrc || a.src || '') : ''; }}")
        self._pick(page, VARSVC_SEL["voice"], voice)
        t = page.locator(VARSVC_SEL["text"]).first
        t.fill(text)
        self._pick(page, VARSVC_SEL["lang"], VARSVC_LANG.get(lang, 'RUS'))
        self._pick(page, VARSVC_SEL["emotion"], 'neutral')
        page.click(VARSVC_SEL["submit"])
        end = time.time() + VARSVC_TIMEOUT_S
        src = ''
        while time.time() < end:
            page.wait_for_timeout(400)
            src = page.evaluate(f"() => {{ const a = document.querySelector('{VARSVC_SEL['audio']}'); return a ? (a.currentSrc || a.src || '') : ''; }}")
            if src and src != before:
                break
            status = ''
            try:
                status = page.locator(VARSVC_SEL["status"]).first.input_value(timeout=500)
            except Exception:
                pass
            low = status.lower()
            if status and ('ошиб' in low or 'error' in low or 'не най' in low or 'not found' in low):
                raise LookupError(status.strip())
        else:
            raise RuntimeError("Сервис переменных не вернул аудио за 2 минуты.")
        import base64
        data = base64.b64decode(page.evaluate(_JS_B64, src))
        tmp = dst + '.part'
        with open(tmp, 'wb') as f:
            f.write(data)
        os.replace(tmp, dst)
        return dst


class TtsVarAsmMixin:

    def _va(self):
        st = self._tts()
        va = st.setdefault("varasm", {})
        va.setdefault("start", None)                      # номер дубля на ленте
        va.setdefault("end", None)
        va.setdefault("kind", "sum")
        va.setdefault("lang", None)
        va.setdefault("voice", VARSVC_VOICES[0])
        va.setdefault("name", "")                          # имя для «Имя» — вводит пользователь
        va.setdefault("base", "")                          # название, если дубли без фразы
        va.setdefault("value", "")                         # последнее значение переменной
        va.setdefault("file", "")                          # файл переменной (из сервиса или свой)
        va.setdefault("end_shared", True)                  # конец общий для многих фраз («…это вы?») — сохраняется один раз
        return va

    def _va_take(self, ref):
        """Дубль слота. Слот хранит файл дубля (номер на ленте меняется при удалении)."""
        st = self._tts()
        if not ref:
            return None
        for t in st["takes"]:
            if t.get("file") == ref and not t.get("rejected"):
                return t
        return None

    def _va_idx(self, ref):
        t = self._va_take(ref)
        return self._tts()["takes"].index(t) if t else None

    def _va_lang(self):
        va = self._va()
        if va.get("lang") in ('ru', 'kz'):
            return va["lang"]
        for key in ("start", "end"):
            t = self._va_take(va.get(key))
            if t and t.get("unit") is not None:
                return self._tts_unit_lang(t["unit"])
        return self._tts().get("lang", "ru")

    def _va_names(self):
        """Куда сохранятся начало и конец: название фразы дубля, иначе <название>_start / _end."""
        va, st = self._va(), self._tts()
        out = {}
        base = clean_name(va.get("base") or '')
        for key in ("start", "end"):
            t = self._va_take(va.get(key))
            u = st["units"][t["unit"]] if t and t.get("unit") is not None and t["unit"] < len(st["units"]) else None
            nm = clean_name(u["name"]) if u else ''
            out[key] = nm or (f"{base}_{key}" if base else '')
        return out

    def tts_varasm_state(self):
        va = self._va()
        st = self._tts()

        def slot(key):
            t = self._va_take(va.get(key))
            if not t:
                return None
            u = st["units"][t["unit"]] if t.get("unit") is not None and t["unit"] < len(st["units"]) else None
            return {"i": self._va_idx(va[key]), "chunk": t.get("chunk"), "name": u["name"] if u else '',
                    "text": (u or {}).get("text") or t.get("heard") or '', "ms": t.get("ms", 0),
                    "synth": bool(t.get("synth")), "live_i": self._va_idx(t.get("synth_of"))}
        return {"start": slot("start"), "end": slot("end"), "kind": va["kind"], "lang": self._va_lang(),
                "voice": va["voice"], "voices": list(VARSVC_VOICES), "name": va["name"], "base": va["base"],
                "value": va["value"], "pretty": var_pretty(va["kind"], va["value"], self._va_lang()), "synth": bool(va.get("synth")), "file": va["file"] if va["file"] and os.path.exists(va["file"]) else '',
                "names": self._va_names(), "url": VARSVC_URL,
                "end_shared": bool(va.get("end_shared")), "end_done": self._va_end_done(),
                "start_done": self._va_done("start")}

    def _va_done(self, key):
        """Файл слота уже лежит в «Проверенные» (ячейка зелёная)."""
        wd = self._tts().get("work_dir")
        nm = self._va_names().get(key)
        return bool(wd and nm and self._va_take(self._va().get(key))
                    and os.path.exists(os.path.join(wd, TTS_DONE_DIR, nm + '.wav')))

    def _va_end_done(self):
        """Конец уже лежит в «Проверенные» — общий конец второй раз не сохраняем."""
        wd = self._tts().get("work_dir")
        nm = self._va_names().get("end")
        return bool(wd and nm and self._va_take(self._va().get("end"))
                    and os.path.exists(os.path.join(wd, TTS_DONE_DIR, nm + '.wav')))

    def tts_varasm_set(self, kw=None, **more):
        """Из JS приходит один словарь: {start: i, end: i, kind, lang, voice, name, base}."""
        kw = {**(kw or {}), **more}
        va = self._va()
        for key in ("start", "end"):
            if key in kw:
                v, takes = kw[key], self._tts()["takes"]
                va[key] = takes[int(v)]["file"] if v is not None and 0 <= int(v) < len(takes) else None
        if kw.get("kind") in VAR_KINDS and kw["kind"] != va["kind"]:
            va["kind"], va["value"], va["file"] = kw["kind"], '', ''
        if "lang" in kw and kw["lang"] in ('ru', 'kz', None):
            if kw["lang"] != va.get("lang"):
                va["file"] = ''
            va["lang"] = kw["lang"]
        if kw.get("voice"):
            va["voice"] = str(kw["voice"])
        if "end_shared" in kw:
            va["end_shared"] = bool(kw["end_shared"])
        for key in ("name", "base"):
            if key in kw:
                va[key] = str(kw[key] or '').strip()
        self._tts_save()
        return self.tts_varasm_state()

    def _va_service(self):
        if getattr(self, '_va_svc', None) is None:
            self._va_svc = _VarService()
        return self._va_svc

    def tts_varasm_fetch(self, value=None):
        """Значение переменной из сервиса: сумма / дата — случайные (или заданное), имя — введённое."""
        va = self._va()
        kind, lang = va["kind"], self._va_lang()
        if kind == 'name':
            value = (value or va.get("name") or '').strip()
            if not value:
                return {"error": "need_name"}
        elif not value:
            value = var_random_sum() if kind == 'sum' else var_random_date()
        if not var_value_ok(kind, value):
            return {"error": "Сумма — только цифры слитно (1101101), дата — ДД.ММ.ГГГГ, год не позже 2025."}
        os.makedirs(VAR_CACHE, exist_ok=True)
        safe = clean_name(f"{va['voice']}_{lang}_{kind}_{value}") or f"var_{int(time.time())}"
        dst = os.path.join(VAR_CACHE, safe + '.wav')
        if not os.path.exists(dst):
            try:
                self._va_service().fetch(va["voice"], value, lang, dst)
            except LookupError as e:
                return {"error": "missing", "message": f"В сервисе нет этого значения ({e}). Загрузите файл переменной сами.",
                        "value": value}
            except Exception as e:
                return {"error": "service", "message": f"{e}\nМожно выбрать файл переменной самому.", "value": value}
        va["value"], va["file"], va["synth"] = value, dst, False
        self._tts_save()
        return {**self.tts_varasm_state(), "fetched": True}

    def tts_varasm_synth(self):
        """Переменная синтезом: голос — образец из дубля «Начало» (его звук и транскрипт — текст фразы),
        текст — значение словами («пятнадцать миллионов … тенге»). Ждёт результат (до ~3 мин)."""
        va = self._va()
        st = self._tts()
        t = self._va_take(va.get("start"))
        if not t:
            return {"error": "Поставьте дубль в «Начало» — его голос и текст станут образцом для синтеза."}
        kind, lang = va["kind"], self._va_lang()
        value = va.get("value") or ''
        if kind == 'name':
            value = (va.get("name") or '').strip()
            if not value:
                return {"error": "need_name"}
        elif not value:
            value = var_random_sum() if kind == 'sum' else var_random_date()
        big, words = var_pretty(kind, value, lang)
        text = words if kind == 'sum' else big
        u = st["units"][t["unit"]] if t.get("unit") is not None and t["unit"] < len(st["units"]) else None
        ref_text = ((u or {}).get("text") or t.get("heard") or '').strip()
        if not ref_text:
            return {"error": "У дубля «Начало» нет текста (транскрипта) — привяжите его к фразе."}
        src = os.path.join(st["work_dir"], t["file"])
        if not os.path.exists(src):
            return {"error": "Файл дубля «Начало» пропал."}
        os.makedirs(VAR_CACHE, exist_ok=True)
        ref = os.path.join(tempfile.gettempdir(), f"gvox_varasm_ref_{os.getpid()}.wav")
        AudioSegment.from_file(src).export(ref, format="wav")
        import hashlib
        key = hashlib.sha1(f"{t['file']}|{os.path.getmtime(src)}|{lang}|{text}".encode('utf-8')).hexdigest()[:12]
        dst = os.path.join(VAR_CACHE, f"synth_{kind}_{key}.wav")
        if not os.path.exists(dst):
            done, box = threading.Event(), {}

            def job(worker):
                try:
                    self._synth_request(worker, ref, ref_text, lang, text, dst)
                except Exception as e:                # noqa: BLE001
                    worker._close()
                    box["error"] = str(e)
                finally:
                    done.set()
            self._synth_worker_get().add(job, front=True)
            if not done.wait(240):
                return {"error": "Сервис синтеза не ответил за 4 минуты."}
            if box.get("error") or not os.path.exists(dst):
                return {"error": "Синтез не удался: " + (box.get("error") or "нет файла")}
        va["value"], va["file"], va["synth"] = value, dst, True
        self._tts_save()
        return {**self.tts_varasm_state(), "fetched": True, "synth_text": text}

    def tts_varasm_synth_piece(self, key):
        """«✦ Синтез» в слоте «Начало» / «Конец»: фраза дубля синтезом её же голосом — образец — живой дубль
        (его звук и текст фразы), синтезируется тот же текст. Результат — НОВЫЙ дубль этой фразы (повтор на ленте,
        `synth`, `synth_of` — живой), он встаёт в слот; живой остаётся на ленте («↶ живой» возвращает его)."""
        if key not in ('start', 'end'):
            return {"error": "Нет такого слота."}
        va = self._va()
        st = self._tts()
        t = self._va_take(va.get(key))
        if not t:
            return {"error": "Поставьте дубль в слот — его голос и текст станут образцом."}
        live = self._va_take(t.get("synth_of")) or t          # образец — всегда живая запись, не синтез из синтеза
        u = st["units"][live["unit"]] if live.get("unit") is not None and live["unit"] < len(st["units"]) else None
        text = ((u or {}).get("text") or live.get("heard") or '').strip()
        if not text:
            return {"error": "У дубля нет текста (транскрипта) — привяжите его к фразе."}
        src = os.path.join(st["work_dir"], live["file"])
        if not os.path.exists(src):
            return {"error": "Файл дубля пропал."}
        lang = self._tts_unit_lang(live["unit"]) if live.get("unit") is not None else self._va_lang()
        ref = os.path.join(tempfile.gettempdir(), f"gvox_varasm_pref_{os.getpid()}_{key}.wav")
        AudioSegment.from_file(src).export(ref, format="wav")
        out = os.path.join(tempfile.gettempdir(), f"gvox_varasm_piece_{os.getpid()}_{key}_{time.time_ns()}.wav")
        done, box = threading.Event(), {}

        def job(worker):
            try:
                self._synth_request(worker, ref, text, lang, text, out)
            except Exception as e:                    # noqa: BLE001
                worker._close()
                box["error"] = str(e)
            finally:
                done.set()
        self._synth_worker_get().add(job, front=True)
        if not done.wait(240):
            return {"error": "Сервис синтеза не ответил за 4 минуты."}
        if box.get("error") or not os.path.exists(out):
            return {"error": "Синтез не удался: " + (box.get("error") or "нет файла")}
        from utils.wav_io import export_like
        import shutil
        seg = AudioSegment.from_file(out)
        wd = st["work_dir"]
        n = max([x.get("chunk", 0) for x in st["takes"]] + [0]) + 1
        os.makedirs(os.path.join(wd, TTS_CHUNKS_DIR), exist_ok=True)
        rel = os.path.join(TTS_CHUNKS_DIR, f"{n:04d}.wav")
        export_like(seg, os.path.join(wd, rel), src)          # формат — как у живого дубля
        raw = os.path.join(wd, TTS_RECORDS_DIR, f"Синтез_{n:04d}_{time.time_ns()}.wav")
        os.makedirs(os.path.dirname(raw), exist_ok=True)
        shutil.copy2(os.path.join(wd, rel), raw)
        try:
            os.remove(out)
        except OSError:
            pass
        ms = len(AudioSegment.from_file(os.path.join(wd, rel)))
        st["takes"].append({"file": rel, "start_ms": 0, "ms": ms, "orig": [0, ms], "raw": raw, "heard": '',
                            "listened": False, "chunk": n, "unit": live.get("unit"), "score": 1.0, "status": "manual",
                            "synth": True, "synth_of": live["file"]})
        va[key] = rel
        self._tts_save()
        return {**self.tts_varasm_state(), "index": len(st["takes"]) - 1}

    def tts_varasm_pick_file(self, path=None):
        """Свой файл переменной (нет в сервисе / сервис недоступен)."""
        if path is None:
            picked = webview.windows[0].create_file_dialog(
                webview.FileDialog.OPEN, allow_multiple=False,
                file_types=('Аудио (*.wav;*.mp3;*.flac;*.ogg)', 'Все файлы (*.*)'))
            if not picked:
                return {"error": "cancel"}
            path = picked if isinstance(picked, str) else picked[0]
        if not os.path.exists(path):
            return {"error": "Файл не найден."}
        va = self._va()
        va["file"], va["value"], va["synth"] = path, os.path.splitext(os.path.basename(path))[0], False
        self._tts_save()
        return self.tts_varasm_state()

    def _va_piece(self, key):
        """Начало / конец так, как сохранятся (громкость, темп из «Сборки»)."""
        st = self._tts()
        t = self._va_take(self._va().get(key))
        if not t:
            return None
        src = os.path.join(st["work_dir"], t["file"])
        if not os.path.exists(src):
            return None
        try:
            src = self._tts_preview(src, *self._tts_sound(t))
        except Exception:
            pass
        return AudioSegment.from_file(src)

    def tts_varasm_play(self):
        """Слушать: начало · переменная · конец (каждый раз как есть сейчас)."""
        va = self._va()
        a, b = self._va_piece("start"), self._va_piece("end")
        if a is None and b is None:
            return {"error": "Поставьте дубли в «Начало» и «Конец»."}
        like = a if a is not None else b
        parts = [a] if a is not None else []
        if va.get("file") and os.path.exists(va["file"]):
            v = AudioSegment.from_file(va["file"])
            v = v.set_channels(like.channels).set_frame_rate(like.frame_rate).set_sample_width(like.sample_width)
            if v.dBFS != float('-inf') and like.dBFS != float('-inf'):
                v = v.apply_gain(max(-15.0, min(15.0, like.dBFS - v.dBFS)))
            parts.append(v)
        if b is not None:
            parts.append(b.set_channels(like.channels).set_frame_rate(like.frame_rate).set_sample_width(like.sample_width))
        gap = AudioSegment.silent(duration=VAR_GAP_MS, frame_rate=like.frame_rate).set_channels(like.channels).set_sample_width(like.sample_width)
        out = parts[0]
        for p in parts[1:]:
            out = out + gap + p
        self._va_n = getattr(self, '_va_n', 0) + 1
        dst = os.path.join(tempfile.gettempdir(), f"gvox_varasm_{os.getpid()}_{self._va_n}.wav")
        out.export(dst, format="wav")
        old = getattr(self, '_va_tmp', None)
        self._va_tmp = dst
        if old and old != dst:
            try:
                os.remove(old)
            except OSError:
                pass
        self.player.play(dst)
        return {"playing": True, "ms": len(out), "var": bool(va.get("file"))}

    def tts_varasm_to_audacity(self):
        """Сборка — в Audacity: чистый проект, одна дорожка, три клипа по порядку с паузой —
        «начало», значение переменной (клип назван значением), «конец». Нет переменной — без неё."""
        va = self._va()
        st = self._tts()
        if not (self._va_take(va.get("start")) or self._va_take(va.get("end"))):
            return {"error": "Поставьте дубли в «Начало» и «Конец»."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Откройте его вручную и нажмите ещё раз."}
        import shutil
        tmpd = os.path.join(tempfile.gettempdir(), f"gvox_varasm_aud_{os.getpid()}")
        shutil.rmtree(tmpd, ignore_errors=True)
        os.makedirs(tmpd, exist_ok=True)
        files = []
        for key, label in (("start", "начало"), ("var", None), ("end", "конец")):
            if key == "var":
                if va.get("file") and os.path.exists(va["file"]):
                    name = clean_name(var_pretty(va["kind"], va["value"], self._va_lang())[0]) or 'переменная'
                    dst = os.path.join(tmpd, f"2_{name}.wav")
                    AudioSegment.from_file(va["file"]).export(dst, format="wav")
                    files.append(dst)
                continue
            t = self._va_take(va.get(key))
            if not t:
                continue
            src = os.path.join(st["work_dir"], t["file"])
            if not os.path.exists(src):
                continue
            try:
                src = self._tts_preview(src, *self._tts_sound(t))
            except Exception:
                pass
            dst = os.path.join(tmpd, f"{1 if key == 'start' else 3}_{label}.wav")
            shutil.copy(src, dst)
            files.append(dst)
        a = self.audacity
        a.send_command('SelectAll:')
        self._find_forget()
        a.send_command('RemoveTracks:')
        a.send_command('NewMonoTrack:')
        a.send_command(f'SetTrack: Track=0 Name="{VA_TRACK}"')
        pos = 0.0
        for f in files:
            ln = self._import_clip_to_track0(f, pos)
            pos += (ln or 0) + self.AUD_FRAG_GAP
        a.send_command('SelectTracks: Track=0 Mode=Set')
        a.send_command(f'SelectTime: Start=0 End={pos + 0.5} RelativeTo=ProjectStart')
        a.send_command('ZoomSel:')
        a.send_command('SelectNone:')
        return {"status": "ok", "clips": [os.path.basename(f)[2:-4] for f in files]}

    def tts_varasm_from_audacity(self, save=False):
        """Забрать правку из Audacity: на дорожке «Фраза с переменной» клип «начало» (или первый) —
        в дубль начала, «конец» (или последний) — в дубль конца; переменная не берётся.
        save=True — сразу «Сохранить начало и конец»."""
        va = self._va()
        st = self._tts()
        info = self._aud_info('Tracks') or []
        names = [str(x.get("name", '')) for x in info if isinstance(x, dict)]
        ti = names.index(VA_TRACK) if VA_TRACK in names else (0 if names else None)
        if ti is None:
            return {"error": "В Audacity нет открытого проекта со сборкой — сначала «В Audacity»."}
        clips = []
        for c in self._aud_info('Clips') or []:
            try:
                if int(c.get("track", -1)) == ti:
                    clips.append((float(c["start"]), float(c["end"]), str(c.get("name") or '')))
            except (TypeError, ValueError, KeyError, AttributeError):
                continue
        clips.sort()
        if len(clips) < 2:
            return {"error": f"На дорожке клипов: {len(clips)}. Нужны отдельные клипы «начало» и «конец» — не склеивайте их с переменной."}
        def find(word, default):
            hit = [c for c in clips if word in c[2].lower()]
            return hit[0] if hit else default
        want = {"start": find('начало', clips[0]), "end": find('конец', clips[-1])}
        tmpd = tempfile.mkdtemp(prefix='gvox_varasm_back_')
        a, got = self.audacity, []
        for key, (c0, c1, _n) in want.items():
            t = self._va_take(va.get(key))
            if not t:
                continue
            tmp = os.path.join(tmpd, f"{key}.wav")
            a.send_command(f'SelectTracks: Track={ti} Mode=Set')
            a.send_command(f'SelectTime: Start={c0:.3f} End={c1:.3f} RelativeTo=ProjectStart')
            a.send_command(f'Export2: Filename="{tmp.replace(chr(92), "/")}" NumChannels=1')
            for _ in range(50):
                if os.path.exists(tmp) and os.path.getsize(tmp) > 44:
                    break
                time.sleep(0.1)
            else:
                return {"error": f"Audacity не сохранил клип «{'начало' if key == 'start' else 'конец'}»."}
            time.sleep(0.2)
            self._tts_take_apply_audio(st["takes"].index(t), tmp)
            got.append('начало' if key == 'start' else 'конец')
        a.send_command('SelectNone:')
        if save:
            r = self.tts_varasm_save()
            return {**r, "taken": got} if not r.get("error") else r
        return {**self.tts_varasm_state(), "taken": got, "state": self.tts_state()}

    def tts_varasm_save(self):
        """Сохранить начало и конец финальными файлами в «Проверенные» (прежний файл с тем же именем — в корзину)."""
        st = self._tts()
        wd = st.get("work_dir")
        if not wd:
            return {"error": "Сначала откройте проект Студии."}
        va, names = self._va(), self._va_names()
        todo = [k for k in ("start", "end") if self._va_take(va.get(k))]
        if not todo:
            return {"error": "Поставьте дубли в «Начало» и «Конец»."}
        # Общий конец («…это вы?») — один на много фраз: уже сохранён — сохраняем только начало.
        kept_end = "end" in todo and va.get("end_shared") and self._va_end_done()
        if kept_end:
            todo.remove("end")
            if not todo:
                return {"error": "Конец уже сохранён (общий). Поставьте дубль в «Начало»."}
        miss = [k for k in todo if not names[k]]
        if miss:
            return {"error": "need_base"}
        d = os.path.join(wd, TTS_DONE_DIR)
        os.makedirs(d, exist_ok=True)
        saved = []
        for k in todo:
            t = self._va_take(va[k])
            src = os.path.join(wd, t["file"])
            if not os.path.exists(src):
                return {"error": f"Файл дубля пропал: {t['file']}"}
            dst = os.path.join(d, names[k] + '.wav')
            if os.path.exists(dst):
                self._tts_trash(dst)
            self._tts_render_final(src, dst, *self._tts_sound(t))
            t["varasm_saved"] = os.path.basename(dst)
            saved.append(os.path.basename(dst))
        self._tts_save()
        return {**self.tts_varasm_state(), "saved": saved, "dir": TTS_DONE_DIR, "kept_end": bool(kept_end)}
