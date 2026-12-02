"""«Стиль правок»: как вы подрезали куски сумм в проекте 1 (сырой кусок → «Финал») — переносится на проект 2 (другой голос).

Времена кусков у разных дикторов разные, поэтому переносим не секунды, а ОТСТУПЫ от голоса: сколько тишины вы оставляете до начала голоса и после
его конца (отдельно для каждого класса: млн, сотни, тысячи, тенге). У сырого куска проекта 2 находим голос (`voice_span`) и режем так же:
[начало голоса − отступ слева, конец голоса + отступ справа]. Это черновик — на «Обмене» вместо сырого куска, дальше вы только слушаете и правите."""
import json
import os

import numpy as np

STYLE_FILE = os.path.join(os.path.expanduser('~'), '.gvox', 'rsum_style.json')
MIN_CORR = 0.6              # настолько «Финал» должен совпасть с куском внутри сырого, чтобы пара считалась
MAX_PAD_MS = 600            # отступы больше — это не стиль, а выброс (пара слиплась / не тот файл)


def _mono(path, rate=8000):
    from pydub import AudioSegment
    from utils.wav_io import segment_to
    sg = AudioSegment.from_file(path).set_sample_width(2)
    sg = segment_to(sg.set_channels(1) if sg.channels != 1 else sg, rate, 1)
    return np.array(sg.get_array_of_samples(), dtype=np.float64) / 32768.0


def locate(raw, fin):
    """Где «Финал» лежит внутри сырого куска: (смещение в отсчётах, корреляция 0..1) или None (звук не совпал — правили громкость / склеили)."""
    if len(fin) < 80 or len(fin) > len(raw) + 80:
        return None
    n = len(raw) + len(fin)
    nfft = 1 << (n - 1).bit_length()
    a, b = raw - raw.mean(), fin - fin.mean()
    c = np.fft.irfft(np.fft.rfft(a, nfft) * np.conj(np.fft.rfft(b, nfft)), nfft)[:len(raw) - len(fin) + 1]
    if not len(c):
        return None
    k = int(np.argmax(c))
    seg = a[k:k + len(fin)]
    den = np.sqrt((seg ** 2).sum() * (b ** 2).sum()) + 1e-12
    return k, float(c[k] / den)


def pair_pads(raw_path, fin_path):
    """Отступы одной пары «сырой ↔ Финал»: (слева, справа) в мс от голоса или None (не совпали / выброс)."""
    from core.voice_trim import voice_span
    rate = 8000
    r, f = _mono(raw_path, rate), _mono(fin_path, rate)
    hit = locate(r, f)
    if not hit or hit[1] < MIN_CORR:
        return None
    v0, v1, _i = voice_span(r, rate)
    left = v0 - hit[0] * 1000.0 / rate
    right = (hit[0] + len(f)) * 1000.0 / rate - v1
    if abs(left) > MAX_PAD_MS or abs(right) > MAX_PAD_MS:
        return None
    return left, right


def trim_with(path, left, right, out_path):
    """Куски → [голос − left, голос + right] (мс), не выходя за файл. → путь или None (резать нечего)."""
    from pydub import AudioSegment
    from core.voice_trim import voice_span
    sg = AudioSegment.from_file(path)
    rate = 8000
    v0, v1, _i = voice_span(_mono(path, rate), rate)
    a = int(max(0, v0 - left))
    b = int(min(len(sg), v1 + right))
    if b - a < 120 or (a == 0 and b >= len(sg)):
        return None
    sg[a:b].export(out_path, format='wav')
    return out_path


DECADE_CATS = ('million', 'thousand', 'tenge')


def decade_ref(cat, n):
    """Образец для числа n по правилу десятков: x0 и x1 режутся вручную, x2…x9 берут тайминг у x1 своего десятка (51 → 52…59, 61 → 62…69).
    → число-образец или None (x0 / x1 / не тот класс)."""
    if cat not in DECADE_CATS or n % 10 < 2:
        return None
    return n // 10 * 10 + 1


def style_learn(out):
    """Пары «сырой кусок ↔ Финал» проекта: {класс: {"left": мс, "right": мс, "n": число пар}} — медианные отступы от голоса, плюс "all"."""
    from core.raw_sums import RS_CAT_DIRS, rs_final_dir, rs_sum_files
    from core.voice_trim import voice_span
    raw = rs_sum_files({c: os.path.join(out, d) for c, d in RS_CAT_DIRS.items()})
    fin = rs_sum_files({c: os.path.join(rs_final_dir(out), d) for c, d in RS_CAT_DIRS.items()})
    rate = 8000
    per, skipped = {}, 0
    for cat, files in fin.items():
        for n, fp in files.items():
            rp = (raw.get(cat) or {}).get(n)
            if not rp:
                continue
            try:
                pp = pair_pads(rp, fp)                                  # сколько оставили до начала голоса и после конца
                if not pp:
                    skipped += 1
                    continue
                per.setdefault(cat, []).append(pp)
            except Exception:
                skipped += 1
    prof = {c: {"left": int(round(float(np.median([x[0] for x in v])))), "right": int(round(float(np.median([x[1] for x in v])))), "n": len(v)}
            for c, v in per.items() if v}
    allp = [x for v in per.values() for x in v]
    if allp:
        prof["all"] = {"left": int(round(float(np.median([x[0] for x in allp])))), "right": int(round(float(np.median([x[1] for x in allp])))), "n": len(allp)}
    prof["_skipped"] = skipped
    return prof


def style_load():
    try:
        with open(STYLE_FILE, 'r', encoding='utf-8') as f:
            d = json.load(f)
        return d if d.get("profile") and d.get("on", True) else None
    except (OSError, ValueError):
        return None


def style_save(profile, source, on=True):
    os.makedirs(os.path.dirname(STYLE_FILE), exist_ok=True)
    with open(STYLE_FILE, 'w', encoding='utf-8') as f:
        json.dump({"profile": profile, "source": source, "on": on}, f, ensure_ascii=False, indent=1)


def style_trim(path, cat, profile, out_path):
    """Сырой кусок → черновик по стилю: [голос − отступ слева, голос + отступ справа] (не выходя за файл). → путь черновика или None (не вышло / нечего резать)."""
    p = profile.get(cat) or profile.get("all")
    if not p:
        return None
    return trim_with(path, p["left"], p["right"], out_path)
