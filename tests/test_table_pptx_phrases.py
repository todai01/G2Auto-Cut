"""«Таблица → PowerPoint»: фразы диктора — RU, затем KZ, одна фраза на слайд, ничего не выходит за слайд."""
import openpyxl
from pptx import Presentation

from core import pptx_phrases as pp
from core.table_to_pptx_handler import TableToPptxMixin


class _Api(TableToPptxMixin):
    pass


def test_phrase_table(tmp_path):
    long_ru = 'Пример длинной фразы для диктора, которую нужно прочитать целиком и без спешки. ' * 6
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in (['RU', 'название'], ['Здравствуйте!', 'demo_ru_1'], [long_ru, 'demo_ru_2'], [None, None],
                ['KZ', 'название'], ['Сәлеметсіз бе!', 'demo_kz_1']):
        ws.append(row)
    api = _Api()
    info = api._table_pptx_load_sheet('ru', str(tmp_path / 't.xlsx'), ws)
    assert info['phrases'] and (info['ru'], info['kz']) == (2, 1)

    out = str(tmp_path / 'p.pptx')
    res = pp.build(api.table_pptx_data['ru']['phrases'], out)
    assert res['slides'] == 3 and res['small'] == 0
    prs = Presentation(out)
    texts = [[s.text_frame.text for s in sl.shapes] for sl in prs.slides]
    assert [t[0] for t in texts] == ['RU', 'RU', 'KZ']
    assert texts[1][1:3] == ['demo_ru_2', '2 / 2'] and texts[1][3] == long_ru.strip()
    for sl in prs.slides:
        for s in sl.shapes:
            assert s.left + s.width <= prs.slide_width and s.top + s.height <= prs.slide_height


def test_size_shrinks_with_length():
    sizes = [pp.fit_size('слово ' * n) for n in (3, 40, 120, 400)]
    assert sizes[0] == pp.MAX_PT and sizes == sorted(sizes, reverse=True) and sizes[-1] >= pp.MIN_PT


def test_other_tables_are_not_phrases():
    assert pp.read_phrases([['марка', 'транскрипция'], ['A', 'а']]) is None
    assert pp.read_phrases([['Начало', '1-50 миллионов']]) is None
