// ===== Главное меню: боковая панель, приветствие, карточка последнего проекта. =====
// Действия — прежние: пункты берутся из homeItems() и запускаются radialRun() (script.js).
// Анимации появления играют один раз при входе в меню (homeEnter), а не при каждой перерисовке.
const HOME_NAV = [
    { cat: 'new', title: 'Записи', icon: 'mic' },
    { cat: 'vars', title: 'Переменные', icon: 'tenge', order: ['Разбор записи переменных', 'Прослушка', 'Фразы с переменными', 'Пакетная сборка', 'Готовая папка', 'Конструктор'] },
    { cat: 'tools', title: 'Утилиты', icon: 'zap' },
];
const HOME_SHORT = { 'Разбор записи переменных': 'Разбор записи' };
const HOME_MAX_CELLS = 200;
let homeSt = { name: '', nameP: null, proj: null, projKey: '', others: {}, open: false, entered: false, token: 0,
    group: (() => { try { return localStorage.getItem('gvox_home_group') ?? 'new'; } catch (e) { return 'new'; } })() };   // раскрытый раздел панели

const homeEl = id => document.getElementById(id);
function homePlural(n, one, few, many) {
    let a = n % 10, b = n % 100;
    return a === 1 && b !== 11 ? one : a >= 2 && a <= 4 && (b < 12 || b > 14) ? few : many;
}
function homeHello(d = new Date()) {
    let h = d.getHours();
    if (h >= 5 && h < 17 && d.getDate() % 2 === 0) return 'Продуктивного дня';
    return h >= 5 && h < 12 ? 'Доброе утро' : h >= 12 && h < 18 ? 'Добрый день' : h >= 18 && h < 23 ? 'Добрый вечер' : 'Доброй ночи';
}
function homeSubText() {
    let p = homeSt.proj;
    if (!p || !p.total) return 'Начнём срезку?';
    let left = p.total - p.saved;
    if (!left) return 'Все фразы сохранены. Осталось проверить в аудите.';
    return `${homePlural(left, 'Осталась', 'Осталось', 'Осталось')} ${left} ${homePlural(left, 'фраза', 'фразы', 'фраз')}. ${p.saved ? 'Продолжим?' : 'Начнём срезку?'}`;
}

function homeInit() {
    let root = radialEl('radial');
    root.classList.add('is-home');
    root.insertAdjacentHTML('afterbegin', `<div class="home" id="home">
        <aside class="hs"><div class="hs__top"><div class="hs__logo">G<b>Vox</b></div><button type="button" class="hs__fold" id="homeFold" onclick="homeSide(!homeSt.mini, true)">${iconHTML('sidebar')}</button></div><div class="hs__resume" id="homeResume"></div>
            <nav class="hs__nav" id="homeNav"></nav><div class="hs__bottom" id="homeBottom"></div></aside>
        <main class="hm">
            <h1 class="hm__hello" id="homeHello"></h1><p class="hm__sub" id="homeSub"></p>
            <button type="button" class="hj" id="homeJob" onclick="stJobShow()" style="display:none"></button>
            <section class="hc" id="homeCard" style="display:none"></section>
            <div class="ha" id="homeActs"></div>
            <section class="ho" id="homeOthers" style="display:none"></section>
            <div id="homeProgress"></div>
        </main></div>`);
    let cont = radialEl('radialContinue'), prog = radialEl('progressContainer'), acts = root.querySelector('.radial__actions');
    if (cont) cont.remove();                                 // «Продолжить» теперь — карточка
    if (prog) homeEl('homeProgress').appendChild(prog);
    let resume = radialEl('btnResume'), theme = radialEl('themeBtn'), help = document.querySelector('.radial__actions .btn-help');
    if (resume) homeEl('homeResume').appendChild(resume);
    if (help) { help.innerHTML = `${iconHTML('help')}<span>Обучение</span>`; homeEl('homeBottom').appendChild(help); }
    if (theme) homeEl('homeBottom').appendChild(theme);
    if (acts) acts.remove();
    themeBtnRender();
    homeSideAuto();
    HOME_NARROW.addEventListener('change', homeSideAuto);
    let nav = homeEl('homeNav');
    nav.addEventListener('click', e => {
        let gear = e.target.closest('.hs__gear');
        if (gear) { homeEl('homeVarOpts').classList.toggle('is-open'); gear.classList.toggle('is-on'); return; }
        let head = e.target.closest('.hs__head');
        if (head && homeSt.mini) { homeGroup(head.dataset.g); homeSide(false, true); return; }      // свёрнутая панель: значок раздела разворачивает её на нём
        if (head) { homeGroup(head.dataset.g === homeSt.group ? '' : head.dataset.g); return; }
        let row = e.target.closest('.hs__item[data-cat]');
        let it = row && (radial.homeItems[row.dataset.cat] || [])[+row.dataset.k];
        if (!it) return;
        radial.cat = row.dataset.cat; radial.open = true;
        radialRun(it);
    });
    // Подсветка скользит за курсором от пункта к пункту.
    nav.addEventListener('pointerover', e => {
        let row = e.target.closest('.hs__row, .hs__head'), pill = nav.querySelector('.hs__pill');
        if (!row || !pill) return;
        let first = !pill.classList.contains('is-on');
        if (first) pill.style.transition = 'none';
        pill.style.transform = `translateY(${row.offsetTop}px)`;
        pill.style.height = row.offsetHeight + 'px';
        if (first) { void pill.offsetWidth; pill.style.transition = ''; }
        pill.classList.add('is-on');
    });
    nav.addEventListener('pointerleave', () => { let p = nav.querySelector('.hs__pill'); if (p) p.classList.remove('is-on'); });
    homeEl('homeActs').addEventListener('click', e => {
        let b = e.target.closest('[data-act]');
        if (b) ({ rec: () => openTts(), cut: homeCut, names: () => listenStart() })[b.dataset.act]();
    });
    homeEl('homeCard').addEventListener('click', homeCardClick);
    homeStripBind(homeEl('homeCard'));
    if (window.pywebview && pywebview.api) homeLoadName(); else window.addEventListener('pywebviewready', homeLoadName);
    homeEnter();
}

// Боковая панель: развёрнута или узкая, со значками. Выбор запоминается; в узком окне сворачивается сама и раскрывается поверх.
const HOME_NARROW = matchMedia('(max-width: 1040px)');
function homeSide(mini, byUser) {
    homeSt.mini = mini;
    radialEl('radial').classList.toggle('is-mini', mini);
    homeEl('homeFold').title = mini ? 'Развернуть меню' : 'Свернуть меню';
    homeEl('homeFold').setAttribute('aria-expanded', !mini);
    homeSideTips();
    if (byUser && !HOME_NARROW.matches) { homeSt.miniSaved = mini; pywebview.api.home_mini(mini).catch(() => {}); }
}
function homeSideAuto() {
    homeSide(HOME_NARROW.matches || !!homeSt.miniSaved);
}
// У одних значков подписи нет — показываем её подсказкой.
function homeSideTips() {
    document.querySelectorAll('#home .hs__head, #homeBottom button, #home .is-one .hs__item').forEach(b => {
        let t = b.querySelector('span');
        if (t) b.title = homeSt.mini ? t.textContent : '';
    });
}

// Разделы панели раскрываются по одному: открыли другой — прежний сворачивается.
function homeGroup(g) {
    homeSt.group = g;
    try { localStorage.setItem('gvox_home_group', g); } catch (e) {}
    let pill = document.querySelector('.hs__pill');
    if (pill) pill.classList.remove('is-on');              // строки сейчас поедут — подсветка вернётся с движением мыши
    homeGroupApply();
}
function homeGroupApply() {
    document.querySelectorAll('#homeNav .hs__group').forEach(el => {
        let on = el.dataset.g === homeSt.group;
        el.classList.toggle('is-open', on);
        let h = el.querySelector('.hs__head');
        if (h) h.setAttribute('aria-expanded', on);
    });
}

// ---------- имя ----------
function homeLoadName() {
    if (homeSt.nameP) return homeSt.nameP;
    pywebview.api.home_mini().then(r => { if (r && r.mini && homeSt.miniSaved === undefined) { homeSt.miniSaved = true; homeSideAuto(); } }).catch(() => {});
    return homeSt.nameP = pywebview.api.home_name().then(r => {
        homeSt.name = r && r.name || '';
        homeHelloRender(homeSt.entered);
    }).catch(() => {});
}
function homeHelloRender(animate) {
    let h = homeEl('homeHello');
    if (!h || h.querySelector('input')) return;
    let words = homeHello().split(' '), n = homeSt.name;
    let html = words.map((w, i) => `<span class="w" style="--i:${i}">${w}${n && i === words.length - 1 ? ',' : ''}</span>`).join(' ')
        + (n ? ` <button type="button" class="w hm__name" style="--i:${words.length}" onclick="homeNameEdit()" title="Изменить имя">${escapeHtml(n)}</button>`
             : homeSt.nameP ? `<button type="button" class="hm__ask" onclick="homeNameEdit()">Как к вам обращаться?</button>` : '');
    if (h.dataset.html === html) return;
    h.dataset.html = html; h.innerHTML = html;
    if (animate) homeReplay(h);
}
function homeNameEdit() {
    let h = homeEl('homeHello');
    h.dataset.html = '';
    h.innerHTML = `<span>${homeHello()},</span> <input type="text" class="hm__input" maxlength="40" value="${escapeHtml(homeSt.name).replace(/"/g, '&quot;')}" placeholder="ваше имя" aria-label="Ваше имя">`;
    let inp = h.querySelector('input'), done = false;
    let finish = async save => {
        if (done) return;
        done = true;
        if (save) {
            let r = await pywebview.api.home_name(inp.value);
            if (r && r.error) showToast(r.error); else homeSt.name = r && r.name || '';
        }
        h.innerHTML = '';
        homeHelloRender(true);
    };
    inp.addEventListener('keydown', e => {
        e.stopPropagation();
        if (e.key === 'Enter') { e.preventDefault(); finish(true); }
        else if (e.key === 'Escape') { e.preventDefault(); finish(false); }
    });
    inp.addEventListener('blur', () => finish(true));
    inp.focus(); inp.select();
}

// ---------- отрисовка ----------
function homeSet(el, html) {
    if (!el || el.dataset.html === html) return false;
    el.dataset.html = html; el.innerHTML = html;
    return true;
}
function homeRender() {
    if (!homeEl('home')) return;
    radial.homeItems = {};
    let k0 = 0;
    let html = HOME_NAV.map(g => {
        let list = homeItems(g.cat);
        if (g.order) list.sort((a, b) => g.order.indexOf(a.title) - g.order.indexOf(b.title));
        radial.homeItems[g.cat] = list;
        if (!list.length) return '';
        // В разделе один пункт (отдельные сборки) — раскрывать нечего, показываем его сразу.
        let one = list.length === 1;
        return `<div class="hs__group ${one ? 'is-one' : ''}" data-g="${g.cat}">${one ? '' : `<button type="button" class="hs__head" style="--i:${k0++}" data-g="${g.cat}" title="${g.title}">${iconHTML(g.icon)}<span>${g.title}</span>${iconHTML('chevron')}</button>`}<div class="hs__items"><div>${list.map((it, k) => {
            let opts = it.title === 'Пакетная сборка' && !document.documentElement.dataset.edition;
            return `<div class="hs__row" style="--i:${k0++}"><button type="button" class="hs__item" data-cat="${g.cat}" data-k="${k}" title="${escapeHtml(radialDesc(it))}">${iconHTML(it.icon)}<span>${escapeHtml(HOME_SHORT[it.title] || it.title)}</span></button>${
                opts ? `<button type="button" class="hs__gear" title="Настройки пакетной сборки">${iconHTML('sliders')}</button>` : ''}</div>${
                opts ? '<div class="hs__opts" id="homeVarOpts"><div></div></div>' : ''}`;
        }).join('')}</div></div></div>`;
    }).join('');
    let nav = homeEl('homeNav');
    if (nav.dataset.html !== html) {
        let keep = document.querySelector('#homeVarOpts .menu-row__opts');      // флажки живут в одном экземпляре — не потерять
        if (keep) document.querySelector('.menu-grid .menu-row--var').appendChild(keep);
        homeSet(nav, '<span class="hs__pill"></span>' + html);
        nav.dataset.html = html;
        homeGroupApply();
        homeSideTips();
    }
    radialExtraRender();
    homeSet(homeEl('homeActs'), [
        LISTEN_ONLY ? '' : ['rec', 'mic', 'Записать по таблице', 'Суфлёр ведёт по фразам'],
        LISTEN_ONLY || STUDIO_ONLY ? '' : ['cut', 'scissors', 'Нарезать запись', 'Таблица и готовый аудиофайл'],
        STUDIO_ONLY ? '' : ['names', 'headphones', 'Прослушать фамилии', 'По одной, в составе фразы'],
    ].filter(Boolean).map(([a, ic, t, d], i) => `<button type="button" class="ha__b ha__b--${a}" data-act="${a}" style="--i:${i}" title="${d}">${iconHTML(ic)}<b>${t}</b></button>`).join(''));
    homeHelloRender(false);
    homeJobRender();
    homeCardRender();
    homeOthersRender();
}
// Флажки «Пакетной сборки» — под её строкой, раскрываются настройкой справа (вызывает radialExtraRender).
function homeExtraRender(opts, cut, col) {
    let slot = document.querySelector('#homeVarOpts > div');
    if (opts && slot && opts.parentNode !== slot) slot.appendChild(opts);
    if (cut && col && cut.parentNode !== col) col.insertBefore(cut, radialEl('btnLoadFolder'));
}

// ---------- распознавание в фоне ----------
// Мини-карточка: сколько сделано и сколько осталось; клик — в Студию (ход и «Остановить» — там).
function homeJobRender() {
    let el = homeEl('homeJob');
    if (!el) return;
    let j = stJob, was = el.style.display !== 'none';
    el.style.display = j ? '' : 'none';
    if (!j) { el.innerHTML = ''; return; }
    if (!el.firstElementChild) el.innerHTML = `<span class="hj__ring"><svg viewBox="0 0 44 44"><circle cx="22" cy="22" r="19"/><circle class="hj__arc" cx="22" cy="22" r="19" pathLength="100"/></svg><b></b></span>
        <span class="hj__t"><b></b><small></small></span><span class="hj__left"></span>${iconHTML('next')}`;
    el.classList.toggle('is-wait', !j.done && !j.pct);
    el.classList.toggle('is-done', !!j.done);
    el.querySelector('.hj__arc').style.strokeDashoffset = 100 - (j.pct || 22);
    homeSet(el.querySelector('.hj__ring b'), j.done ? iconHTML('check') : j.pct ? `${j.pct}%` : '');
    el.querySelector('.hj__t b').textContent = `${j.done ? 'Распознано' : 'Распознаётся'}${j.name ? ` «${j.name}»` : ''}`;
    el.querySelector('.hj__t small').textContent = j.text || '';
    el.querySelector('.hj__left').textContent = j.done ? 'Открыть' : j.left || '';
    el.title = j.done ? 'Открыть Студию' : 'Показать в Студии';
    if (!was && motionOK()) el.animate([{ opacity: 0, transform: 'translateY(10px)' }, { opacity: 1, transform: 'none' }], { duration: 300, easing: 'cubic-bezier(.2,.8,.25,1)' });
}

// ---------- карточка последнего проекта ----------
// Полоска: одна черта — одна фраза таблицы. Фраз больше, чем помещается, — черта на несколько (цвет — чего в них больше).
function homeCells(p) {
    let n = p.cells.length, step = Math.max(1, Math.ceil(n / HOME_MAX_CELLS)), out = [];
    for (let i = 0; i < n; i += step) {
        let part = p.cells.slice(i, i + step), best = 's';
        for (let c of ['f', 'm']) if (part.split(c).length > part.split(best).length) best = c;
        out.push({ c: best, i, n: part.length });
    }
    return out;
}
function homeCardRender() {
    let box = homeEl('homeCard'), last = LISTEN_ONLY ? null : (recentProjectsCache || [])[0];
    if (!last) {
        box.style.display = 'none';
        homeSt.proj = null; homeSt.projKey = '';
        homeSet(homeEl('homeSub'), escapeHtml(homeSubText()));
        return;
    }
    let p = homeSt.proj && homeSt.proj.path === last.path ? homeSt.proj : null;
    if (homeSt.projKey !== last.path + '|' + last.updated_at) homeLoadProject(last);
    let cells = p && p.total ? homeCells(p) : [];
    let html = `<div class="hc__top"><div class="hc__name"><small>Продолжить</small><h2 title="${escapeHtml(last.path || '')}">${escapeHtml(last.name)}</h2></div>
        ${p && p.total ? `<div class="hc__nums"><span><b data-n="${p.saved}">${p.saved}</b> из ${p.total} сохранено</span>${p.missing ? `<span class="is-miss"><b data-n="${p.missing}">${p.missing}</b> нет записи</span>` : ''}</div>` : ''}</div>
        ${cells.length ? `<div class="hc__strip" style="--n:${cells.length}">${cells.map((c, k) => `<i class="${c.c}" style="--i:${k}"></i>`).join('')}</div>` : ''}
        <div class="hc__foot"><button type="button" class="hc__go" data-go="open">${cells.length && p.saved === p.total ? 'Открыть' : 'Продолжить'} <kbd>Enter</kbd></button>
        <button type="button" class="hc__dir" data-go="dir">Открыть папку</button><span>${escapeHtml(formatRecentTime(last.updated_at))}</span></div>`;
    box.style.display = '';
    if (homeSet(box, html) && p) homeCardPlay(box);
    if (p || homeSt.projKey === '') homeSet(homeEl('homeSub'), escapeHtml(homeSubText()));
}
async function homeLoadProject(last) {
    homeSt.projKey = last.path + '|' + last.updated_at;
    if (!window.pywebview || !pywebview.api) { homeSt.projKey = ''; return; }
    let key = homeSt.projKey, r = null;
    try { r = await pywebview.api.home_project(last.path); } catch (e) {}
    if (homeSt.projKey !== key) return;                      // пока читали — проект сменился
    homeSt.proj = r && !r.error ? r : { path: last.path, total: 0, saved: 0, missing: 0, cells: '' };
    homeCardRender();
}
function homeCardClick(e) {
    let go = e.target.closest('[data-go]'), last = (recentProjectsCache || [])[0];
    if (!go || !last) return;
    if (go.dataset.go === 'dir') pywebview.api.audit_open_folder(last.path);
    else openRecentProject(0);
}
// Черта под курсором приподнимается вместе с соседями, над ней — какая это фраза; клик открывает проект на ней.
function homeStripBind(box) {
    let tip = document.createElement('div');
    tip.className = 'hc__tip';
    document.body.appendChild(tip);
    let hot = [];
    const clear = () => { hot.forEach(c => { c.style.transform = ''; }); hot = []; tip.classList.remove('is-on'); };
    const at = e => {
        let s = e.target.closest && e.target.closest('.hc__strip');
        if (!s || !homeSt.proj) return null;
        let r = s.getBoundingClientRect(), n = s.children.length;
        let k = Math.max(0, Math.min(n - 1, Math.floor((e.clientX - r.left) / r.width * n)));
        return { s, k, cell: homeCells(homeSt.proj)[k] };
    };
    box.addEventListener('pointermove', e => {
        let q = at(e);
        if (!q || !q.cell) { clear(); return; }
        let next = [];
        for (let d = -3; d <= 3; d++) {
            let c = q.s.children[q.k + d];
            if (c) { c.style.transform = `scaleY(${1 + .34 * Math.exp(-d * d / 2.6)})`; next.push(c); }
        }
        hot.forEach(c => { if (!next.includes(c)) c.style.transform = ''; });
        hot = next;
        let p = homeSt.proj, i = q.cell.i, one = q.cell.n === 1;
        tip.innerHTML = `<b>${escapeHtml(one ? p.names[i] : `фразы ${i + 1}–${i + q.cell.n}`)}</b><small>${{ s: 'сохранена', f: 'найдена, не сохранена', m: 'нет записи' }[q.cell.c]}</small>`;
        let r = q.s.children[q.k].getBoundingClientRect(), w = tip.offsetWidth;
        tip.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.left + r.width / 2 - w / 2)) + 'px';
        tip.style.top = (q.s.getBoundingClientRect().top - tip.offsetHeight - 14) + 'px';
        tip.classList.add('is-on');
    });
    box.addEventListener('pointerleave', clear);
    box.addEventListener('click', async e => {
        let q = at(e);
        if (!q || !q.cell) return;
        clear();
        await homeOpenUnit(homeSt.proj.ids[q.cell.i], homeSt.proj.names[q.cell.i]);
    });
}
async function homeOpenUnit(id, name) {
    await openRecentProject(0);
    if (!isShown('stage4-tts') || !tts || !tts.units[id] || tts.units[id].name !== name) return;
    ttsRailFilter('found');
    let t = tts.takes.find(x => x.unit === id && !x.rejected);
    if (t) await ttsRailClick(t.i);
    else if (!tts.units[id].saved) await ttsMissOpen(id);
}

// «Нарезать запись»: новый проект (текущий сохранён на диске) → таблица → файл записи.
async function homeCut() {
    if (stJobOn()) { stJobAsk(); return; }
    let st = await pywebview.api.tts_state();
    if (st && st.loaded) {
        let r = await pywebview.api.tts_reset();
        if (r && r.error) { showToast(r.error); return; }
        tts = r;
    }
    st = await ttsPickExcelFlow();
    if (!st) { loadMenuRecent(); return; }
    openTtsScreen(st);
    if (!(st.vars_only || (st.analysis && st.analysis.vars_only))) ttsLoadRecording();
}

// ---------- другие проекты ----------
function homeOthersRender() {
    let box = homeEl('homeOthers'), list = LISTEN_ONLY ? [] : (recentProjectsCache || []).slice(1);
    box.style.display = list.length ? '' : 'none';
    if (!list.length) return;
    let html = `<button type="button" class="ho__t" onclick="homeOthersToggle()">Другие проекты <b>${list.length}</b>${iconHTML('chevron')}</button>
        <div class="ho__wrap"><div class="ho__in">${list.map((it, k) => {
            let p = homeSt.others[it.path], pct = p && p.total ? Math.round(p.saved * 100 / p.total) : 0;
            return `<button type="button" class="ho__row" style="--i:${k}" onclick="openRecentProject(${k + 1})" title="${escapeHtml(it.path || '')}">
                <b>${escapeHtml(it.name)}</b><span>${escapeHtml(formatRecentTime(it.updated_at))}</span>
                <span class="ho__bar">${p && p.total ? `<i style="--p:${pct / 100}"></i>` : ''}</span><span>${p && p.total ? `${p.saved} / ${p.total}` : ''}</span></button>`;
        }).join('')}<button type="button" class="ho__clear" id="radialRecentClear" onclick="radialRecentClear()" title="Убрать все проекты из списка. Сами папки и файлы не удаляются">Очистить список</button></div></div>`;
    homeSet(box, html);
    box.classList.toggle('is-open', homeSt.open);
}
async function homeOthersToggle() {
    homeSt.open = !homeSt.open;
    homeEl('homeOthers').classList.toggle('is-open', homeSt.open);
    if (!homeSt.open) return;
    let list = (recentProjectsCache || []).slice(1);
    await Promise.all(list.map(async it => {
        try { homeSt.others[it.path] = await pywebview.api.home_project(it.path); } catch (e) {}
    }));
    homeOthersRender();
}

// ---------- анимации ----------
function homeReplay(el) {
    if (!el || !motionOK()) return;
    el.classList.remove('is-in'); void el.offsetWidth; el.classList.add('is-in');
}
// Вход в меню: появление всего экрана по очереди; данные проекта перечитываются — за это время могли сохранить фразы.
function homeEnter() {
    let root = homeEl('home');
    if (!root) return;
    homeSt.entered = true;
    homeSt.projKey = '';
    if (homeSt.open) { homeSt.open = false; homeSt.others = {}; }
    homeRender();
    if (!motionOK()) return;
    root.classList.remove('is-enter'); void root.offsetWidth; root.classList.add('is-enter');
    homeReplay(homeEl('homeHello'));
    let card = homeEl('homeCard');
    if (homeSt.proj && card.style.display !== 'none') homeCardPlay(card);
    let my = ++homeSt.token;
    setTimeout(() => { if (homeSt.token === my) root.classList.remove('is-enter'); }, 1600);
}
// Полоска вырастает волной слева направо, числа досчитывают вместе с ней.
function homeCardPlay(box) {
    if (!motionOK()) return;
    let strip = box.querySelector('.hc__strip');
    homeReplay(strip);
    box.querySelectorAll('[data-n]').forEach(b => {
        let to = +b.dataset.n, t0 = performance.now();
        let tick = now => {
            let x = Math.min(1, (now - t0) / 900), v = Math.round(to * (1 - (1 - x) ** 3));
            b.textContent = v;
            if (x < 1 && b.isConnected) requestAnimationFrame(tick);
        };
        b.textContent = 0;
        requestAnimationFrame(tick);
    });
}
