"""«Разбор записи переменных» → «Аудит»: недостающие куски дат — синтезом голосом диктора.

Образец — начальная фраза (аудиофайл) и её расшифровка, которую вписывает пользователь; синтезируется каждый недостающий кусок
словами («тринадцатого», «января», «две тысячи двадцать шестого года» — `aud_words`), по одному, с паузой между запросами.
Готовый файл ложится туда же, где лежат сырые куски разбора (`<куски>/<блок>/Дни|Месяцы|Годы/<число>.wav`): дальше —
обычная сборка в Audacity и «Финал». Что синтезировано — `<куски>/Сборки/синтез.json` (метка «синтез» в аудите).
Существующие файлы не перезаписываются."""
import json
import os
import tempfile
import threading
import time

from core.raw_sums import RS_PAD, rs_cat_dir, rs_normalize_file
from core.rsum_audit import aud_expected, aud_words

RSUM_SAMPLE_FILE = os.path.join(os.path.expanduser('~'), '.gvox', 'rsum_synth_sample.json')
RSUM_SYNTH_PAUSE = 2.0          # с между запросами к сервису (после ошибки — ×5)
RSUM_SYNTH_WAIT = 240           # с на один кусок


def rsum_synth_log_path(out):
    return os.path.join(out, 'Сборки', 'синтез.json')


def rsum_synth_marks(out):
    """{(класс, число)} синтезированных кусков."""
    try:
        with open(rsum_synth_log_path(out), 'r', encoding='utf-8') as f:
            return {(c, int(n)) for c, n in json.load(f).get("pieces", [])}
    except (OSError, ValueError, TypeError):
        return set()


def _mark(out, cat, n):
    p = rsum_synth_log_path(out)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    have = sorted(rsum_synth_marks(out) | {(cat, int(n))})
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({"pieces": [[c, k] for c, k in have]}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


RSUM_CTX_WORDS = 3              # слов из конца начальной фразы перед переменной (для интонации), 0 — без них
CTX_GAP_MS = 90                 # пауза после точки, по которой отрезается подводка


def rsum_synth_text(sample_text, words, ctx=RSUM_CTX_WORDS):
    """Текст синтеза: последние ctx слов начальной фразы с точкой, потом части даты через запятую, в конце точка:
    «Банк предоставляет только эту дату» + [«четырнадцатого», «января»] → («только эту дату. четырнадцатого, января.»,
    «только эту дату»). words — строка или список частей."""
    import re
    parts = [str(w).strip().rstrip('.') for w in ([words] if isinstance(words, str) else words) if str(w).strip()]
    var = (', '.join(parts) + '.') if parts else ''              # «четырнадцатого, марта.»
    tail = [w for w in re.sub(r'[^\w\s-]', ' ', str(sample_text or '')).split() if w][-max(0, int(ctx or 0)):] if ctx else []
    if not tail:
        return var, ''
    lead = ' '.join(tail)
    return f'{lead}. {var}', lead


def rsum_date_words(tdata, cat, n, chosen=None):
    """Части даты для синтеза куска (cat, n) — словами, по порядку день · месяц · год: chosen ({класс: число}, из конструктора)
    или строка таблицы, где этот кусок есть; месяца там нет — без месяца."""
    from core.raw_sums import RS_DATE_CATS, rs_date_key
    _g, cl = str(cat).split('|', 1)
    vals = dict(chosen or {})
    if not vals:
        for ph in (tdata or {}).get("phrases", []):
            cells = [c for c in ph.get("cells", []) if c.get("cat") and c["cat"][0] in RS_DATE_CATS]
            keys = {(rs_date_key(c.get("group"), c["cat"][0]), int(c["cat"][1])) for c in cells}
            if (cat, int(n)) in keys:
                vals = {k: v for k, v in keys}
                break
    vals[cat] = int(n)                                     # месяца нет (не выбран / нет в строке) — синтез без месяца
    # день и месяц — из общего блока, год — из своего: порядок по классу, не по блоку
    by_cl = {}
    for k, v in vals.items():
        if '|' in str(k):
            by_cl.setdefault(str(k).split('|', 1)[1], (k, v))
    by_cl[cl] = (cat, int(n))
    return [aud_words(*by_cl[c]) for c in RS_DATE_CATS if c in by_cl]


def rsum_synth_cut_ctx(seg, lead, words):
    """Отрезать подводку (слова начальной фразы до точки): пауза после точки, ближайшая к ожидаемой границе по доле букв.
    → кусок после паузы или None (паузы не нашлось — оставить как есть)."""
    import numpy as np
    x = np.frombuffer(seg.set_sample_width(2).set_channels(1).raw_data, '<i2').astype(np.float64) / 32768.0
    rate, hop = seg.frame_rate, max(1, seg.frame_rate // 100)              # кадр 10 мс
    n = len(x) // hop
    if n < 20:
        return None
    e = np.sqrt(np.mean(x[:n * hop].reshape(n, hop) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(e)
    on = db > max(-55.0, float(db.max()) - 32.0)
    idx = np.nonzero(on)[0]
    if len(idx) < 5:
        return None
    a, b = int(idx[0]), int(idx[-1])
    la, lb = len(lead.replace(' ', '')), len(str(words).replace(' ', ''))
    t_exp = a + (b - a) * la / max(1, la + lb)
    gaps, k = [], a
    while k <= b:
        if not on[k]:
            j = k
            while j <= b and not on[j]:
                j += 1
            if (j - k) * 10 >= CTX_GAP_MS:
                gaps.append((k, j))
            k = j
        else:
            k += 1
    lo, hi = a + 0.35 * (t_exp - a), b - 0.25 * (b - t_exp)
    gaps = [g for g in gaps if lo <= (g[0] + g[1]) / 2 <= hi]
    if not gaps:
        return None
    g0, g1 = min(gaps, key=lambda g: abs((g[0] + g[1]) / 2 - t_exp))
    cut = max(g0, g1 - 4) * 10                                            # мс: перед голосом переменной 40 мс тишины
    return seg[cut:]


def rsum_synth_fit(raw, dst, like=None, ref_loud=None, lead='', words=''):
    """Синтез → кусок: подводка (lead — слова начальной фразы до точки) отрезается по паузе, голос с запасом RS_PAD по краям,
    формат — как у соседнего куска класса (like) или как есть, громкость — по образцу. Запись через .part → os.replace.
    → False, если подводку отрезать не удалось (файл тогда целиком — дорезать в Audacity), иначе True."""
    import numpy as np
    from pydub import AudioSegment
    from core.voice_trim import voice_span
    from utils.wav_io import segment_like
    seg = AudioSegment.from_file(raw)
    cut_ok = True
    if lead:
        rest = rsum_synth_cut_ctx(seg, lead, words)
        if rest is None:
            cut_ok = False
        else:
            seg = rest
    x = np.frombuffer(seg.set_sample_width(2).raw_data, '<i2').reshape(-1, seg.channels)
    try:
        v0, v1, _ = voice_span(x.astype(np.float64) / 32768.0, seg.frame_rate)
        pad = int(RS_PAD * 1000)
        if v1 > v0:
            seg = seg[max(0, v0 - pad):min(len(seg), v1 + pad)]
    except Exception:
        pass
    if like and os.path.exists(like):
        seg = segment_like(seg, AudioSegment.from_file(like))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    part = dst + '.part.wav'
    seg.export(part, format='wav')
    os.replace(part, dst)
    if ref_loud is not None:
        rs_normalize_file(dst, ref_loud)
    return cut_ok


rsum_synth_mark = _mark


def rsum_synth_one(api, sample, sample_text, words, dst, like=None, ctx=RSUM_CTX_WORDS, info=None):
    """Один кусок синтезом (ждёт до RSUM_SYNTH_WAIT): образец sample с расшифровкой sample_text, текст — подводка из ctx последних
    слов начальной фразы с точкой + части даты с точками (`rsum_synth_text`) → dst ЦЕЛИКОМ (подводка остаётся — режет пользователь;
    тишина по краям с запасом, формат как у like, громкость по образцу). → None или текст ошибки; info (dict) получает "text".
    Существующий dst не перезаписывается."""
    text, lead = rsum_synth_text(sample_text, words, ctx)
    if info is not None:
        info["text"] = text
    from pydub import AudioSegment
    if os.path.exists(dst):
        return 'Файл уже есть.'
    ref = os.path.join(tempfile.gettempdir(), f'gvox_rsum_ref1_{os.getpid()}_{time.time_ns()}.wav')
    raw = os.path.join(tempfile.gettempdir(), f'gvox_rsum_syn1_{os.getpid()}_{time.time_ns()}.wav')
    try:
        seg = AudioSegment.from_file(sample)
        seg.export(ref, format='wav')
        try:
            ref_loud = api._loudness(seg)
        except Exception:
            ref_loud = None
        done, box = threading.Event(), {}

        def job(worker):
            try:
                api._synth_request(worker, ref, sample_text, 'ru', text, raw)
            except Exception as e:                      # noqa: BLE001
                try:
                    worker._close()
                except Exception:
                    pass
                box["error"] = str(e)
            finally:
                done.set()
        api._synth_worker_get().add(job, front=True)
        if not done.wait(RSUM_SYNTH_WAIT):
            return 'Сервис синтеза не ответил за 4 минуты.'
        if box.get("error") or not os.path.exists(raw):
            return 'Синтез не удался: ' + (box.get("error") or 'нет файла')
        rsum_synth_fit(raw, dst, like, ref_loud)               # подводка остаётся в файле — режет пользователь
        return None
    except Exception as e:                              # noqa: BLE001
        return f'Синтез не удался: {e}'
    finally:
        for f in (ref, raw):
            try:
                os.remove(f)
            except OSError:
                pass


class RsumSynthMixin:
    """Синтез недостающих кусков дат во вкладке «Аудит» окна разбора."""

    def _rs_synth(self):
        s = self.__dict__.get('_rs_synth_st')
        if s is None:
            s = self._rs_synth_st = {"running": False, "done": 0, "total": 0, "cur": '', "errors": [], "stop": False}
        return s

    def rsum_synth_sample(self):
        """Сохранённый образец: {"path", "text"} (файл может уже не существовать)."""
        try:
            with open(RSUM_SAMPLE_FILE, 'r', encoding='utf-8') as f:
                smp = json.load(f)
        except (OSError, ValueError):
            smp = {}
        st = self._rsum()
        path = smp.get("path") if smp.get("path") and os.path.exists(smp["path"]) else (st.get("ctx_start") or '')
        ctx = smp.get("ctx")
        return {"path": path if path and os.path.exists(path) else '', "text": smp.get("text") or '',
                "ctx": RSUM_CTX_WORDS if ctx is None else int(ctx)}

    @staticmethod
    def _rs_ctx(ctx):
        try:
            return max(0, min(8, int(ctx)))
        except (TypeError, ValueError):
            return RSUM_CTX_WORDS

    def rsum_synth_preview(self, text, ctx=RSUM_CTX_WORDS):
        """Как прозвучит текст синтеза: «только эту дату. четырнадцатого»."""
        return {"text": rsum_synth_text(text, ['четырнадцатого', 'января'], self._rs_ctx(ctx))[0]}

    def rsum_synth_set_sample(self, path, text, ctx=RSUM_CTX_WORDS):
        """Запомнить образец (начальная фраза) и расшифровку — для «✦ Синтез» в конструкторе."""
        path, text = str(path or ''), ' '.join(str(text or '').split())
        if not path or not os.path.exists(path):
            return {"error": "Файл начальной фразы не найден."}
        if not text:
            return {"error": "Нужна расшифровка начальной фразы — что именно в ней сказано."}
        try:
            os.makedirs(os.path.dirname(RSUM_SAMPLE_FILE), exist_ok=True)
            with open(RSUM_SAMPLE_FILE, 'w', encoding='utf-8') as f:
                json.dump({"path": path, "text": text, "ctx": self._rs_ctx(ctx)}, f, ensure_ascii=False)
        except OSError as e:
            return {"error": str(e)}
        return {"ok": True, "path": path, "text": text, "ctx": self._rs_ctx(ctx)}

    def rsum_synth_pick_sample(self):
        import webview
        picked = webview.windows[0].create_file_dialog(
            webview.FileDialog.OPEN, file_types=('Аудио (*.wav;*.mp3;*.ogg;*.flac;*.m4a)', 'Все файлы (*.*)'))
        if not picked:
            return {"error": "cancel"}
        return {"path": picked if isinstance(picked, str) else picked[0]}

    def _rs_synth_missing(self):
        """[(класс, число)] недостающих кусков дат, в порядке аудита."""
        from core.rsum_audit import aud_cats
        need, have = aud_expected(self._rsum().get("tdata")), self._aud_files()
        res = []
        for cat in aud_cats(list(need)):
            if '|' not in str(cat):
                continue
            res += [(cat, n) for n in sorted(need[cat]) if n not in have.get(cat, {})]
        return res

    def rsum_synth_start(self, path, text, ctx=RSUM_CTX_WORDS):
        """Синтезировать все недостающие куски дат голосом образца (path) с расшифровкой text. Идёт в фоне — `rsum_synth_state`."""
        st = self._rsum()
        out = st.get("out")
        if not out or not os.path.isdir(out):
            return {"error": "Нет папки кусков — сначала «Разобрать» или укажите папку кусков."}
        path, text = str(path or ''), ' '.join(str(text or '').split())
        if not path or not os.path.exists(path):
            return {"error": "Файл начальной фразы не найден."}
        if not text:
            return {"error": "Нужна расшифровка начальной фразы — что именно в ней сказано."}
        s = self._rs_synth()
        if s["running"]:
            return {"error": "Синтез уже идёт."}
        todo = self._rs_synth_missing()
        if not todo:
            return {"error": "Недостающих кусков дат нет."}
        try:
            os.makedirs(os.path.dirname(RSUM_SAMPLE_FILE), exist_ok=True)
            with open(RSUM_SAMPLE_FILE, 'w', encoding='utf-8') as f:
                json.dump({"path": path, "text": text, "ctx": self._rs_ctx(ctx)}, f, ensure_ascii=False)
        except OSError:
            pass
        s.update({"running": True, "done": 0, "total": len(todo), "cur": '', "errors": [], "stop": False, "out": out, "uncut": []})
        threading.Thread(target=self._rs_synth_run, args=(out, path, text, todo, self._rs_ctx(ctx)), daemon=True).start()
        return self.rsum_synth_state()

    def _rs_synth_run(self, out, path, text, todo, ctx=RSUM_CTX_WORDS):
        from pydub import AudioSegment
        s = self._rs_synth()
        ref = os.path.join(tempfile.gettempdir(), f'gvox_rsum_ref_{os.getpid()}.wav')
        try:
            AudioSegment.from_file(path).export(ref, format='wav')
            try:
                ref_loud = self._loudness(AudioSegment.from_file(path))
            except Exception:
                ref_loud = None
            files = self._aud_files()
            pause = RSUM_SYNTH_PAUSE
            for k, (cat, n) in enumerate(todo):
                if s["stop"]:
                    break
                words = aud_words(cat, n)
                s["cur"] = words
                dst = os.path.join(out, rs_cat_dir(cat), f'{n}.wav')
                if os.path.exists(dst):                    # появился сам (сборка / руками) — не трогаем
                    s["done"] += 1
                    continue
                like = next((p for p, _src in (files.get(cat) or {}).values()), None)
                raw = os.path.join(tempfile.gettempdir(), f'gvox_rsum_syn_{os.getpid()}_{time.time_ns()}.wav')
                done, box = threading.Event(), {}

                say, _lead = rsum_synth_text(text, rsum_date_words(self._rsum().get("tdata"), cat, n), ctx)   # «только эту дату. тринадцатого, января.»

                def job(worker, raw=raw, say=say):
                    try:
                        self._synth_request(worker, ref, text, 'ru', say, raw)
                    except Exception as e:                  # noqa: BLE001
                        try:
                            worker._close()
                        except Exception:
                            pass
                        box["error"] = str(e)
                    finally:
                        done.set()
                self._synth_worker_get().add(job)
                ok = done.wait(RSUM_SYNTH_WAIT)
                try:
                    if not ok or box.get("error") or not os.path.exists(raw):
                        s["errors"].append(f'{words}: ' + (box.get("error") or ('нет ответа' if not ok else 'нет файла')))
                        pause = RSUM_SYNTH_PAUSE * 5
                    else:
                        rsum_synth_fit(raw, dst, like, ref_loud)       # файл целиком, с подводкой — режет пользователь
                        _mark(out, cat, n)
                        s["done"] += 1
                        pause = RSUM_SYNTH_PAUSE
                except Exception as e:                      # noqa: BLE001
                    s["errors"].append(f'{words}: {e}')
                finally:
                    try:
                        os.remove(raw)
                    except OSError:
                        pass
                if k + 1 < len(todo):
                    t_end = time.time() + pause
                    while time.time() < t_end and not s["stop"]:
                        time.sleep(0.1)
        except Exception as e:                              # noqa: BLE001
            s["errors"].append(str(e))
        finally:
            s["running"], s["cur"] = False, ''
            try:
                os.remove(ref)
            except OSError:
                pass

    def rsum_synth_state(self):
        s = self._rs_synth()
        try:
            out = self._rsum().get("out")
            miss = len(self._rs_synth_missing()) if out and os.path.isdir(out) else 0
        except Exception:
            miss = 0
        return {"missing": miss, "uncut": (s.get("uncut") or [])[-10:], "uncut_n": len(s.get("uncut") or []), "running": s["running"], "done": s["done"], "total": s["total"], "cur": s["cur"],
                "errors": s["errors"][-5:], "errors_n": len(s["errors"]), "stopping": s["stop"] and s["running"]}

    def rsum_synth_stop(self):
        self._rs_synth()["stop"] = True
        return self.rsum_synth_state()
