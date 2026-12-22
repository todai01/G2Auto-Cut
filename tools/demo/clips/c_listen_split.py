"""Ролик «Прослушка: как разделить материал на сотрудников» — отдельный mp4 без звука (не урок внутри программы).
Схемы — поверх окна, шаги в программе — настоящий интерфейс сборки «Прослушка». Результат: tools/demo/_work/listen_split.mp4"""
import os, sys
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import harness
from harness import *
import openpyxl

FAST = []                                            # (с, по, во сколько раз быстрее) — окна выбора папок
DST = os.path.join(VID, 'listen_split.mp4')


def encode_mp4(frames, name, t0, t_end, vdir):
    fr = [(t, f) for t, f in frames if t >= t0 - 0.5] or frames[-1:]
    lst = os.path.join(vdir, 'list.txt')
    with open(lst, 'w') as o:
        for k, (t, f) in enumerate(fr):
            nxt = fr[k + 1][0] if k + 1 < len(fr) else t_end
            k_ = next((x for a0, a1, x in FAST if a0 <= t < a1), 1.0)
            o.write(f"file '{f}'\nduration {max(0.001, nxt - max(t, t0)) / k_:.3f}\n")
        o.write(f"file '{fr[-1][1]}'\n")
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', lst, '-vf', 'fps=30,format=yuv420p',
                    '-c:v', 'libx264', '-crf', '20', '-preset', 'slow', '-movflags', '+faststart', '-an', DST], check=True)


harness.encode = encode_mp4

NAMES = ['Абрамов', 'Беляева', 'Громов', 'Жукова', 'Каримов', 'Лебедева', 'Морозов', 'Нурланова', 'Орлов', 'Соколова', 'Титов', 'Шевцова']
D = os.path.join(VID, 'Сотрудник 1'); shutil.rmtree(D, ignore_errors=True)
V = os.path.join(D, 'Записи_1'); os.makedirs(V)
for n in NAMES:
    write(os.path.join(V, n + '.wav'), speech(n, decl=1))
F = os.path.join(D, 'Фразы'); os.makedirs(F)
write(os.path.join(F, 'start.wav'), speech('Здравствуйте, вас приветствует отдел обслуживания', decl=2))
write(os.path.join(F, 'end.wav'), speech('пожалуйста, оставайтесь на линии', decl=2))
XL = os.path.join(D, 'Часть 1.xlsx'); wb = openpyxl.Workbook(); ws = wb.active
ws.append(['ФИО'])
for n in NAMES[:4]: ws.append([n])
wb.save(XL)
G = os.path.join(D, 'Готово'); os.makedirs(G)

SLIDES = r"""
(() => {
  const css = document.createElement('style');
  css.textContent = `
  #sl{position:fixed;inset:0;z-index:2147483000;background:#0e1116;color:#eef1f6;font-family:Inter,'Segoe UI',system-ui,sans-serif;opacity:0;pointer-events:none;transition:opacity .4s}
  #sl.on{opacity:1}
  #sl .st{position:absolute;left:0;right:0;top:64px;text-align:center;color:#5b8cff;font-size:26px;font-weight:700}
  #sl h1{position:absolute;left:0;right:0;top:100px;margin:0;text-align:center;font-size:46px;font-weight:700;letter-spacing:-.01em}
  #sl .hint{position:absolute;left:0;right:0;bottom:62px;text-align:center;font-size:28px;color:#c3cad6;opacity:0;transition:opacity .5s}
  #sl .hint.on{opacity:1} #sl .hint b{color:#fbbf24}
  #sl .row{position:absolute;left:100px;right:100px;top:225px;bottom:140px;display:flex;align-items:center;justify-content:center;gap:56px}
  .fd{opacity:0;transform:translateY(18px);transition:opacity .5s,transform .5s} .fd.on{opacity:1;transform:none}
  .cd{background:#171b22;border-radius:18px;padding:24px 28px;box-shadow:0 12px 40px rgba(0,0,0,.4)}
  .cd .t{font-size:26px;font-weight:700;margin-bottom:12px}
  .nm{font-size:23px;line-height:34px;padding:0 14px;border-radius:7px;margin:3px 0}
  .c1{--c:#5b8cff}.c2{--c:#34d399}.c3{--c:#fbbf24}
  .nm.k{background:color-mix(in srgb,var(--c) 24%,transparent)}
  .cd.k{border-top:6px solid var(--c)} .who{font-size:24px;color:var(--c);font-weight:700;margin-bottom:6px}
  .it{font-size:25px;line-height:46px} .it i{font-style:normal;color:var(--c);margin-right:12px;font-weight:700}
  .ar{font-size:64px;color:#7d8796}`;
  document.head.appendChild(css);
  const s = document.createElement('div'); s.id = 'sl'; document.body.appendChild(s);
  window.sl = html => { document.getElementById('tutCursor').style.visibility = 'hidden'; s.innerHTML = html; s.classList.add('on'); };
  window.slOff = () => { document.getElementById('tutCursor').style.visibility = ''; return s.classList.remove('on'); };
  window.slOn = sel => s.querySelectorAll(sel).forEach(e => e.classList.add('on'));
})();
"""
part = lambda k: NAMES[(k - 1) * 4:k * 4]
nm = lambda k: ''.join(f'<div class="nm k c{k}">{n}</div>' for n in part(k))
S1 = ('<div class="st">Шаг 1</div><h1>Разделите таблицу Excel на части</h1><div class="row">'
      '<div class="cd fd a" style="width:300px"><div class="t">Все фамилии.xlsx</div>' + ''.join(nm(k) for k in (1, 2, 3)) + '</div>'
      '<div class="ar fd b">→</div>'
      + ''.join(f'<div class="cd k c{k} fd p{k}" style="width:220px"><div class="t">Часть {k}.xlsx</div>{nm(k)}</div>' for k in (1, 2, 3))
      + '</div><div class="hint">Похожие фамилии (<b>Умит</b> и <b>Үмит</b>) оставляйте в одной части</div>')
S2 = ('<div class="st">Шаг 2</div><h1>Каждому — свой набор</h1><div class="row">'
      + ''.join(f'<div class="cd k c{k} fd p{k}" style="width:370px"><div class="who">Сотрудник {k}</div><div class="it"><i>✓</i>GVox-listen</div>'
                f'<div class="it"><i>✓</i>Часть {k}.xlsx</div><div class="it"><i>✓</i>Записи_{k} (копия)</div>'
                f'<div class="it"><i>✓</i>Начало и конец фразы</div></div>' for k in (1, 2, 3))
      + '</div><div class="hint">У каждого <b>своя копия папки</b>. В одной общей папке вместе не работать</div>')
S5 = ('<div class="st">Шаг 5</div><h1>Соберите всё в одну папку</h1><div class="row"><div>'
      + ''.join(f'<div class="cd k c{k} fd p{k}" style="width:390px;margin:16px 0;padding:18px 28px"><div class="who">Сотрудник {k}</div>'
                f'<div class="it">Записи_{k}_финал</div></div>' for k in (1, 2, 3))
      + '</div><div class="ar fd b">→</div><div class="cd fd z" style="width:400px"><div class="t">Готовые фамилии</div>'
      + '<div style="display:grid;grid-template-columns:1fr 1fr;gap:0 10px">' + ''.join(nm(k) for k in (1, 2, 3)) + '</div></div></div>'
      '<div class="hint">Части разные, поэтому файлы не перезапишут друг друга</div>')
S6 = ('<h1 style="top:150px">Коротко</h1><div class="row" style="top:250px"><div>'
      + ''.join(f'<div class="it c1 fd p{k}" style="font-size:36px;line-height:78px"><i>{k}</i>{t}</div>' for k, t in enumerate(
          ['Разделить таблицу на части', 'Дать каждому свой набор', 'Каждый проверяет свою часть', 'Каждый собирает «Финальную папку»', 'Сложить всё в одну папку'], 1))
      + '</div></div>')

a = Api()
with Rec('listen_split', a) as r:
    r.pg.add_init_script("Object.defineProperty(window, 'GVOX_EDITION', {value: 'listen', writable: false});")   # меню — как в GVox-listen
    r.pg.goto('file://' + APP); r.wait(1500)
    r.js("resumePromptAnswered = true; document.getElementById('resumeProjectOverlay').style.display = 'none'; showMenuNow()", 900)
    r.pg.add_style_tag(content='#tutCap{font-size:26px!important}')
    r.pg.evaluate(OVERLAY_JS); r.pg.evaluate(SLIDES)
    r.pg.add_style_tag(content='#tutCap{font-size:28px!important} #tutCursor{width:30px;height:30px} #tutCursor svg{width:30px;height:30px} .custom-alert-box{zoom:1.35} .toast,.toast-container,#toast{display:none!important}')
    if '--menu' in sys.argv:
        r.pg.screenshot(path=os.path.join(VID, 'menu.png')); sys.exit()
    show = lambda sel, ms: (r.js(f"slOn('{sel}')"), r.wait(ms))
    r.js("""sl('<h1 style="top:350px;font-size:60px">Как разделить материал<br>на нескольких сотрудников</h1><div class="hint on" style="bottom:250px">GVox · Прослушка</div>')""")
    r.wait(700)
    r.start(); r.wait(2800)
    r.pg.evaluate("h => sl(h)", S1); r.wait(300)
    show('.a', 1800); show('.b', 300); show('.p1', 500); show('.p2', 500); show('.p3', 1400); show('.hint', 2900)
    r.pg.evaluate("h => sl(h)", S2); r.wait(300)
    show('.p1', 1700); show('.p2', 600); show('.p3', 1300); show('.hint', 2900)
    # Шаг 3 — в программе
    r.js("slOff()"); r.top = False
    r.cap('<b>Шаг 3.</b> Каждый открывает свою часть', 2200)
    DIALOG.extend([[V], [F], [XL], [G]])
    f0 = time.time()
    r.click(':text-is("Прослушка")', after=1000)
    r.click('button:has-text("Есть записи")', after=900)
    r.cap('Своя папка с записями: <b>Записи_1</b>', 1500)
    r.click('#customAlertOk', after=900)
    r.cap('Папка с начальной и конечной фразой', 1500)
    r.click('#customAlertOk', after=1000)
    r.click('.listen-phr__row:has-text("start") button:has-text("Начало")', after=500)
    r.click('.listen-phr__row:has-text("end") button:has-text("Конец")', after=700)
    r.click('#listenPhrOverlay .custom-alert-btn', after=900)
    r.cap('Своя таблица: <b>Часть 1.xlsx</b>', 1500)
    r.click('#customAlertOk', after=1500)
    FAST.append((f0, time.time() - 1.2, 1.7))
    r.cap('В списке только фамилии этого сотрудника', 600)
    r.move('#listenList', 700, dy=0.15); r.wait(2000)
    r.cap('<b>Space</b> — слушать, <b>Enter</b> — сохранить и дальше', 900)
    r.key('Space', 'Space', 1700)
    for _ in range(4):
        r.key('Enter', 'Enter', 1100)
    for _ in range(20):                               # последняя фамилия пишется в фоне — дождаться
        if r.js("LS.rows.every(x => x.done)"): break
        r.wait(200)
    r.wait(400)
    # Шаг 4
    r.cap('<b>Шаг 4.</b> Всё проверено — нажмите «Финальная папка»', 1200)
    r.click('button:has-text("Финальная папка")', after=1300)
    r.cap('В неё попадут только сохранённые фамилии', 1500)
    r.click('button:has-text("Только сохранённые")', after=2600)
    r.cap(''); r.wait(300)
    r.pg.evaluate("h => sl(h)", S5); r.wait(400)
    show('.p1', 450); show('.p2', 450); show('.p3', 900); show('.b', 400); show('.z', 1500); show('.hint', 3000)
    r.pg.evaluate("h => sl(h)", S6); r.wait(300)
    for k in range(1, 6): show(f'.p{k}', 450)
    r.wait(2200)
print(DST, os.listdir(G), sorted(os.listdir(os.path.join(G, 'Записи_1_финал'))))
