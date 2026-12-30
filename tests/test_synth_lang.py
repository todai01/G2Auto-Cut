"""Язык синтеза: страница сервиса сбрасывает список языков — казахский не должен уходить как русский; тумблер RU / KZ в Прослушке."""
import glob
import os
import threading

import openpyxl
import pytest

from conftest import wav
from core import tts_synth
from test_listen_synth import FakeWorker, idx, lw          # noqa: F401

LANGS = '<option value="ru">Русский</option><option value="kk">Казахский</option><option value="tr">Турецкий</option>'
PAGE = """<body><main><nav><button onclick="tab(0)">Голоса</button><button onclick="tab(1)">Клон</button></nav>
<section class="panel active"><form onsubmit="return go(event)"><label>Голос<select id="preset-voice">%s</select></label>
<label>Язык<select id="preset-lang">LANGS</select></label><label>Текст<textarea></textarea></label><button>Синтезировать</button></form></section>
<section class="panel"><form onsubmit="return go(event)"><label>Язык<select>LANGS</select></label>
<label>Образец<input type="file" onchange="this.form.querySelector('select').selectedIndex = 0"></label>
<label>Текст образца<input type="text"></label><label>Текст<textarea></textarea></label><button>Синтезировать</button></form></section>
<div id="out"></div></main><script>
const P = [...document.querySelectorAll('.panel')];
const tab = k => P.forEach((p, i) => p.classList.toggle('active', i === k));
function go(e) {                       // как сервис: списки сбрасываются сразу, значения читаются чуть позже
    e.preventDefault();
    const f = e.target, text = f.querySelector('textarea').value;
    f.querySelectorAll('select').forEach(s => s.selectedIndex = 0);
    setTimeout(() => {
        const v = [...f.querySelectorAll('select')].map(s => s.value).join('|');
        document.getElementById('out').innerHTML = `<a id="download" download="r.txt" href="data:text/plain;charset=utf-8,${encodeURIComponent(v + '|' + text)}">Скачать</a>`;
    }, 900);
    return false;
}</script></body>""".replace('LANGS', LANGS) % ''.join(f'<option value="v{i}">Голос {i + 1}</option>' for i in range(8))


@pytest.fixture
def page(tmp_path, monkeypatch):
    sync = pytest.importorskip('playwright.sync_api')
    monkeypatch.setattr(tts_synth, 'SYNTH_LOG', str(tmp_path / 'synth.log'))
    exe = next(iter(glob.glob('/opt/pw-browsers/chromium')), None)
    with sync.sync_playwright() as p:
        try:
            b = p.chromium.launch(**({"executable_path": exe} if exe else {}))
        except Exception:
            pytest.skip('нет браузера')
        pg = b.new_page(accept_downloads=True)
        pg.set_content(PAGE)
        yield pg
        b.close()


def _text(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def test_clone_language_survives_page_resets(page, tmp_path):
    page.click(tts_synth.SYNTH_SEL["clone_tab"])
    smp, raw = wav(str(tmp_path / 'о.wav'), 'раз'), str(tmp_path / 'raw')
    for lang, code, name in (('kz', 'kk', 'Казахский'), ('ru', 'ru', 'Русский'), ('kz', 'kk', 'Казахский')):
        assert tts_synth.synth_clone(page, smp, 'үлгі', lang, 'сегіз отмена', raw) == name
        assert _text(raw) == f'{code}|сегіз отмена'
    assert 'Казахский' in _text(tts_synth.SYNTH_LOG) and 'сегіз' not in _text(tts_synth.SYNTH_LOG)


def test_preset_language_and_voice(page, tmp_path):
    raw = str(tmp_path / 'raw')
    assert tts_synth.synth_preset(page, 3, 'kz', 'сегіз', raw) == ('Голос 4', 'Казахский')
    assert _text(raw) == 'v3|kk|сегіз'
    assert tts_synth.synth_preset(page, 7, 'tr', 'Beritan', raw) == ('Голос 8', 'Турецкий')
    assert _text(raw) == 'v7|tr|Beritan'


def test_language_by_name_not_number(page):
    page.evaluate("""() => { document.querySelector('#preset-lang').innerHTML =
        '<option value="kk">Қазақша</option><option value="ru">Русский</option>'; }""")
    assert tts_synth.SynthLang(page, '#preset-lang', 'kz').index == 0
    with pytest.raises(RuntimeError, match='нет нужного языка'):
        tts_synth.SynthLang(page, '#preset-lang', 'tr')


def test_switch_drops_old_language_synth(lw, tmp_path, monkeypatch):
    """Сменили язык: заказанное на прежнем снимается, идущее на дорожку не встаёт, авто-синтез идёт на новом языке."""
    a, w = lw
    a.listen_set(None, 'ru')
    a.listen_set_voice(3)
    k = 0
    a.listen_synth(k, 'раз', 'ru', take=True)
    a.listen_synth(k + 1, 'два', 'ru', take=True)
    running = w.jobs.pop(0)
    other = lambda worker: None                                             # чужое задание остаётся в очереди
    w.jobs.append(other)
    st = a.listen_set(None, 'kz')
    assert st["synth_dropped"] == 2 and w.jobs == [other] and not a._ls()["synth"]
    before = a._ls()["rows"][k]["path"]

    said = []
    monkeypatch.setattr(a, '_listen_synth_page', lambda page, v, e, et, text, lang, raw: (said.append(lang), wav(raw, text))[0] or ('г', 'я'))
    monkeypatch.setattr(w, 'page_ready', lambda: None, raising=False)
    taken = []
    monkeypatch.setattr(a, 'listen_synth_take', lambda *x, **y: taken.append(x) or {"ok": True})
    running(w)
    assert said == ['ru'] and not taken and not a._ls()["synth"] and a._ls()["rows"][k]["path"] == before

    a.listen_synth(k, 'сегіз', None, take=True, front=True)
    assert a._ls()["synth"][k]["lang"] == 'kz'
    w.jobs.pop(0)(w)
    assert said[-1] == 'kz' and taken == [(k,)]


def test_kazakh_table_opens_as_kz(listen, tmp_path, monkeypatch):
    import webview
    p = str(tmp_path / 'сан.xlsx')

    def pick(names):
        wb = openpyxl.Workbook()
        for n in names:
            wb.active.append([n])
        wb.save(p)
        monkeypatch.setattr(webview.windows[0], 'create_file_dialog', lambda *x, **y: [p])
        listen._ls()["lang"] = 'ru'
        return listen.listen_pick_table()["lang"]
    assert pick(['бір отмена', 'екі отмена', 'үш отмена', 'бес отмена']) == 'kz'
    assert pick(['Гизат', 'Үмит', 'Марат', 'Асем']) == 'ru'
