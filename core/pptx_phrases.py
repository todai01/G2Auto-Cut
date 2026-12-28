"""«Таблица → PowerPoint» для таблицы фраз диктора: одна фраза — один слайд.

Формат листа: строка «RU | название», под ней фразы и названия файлов; с строки «KZ | название» — казахский блок.
"""
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR, MSO_AUTO_SIZE

_MARKS = {'ru': 'ru', 'рус': 'ru', 'kz': 'kz', 'kk': 'kz', 'қаз': 'kz', 'каз': 'kz'}
_NAME_WORDS = ('назв', 'name', 'атау', 'файл')

SLIDE_W, SLIDE_H = Inches(13.333), Inches(7.5)
LEFT = Inches(0.6)
BODY_TOP, BODY_H = Inches(1.1), Inches(6.0)
BODY_W = SLIDE_W - LEFT * 2
FONT = 'Arial'
MAX_PT, MIN_PT = 48, 10
SMALL_PT = 20          # мельче — диктору читать неудобно, об этом сообщаем
LINE_SPACING = 1.1
GREY = RGBColor(0x70, 0x70, 0x70)
BLACK = RGBColor(0x00, 0x00, 0x00)


def _cell(v):
    return '' if v is None else str(v).replace('\r\n', '\n').replace('\r', '\n').strip()


def _mark(row):
    """(язык, колонка), если строка — заголовок блока «RU | название», иначе None."""
    for i, v in enumerate(row):
        s = _cell(v)
        if not s:
            continue
        lang = _MARKS.get(s.casefold())
        after = _cell(row[i + 1]).casefold() if i + 1 < len(row) else ''
        if lang and (not after or any(w in after for w in _NAME_WORDS)):
            return lang, i
        return None
    return None


def read_phrases(grid):
    """Строки листа → [{'lang','text','name'}] или None, если лист не этого вида."""
    lang, col, out, started = None, 0, [], False
    for row in grid:
        if not any(_cell(c) for c in row):
            continue
        m = _mark(row)
        if m:
            lang, col, started = m[0], m[1], True
            continue
        if not started:
            return None
        text = _cell(row[col]) if col < len(row) else ''
        name = _cell(row[col + 1]) if col + 1 < len(row) else ''
        if text:
            out.append({'lang': lang, 'text': text, 'name': name})
    return out if started else None


def _char_w(ch):
    """Ширина знака Arial в долях кегля — с запасом."""
    if ch in ' .,:;!|\'«»()-iIl1':
        return 0.38
    if ch in 'жшщыюмфmwМЖШЩЫЮФW@%—':
        return 0.90
    if ch.isupper():
        return 0.74
    return 0.58


def _lines(text, size, width_pt):
    total = 0
    for para in text.split('\n'):
        lines, used = 1, 0.0
        for word in para.split():
            w = sum(_char_w(c) for c in word) * size
            space = _char_w(' ') * size if used else 0
            if used + space + w <= width_pt:
                used += space + w
                continue
            if used:
                lines += 1
            extra = int(w // width_pt)      # слово длиннее строки — переносится по буквам
            lines += extra
            used = w - extra * width_pt
        total += lines
    return total


def fit_size(text, width_emu=BODY_W, height_emu=BODY_H):
    """Самый крупный кегль, при котором фраза целиком помещается в поле."""
    width = width_emu / 12700 - 16          # внутренние поля рамки и запас
    height = height_emu / 12700 - 10
    for size in range(MAX_PT, MIN_PT, -1):
        if _lines(text, size, width) * size * 1.2 * LINE_SPACING <= height:
            return size
    return MIN_PT


def _box(slide, left, top, width, height, text, size, color=BLACK, bold=False,
         align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
    tf = slide.shapes.add_textbox(left, top, width, height).text_frame
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.vertical_anchor = anchor
    for i, line in enumerate(text.split('\n')):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = LINE_SPACING
        r = p.add_run()
        r.text = line
        r.font.size, r.font.bold, r.font.name = Pt(size), bold, FONT
        r.font.color.rgb = color


def build(items, path):
    """Сначала блок RU, затем KZ (порядок строк внутри блока — как в таблице)."""
    ordered = sorted(items, key=lambda it: it['lang'] != 'ru')
    totals = {lg: sum(1 for it in ordered if it['lang'] == lg) for lg in ('ru', 'kz')}
    seen = {'ru': 0, 'kz': 0}
    prs = Presentation()
    prs.slide_width, prs.slide_height = SLIDE_W, SLIDE_H
    small = 0
    for it in ordered:
        lg = it['lang']
        seen[lg] += 1
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        head_y, head_h = Inches(0.3), Inches(0.6)
        _box(slide, LEFT, head_y, Inches(1.2), head_h, lg.upper(), 26, bold=True)
        if it['name']:
            _box(slide, LEFT + Inches(1.3), head_y + Inches(0.07), Inches(8.8), head_h, it['name'], 18, GREY)
        _box(slide, SLIDE_W - LEFT - Inches(2), head_y + Inches(0.07), Inches(2), head_h,
             f'{seen[lg]} / {totals[lg]}', 18, GREY, align=PP_ALIGN.RIGHT)
        size = fit_size(it['text'])
        small += size < SMALL_PT
        _box(slide, LEFT, BODY_TOP, BODY_W, BODY_H, it['text'], size, anchor=MSO_ANCHOR.MIDDLE)
    prs.save(path)
    return {'slides': len(ordered), 'small': small, **totals}
