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


def rsum_synth_fit(raw, dst, like=None, ref_loud=None):
    """Синтез → кусок: голос с запасом RS_PAD по краям, формат — как у соседнего куска класса (like) или как есть,
    громкость — по образцу. Запись через .part → os.replace."""
    import numpy as np
    from pydub import AudioSegment
    from core.voice_trim import voice_span
    from utils.wav_io import segment_like
    seg = AudioSegment.from_file(raw)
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


rsum_synth_mark = _mark


def rsum_synth_one(api, sample, sample_text, words, dst, like=None):
    """Один кусок синтезом (ждёт до RSUM_SYNTH_WAIT): образец sample с расшифровкой sample_text, текст words → dst
    (голос с запасом, формат как у like, громкость по образцу). → None или текст ошибки. Существующий dst не перезаписывается."""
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
                api._synth_request(worker, ref, sample_text, 'ru', words, raw)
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
        rsum_synth_fit(raw, dst, like, ref_loud)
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
        return {"path": path if path and os.path.exists(path) else '', "text": smp.get("text") or ''}

    def rsum_synth_set_sample(self, path, text):
        """Запомнить образец (начальная фраза) и расшифровку — для «✦ Синтез» в конструкторе."""
        path, text = str(path or ''), ' '.join(str(text or '').split())
        if not path or not os.path.exists(path):
            return {"error": "Файл начальной фразы не найден."}
        if not text:
            return {"error": "Нужна расшифровка начальной фразы — что именно в ней сказано."}
        try:
            os.makedirs(os.path.dirname(RSUM_SAMPLE_FILE), exist_ok=True)
            with open(RSUM_SAMPLE_FILE, 'w', encoding='utf-8') as f:
                json.dump({"path": path, "text": text}, f, ensure_ascii=False)
        except OSError as e:
            return {"error": str(e)}
        return {"ok": True, "path": path, "text": text}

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

    def rsum_synth_start(self, path, text):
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
                json.dump({"path": path, "text": text}, f, ensure_ascii=False)
        except OSError:
            pass
        s.update({"running": True, "done": 0, "total": len(todo), "cur": '', "errors": [], "stop": False, "out": out})
        threading.Thread(target=self._rs_synth_run, args=(out, path, text, todo), daemon=True).start()
        return self.rsum_synth_state()

    def _rs_synth_run(self, out, path, text, todo):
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

                def job(worker, raw=raw, words=words):
                    try:
                        self._synth_request(worker, ref, text, 'ru', words, raw)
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
                        rsum_synth_fit(raw, dst, like, ref_loud)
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
        return {"missing": miss,"running": s["running"], "done": s["done"], "total": s["total"], "cur": s["cur"],
                "errors": s["errors"][-5:], "errors_n": len(s["errors"]), "stopping": s["stop"] and s["running"]}

    def rsum_synth_stop(self):
        self._rs_synth()["stop"] = True
        return self.rsum_synth_state()
