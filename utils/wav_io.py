"""Работа с WAV без потери качества.

pydub при сохранении меняет формат: 24-битная запись становится 32-битной,
float — целочисленной. Здесь:
  • wav_slice — вырезать кусок байт в байт (никакого перекодирования);
  • export_like — сохранить обработанный звук (громкость, обрезка, склейка)
    в том же формате, что исходник: та же разрядность, float остаётся float."""

import os
import struct

WAVE_PCM, WAVE_FLOAT, WAVE_EXT = 1, 3, 0xFFFE


def wav_layout(path):
    """(байты fmt, начало data, размер data, байт на кадр, частота) или None."""
    try:
        total = os.path.getsize(path)
        with open(path, 'rb') as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b'RIFF' or head[8:12] != b'WAVE':
                return None
            fmt, pos = None, 12
            while pos + 8 <= total:
                f.seek(pos)
                cid, size = struct.unpack('<4sI', f.read(8))
                if cid == b'fmt ':
                    fmt = f.read(size)
                elif cid == b'data':
                    if fmt is None or len(fmt) < 16:
                        return None
                    block = struct.unpack('<H', fmt[12:14])[0]
                    rate = struct.unpack('<I', fmt[4:8])[0]
                    return fmt, pos + 8, min(size, total - pos - 8), block, rate
                pos += 8 + size + (size & 1)
    except (OSError, struct.error):
        return None
    return None


def wav_kind(path):
    """('float' | 'int', бит на сэмпл) исходника или None."""
    lay = wav_layout(path)
    if not lay:
        return None
    fmt = lay[0]
    tag, bits = struct.unpack('<H', fmt[0:2])[0], struct.unpack('<H', fmt[14:16])[0]
    if tag == WAVE_EXT and len(fmt) >= 26:
        tag = struct.unpack('<H', fmt[24:26])[0]   # первые 2 байта SubFormat GUID
    return ('float' if tag == WAVE_FLOAT else 'int'), bits


def _write_wav(dst, fmt, data):
    fmt_chunk = b'fmt ' + struct.pack('<I', len(fmt)) + fmt + (b'\0' if len(fmt) & 1 else b'')
    body = b'WAVE' + fmt_chunk + b'data' + struct.pack('<I', len(data)) + data + (b'\0' if len(data) & 1 else b'')
    with open(dst, 'wb') as f:
        f.write(b'RIFF' + struct.pack('<I', len(body)) + body)


def wav_channels(path):
    """Число каналов WAV (по fmt) или None — не WAV."""
    lay = wav_layout(path)
    return struct.unpack('<H', lay[0][2:4])[0] if lay else None


def wav_to_mono(src, dst, block_frames=1 << 18):
    """Стерео (и больше каналов) WAV → моно тем же форматом (частота, разрядность, int / float):
    каналы усредняются, по кускам — длинная запись не грузится в память целиком.
    False — не WAV или формат не тот (тогда — запасной путь через pydub у вызывающего)."""
    import numpy as np
    lay = wav_layout(src)
    kind = wav_kind(src)
    if not lay or not kind:
        return False
    fmt, data_pos, data_size, block, rate = lay
    ch = struct.unpack('<H', fmt[2:4])[0]
    bits = kind[1]
    if ch < 2 or bits not in (16, 24, 32) or block != ch * bits // 8:
        return False
    width = bits // 8
    out_fmt = bytearray(fmt)
    out_fmt[2:4] = struct.pack('<H', 1)
    out_fmt[8:12] = struct.pack('<I', rate * width)          # байт в секунду
    out_fmt[12:14] = struct.pack('<H', width)                # байт на кадр
    if len(out_fmt) >= 24 and struct.unpack('<H', fmt[0:2])[0] == WAVE_EXT:
        out_fmt[20:24] = struct.pack('<I', 0x4)              # маска каналов: центр
    tmp = dst + '.part'
    frames = data_size // block
    with open(src, 'rb') as f, open(tmp, 'wb') as o:
        o.write(b'RIFF' + b'\0' * 4 + b'WAVE')
        o.write(b'fmt ' + struct.pack('<I', len(out_fmt)) + bytes(out_fmt) + (b'\0' if len(out_fmt) & 1 else b''))
        o.write(b'data' + struct.pack('<I', frames * width))
        f.seek(data_pos)
        left = frames
        while left > 0:
            n = min(block_frames, left)
            raw = f.read(n * block)
            n = len(raw) // block
            if n <= 0:
                break
            if kind[0] == 'float' and bits == 32:
                x = np.frombuffer(raw[:n * block], '<f4').reshape(n, ch).mean(axis=1).astype('<f4')
                o.write(x.tobytes())
            elif bits == 24:
                b = np.frombuffer(raw[:n * block], np.uint8).reshape(n, ch, 3).astype(np.int32)
                v = b[..., 0] | (b[..., 1] << 8) | (b[..., 2] << 16)
                v = np.where(v >= 1 << 23, v - (1 << 24), v)
                m = np.round(v.mean(axis=1)).astype(np.int32)
                m = np.clip(m, -(1 << 23), (1 << 23) - 1) & 0xFFFFFF
                out = np.stack([m & 0xFF, (m >> 8) & 0xFF, (m >> 16) & 0xFF], axis=1).astype(np.uint8)
                o.write(out.tobytes())
            else:
                dt = '<i2' if bits == 16 else '<i4'
                x = np.frombuffer(raw[:n * block], dt).reshape(n, ch).astype(np.int64).mean(axis=1)
                lim = (1 << (bits - 1))
                o.write(np.clip(np.round(x), -lim, lim - 1).astype(dt).tobytes())
            left -= n
        if (frames * width) & 1:
            o.write(b'\0')
        size = o.tell()
        o.seek(4)
        o.write(struct.pack('<I', size - 8))
    os.replace(tmp, dst)
    return True


def wav_slice(src, dst, start_ms, end_ms):
    """Вырезает кусок WAV без перекодирования — те же байты и тот же
    fmt-блок (частота, разрядность, каналы). False — исходник не WAV."""
    lay = wav_layout(src)
    if not lay:
        return False
    fmt, data_pos, data_size, block, rate = lay
    if block <= 0 or rate <= 0:
        return False
    a = max(0, int(start_ms * rate / 1000)) * block
    b = min(data_size // block, int(end_ms * rate / 1000)) * block
    if b <= a:
        return False
    with open(src, 'rb') as f:
        f.seek(data_pos + a)
        data = f.read(b - a)
    _write_wav(dst, fmt, data)
    return True


def slice_or_export(src, dst, start_ms, end_ms, segment=None):
    """Кусок [start_ms, end_ms) исходника в dst: байт в байт, если это WAV,
    иначе (mp3 и т.п.) — обычным сохранением pydub из уже прочитанного segment."""
    if wav_slice(src, dst, start_ms, end_ms):
        return
    if segment is None:
        from pydub import AudioSegment
        segment = AudioSegment.from_file(src)
    segment[start_ms:end_ms].export(dst, format="wav")


def export_like(segment, dst, like_path=None, kind=None):
    """Сохраняет обработанный звук в WAV той же разрядности и того же типа
    (int/float), что like_path (или kind=('int'|'float', бит)). Частота и
    каналы — как у segment (если их меняли намеренно — так и остаётся)."""
    kind = kind or (wav_kind(like_path) if like_path and os.path.exists(like_path) else None)
    if not kind:
        segment.export(dst, format="wav")
        return
    sort, bits = kind
    if sort == 'int' and bits in (8, 16, 32) and bits // 8 == segment.sample_width:
        segment.export(dst, format="wav")
        return
    import numpy as np
    w = segment.sample_width
    raw = np.frombuffer(segment.raw_data, dtype={1: np.uint8, 2: '<i2', 4: '<i4'}.get(w, '<i2'))
    if w == 1:
        x = (raw.astype(np.float64) - 128) / 128.0
    else:
        x = raw.astype(np.float64) / float(2 ** (8 * w - 1))
    ch, rate = segment.channels, segment.frame_rate
    if sort == 'float':
        bits = 64 if bits == 64 else 32
        data = x.astype('<f8' if bits == 64 else '<f4').tobytes()
        tag, extra = WAVE_FLOAT, struct.pack('<H', 0)
    else:
        bits = bits if bits in (8, 16, 24, 32) else 16
        if bits == 8:
            data = np.clip(np.round(x * 128 + 128), 0, 255).astype(np.uint8).tobytes()
        else:
            top = 2 ** (bits - 1)
            v = np.clip(np.round(x * top), -top, top - 1).astype('<i4')
            data = v.tobytes() if bits == 32 else (
                v.astype('<i2').tobytes() if bits == 16 else v.view(np.uint8).reshape(-1, 4)[:, :3].tobytes())
        tag, extra = WAVE_PCM, b''
    block = ch * bits // 8
    fmt = struct.pack('<HHIIHH', tag, ch, rate, rate * block, block, bits) + extra
    _write_wav(dst, fmt, data)


def wav_concat(src, dst, ranges_ms):
    """Склеивает куски исходника [(начало_мс, конец_мс), …] в один WAV —
    байт в байт, без перекодирования (вырезы внутри фразы)."""
    lay = wav_layout(src)
    if not lay:
        return False
    fmt, data_pos, data_size, block, rate = lay
    if block <= 0 or rate <= 0:
        return False
    out = []
    with open(src, 'rb') as f:
        for s, e in ranges_ms:
            a = max(0, int(s * rate / 1000)) * block
            b = min(data_size // block, int(e * rate / 1000)) * block
            if b > a:
                f.seek(data_pos + a)
                out.append(f.read(b - a))
    if not out:
        return False
    _write_wav(dst, fmt, b''.join(out))
    return True


def fix_wav_header(path):
    """Запись оборвалась (программу закрыли во время записи) — в шапке
    осталось «до конца файла». Проставляем настоящий размер."""
    try:
        with open(path, 'r+b') as f:
            head = f.read(44)
            if len(head) < 44 or head[:4] != b'RIFF' or head[36:40] != b'data':
                return
            size = struct.unpack('<I', head[40:44])[0]
            real = os.path.getsize(path) - 44
            if size != real and size >= 0xFFFFFFFF - 64:
                block = struct.unpack('<H', head[32:34])[0] or 1
                real -= real % block
                f.seek(4); f.write(struct.pack('<I', 36 + real))
                f.seek(40); f.write(struct.pack('<I', real))
    except OSError:
        pass


def wav_render(dst, pieces):
    """Собирает WAV из кусков исходников и тишины — байт в байт, без
    перекодирования. pieces: [("audio", src, a_ms, b_ms) | ("silence", ms)].
    Все исходники должны быть в одном формате; иначе — False."""
    fmt = block = rate = None
    lays = {}
    for p in pieces:
        if p[0] != "audio":
            continue
        lay = lays.get(p[1]) or wav_layout(p[1])
        if not lay:
            return False
        lays[p[1]] = lay
        if fmt is None:
            fmt, block, rate = lay[0], lay[3], lay[4]
        elif lay[0] != fmt:
            return False
    if fmt is None or block <= 0 or rate <= 0:
        return False
    out = []
    for p in pieces:
        if p[0] == "silence":
            n = max(0, int(p[1] * rate / 1000)) * block
            if n:
                out.append(bytes(n))
            continue
        _, src, s, e = p
        _, data_pos, data_size, _, _ = lays[src]
        a = max(0, int(s * rate / 1000)) * block
        b = min(data_size // block, int(e * rate / 1000)) * block
        if b > a:
            with open(src, 'rb') as f:
                f.seek(data_pos + a)
                out.append(f.read(b - a))
    if not out:
        return False
    _write_wav(dst, fmt, b''.join(out))
    return True


def resample_audio(data, rate, out_rate):
    """Пересчёт частоты без «робота»: scipy (если есть) или через спектр (FFT).
    data — float32 [кадры, каналы]. Простая интерполяция (pydub set_frame_rate / audioop.ratecv)
    оставляет металлический шум — голос звучит роботизированно."""
    import numpy as np
    if out_rate == rate or not len(data):
        return data
    try:
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(int(out_rate), int(rate))
        return resample_poly(data, int(out_rate) // g, int(rate) // g, axis=0).astype(np.float32)
    except Exception:
        pass
    n = len(data)
    m = int(round(n * out_rate / rate))
    spec = np.fft.rfft(data, axis=0)
    keep = min(spec.shape[0], m // 2 + 1)
    out = np.zeros((m // 2 + 1, data.shape[1]), dtype=spec.dtype)
    out[:keep] = spec[:keep]
    y = np.fft.irfft(out, n=m, axis=0) * (m / n)
    f = min(len(y) // 2, int(out_rate * 0.004))               # края — короткое затухание, чтобы не щёлкало
    if f > 1:
        ramp = np.linspace(0, 1, f)[:, None]
        y[:f] *= ramp
        y[-f:] *= ramp[::-1]
    return y.astype(np.float32)


def segment_to(seg, rate, channels):
    """AudioSegment → 16 бит, нужной частоты и числа каналов; частоту меняет resample_audio."""
    import numpy as np
    from pydub import AudioSegment
    seg = seg.set_sample_width(2)
    if seg.frame_rate != rate:
        x = np.frombuffer(seg.raw_data, '<i2').astype(np.float32).reshape(-1, seg.channels) / 32768.0
        y = np.clip(resample_audio(x, seg.frame_rate, rate), -1.0, 1.0)
        seg = AudioSegment(data=np.round(y * 32767).astype('<i2').tobytes(), sample_width=2,
                           frame_rate=int(rate), channels=seg.channels)
    return seg.set_channels(channels) if seg.channels != channels else seg


def segment_like(seg, ref):
    """seg — в формате ref (частота, каналы, разрядность). Частота та же — формат меняется как раньше;
    другая — пересчёт через resample_audio (без «робота»)."""
    if seg.frame_rate != ref.frame_rate:
        seg = segment_to(seg, ref.frame_rate, seg.channels)
    return seg.set_channels(ref.channels).set_sample_width(ref.sample_width)
