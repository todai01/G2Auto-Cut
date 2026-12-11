"""«Таблица → PowerPoint»: свободная таблица сумм → RU и KZ, начальная фраза правится."""
import os
import openpyxl
from pptx import Presentation

from core.table_to_pptx_handler import TableToPptxMixin, free_cell_kz


class _Api(TableToPptxMixin):
    pass


def _slides_text(path):
    out = []
    for sl in Presentation(path).slides:
        out.append([sh.text_frame.text for sh in sl.shapes if sh.has_text_frame])
    return out


def _table(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['Начало', '1-50 миллионов', '51-100 к', None, '100-900', '1-50 тенге', None,
               'Начало', '100-900 тысяч'])
    ws.append(['Фраза', 'один миллион', 'пятьдесят одна', 'тысяча', 'сто', 'одна тенге', None, 'Фраза', 'сто тысяч'])
    ws.append(['Фраза', 'два миллиона', 'пятьдесят две', 'тысячи', 'двести', 'две тенге', None, 'Фраза', 'двести тысяч'])
    ws.append(['Фраза', 'три миллиона', 'пятьдесят три', 'тысячи', 'триста', 'три тенге', None, 'Фраза', 'триста тысяч'])
    wb.save(path)


def test_free_sums_ru_and_kz(tmp_path, monkeypatch):
    src = str(tmp_path / 'суммы.xlsx')
    _table(src)
    api = _Api()
    wb = openpyxl.load_workbook(src, data_only=True)
    info = api._table_pptx_load_sheet('ru', src, wb.active)
    assert info["free"] and info["rows"] == 6 and info["blocks"] == 2
    assert [s["ru"] for s in info["starts"]] == ['Фраза']

    out = str(tmp_path / 'Слайды.pptx')

    class _W:
        def create_file_dialog(self, *a, **k):
            return out
    import webview
    monkeypatch.setattr(webview, 'windows', [_W()], raising=False)

    # KZ без начальной фразы — ошибка, ничего не создаётся
    r = api.table_pptx_export('ru', {"starts": [{"src": 'Фраза', "ru": 'Фраза', "kz": ''}], "langs": ['ru', 'kz']})
    assert 'казахский' in r["error"] and not [f for f in os.listdir(tmp_path) if f.endswith('.pptx')]

    r = api.table_pptx_export('ru', {"starts": [{"src": 'Фраза', "ru": 'Сумма', "kz": 'Сома'}], "langs": ['ru', 'kz']})
    assert r["status"] == 'ok' and r["slides"] == 6
    ru_f, kz_f = r["files"]
    assert ru_f.endswith(' RU.pptx') and kz_f.endswith(' KZ.pptx')
    ru, kz = _slides_text(ru_f), _slides_text(kz_f)
    assert len(ru) == len(kz) == 6
    assert ru[0][0] == 'Сумма' and 'пятьдесят одна тысяча' in ru[0] and 'одна тенге' in ru[0]
    assert 'Пауза' in ru[0]
    assert kz[0][0] == 'Сома'
    assert 'бір миллион' in kz[0] and 'елу бір мың' in kz[0] and 'жүз' in kz[0] and 'бір теңге' in kz[0]
    assert 'Үзіліс' in kz[0]
    assert 'жүз мың' in kz[3] and 'екі жүз мың' in kz[4]      # блоки — по порядку


def test_kz_cells():
    assert free_cell_kz(('thousand', 1)) == 'бір мың'
    assert free_cell_kz(('million', 51)) == 'елу бір миллион'
    assert free_cell_kz(('tenge', 52)) == 'елу екі теңге'
    assert free_cell_kz(('hundred', 400)) == 'төрт жүз'
