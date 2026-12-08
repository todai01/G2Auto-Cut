"""Стерео-запись → моно: каналы усредняются, формат и длина те же; Студия режет дубли из моно-копии."""
import os
import struct
import wave

import numpy as np

import harness  # noqa: F401  (заглушки webview / звука)
from utils.wav_io import wav_channels, wav_layout, wav_to_mono


def _stereo16(path, n=48000, rate=48000):
    t = np.arange(n)
    l = (np.sin(t * 0.01) * 10000).astype(np.int16)
    r = (np.sin(t * 0.02) * 6000).astype(np.int16)
    with wave.open(path, 'wb') as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(np.stack([l, r], 1).tobytes())
    return l, r


def test_wav_to_mono_16bit(tmp_path):
    src, dst = str(tmp_path / 's.wav'), str(tmp_path / 'm.wav')
    l, r = _stereo16(src)
    assert wav_to_mono(src, dst, block_frames=1000)
    assert wav_channels(dst) == 1
    with wave.open(dst) as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == 48000 and w.getnframes() == len(l)
        m = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    assert np.max(np.abs(m - np.round((l.astype(int) + r) / 2))) <= 1


def test_wav_to_mono_24bit(tmp_path):
    src, dst = str(tmp_path / 's24.wav'), str(tmp_path / 'm24.wav')
    n = 3000
    l = (np.arange(n) * 1000 - 1_500_000).astype(np.int32)
    r = -l
    def pack24(v):
        v = v & 0xFFFFFF
        return np.stack([v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF], -1).astype(np.uint8)
    with wave.open(src, 'wb') as w:
        w.setnchannels(2); w.setsampwidth(3); w.setframerate(44100)
        w.writeframes(np.stack([pack24(l), pack24(r)], 1).tobytes())
    assert wav_to_mono(src, dst)
    with wave.open(dst) as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 3 and w.getnframes() == n
        b = np.frombuffer(w.readframes(n), np.uint8).reshape(n, 3).astype(np.int32)
    v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
    v = np.where(v >= 1 << 23, v - (1 << 24), v)
    assert np.all(np.abs(v) <= 1)                                     # (l + (-l)) / 2 = 0


def test_mono_stays_and_studio_uses_mono_copy(studio, tmp_path):
    a, st, U, wd = studio
    src = str(tmp_path / 'запись.wav')
    _stereo16(src)
    out = a._tts_mono_source(src)
    assert out != src and out.endswith('_моно.wav') and wav_channels(out) == 1
    assert os.path.dirname(out) == os.path.join(wd, 'Записи') and os.path.exists(src)
    assert a._tts_mono_source(out) == out                             # моно — как есть
    assert a._tts_mono_source(src) == out                             # второй раз — та же копия
