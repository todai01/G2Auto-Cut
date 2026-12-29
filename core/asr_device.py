"""На чём распознавать речь: видеокарта NVIDIA (CUDA) или процессор.

Видеокарта берётся сама, если есть драйвер и библиотеки NVIDIA (requirements-gpu.txt или папка «cuda» рядом с программой)
и проба прошла. Проба — в ОТДЕЛЬНОМ процессе: без нужной DLL CTranslate2 роняет весь процесс, а не даёт ошибку.
Любая неудача — распознавание на процессоре, как раньше. GVOX_GPU=0 — видеокарту не использовать."""
import glob
import json
import os
import subprocess
import sys
import tempfile
import threading

GPU_COMPUTE = 'float16'
GPU_WORKERS = 2             # два окна сразу: пока видеокарта считает одно, процессор готовит следующее
NEED_DLLS = ('cublas64_12.dll', 'cublasLt64_12.dll', 'cudnn_ops64_9.dll', 'cudnn_cnn64_9.dll')
PROBE_FILE = os.path.join(os.path.expanduser('~'), '.gvox', 'gpu_probe.json')
PROBE_TIMEOUT = 180
GPU_PIP = 'python -m pip install -r requirements-gpu.txt'
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_lock = threading.Lock()
_session = {}               # модель → (можно, почему нет): неудачу за один запуск программы не перепроверяем


def dll_dirs():
    """Папки с библиотеками NVIDIA: «cuda» рядом с программой, пакеты pip, установленный CUDA Toolkit."""
    base = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else _ROOT
    out = [os.path.join(base, 'cuda')]
    for p in sys.path:
        out += sorted(glob.glob(os.path.join(p or '.', 'nvidia', '*', 'bin')))
    out += [os.path.join(v, 'bin') for k, v in sorted(os.environ.items()) if k.startswith('CUDA_PATH')]
    seen = []
    for d in out:
        d = os.path.abspath(d)
        if os.path.isdir(d) and d not in seen:
            seen.append(d)
    return seen


def missing_dlls(dirs=None):
    if os.name != 'nt':
        return []                                   # Linux: библиотеки ищет сам загрузчик, решает проба
    dirs = (dll_dirs() if dirs is None else dirs) + os.environ.get('PATH', '').split(os.pathsep)
    return [n for n in NEED_DLLS if not any(d and os.path.isfile(os.path.join(d, n)) for d in dirs)]


def prepare_dlls():
    """CTranslate2 грузит DLL по имени — их папки должны быть в PATH до первого обращения к видеокарте."""
    have = os.environ.get('PATH', '').split(os.pathsep)
    new = [d for d in dll_dirs() if d not in have]
    if new:
        os.environ['PATH'] = os.pathsep.join(new + have)
    if hasattr(os, 'add_dll_directory'):
        for d in new:
            try:
                os.add_dll_directory(d)
            except OSError:
                pass


def probe_main(model_path, out_path):
    """Отдельный процесс: загрузить модель на видеокарту и распознать секунду шума."""
    res = {"ok": False, "why": ''}
    try:
        prepare_dlls()
        import numpy as np
        from faster_whisper import WhisperModel
        from core.auto_check import ensure_ct2_vocabulary, fix_feature_size
        ensure_ct2_vocabulary(model_path)
        m = WhisperModel(model_path, device='cuda', compute_type=GPU_COMPUTE)
        fix_feature_size(m)
        noise = np.random.default_rng(0).normal(0, 0.01, 16000).astype(np.float32)
        list(m.transcribe(noise, language='ru', beam_size=1, word_timestamps=True)[0])
        res["ok"] = True
    except Exception as e:
        res["why"] = str(e)
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(res, f, ensure_ascii=False)
    return 0


def _probe(model_path):
    fd, out = tempfile.mkstemp(suffix='.json', prefix='gvox_gpu_')
    os.close(fd)
    if getattr(sys, 'frozen', False):
        cmd = [sys.executable, '--gpu-probe', model_path, out]
    else:
        cmd = [sys.executable, '-c', 'import sys; sys.path.insert(0, sys.argv[1]); from core.asr_device import probe_main; '
               'sys.exit(probe_main(sys.argv[2], sys.argv[3]))', _ROOT, model_path, out]
    try:
        code = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=PROBE_TIMEOUT).returncode
        with open(out, 'r', encoding='utf-8') as f:
            text = f.read()
        if not text:                                # процесс упал, не дойдя до ответа
            return False, f'проба видеокарты завершилась сбоем (код {code})'
        r = json.loads(text)
        return bool(r["ok"]), r.get("why") or ''
    except subprocess.TimeoutExpired:
        return False, 'проба видеокарты не ответила за 3 минуты'
    except Exception as e:
        return False, str(e)
    finally:
        try:
            os.remove(out)
        except OSError:
            pass


def _probe_key(model_path):
    import ctranslate2
    return json.dumps([ctranslate2.__version__, dll_dirs(), os.path.abspath(model_path),
                       int(os.path.getmtime(os.path.join(model_path, 'model.bin')))], ensure_ascii=False)


def gpu_ready(model_path, retry=False):
    """(можно ли эту модель считать на видеокарте, почему нет). Удачная проба запоминается между запусками."""
    if os.environ.get('GVOX_GPU') == '0':
        return False, 'видеокарта отключена (GVOX_GPU=0)'
    if not model_path:
        return False, 'модель не лежит в папке программы'
    with _lock:
        if not retry and model_path in _session:
            return _session[model_path]
        res = _session[model_path] = _gpu_ready(model_path)
        return res


def _gpu_ready(model_path):
    try:
        prepare_dlls()
        import ctranslate2
        if ctranslate2.get_cuda_device_count() < 1:
            return False, 'видеокарта NVIDIA не найдена или не установлен её драйвер'
    except Exception as e:
        return False, str(e)
    lost = missing_dlls()
    if lost:
        return False, 'нет библиотек NVIDIA (' + ', '.join(lost) + '). Поставьте: ' + GPU_PIP
    try:
        key = _probe_key(model_path)
        with open(PROBE_FILE, 'r', encoding='utf-8') as f:
            if key in json.load(f):
                return True, ''
    except (OSError, ValueError):
        pass
    ok, why = _probe(model_path)
    if ok:
        try:
            os.makedirs(os.path.dirname(PROBE_FILE), exist_ok=True)
            with open(PROBE_FILE, 'w', encoding='utf-8') as f:
                json.dump([_probe_key(model_path)], f, ensure_ascii=False)
        except OSError:
            pass
    return ok, why


def load_whisper(path, cpu_threads, num_workers=1, fallback=None):
    """Модель: видеокарта, если она готова, иначе процессор (int8). У модели — `_gvox_gpu`, `_gvox_workers`.
    path — папка; нет её — fallback (название для скачивания, только процессор)."""
    from faster_whisper import WhisperModel
    from core.auto_check import _crash_note, ensure_ct2_vocabulary, fix_feature_size
    if path:
        ensure_ct2_vocabulary(path)
    m = None
    if path and gpu_ready(path)[0]:
        try:
            m = WhisperModel(path, device='cuda', compute_type=GPU_COMPUTE)
            m._gvox_gpu, m._gvox_workers = True, GPU_WORKERS
        except Exception as e:                      # например, память видеокарты занята игрой
            _crash_note(f'видеокарта не взяла модель: {e}')
            m = None
    if m is None:
        m = WhisperModel(path or fallback, device='cpu', compute_type='int8', cpu_threads=int(cpu_threads),
                         num_workers=int(num_workers))
        m._gvox_gpu, m._gvox_workers = False, int(num_workers)
    fix_feature_size(m)
    _crash_note(f'модель загружена: {"видеокарта" if m._gvox_gpu else "процессор"} · {path or fallback}')
    return m


def gpu_name():
    try:
        r = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv,noheader'],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else ''
    except Exception:
        return ''


class AsrDeviceMixin:

    def asr_device_check(self):
        """На чём пойдёт распознавание: проба видеокарты заново."""
        big = self._auto_check_model_path('kz')
        path = big or self._auto_check_model_path()
        ok, why = gpu_ready(path, retry=True)
        if ok:                                      # загруженные на процессор модели — заменить при следующем распознавании
            for slot in ('_asr_model', '_asr_model_kz'):
                m = getattr(self, slot, None)
                if m is not None and not getattr(m, '_gvox_gpu', False):
                    setattr(self, slot, None)
        return {"gpu": ok, "why": why, "name": gpu_name(), "big_ru": bool(ok and big), "cores": os.cpu_count()}
