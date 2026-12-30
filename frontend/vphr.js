// ===== «Фразы с переменными» (core/var_phrases.py) =====
// Слева — список фраз, справа — одна выбранная: кусочки по порядку, между ними — место переменной; края кусочков тянутся мышью. Правка — в vpEd (по файлу), в файлы уходит по «Сохранить».
let VP = null;                                  // состояние с сервера
let vp = { k: 0, clip: null, lang: 'all', f: 'all', waves: {}, ed: {}, val: {}, play: null, drag: null, busy: '' };
const vpEl = id => document.getElementById(id);
function vpToast(text, ms) { document.querySelectorAll('.toast').forEach(t => t.remove()); if (text) showToast(text, ms); }      // одно уведомление, без стопки
const vpWhy = { tts: 'нет в ТТС', name: 'нет названия', file: 'нет записи' };

async function vpOpen() {
    let r = await pywebview.api.vphr_state();
    if (!r) return;
    VP = r;
    showStage('stage6-vphr');
    vpRender();
}
async function vpExit() {
    if (vpDirtyAny() && !(await showBeautifulConfirm('Правка не сохранена. Выйти без сохранения?', 'Выйти', 'Остаться'))) return;
    vpStop(); vp.ed = {};
    showMenu();
}
const VP_PICK = { table: 'vphr_pick_table', folder: 'vphr_pick_folder', vars: 'vphr_pick_vars' };
async function vpPick(what) {
    if (vpDirtyAny() && !(await showBeautifulConfirm('Правка не сохранена. Продолжить без сохранения?', 'Продолжить', 'Остаться'))) return;
    let r = await pywebview.api[VP_PICK[what]]();
    if (!r || r.error === 'cancel') return;
    if (r.error) { if (r.state) { VP = r.state; vpRender(); } showBeautifulAlert('⚠️ ' + escapeHtml(r.error)); return; }
    vpSet(r, what !== 'vars');
    if (what === 'vars') {
        let no = Object.keys(VP.vars).filter(n => !VP.vars[n].sample);
        vpToast(no.length ? `Без папки: ${no.join(', ')} — выберите на дорожке` : 'Папки подставлены ко всем переменным', 6000);
    }
    if (what === 'table' && !VP.folder) vpPick('folder');
}
async function vpReload() {
    let r = await pywebview.api.vphr_reload();
    if (r && r.error) { showBeautifulAlert('⚠️ ' + escapeHtml(r.error)); return; }
    vpSet(r, true);
    vpToast('Перечитано');
}
function vpSet(st, fresh) {
    VP = st;
    if (fresh) { vpStop(); vp.waves = {}; vp.ed = {}; vp.k = 0; vp.clip = null; }
    vpRender();
}

// ----- список -----
const vpShown = () => VP.phrases.filter(p => (vp.lang === 'all' || p.lang === vp.lang) && (vp.f === 'all' || (vp.f === 'miss' ? p.miss : vp.f === 'doubt' ? p.doubt : !p.done)));
const vpCur = () => VP && VP.phrases[vp.k];
const vpPieces = p => p.clips.filter(c => c.path);
const vpW = path => vp.waves[path];
const vpEdit = path => vp.ed[path] || (vpW(path) && { ranges: vpW(path).ranges, gain: vpW(path).gain });
const vpDirty = p => vpPieces(p).some(c => vp.ed[c.path]);
const vpDirtyAny = () => Object.keys(vp.ed).length > 0;
const vpSec = ms => (ms / 1000).toFixed(1).replace('.', ',') + ' с';

function vpRender() {
    let has = VP.table && VP.folder;
    vpEl('stage6-vphr').classList.toggle('is-empty', !has);
    vpEl('vpAud').style.display = has ? '' : 'none';
    vpEl('vpSub').innerText = [VP.table, VP.folder && `${VP.folder} · ${VP.files} аудио`].filter(Boolean).join(' · ');
    if (!has) {
        vpEl('vpBar').innerHTML = vpEl('vpFoot').innerHTML = vpEl('vpList').innerHTML = '';
        vpEl('vpOne').innerHTML = `<div class="vp-start">
            <button type="button" class="${VP.table ? 'is-done' : 'is-next'}" onclick="vpPick('table')"><i>${VP.table ? iconHTML('check') : 1}</i><b>${VP.table ? escapeHtml(VP.table) : 'Таблица сценария'}</b>
                <span>${VP.table ? `фраз с переменными: ${VP.phrases.length}` : 'Листы «… рус», «ТТС рус», «… каз», «ТТС каз»'}</span></button>
            <button type="button" class="${VP.table ? 'is-next' : ''}" onclick="vpPick('folder')"><i>2</i><b>Папка с аудио</b><span>Записи с названиями из листов ТТС</span></button></div>`;
        return;
    }
    if (!vpShown().some(p => p.id === vp.k)) vp.k = (vpShown()[0] || { id: vp.k }).id;
    vpRenderBar();
    vpRenderList();
    vpRenderOne();
    vpRenderFoot();
}
function vpRenderBar() {
    let all = VP.phrases, n = f => all.filter(f).length, inLang = all.filter(p => vp.lang === 'all' || p.lang === vp.lang);
    let langs = [['all', 'Все', all.length], ['ru', 'RU', n(p => p.lang === 'ru')], ['kz', 'KZ', n(p => p.lang === 'kz')]];
    let miss = inLang.filter(p => p.miss).length, doubt = inLang.filter(p => p.doubt).length, done = inLang.filter(p => p.done).length;
    let fl = [['all', 'Все', '', ''], ['todo', 'Не проверены', inLang.length - done, ''], ['miss', 'Нет записи', miss, 'is-m'], ['doubt', 'Похожий текст', doubt, 'is-d']].filter(x => x[0] === 'all' || x[2] || vp.f === x[0]);
    vpEl('vpBar').innerHTML = `<div class="vp-seg">${langs.filter(l => l[2]).map(l => `<button type="button" class="${vp.lang === l[0] ? 'is-on' : ''}" onclick="vp.lang='${l[0]}'; vpRender()">${l[1]} <b>${l[2]}</b></button>`).join('')}</div>
        <div class="st-filters vp-filters">${fl.map(x => `<button type="button" class="${x[3]} ${vp.f === x[0] ? 'is-on' : ''}" onclick="vp.f='${x[0]}'; vpRender()">${x[1]}${x[2] === '' ? '' : ` <b>${x[2]}</b>`}</button>`).join('')}</div>
        ${VP.warn.length ? `<span class="vp-warn" title="${escapeHtml(VP.warn.join('\n'))}">${iconHTML('alert-triangle')}${escapeHtml(VP.warn[0])}</span>` : ''}
        <span class="vp-done">Проверено <b>${done} / ${inLang.length}</b></span>`;
}
function vpTextHTML(p) {
    return p.clips.map(c => c.kind === 'var' ? `<em>${escapeHtml(c.name)}</em>` : `<span class="${c.why ? 'is-m' : ''}">${escapeHtml(c.text)}</span>`).join(' ');
}
function vpTag(p) {
    return p.miss ? ['is-miss', p.clips.find(c => c.why === 'tts') ? 'нет в ТТС' : p.clips.find(c => c.why === 'name') ? 'нет названия' : 'нет записи']
        : vpDirty(p) ? ['is-var', 'не сохранена'] : p.done ? ['is-good', 'проверена'] : p.doubt ? ['is-var', 'похожий текст'] : null;
}
function vpRowHTML(p) {
    let c = p.miss ? 'is-m' : vpDirty(p) || (p.doubt && !p.done) ? 'is-d' : p.done ? 'is-s' : '', first = p.clips.find(x => x.kind === 'piece' && x.name);
    return `<button type="button" class="st-row ${c} ${p.id === vp.k ? 'is-current' : ''}" data-k="${p.id}" title="${escapeHtml(p.clips.map(x => x.kind === 'var' ? `<${x.name}>` : x.text).join(' '))}">
        <span class="st-row__n">${p.done && !p.miss ? iconHTML('check') : p.id + 1}</span><span class="st-row__t"><b>${escapeHtml(p.clips.map(x => x.kind === 'var' ? '…' : x.text).join(' '))}</b><small>${first ? escapeHtml(first.name) : vpWhy.tts}</small></span><em>${p.lang.toUpperCase()}</em></button>`;
}
function vpTrackHTML(p) {
    let tag = vpTag(p);
    return `<section class="vp-t is-on" data-k="${p.id}">
        <div class="vp-t__h"><i>${p.id + 1} из ${VP.phrases.length}</i><small>${p.lang.toUpperCase()}</small><span>${escapeHtml(p.sheet)}, ${p.cell}${p.count > 1 ? ` · повторов в скелете: ${p.count}` : ''}</span>${tag ? `<span class="st-chip ${tag[0]}">${tag[1]}</span>` : ''}</div>
        <p>${vpTextHTML(p)}</p>
        <div class="vp-lane">${p.clips.map((c, i) => vpClipHTML(p, c, i)).join('')}<i class="vp-head"></i></div></section>`;
}
function vpClipHTML(p, c, i) {
    if (c.kind === 'var') {
        let v = VP.vars[c.name] || {}, vs = (v.values || {})[p.lang] || [], n = vpVal(c.name, vs), cur = v.sample && !v.sample.match(/\.\w+$/) && v.sample;
        return `<div class="vp-var" data-i="${i}"><div class="tts-dd"><button type="button" onclick="ttsDd(this, event)" title="Записи этой переменной — для прослушивания"><b>${escapeHtml(c.name)}</b><span>${vs.length ? escapeHtml(vs[n]) : 'выбрать записи'}</span></button>
            <div class="tts-dd__menu"><div class="tts-dd__head">Записи переменной</div>
                ${VP.vardirs.map((d, j) => `<button type="button" class="${cur === d ? 'is-on' : ''}" onclick="vpVar(${p.id}, ${i}, 'dir:' + VP.vardirs[${j}])">${escapeHtml(d)}</button>`).join('')}${VP.vardirs.length ? '<hr>' : `<button type="button" onclick="ttsDdClose(); vpPick('vars')">Папка всех переменных…</button>`}
                <button type="button" onclick="vpVar(${p.id}, ${i}, 'folder')">Другая папка…</button><button type="button" onclick="vpVar(${p.id}, ${i}, 'file')">Аудиофайл…</button>
                ${v.sample ? `<button type="button" onclick="vpVar(${p.id}, ${i}, null)">Без записи (пауза)</button>` : ''}</div></div>
            ${vs.length > 1 ? `<div class="vp-var__n"><button type="button" onclick="vpValStep(${i}, -1)" title="Предыдущее значение">${iconHTML('prev')}</button><small>${n + 1} / ${vs.length}</small><button type="button" onclick="vpValStep(${i}, 1)" title="Следующее значение (V)">${iconHTML('next')}</button></div>` : ''}</div>`;
    }
    let title = `${c.text}${c.row ? `\n${c.sheet}, строка ${c.row}` : ''}`;
    if (c.why) return `<div class="vp-clip is-void" data-i="${i}" title="${escapeHtml(title)}"><b>${vpWhy[c.why]}</b><span>${escapeHtml(c.why === 'file' ? c.name : c.text)}</span></div>`;
    let q = c.sim < 1 ? `<u title="В ТТС: ${escapeHtml(c.tts)}">похоже ${Math.round(c.sim * 100)}%</u>` : '';
    return `<div class="vp-clip ${vp.k === p.id && vp.clip === i ? 'is-sel' : ''}" data-i="${i}" title="${escapeHtml(title)}"><div class="vp-clip__n"><b>${escapeHtml(c.name)}</b>${q}<span></span></div><canvas></canvas></div>`;
}
function vpRenderList() {
    let box = vpEl('vpList'), top = box.scrollTop;
    box.innerHTML = vpShown().map(vpRowHTML).join('') || '<div class="st-none">Таких фраз нет</div>';
    box.scrollTop = top;
}
function vpRenderOne() {
    let p = vpCur();
    vpEl('vpOne').innerHTML = p ? vpTrackHTML(p) : '';
    if (p) vpLoad(p.id);
}
const vpTrack = k => vpEl('vpOne').querySelector(`.vp-t[data-k="${k}"]`);
// какое значение переменной звучит: номер в списке записей, свой на каждую переменную
const vpVal = (name, vs) => vs.length ? (((vp.val[name] || 0) % vs.length) + vs.length) % vs.length : 0;
function vpValStep(i, d) {
    let p = vpCur(), c = p.clips[i], vs = (VP.vars[c.name].values || {})[p.lang] || [];
    vp.val[c.name] = vpVal(c.name, vs) + d;
    vpStop(); vpRenderOne(); vpPlay();
}
async function vpLoad(k) {                                         // волны фразы
    let p = VP.phrases[k], need = vpPieces(p).map(c => c.path).filter(x => !vpW(x));
    if (need.length) Object.assign(vp.waves, await pywebview.api.vphr_waves(need));
    if (k === vp.k && vp.clip === null) vp.clip = p.clips.findIndex(c => c.path);
    if (k === vp.k) vpRenderFoot();
    vpDraw(k);
}
function vpRedraw(k) {                                             // одна дорожка заново (текст, метки, волны)
    let t = vpTrack(k);
    if (!t) return;
    t.outerHTML = vpTrackHTML(VP.phrases[k]);
    let row = vpEl('vpList').querySelector(`[data-k="${k}"]`);
    if (row) row.outerHTML = vpRowHTML(VP.phrases[k]);
    vpDraw(k);
}

// ----- волна -----
function vpDraw(k) {
    let t = vpTrack(k), p = VP.phrases[k], on = k === vp.k;
    if (!t) return;
    p.clips.forEach((c, i) => {
        if (!c.path || !vpW(c.path)) return;
        let el = t.querySelector(`.vp-clip[data-i="${i}"]`), w = vpW(c.path), e = vpEdit(c.path);
        el.style.flexGrow = Math.max(400, w.dur);
        el.classList.toggle('is-sel', on && vp.clip === i);
        el.querySelector('.vp-clip__n span').innerText = vpSec(e.ranges.reduce((s, r) => s + r[1] - r[0], 0)) + (Math.abs(e.gain) > .05 ? ` · ${e.gain > 0 ? '+' : '−'}${Math.abs(e.gain).toFixed(1).replace('.', ',')} дБ` : '');
    });
    p.clips.forEach((c, i) => { if (c.path && vpW(c.path)) vpDrawClip(t.querySelector(`.vp-clip[data-i="${i}"] canvas`), vpW(c.path), vpEdit(c.path), on); });
}
function vpDrawClip(cv, w, e, on) {
    let d = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
    if (!W) return;
    cv.width = W * d; cv.height = H * d;
    let x = cv.getContext('2d'), css = getComputedStyle(vpEl('stage6-vphr'));
    x.scale(d, d);
    let col = css.getPropertyValue(on ? '--accent-primary' : '--vp-wave').trim(), dim = ink(.16), g = Math.pow(10, (e.gain || 0) / 20), n = Math.floor(W / 3), per = w.peaks.length / n;
    for (let i = 0; i < n; i++) {
        let a = Math.floor(i * per), m = 0;
        for (let j = a; j < Math.max(a + 1, (i + 1) * per) && j < w.peaks.length; j++) m = Math.max(m, w.peaks[j]);
        let ms = (i + .5) / n * w.dur, keep = e.ranges.some(r => ms >= r[0] && ms <= r[1]), h = Math.max(1.5, Math.min(1, m * (keep ? g : 1)) * (H - 8));
        x.fillStyle = keep ? col : dim;
        x.beginPath(); x.roundRect(i * 3, (H - h) / 2, 2, h, 1); x.fill();
    }
    if (!on) return;
    let ends = [e.ranges[0][0], e.ranges[e.ranges.length - 1][1]];
    ends.forEach((ms, j) => {
        let px = Math.max(1, Math.min(W - 1, ms / w.dur * W));
        x.fillStyle = shade(.45);
        if (j ? px < W - 1 : px > 1) x.fillRect(j ? px : 0, 0, j ? W - px : px, H);
        x.fillStyle = inkSolid();
        x.fillRect(px - 1, 0, 2, H);
        x.beginPath(); x.roundRect(px - 3, H / 2 - 9, 6, 18, 3); x.fill();
    });
}

// ----- выбор, мышь -----
function vpGo(k, clip = null) {
    if (k === vp.k) { if (clip !== null) vp.clip = clip; vpDraw(k); vpRenderFoot(); return; }
    vpStop();
    vp.k = k; vp.clip = null;
    vpRenderList(); vpRenderOne(); vpRenderFoot();
    let row = vpEl('vpList').querySelector('.is-current');
    if (row) row.scrollIntoView({ block: 'nearest' });
}
function vpPos(e, cv, w) { let r = cv.getBoundingClientRect(); return Math.max(0, Math.min(w.dur, (e.clientX - r.left) / r.width * w.dur)); }
function vpEdge(e, cv, w, ed) {
    let r = cv.getBoundingClientRect(), x = e.clientX - r.left, a = ed.ranges[0][0] / w.dur * r.width, b = ed.ranges[ed.ranges.length - 1][1] / w.dur * r.width;
    return Math.abs(x - a) < 9 && Math.abs(x - a) <= Math.abs(x - b) ? 'a' : Math.abs(x - b) < 9 ? 'b' : null;
}
function vpSetEdge(path, side, ms) {                               // двигается левый / правый край; вырезанное раньше внутри — остаётся
    let e = vpEdit(path), w = vpW(path), rs = e.ranges.map(r => [...r]), n = rs.length - 1;
    ms = Math.round(ms);
    if (side === 'a') { rs[0][0] = Math.max(0, Math.min(ms, rs[0][1] - 40)); } else { rs[n][1] = Math.min(w.dur, Math.max(ms, rs[n][0] + 40)); }
    vpPut(path, rs, e.gain);
}
function vpPut(path, ranges, gain) {
    let w = vpW(path);
    if (JSON.stringify(ranges) === JSON.stringify(w.ranges) && Math.abs(gain - w.gain) < .05) delete vp.ed[path];
    else vp.ed[path] = { ranges, gain };
}
document.addEventListener('DOMContentLoaded', () => {
    vpEl('vpList').addEventListener('click', async e => {
        let row = e.target.closest('.st-row');
        if (row) { row.blur(); vpGo(+row.dataset.k); await vpLoad(vp.k); vpPlay({ i: 0, ms: 0 }); }
    });
    vpEl('vpOne').addEventListener('pointerdown', e => {
        let el = e.target.closest('.vp-clip');
        if (e.button || !el || e.target.tagName !== 'CANVAS') return;
        let i = +el.dataset.i, c = vpCur().clips[i];
        if (!c.path || !vpW(c.path)) return;
        let side = vpEdge(e, e.target, vpW(c.path), vpEdit(c.path));
        vpGo(vp.k, i);
        vp.drag = { path: c.path, i, side, cv: e.target, play: !side };
        if (side) vpStop();
        e.preventDefault();
    });
    window.addEventListener('pointermove', e => {
        if (!isShown('stage6-vphr')) return;
        if (vp.drag && vp.drag.side) { vpSetEdge(vp.drag.path, vp.drag.side, vpPos(e, vp.drag.cv, vpW(vp.drag.path))); vpDraw(vp.k); return; }
        let cv = e.target.tagName === 'CANVAS' && e.target.closest('.vp-t.is-on .vp-clip') && e.target;
        if (cv) { let c = vpCur().clips[+cv.parentNode.dataset.i]; if (c && vpW(c.path)) cv.style.cursor = vpEdge(e, cv, vpW(c.path), vpEdit(c.path)) ? 'ew-resize' : 'pointer'; }
    });
    window.addEventListener('pointerup', e => {
        let g = vp.drag;
        vp.drag = null;
        if (!g || !isShown('stage6-vphr')) return;
        if (g.side) { vpRedraw(vp.k); vpRenderFoot(); } else if (g.play) vpPlay({ i: g.i, ms: vpPos(e, g.cv, vpW(g.path)) });
    });
    window.addEventListener('resize', () => { if (VP && VP.folder && isShown('stage6-vphr')) vpDraw(vp.k); });
});

// ----- прослушивание -----
const vpEdits = p => Object.fromEntries(vpPieces(p).filter(c => vp.ed[c.path]).map(c => [c.path, vp.ed[c.path]]));
function vpInner(e, ms) {                                          // место в исходнике → место после правки
    let t = 0;
    for (let r of e.ranges) { if (ms <= r[0]) return t; if (ms < r[1]) return t + ms - r[0]; t += r[1] - r[0]; }
    return Math.max(0, t - 60);
}
function vpOuter(e, ms) {
    for (let r of e.ranges) { if (ms <= r[1] - r[0]) return r[0] + ms; ms -= r[1] - r[0]; }
    return e.ranges[e.ranges.length - 1][1];
}
async function vpPlay(from) {
    let k = vp.k, p = vpCur();
    if (!p) return;
    if (vp.play && vp.play.k === k && !from) { vpStop(); return; }
    vpHeadStop();
    let c = from && p.clips[from.i], e = c && c.path && vpW(c.path) && vpEdit(c.path);     // место клика — от начала этого клипа
    let vals = Object.fromEntries(p.clips.filter(x => x.kind === 'var').map(x => [x.name, vpVal(x.name, (VP.vars[x.name].values || {})[p.lang] || [])]));
    let r = await pywebview.api.vphr_play(k, vpEdits(p), e ? Math.round(vpInner(e, from.ms)) : 0, vals, e ? from.i : null);
    if (!r || r.error === 'skip') return;
    if (r.error) { vpToast(r.error); return; }
    if (k !== vp.k) return;
    vp.play = { k, t0: performance.now() - r.from, ms: r.ms, marks: r.marks };
    vpEl('stage6-vphr').classList.add('is-playing');
    vpRenderFoot();
    vpTick();
}
function vpTick() {
    let g = vp.play;
    if (!g) return;
    let t = performance.now() - g.t0, tr = vpTrack(g.k), p = VP.phrases[g.k];
    if (t >= g.ms) { vpHeadStop(); return; }
    if (tr) {
        let i = g.marks.findIndex((m, j) => m[1] && t < m[0] + m[1]), el = tr.querySelector(`[data-i="${i}"]`), h = tr.querySelector('.vp-head'), c = p.clips[i];
        if (el && h) {
            let f = Math.max(0, t - g.marks[i][0]) / g.marks[i][1], w = c.path && vpW(c.path);
            if (w) f = vpOuter(vpEdit(c.path), Math.max(0, t - g.marks[i][0])) / w.dur;
            h.style.transform = `translateX(${el.offsetLeft + f * el.offsetWidth}px)`;
            h.style.opacity = 1;
        }
    }
    requestAnimationFrame(vpTick);
}
function vpHeadStop() {
    if (vp.play) { let h = (vpTrack(vp.play.k) || document).querySelector('.vp-head'); if (h) h.style.opacity = 0; }
    vp.play = null;
    vpEl('stage6-vphr').classList.remove('is-playing');
    if (VP && VP.folder) vpRenderFoot();
}
function vpStop() { if (vp.play) pywebview.api.vphr_stop(); vpHeadStop(); }
async function vpVar(k, i, what) {
    ttsDdClose();
    let r = await pywebview.api.vphr_set_var(VP.phrases[k].clips[i].name, what);
    if (!r || r.error === 'cancel') return;
    if (r.error) { vpToast(r.error); return; }
    VP = r; vp.val = {}; vpStop();
    vpRenderOne();
}

// ----- правка выбранной фразы -----
function vpRenderFoot() {
    let p = vpCur(), box = vpEl('vpFoot');
    if (!p || !VP.folder) { box.innerHTML = ''; return; }
    let c = p.clips[vp.clip], w = c && c.path && vpW(c.path), e = w && vpEdit(c.path), any = vpPieces(p).length;
    box.innerHTML = `<button type="button" class="st-b vp-foot__play" onclick="vpPlay()" ${any ? '' : 'disabled'}>${iconHTML(vp.play ? 'stop' : 'play')}${vp.play ? 'Стоп' : 'Слушать'} <kbd>Space</kbd></button>
        <button type="button" class="st-b" onclick="vpAuto()" ${any ? '' : 'disabled'} title="Срезать тишину и вдохи по краям всех кусочков фразы">${iconHTML('scissors')}Авто <kbd>A</kbd></button>
        ${w ? `<div class="vp-foot__clip"><span title="Громкость и «Как было» — для выбранного кусочка">${escapeHtml(c.name)}</span>
            <button type="button" onclick="vpGain(-1)" title="Тише на 1 дБ">&minus;</button><b>${e.gain > .05 ? '+' : e.gain < -.05 ? '−' : ''}${Math.abs(e.gain).toFixed(1).replace('.0', '').replace('.', ',')} дБ</b><button type="button" onclick="vpGain(1)" title="Громче на 1 дБ">+</button>
            <button type="button" class="vp-foot__undo" onclick="vpUndo()" ${vp.ed[c.path] || w.edited ? '' : 'disabled'} title="Вернуть исходную запись кусочка">${iconHTML('undo')}Как было</button></div>` : ''}
        <button type="button" class="st-b vp-foot__save ${p.miss && !vpDirty(p) ? 'is-skip' : ''}" onclick="vpSave()">${vpDirty(p) ? 'Сохранить и дальше' : p.miss ? 'Дальше' : 'Проверена, дальше'} <kbd>Enter</kbd></button>`;
}
function vpGain(d) {
    let c = vpCur().clips[vp.clip], e = vpEdit(c.path);
    vpPut(c.path, e.ranges, Math.max(-20, Math.min(20, e.gain + d)));
    vpRedraw(vp.k); vpRenderFoot();
}
function vpAuto() {
    vpPieces(vpCur()).forEach(c => { let w = vpW(c.path); if (w && w.auto) vpPut(c.path, [w.auto], vpEdit(c.path).gain); });
    vpRedraw(vp.k); vpRenderFoot();
}
async function vpUndo() {
    let c = vpCur().clips[vp.clip];
    delete vp.ed[c.path];
    if (vpW(c.path).edited) {
        let r = await pywebview.api.vphr_restore(c.path);
        if (r && r.error) { vpToast(r.error); return; }
        Object.assign(vp.waves, r.waves);
    }
    vpRedraw(vp.k); vpRenderFoot();
}
async function vpSave() {
    let p = vpCur(), k = vp.k, list = vpShown(), at = list.findIndex(x => x.id === k), next = list[at + 1], ed = vpEdits(p);
    if (vp.busy || !p) return;
    if (p.miss && !Object.keys(ed).length) {                        // записи не хватает — отметить нечего, просто следующая
        if (next) { vpStop(); vpGo(next.id); await vpLoad(next.id); vpPlay(); }
        return;
    }
    vp.busy = 'save'; vpStop();
    let r = await pywebview.api.vphr_save(k, ed);
    vp.busy = '';
    if (!r || r.error) { showBeautifulAlert('⚠️ ' + escapeHtml((r && r.error) || 'Не удалось сохранить.')); return; }
    VP = r.state;
    Object.keys(ed).forEach(x => { delete vp.ed[x]; delete vp.waves[x]; });
    if (next) { vp.k = next.id; vp.clip = null; }
    vpRender();
    let row = vpEl('vpList').querySelector('.is-current');
    if (row) row.scrollIntoView({ block: 'nearest' });
    if (next) { await vpLoad(next.id); vpPlay(); } else vpToast(vpShown().every(x => x.done) ? 'Все фразы проверены' : 'Сохранено');
}

// ----- Audacity -----
async function vpToAud(one) {
    if (vp.busy) return;
    if (vpDirtyAny()) { vpToast('Сначала сохраните правку: в Audacity уходят файлы с диска', 4500); return; }
    let ids = one ? [vp.k] : vpShown().map(p => p.id);
    vp.busy = 'aud'; vpStop();
    vpToast('Собираю проект в Audacity…', 60000);
    let r = await pywebview.api.vphr_to_audacity(ids);
    vp.busy = '';
    if (!r || r.error) { vpToast(''); showBeautifulAlert('⚠️ ' + escapeHtml((r && r.error) || 'Audacity не ответил.')); return; }
    vpToast(`В Audacity: дорожек ${r.tracks}, кусочков ${r.clips}` + (r.missing.length ? ` · без записи ${r.missing.length}` : ''), 6000);
}
async function vpFromAud() {
    if (vp.busy) return;
    if (vpDirtyAny()) { vpToast('Сначала сохраните правку в GVox', 4500); return; }
    vp.busy = 'aud'; vpStop();
    vpToast('Забираю из Audacity…', 60000);
    let r = await pywebview.api.vphr_from_audacity();
    vp.busy = '';
    if (!r || r.error) { vpToast(''); showBeautifulAlert('⚠️ ' + escapeHtml((r && r.error) || 'Audacity не ответил.')); return; }
    VP = r.state; vp.waves = {};
    vpRender();
    vpToast(r.changed.length ? `Обновлено файлов: ${r.changed.length}` : 'Изменений нет', 5000);
    if (r.skipped.length) showBeautifulAlert('<b>Не забрано</b><br><br>' + r.skipped.map(escapeHtml).join('<br>'));
}
function vphrEvent(p) { if (p.stage === 'aud' && vp.busy === 'aud') vpToast(`Audacity: ${p.i} / ${p.n}`, 60000); }

// ----- клавиши -----
function vpKey(e) {
    if (e.target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
    if (!VP || !VP.table || !VP.folder || vp.busy) return;
    let list = vpShown(), at = list.findIndex(p => p.id === vp.k), p = vpCur();
    let go = { Space: () => { if (!e.repeat) vpPlay(); }, Numpad0: () => { if (!e.repeat) vpPlay(); }, Enter: () => { if (!e.repeat) vpSave(); }, NumpadEnter: () => { if (!e.repeat) vpSave(); }, KeyA: vpAuto, KeyV: () => { let i = p.clips.findIndex(c => c.kind === 'var' && ((VP.vars[c.name].values || {})[p.lang] || []).length > 1); if (i >= 0) vpValStep(i, 1); },
        ArrowDown: () => { if (list[at + 1]) vpGo(list[at + 1].id); }, ArrowUp: () => { if (list[at - 1]) vpGo(list[at - 1].id); },
        ArrowRight: () => vpClipStep(p, 1), ArrowLeft: () => vpClipStep(p, -1) }[e.code];
    if (!go) return;
    e.preventDefault();
    if (document.activeElement && document.activeElement.tagName === 'BUTTON') document.activeElement.blur();
    go();
}
function vpClipStep(p, d) {
    let ix = p.clips.map((c, i) => c.path ? i : -1).filter(i => i >= 0), n = ix.indexOf(vp.clip) + d;
    if (ix[n] !== undefined) vpGo(vp.k, ix[n]);
}
