"""Светлая тема GVox: генерирует frontend/light.css из style.css, ios.css и gtime.css.

    python tools/make_light_css.py

Каждое правило с цветовым свойством (фон, текст, рамки, тени, svg) повторяется под
`:where(html[data-theme="light"])` — специфичность та же, файл грузится последним, поэтому порядок
каскада между правилами сохраняется, а цвета берутся светлые:
  * тёмные нейтральные фоны → светлые (чем «выше» карточка в тёмной теме, тем белее в светлой);
  * светлый текст → тёмный, акцентный текст — темнее (контраст на белом);
  * полупрозрачный белый (заливки, линии) → полупрозрачный тёмный; тени — слабее;
  * акцентные заливки и цветные подложки — как есть.
В конце файла — ручная часть (`tools/light_extra.css`): точные токены, скроллбары, правки по скриншотам.
После правки style.css / ios.css / gtime.css — запустить заново и поднять ?v= у light.css в index.html."""
import colorsys
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
FRONT = os.path.join(HERE, '..', 'frontend')
SRC = ['style.css', 'ios.css', 'gtime.css']
EXTRA = os.path.join(HERE, 'light_extra.css')
OUT = os.path.join(FRONT, 'light.css')
SCOPE = ':where(html[data-theme="light"])'

NAMED = {'white': (255, 255, 255, 1.0), 'black': (0, 0, 0, 1.0), '#fff': None}
COLOR_RE = re.compile(r'#[0-9a-fA-F]{3,8}\b|rgba?\([^()]*\)|\b(?:white|black)\b')
PROP_RE = re.compile(r'^(--[\w-]+|background(-[\w-]+)?|color|border(?!-radius)(-[\w-]+)?|outline(-color)?|box-shadow|text-shadow|'
                     r'fill|stroke|caret-color|accent-color|-webkit-text-fill-color|column-rule(-color)?|text-decoration-color|'
                     r'scrollbar-color|color-scheme)$')
FG_PROPS = {'color', 'caret-color', '-webkit-text-fill-color', 'text-decoration-color'}


def parse_color(s):
    s = s.strip().lower()
    if s in ('white', 'black'):
        return NAMED[s]
    if s.startswith('#'):
        h = s[1:]
        if len(h) in (3, 4):
            h = ''.join(c * 2 for c in h)
        if len(h) not in (6, 8):
            return None
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        a = int(h[6:8], 16) / 255.0 if len(h) == 8 else 1.0
        return r, g, b, a
    m = re.match(r'rgba?\(([^)]*)\)', s)
    if not m:
        return None
    parts = [p.strip() for p in re.split(r'[,\s/]+', m.group(1)) if p.strip()]
    try:
        vals = [float(p[:-1]) * 2.55 if p.endswith('%') else float(p) for p in parts[:3]]
        a = float(parts[3][:-1]) / 100 if len(parts) > 3 and parts[3].endswith('%') else (float(parts[3]) if len(parts) > 3 else 1.0)
    except ValueError:
        return None
    if len(vals) < 3:
        return None
    return vals[0], vals[1], vals[2], a


def fmt(r, g, b, a):
    r, g, b = (int(round(max(0, min(255, v)))) for v in (r, g, b))
    a = max(0.0, min(1.0, a))
    if a >= 0.999:
        return '#%02x%02x%02x' % (r, g, b)
    return 'rgba(%d, %d, %d, %s)' % (r, g, b, ('%.3f' % a).rstrip('0').rstrip('.'))


def hls(r, g, b):
    return colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)


def from_hls(h, l, s, a):
    r, g, b = colorsys.hls_to_rgb(h, max(0, min(1, l)), max(0, min(1, s)))
    return fmt(r * 255, g * 255, b * 255, a)


INK = (22, 27, 36)          # «тёмная краска» светлой темы: текст, линии, заливки вместо белого


def map_color(c, role):
    """role: fg — текст; border — рамки / линии; shadow — тени; bg — фоны и прочее."""
    p = parse_color(c)
    if p is None:
        return c
    r, g, b, a = p
    h, l, s = hls(r, g, b)
    neutral = s < 0.2 or l < 0.1 or l > 0.93
    if a < 0.999:
        if neutral and l > 0.6:                       # белое полупрозрачное → тёмное полупрозрачное
            k = 1.0 if role == 'fg' else 0.85
            return fmt(*INK, min(1.0, a * k))
        if neutral and l < 0.25:                      # чёрное полупрозрачное: тени, затемнения
            if role == 'fg':
                return fmt(*INK, a)
            if role in ('shadow', 'bg'):
                return fmt(16, 24, 40, a * (0.28 if role == 'shadow' else 0.18))
            return fmt(16, 24, 40, a * 0.4)
        if neutral:                                   # серое полупрозрачное
            return fmt(110, 118, 132, a * (0.9 if role != 'fg' else 1.0))
        if role == 'fg' and l > 0.5:                  # цветной полупрозрачный текст — темнее
            return from_hls(h, max(0.3, l - 0.25), s, a)
        if role == 'bg' and l < 0.3:                  # тёмная цветная подложка → светлая цветная
            return from_hls(h, 0.9, min(s, 0.6), a)
        return fmt(r, g, b, a)
    # непрозрачные
    if role == 'fg':
        if neutral:
            if l >= 0.4:
                return from_hls(h, max(0.1, min(0.62, 1.02 - l)), s * 0.6, 1)
            return fmt(r, g, b, 1)                    # тёмный текст (на цветной кнопке) — как есть
        if l > 0.5:
            return from_hls(h, max(0.3, l - 0.26), min(1, s * 1.05), 1)
        return fmt(r, g, b, 1)
    if role in ('border', 'shadow'):
        if neutral and l < 0.5:
            return from_hls(h, min(0.92, 1 - l * 0.6), s * 0.4, 1)
        if neutral:
            return from_hls(h, max(0.55, 1.05 - l), s * 0.4, 1)
        if l < 0.3:
            return from_hls(h, 0.82, min(s, 0.55), 1)
        return fmt(r, g, b, 1)
    # bg
    if neutral and l < 0.4:
        return from_hls(h, min(0.995, 0.93 + (l - 0.03) * 0.75), s * 0.5, 1)
    if neutral and l < 0.6:
        return from_hls(h, 1.0 - l * 0.35, s * 0.5, 1)
    if not neutral and l < 0.3:
        return from_hls(h, 0.92 + l * 0.15, min(s, 0.55), 1)
    return fmt(r, g, b, 1)


def role_of(prop):
    if prop in FG_PROPS:
        return 'fg'
    if prop.startswith('--'):
        n = prop.lower()
        if 'text' in n or n.endswith('-fg') or n.endswith('-ink'):
            return 'fg'
        if 'shadow' in n:
            return 'shadow'
        if 'border' in n or 'line' in n or 'hairline' in n:
            return 'border'
        return 'bg'
    if prop.startswith('border') or prop.startswith('outline') or prop.startswith('column-rule') or prop == 'stroke':
        return 'border'
    if prop in ('box-shadow', 'text-shadow'):
        return 'shadow'
    return 'bg'


def strip_comments(css):
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    return re.sub(r'@import\s+url\([^)]*\)\s*;|@import[^;]*;|@charset[^;]*;', '', css)


def split_top(text, sep):
    out, depth, cur, q = [], 0, [], None
    for ch in text:
        if q:
            cur.append(ch)
            if ch == q:
                q = None
            continue
        if ch in '"\'':
            q = ch
        elif ch in '([':
            depth += 1
        elif ch in ')]':
            depth -= 1
        if ch == sep and depth == 0:
            out.append(''.join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append(''.join(cur))
    return out


def blocks(css):
    """[(prelude, body)] верхнего уровня; body — строка внутри фигурных скобок."""
    out, i, n = [], 0, len(css)
    while i < n:
        j = css.find('{', i)
        if j < 0:
            break
        pre = css[i:j].strip()
        # @import / @charset — до точки с запятой
        while pre.startswith('@') and ';' in pre and not pre.startswith(('@media', '@supports')):
            pre = pre.split(';', 1)[1].strip()
        depth, k = 1, j + 1
        while k < n and depth:
            if css[k] == '{':
                depth += 1
            elif css[k] == '}':
                depth -= 1
            k += 1
        out.append((pre, css[j + 1:k - 1]))
        i = k
    return out


def scope_sel(sel):
    sel = sel.strip()
    if not sel:
        return sel
    if sel.startswith(':root'):
        return ':root:where([data-theme="light"])' + sel[5:]      # та же специфичность, что у :root
    if re.match(r'html\b', sel):
        return 'html[data-theme="light"]' + sel[4:]
    return SCOPE + ' ' + sel


def bg_is_accent_fill(decls):
    for prop, val in decls:
        if prop in ('background', 'background-color') and 'gradient' not in val:
            if re.search(r'var\(--accent-', val):
                return True
            for m in COLOR_RE.findall(val):
                p = parse_color(m)
                if p and p[3] > 0.85:
                    h, l, s = hls(*p[:3])
                    if s > 0.35 and 0.3 < l < 0.8:
                        return True
    return False


def convert_rule(body):
    decls = []
    for d in split_top(body, ';'):
        if ':' not in d:
            continue
        prop, val = d.split(':', 1)
        prop, val = prop.strip().lower(), val.strip()
        if prop and PROP_RE.match(prop):
            decls.append((prop, val))
    if not decls:
        return None
    keep_fg = bg_is_accent_fill(decls)
    out = []
    for prop, val in decls:
        if prop == 'color-scheme':
            out.append('color-scheme: light')
            continue
        role = role_of(prop)
        if role == 'fg' and keep_fg and not prop.startswith('--'):
            out.append(f'{prop}: {val}')
            continue
        if prop.startswith('--') and not (COLOR_RE.search(val) or 'var(' in val):
            continue
        new = COLOR_RE.sub(lambda m: map_color(m.group(0), role), val)
        out.append(f'{prop}: {new}')
    return out


def convert(css):
    res = []
    for pre, body in blocks(css):
        if pre.startswith('@media') or pre.startswith('@supports'):
            inner = convert(body)
            if inner.strip():
                res.append(f'{pre}{{\n{inner}}}\n')
            continue
        if pre.startswith('@'):
            continue                                   # @keyframes, @font-face — как есть
        decls = convert_rule(body)
        if not decls:
            continue
        sels = ', '.join(scope_sel(s) for s in split_top(pre, ',') if s.strip())
        res.append(sels + '{ ' + '; '.join(decls) + '; }\n')
    return ''.join(res)


def main():
    parts = ['/* СГЕНЕРИРОВАНО tools/make_light_css.py — не править руками (ручные правки — tools/light_extra.css).\n'
             '   Светлая тема GVox: html[data-theme="light"], переключатель — themeToggle() в script.js. */\n']
    for name in SRC:
        with open(os.path.join(FRONT, name), encoding='utf-8') as f:
            parts.append(f'\n/* ===== из {name} ===== */\n')
            parts.append(convert(strip_comments(f.read())))
    with open(EXTRA, encoding='utf-8') as f:
        parts.append('\n/* ===== ручная часть (tools/light_extra.css) ===== */\n')
        parts.append(f.read())
    with open(OUT, 'w', encoding='utf-8', newline='\n') as f:
        f.write(''.join(parts))
    print(OUT, sum(p.count('\n') for p in parts), 'строк')


if __name__ == '__main__':
    main()
