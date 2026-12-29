"""Распознавание на видеокарте: когда берётся, что при неудаче, одна модель на два языка. Whisper и CUDA — заглушки."""
import os
import sys
import types

import pytest

from core import asr_device as ad


@pytest.fixture
def fake(monkeypatch, tmp_path):
    made = []

    class WhisperModel:
        fail_gpu = False

        def __init__(self, path, device='cpu', **k):
            if device == 'cuda' and WhisperModel.fail_gpu:
                raise RuntimeError('CUDA out of memory')
            made.append((os.path.basename(path), device, k.get('compute_type')))
    fw = types.ModuleType('faster_whisper')
    fw.WhisperModel = WhisperModel
    ct = types.ModuleType('ctranslate2')
    ct.__version__, ct.cards = 'test', 1
    ct.get_cuda_device_count = lambda: ct.cards
    monkeypatch.setitem(sys.modules, 'faster_whisper', fw)
    monkeypatch.setitem(sys.modules, 'ctranslate2', ct)
    monkeypatch.setattr('core.auto_check.fix_feature_size', lambda m, n=None: False)
    monkeypatch.setattr('core.auto_check.ensure_ct2_vocabulary', lambda p: None)
    monkeypatch.setattr(ad, '_session', {})
    monkeypatch.setattr(ad, 'PROBE_FILE', str(tmp_path / 'home' / 'probe.json'))
    monkeypatch.setattr(ad, 'missing_dlls', lambda dirs=None: [])
    monkeypatch.delenv('GVOX_GPU', raising=False)
    probes = []
    monkeypatch.setattr(ad, '_probe', lambda p: (probes.append(p), (True, ''))[1])
    paths = {}
    for k, n in ((None, 'whisper-model'), ('kz', 'whisper-model-kz')):
        d = tmp_path / n
        d.mkdir()
        (d / 'model.bin').write_bytes(b'x')
        paths[k] = str(d)
    return types.SimpleNamespace(made=made, probes=probes, ct=ct, WM=WhisperModel, paths=paths)


def _bind(api, monkeypatch, fake):
    monkeypatch.setattr(api, '_auto_check_model_path', lambda lang=None: fake.paths['kz' if lang == 'kz' else None], raising=False)
    api._asr_model = api._asr_model_kz = None


def test_gpu_one_big_model_for_both_languages(api, monkeypatch, fake):
    _bind(api, monkeypatch, fake)
    ru, err = api._auto_check_model('ru')
    kz, err2 = api._auto_check_model('kz')
    assert not err and not err2 and ru is kz
    assert fake.made == [('whisper-model-kz', 'cuda', 'float16')] and api._asr_workers == ad.GPU_WORKERS
    ad._session.clear()                                    # новый запуск: удачная проба запомнена
    assert ad.gpu_ready(fake.paths['kz']) == (True, '') and len(fake.probes) == 1


@pytest.mark.parametrize('why', ['card', 'dll', 'probe', 'off'])
def test_no_gpu_works_on_cpu_as_before(api, monkeypatch, fake, why):
    _bind(api, monkeypatch, fake)
    if why == 'card':
        fake.ct.cards = 0
    elif why == 'dll':
        monkeypatch.setattr(ad, 'missing_dlls', lambda dirs=None: ['cublas64_12.dll'])
    elif why == 'probe':
        monkeypatch.setattr(ad, '_probe', lambda p: (False, 'сбой'))
    else:
        monkeypatch.setenv('GVOX_GPU', '0')
    api._auto_check_model('ru')
    api._auto_check_model('kz')
    assert fake.made == [('whisper-model', 'cpu', 'int8'), ('whisper-model-kz', 'cpu', 'int8')]
    r = api.asr_device_check()
    assert not r["gpu"] and r["why"]


def test_gpu_memory_busy_falls_back(api, monkeypatch, fake):
    _bind(api, monkeypatch, fake)
    monkeypatch.setattr(fake.WM, 'fail_gpu', True)
    m, err = api._auto_check_model('ru')
    assert not err and not m._gvox_gpu and fake.made[-1] == ('whisper-model', 'cpu', 'int8')


def test_check_replaces_cpu_model(api, monkeypatch, fake):
    """Библиотеки поставили при открытой программе: проверка — и модель с процессора заменяется."""
    _bind(api, monkeypatch, fake)
    fake.ct.cards = 0
    api._auto_check_model('ru')
    fake.ct.cards = 1
    assert api.asr_device_check()["gpu"] and api._asr_model is None
    assert api._auto_check_model('ru')[0]._gvox_gpu


def test_missing_dlls_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(ad.os, 'name', 'nt')
    monkeypatch.setenv('PATH', '')
    d = str(tmp_path)
    assert ad.missing_dlls([d]) == list(ad.NEED_DLLS)
    for n in ad.NEED_DLLS:
        open(os.path.join(d, n), 'w').close()
    assert ad.missing_dlls([d]) == []


def test_probe_process_failure_is_reported(tmp_path):
    """Настоящий отдельный процесс: модели нет — ответ «нет» с причиной, программа не падает."""
    ok, why = ad._probe(str(tmp_path))
    assert not ok and why
