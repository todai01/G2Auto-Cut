/* ===== Студия: экран «Срезка | Запись | Суммы» (вид — studio.css) =====
   Состояние, запись, клипы, Audacity — в script.js; здесь только то, что видно: список фраз, полоска таблицы, сцена дубля с волной,
   плеер, голосовая волна записи. «Срезка» = класс show-assembly (ttsShowAssembly(true)), «Запись» = суфлёр. */

const stEl = id => document.getElementById(id);
const stStage = () => stEl('stage4-tts');
const stIsCut = () => stStage().classList.contains('show-assembly');

// Кусок разметки меняется, только если он правда другой: иначе мигают картинки и сбивается прокрутка.
function stSet(el, html) { if (el && el._st !== html) { el._st = html; el.innerHTML = html; } }

// ---------- режим ----------
function stModeRender() {
    let cut = stIsCut();
    document.querySelectorAll('#stSeg [data-m]').forEach(b => b.classList.toggle('is-on', b.dataset.m === (stSumsOn() ? 'sums' : cut ? 'cut' : 'rec')));
    if (tts) { ttsRenderRail(); }
    if (!cut) requestAnimationFrame(ttsFitPrompt);
    stLevelRun();
}
async function stMode(m) {
    if (m === 'sums') { if (!stSumsOn()) stSums(true); return; }
    if (stSumsOn()) { if (!(await sumSynLeave())) return; stSums(false); }
    if ((m === 'cut') === stIsCut()) return;
    ttsShowAssembly(m === 'cut');
}
// Раздел «Суммы»: разбор записи сумм и дат на ярусы, сборка, аудит (rsum* в script.js). Под ним остаётся «Срезка» — микрофон выключен.
const stSumsOn = () => stStage().classList.contains('is-sums');
async function stSums(on, kind) {
    stTierClose();
    if (on) {
        if (!(await sumSynLeave())) return;
        sumSynUnmount();
        if (!stIsCut()) ttsShowAssembly(true);
        if (ttsPlayingIdx >= 0) ttsStopPlay();
        stStage().classList.add('is-sums');
        stModeRender();
        await rsumOpenKind(kind);
        return;
    }
    stStage().classList.remove('is-sums');
    closeRsum();
    stVarsFor = null;                                                  // куски сумм могли поменяться — в фразах прозвучат новые
    stModeRender();
    ttsRenderAssembly();
    setTimeout(stVarsLoad, 0);
}
// Вход в Студию: есть нарезанное — сразу срезка, нет — суфлёр.
function stOpen() {
    stSeen = null; stWas = null; stFind = ''; stEl('stFind').value = '';
    if (stSumsOn()) stSums(false);
    stJobRender();
    if (!ttsRec.on) ttsShowAssembly(!!tts.takes.length || !tts.loaded);
    else stModeRender();
}

// ---------- чтение таблицы ----------
// Окно поверх любого экрана (таблицу открывают и из меню): файл, что делается сейчас, полоса. Мелькнуть не успевает — минимум 0,4 с.
let stXl = { on: false, t0: 0, hide: 0 };
function stExcelStep(p) {
    let el = stEl('stExcel');
    if (p.end) {
        clearTimeout(stXl.hide);
        stXl.hide = setTimeout(() => { stXl.on = false; el.classList.remove('is-on'); }, Math.max(0, 400 - (performance.now() - stXl.t0)));
        return;
    }
    clearTimeout(stXl.hide);
    if (!stXl.on) { stXl.on = true; stXl.t0 = performance.now(); el.classList.add('is-on'); }
    let k = p.total ? p.done / p.total : 0;
    el.classList.toggle('is-wait', !k);
    el.querySelector('b').textContent = p.file || '';
    el.querySelector('span').textContent = p.text + (k ? ` — ${p.done} из ${p.total}` : '…');
    el.querySelector('i').style.transform = `scaleX(${k})`;
}
// Пока таблица читается, клавиши не должны ничего нажимать под окном.
window.addEventListener('keydown', e => { if (stXl.on) { e.preventDefault(); e.stopImmediatePropagation(); } }, true);

// ---------- ход нарезки и распознавания ----------
// Идёт в фоне и не зависит от экрана: в Студии — на всю сцену, в главном меню — карточкой (home.js). Клик по карточке — в Студию.
let stJob = null;                              // {name, path, text, pct, left, done, …}; done — закончилось, карточка ждёт клика
const stJobOn = () => !!(stJob && !stJob.done);
function stJobStep(p) {
    if (!stJobOn()) stJob = {};
    if (p.job) Object.assign(stJob, p.job);
    let pass = p.stage + (p.pass || ''), now = performance.now(), n = p.total ? `${p.done} из ${p.total}` : '';
    if (stJob.pass !== pass) Object.assign(stJob, { pass, t0: now, d0: p.done || 0, left: '' });
    // сколько осталось — по скорости этого же прохода; первые секунды она ещё ни о чём не говорит
    let got = (p.done || 0) - stJob.d0, sec = (now - stJob.t0) / 1000;
    if (p.stage === 'asr') stJob.left = p.done < p.total && got > 0 && sec > 8 ? stLeft(sec / got * (p.total - p.done)) : '';
    stJob.pct = p.total ? Math.round(p.done / p.total * 100) : 0;
    stJob.text = p.stage === 'cut' ? (n ? `Режу запись: ${n}` : 'Режу запись на дубли…')
        : p.stage === 'model' ? `Загружаю модель распознавания${p.pass ? ' ' + p.pass : ''}…`
        : p.stage === 'match' ? 'Сверяю с таблицей…'
        : p.stage === 'save' ? `Раскладываю фразы: ${n}`
        : `Слушаю дубли${p.pass ? ` (${p.pass}${p.pass === 'RU' ? ', потом KZ' : ''})` : ''}: ${n}`;
    stJobRender();
}
function stLeft(sec) {
    let m = Math.round(sec / 60);
    return m < 1 ? 'осталось меньше минуты' : m < 60 ? `осталось ≈ ${m} мин` : `осталось ≈ ${Math.floor(m / 60)} ч ${m % 60} мин`;
}
function stFoundText(st) {                       // считаем по языкам, запись которых нарезана
    let us = st.units.filter(ttsIsTableUnit), has = u => (u.takes || []).length || u.saved, lg = new Set(us.filter(u => (u.takes || []).length).map(u => u.lg));
    us = us.filter(u => lg.has(u.lg));
    return `Найдено фраз: ${us.filter(has).length} из ${us.length}`;
}
// Закончилось: из меню это видно по карточке «Готово», в Студии — сразу дубли.
function stJobEnd(st) {
    stJob = st && stJob && !isShown('stage4-tts') ? { ...stJob, done: true, pct: 100, left: '', text: stFoundText(st) } : null;
    stJobRender();
    if (isShown('stage1-loading')) { homeSt.projKey = ''; loadMenuRecent(); }          // карточка проекта — с новыми дублями
}
function stJobRender() {
    let el = stEl('stBusy'), on = stJobOn();
    el.classList.toggle('is-on', on);
    if (stJob && stJob.done && isShown('stage4-tts')) stJob = null;            // пришли смотреть — карточка больше не нужна
    if (typeof homeJobRender === 'function') homeJobRender();
    if (!on) return;
    if (!el.firstElementChild) el.innerHTML = `<div class="st-busy__box"><b class="st-busy__pct"></b><div class="st-busy__track"><i></i></div>
        <span class="st-busy__text"></span><span class="st-busy__left"></span><button type="button" class="st-b" onclick="pywebview.api.tts_stop()">Остановить</button></div>`;
    el.classList.toggle('is-wait', !stJob.pct);
    el.querySelector('.st-busy__pct').textContent = stJob.pct ? stJob.pct + '%' : '';
    el.querySelector('.st-busy__track i').style.transform = `scaleX(${stJob.pct / 100})`;
    el.querySelector('.st-busy__text').textContent = stJob.text || '';
    el.querySelector('.st-busy__left').textContent = stJob.left || '';
}
async function stJobShow() {
    let st = await pywebview.api.tts_state();
    if (st) openTtsScreen(st);
}
// Дубли лягут в распознаваемый проект — до конца разбора его нельзя сменить и править.
function stJobBusy() {
    if (stJobOn()) showToast('Идёт распознавание — дождитесь конца или остановите');
    return stJobOn();
}
async function stJobAsk() {
    if (await showBeautifulConfirm(`Сейчас распознаётся <b>${escapeHtml(stJob.name || '')}</b>.<br><br>Другой проект откроется, когда распознавание закончится.`, 'Показать ход', 'Понятно')) stJobShow();
}

// ---------- список фраз ----------
// Состояние фразы таблицы: s — сохранена, m — нет записи, d — проверить (распознано неуверенно), f — найдена, e — ещё ничего не нарезано.
function stGroupState(g) {
    let u = ttsUnit(g.unit) || {};
    if (u.saved || g.takes.some(t => t.unit_saved)) return 's';
    if (!g.takes.length) return stHeardLang(u.lg) ? 'm' : 'e';           // язык ещё не записывали — не «нет записи», а просто впереди
    return ttsGroupRep(g.takes).status === 'doubt' ? 'd' : 'f';
}
// Языки, запись которых уже нарезана.
let stLgFor = null, stLgSet = new Set();
function stHeardLang(lg) {
    if (stLgFor !== tts.takes) {
        stLgFor = tts.takes;
        stLgSet = new Set(tts.takes.map(t => t.unit !== null && ttsUnit(t.unit) ? ttsUnit(t.unit).lg : t.lg || '*'));
    }
    return stLgSet.has(lg) || stLgSet.has('*') || (stLgSet.size > 0 && !ttsTwoLangs());
}
const stRow = u => typeof u.row === 'number' ? u.row : u.id + 1;
const ST_LABEL = { m: 'нет записи', d: 'проверить', s: '', f: '', e: '' };
const ST_FILTERS = { miss: 'm', doubt: 'd' };
let stFind = '', stWas = null;                 // stWas — прежние состояния: что стало «сохранено», то вспыхивает
const stJust = new Map();
// Вспышка только что сохранённой: перерисовка списка её не обрывает — продолжается с того же места.
function stFlash() {
    if (!motionOK()) { stJust.clear(); return; }
    let now = performance.now();
    stJust.forEach((t0, u) => {
        if (now - t0 > 1000) { stJust.delete(u); return; }
        let play = (el, frames) => { if (!el || el._fl === t0) return; el._fl = t0; el.animate(frames, { duration: 1000, easing: 'cubic-bezier(.2,.8,.25,1)' }).currentTime = now - t0; };
        play(document.querySelector(`#ttsRail [data-u="${u}"]`), [{ background: 'rgba(52, 211, 153, .45)' }, { background: 'rgba(52, 211, 153, 0)' }]);
        play(document.querySelector(`#stStrip [data-u="${u}"]`), [{ transform: 'scaleY(1)' }, { transform: 'scaleY(1.7)', offset: .3 }, { transform: 'scaleY(1)' }]);
    });
}

function stFindInput() { stFind = stEl('stFind').value.trim().toLowerCase(); ttsRenderRail(); }
function stFindKey(e) {
    e.stopPropagation();
    if (e.key === 'Escape') { e.target.value = ''; stFindInput(); e.target.blur(); }
    else if (e.key === 'Enter') { let r = document.querySelector('#ttsRail button'); if (r) { e.target.blur(); r.click(); } }
}
const stHit = (...x) => !stFind || x.some(v => String(v || '').toLowerCase().includes(stFind));

// Фраза, которая сейчас на суфлёре, — она и подсвечена в списке в режиме «Запись».
let stPromptId = null;
function stPromptRow() {
    let id = ttsPromptNow && ttsPromptNow.current && ttsPromptNow.current[0] ? ttsPromptNow.current[0].id : null;
    if (id === stPromptId) return;
    stPromptId = id;
    if (tts && !stIsCut()) ttsRenderRail();
}
function stCurUnit() {
    if (!stIsCut()) return stPromptId;
    let m = ttsMissUnit(), t = m ? null : ttsCurTake();
    return m ? m.id : t && !ttsTakeLoose(t) ? t.unit : null;
}

function stRowHTML(o) {
    return `<button type="button" class="st-row ${o.cls}" ${o.take !== undefined ? `data-i="${o.take}" draggable="true" ondragstart="ttsTakeDragStart(event, ${o.take})" ondragend="ttsTakeDragEnd()"` : ''}
        ${o.unit !== undefined ? `data-u="${o.unit}"` : ''} onclick="${o.click}" data-tip="${escapeHtml(o.text)}" data-tip2="${escapeHtml(o.tip || '')}">
        <span class="st-row__n">${o.num}</span><span class="st-row__t"><b class="${o.heard ? 'is-heard' : ''}">${o.html || escapeHtml(o.text || '—')}</b><small>${escapeHtml(o.name || '—')}</small></span>
        ${o.label ? `<em>${escapeHtml(o.label)}</em>` : ''}</button>`;
}

function ttsRenderRail() {
    if (!tts) return;
    let rail = stEl('ttsRail'), groups = tts.loaded ? ttsTableGroups() : [];
    let st = new Map(groups.map(g => [g.unit, stGroupState(g)]));
    let cur = stCurUnit();
    if (stWas) st.forEach((v, u) => { if (v === 's' && stWas.has(u) && stWas.get(u) !== 's') stJust.set(u, performance.now()); });
    stWas = st;
    stFiltersRender(st);
    stStripRender(groups, st, cur);

    let html;
    if (['found', 'miss', 'doubt'].includes(ttsRailF)) {
        let only = ST_FILTERS[ttsRailF], chain = null;
        html = groups.filter(g => {
            let u = ttsUnit(g.unit) || {};
            return (!only || st.get(g.unit) === only || g.unit === cur) && stHit(u.text, u.name, stRow(u));
        }).map(g => {
            let u = ttsUnit(g.unit) || {}, k = st.get(g.unit), n = g.takes.length, rep = n ? ttsGroupRep(g.takes) : null;
            let auto = g.takes.some(ttsIsAuto), piece = u.kind === 'piece', first = piece && u.chain !== chain;
            chain = piece ? u.chain : null;
            return stRowHTML({
                cls: `is-${k} ${g.unit === cur ? 'is-current' : ''} ${piece ? 'is-piece' : ''} ${first ? 'is-first' : ''}`, unit: g.unit, html: piece ? stPieceText(u) : '', take: rep ? rep.i : undefined,
                num: k === 's' ? iconHTML('check') : stRow(u), text: u.text || u.name, name: u.name,
                label: auto ? 'авто' : ST_LABEL[k] || (n > 1 && k !== 's' ? `${n} ${n < 5 ? 'повтора' : 'повторов'}` : ''),
                tip: `№ ${stRow(u)}${n > 1 ? ` · повторов: ${n}` : rep && k !== 's' ? ` · совпало ${Math.round((rep.score || 0) * 100)}%` : ''}`,
                click: rep ? `ttsRailClick(${rep.i})` : k === 's' ? `ttsPlayUnit(${g.unit})` : `stOpenEmpty(${g.unit})`
            });
        }).join('');
        let t = ttsCurTake();
        let spare = ttsRailF === 'miss' && !stFind && !ttsRec.on && groups.some(g => st.get(g.unit) === 'm') ? tts.takes.filter(x => x.unit === null && !x.rejected && x.heard).length : 0;
        if (spare) html = `<button type="button" class="st-row is-add" onclick="stRematch()" title="Сверить с таблицей речь, которая осталась без фразы. Распознавать заново не нужно; подобранное станет жёлтым"><span class="st-row__n">${iconHTML('search')}</span><span class="st-row__t"><b>Подобрать недостающие</b><small>из речи без фразы: ${spare}</small></span></button>` + html;
        if (stIsCut() && t && ttsTakeLoose(t)) html += stTakeRow(t);           // открыт дубль без фразы — тоже виден
    } else {
        let list = ttsRailF === 'auto' ? ttsAutoTakes()
            : tts.takes.filter(t => (ttsRailF === 'all' || ttsTakeLoose(t)) && ttsLgOk(t.unit));
        html = list.filter(t => stHit(ttsTakeText(t), t.name, t.chunk)).map(stTakeRow).join('');
        let off = ttsRailF === 'all' && !ttsRec.on ? tts.units.filter(u => u.kind === 'piece' && u.saved && !(u.takes || []).length).length : 0;
        if (off) html += `<button type="button" class="st-row is-add" onclick="ttsReadyToRail()"><span class="st-row__n">+${off}</span><span class="st-row__t"><b>Готовые фразы с переменными</b><small>вывести в список для правки</small></span></button>`;
    }
    let top = rail.scrollTop;
    stSet(rail, html || `<div class="st-none">${!tts.loaded ? '' : stFind ? 'Ничего не нашлось' : ttsRailF === 'miss' ? 'Все фразы есть в записи' : ttsRailF === 'doubt' ? 'Проверять нечего'
        : ttsRailF === 'auto' ? 'Все «авто» проверены' : 'Пусто'}</div>`);
    rail.scrollTop = top;
    rail.classList.toggle('is-playing', ttsPlayingIdx === tts.index);
    let c = rail.querySelector('.is-current'), key = `${ttsRailF}|${cur}|${tts.index}|${stIsCut()}`;
    if (c && key !== ttsRenderRail.key) c.scrollIntoView({ block: 'nearest', behavior: motionOK() && ttsRenderRail.key ? 'smooth' : 'auto' });
    ttsRenderRail.key = key;
    stFlash();
}
// «Нет записи» → подобрать среди дублей без фразы: мягкая сверка, найденное — «Проверить».
async function stRematch() {
    if (stJobBusy()) return;
    showToast('Сверяю с таблицей…', 20000);
    let r;
    try { r = await pywebview.api.tts_rematch(); } catch (e) { r = { error: String(e && e.message || e) }; }
    if (!r || r.error) { showToast(r && r.error || 'Не получилось'); return; }
    tts = r;
    if (r.matched) ttsRailF = 'doubt';
    ttsRender();
    showToast(r.matched ? `Подобрано: ${r.matched} — проверьте на слух` : 'В речи без фразы ничего похожего нет', 4000);
}
// Строка-дубль: «Без фразы», «Все дубли», «Авто» — по порядку записи.
function stTakeRow(t) {
    let loose = ttsTakeLoose(t), num = String(t.chunk || t.i + 1);
    return stRowHTML({
        cls: `is-${t.unit_saved ? 's' : loose ? 'e' : t.status === 'doubt' ? 'd' : 'f'} ${stIsCut() && !ttsMissUnit() && t.i === tts.index ? 'is-current' : ''}`, take: t.i,
        num, text: ttsTakeText(t), heard: t.unit === null, name: t.name || `дубль ${num}`,
        label: ttsIsAuto(t) ? 'авто' : t.unit_saved ? 'сохранён' : t.ready ? 'готовый' : t.raw_var && !t.raw_var_rail ? 'в переменных' : loose ? '' : t.status === 'manual' ? 'вручную' : Math.round((t.score || 0) * 100) + '%',
        tip: `дубль ${num}${t.take_total > 1 ? ` · повтор ${t.take_no} из ${t.take_total}` : ''}${t.split ? ' · вырезан из другого дубля' : ''}`, click: `ttsRailClick(${t.i})`
    });
}
// Фраза без записи: в «Срезке» — пустая дорожка с поиском в исходнике, в «Записи» (или пока ничего не нарезано) — суфлёр на неё.
function stOpenEmpty(uid) {
    if (stIsCut() && tts.takes.length) ttsMissOpen(uid); else ttsGotoUnit(uid);
}

function stFiltersRender(st) {
    let n = { m: 0, d: 0 };
    st.forEach(v => { if (v in n) n[v]++; });
    let N = { all: 0, whole: 0, var: 0 };
    if (ttsTwoKinds()) tts.units.forEach(u => { if (ttsIsTableUnit(u) && (ttsRailLg === 'all' || u.lg === ttsRailLg || !ttsTwoLangs())) { N.all++; N[u.kind === 'piece' ? 'var' : 'whole']++; } });
    stSet(stEl('stKinds'), !N.all ? '' : [['all', 'Все', ''], ['whole', 'Цельные', 'Фразы без переменных'], ['var', 'Переменные', 'Кусочки фраз с переменной: начало, середина, конец']].map(([k, l, tip]) =>
        `<button type="button" class="${ttsRailKind === k ? 'is-on' : ''} is-${k}" onclick="ttsRailKindSet('${k}')" title="${tip}">${l} <b>${N[k]}</b></button>`).join(''));
    let auto = ttsAutoTakes().length, loose = tts.takes.filter(ttsTakeLoose).length;
    let b = (k, label, c, cls = '') => `<button type="button" class="${c ? cls : ''} ${ttsRailF === k ? 'is-on' : ''}" onclick="ttsRailFilter('${k}')">${label} <b>${c}</b></button>`;
    stSet(stEl('ttsRailBar'), !tts.loaded ? '' : ['none', 'all'].includes(ttsRailF)
        ? `<button type="button" class="is-on" onclick="ttsRailFilter('found')" title="Вернуться к таблице">${ttsRailF === 'none' ? 'Дубли без фразы' : 'Все дубли'} <b>${ttsRailF === 'none' ? loose : tts.takes.length}</b> <i>&times;</i></button>`
        : b('found', 'Все', st.size) + (n.m || ttsRailF === 'miss' ? b('miss', 'Нет записи', n.m, 'is-m') : '') + (n.d || ttsRailF === 'doubt' ? b('doubt', 'Проверить', n.d, 'is-d') : '') + (auto || ttsRailF === 'auto' ? b('auto', 'Авто', auto, 'is-a') : ''));
    let L = { all: 0, ru: 0, kz: 0 };
    if (ttsTwoLangs()) tts.units.forEach(u => { if (ttsIsTableUnit(u)) { L.all++; L[u.lg]++; } });
    stSet(stEl('stLangs'), L.all ? [['all', 'RU + KZ'], ['ru', 'RU'], ['kz', 'KZ']].map(([k, l]) =>
        `<button type="button" class="${ttsRailLg === k ? 'is-on' : ''}" onclick="ttsRailLang('${k}')">${l} <b>${L[k]}</b></button>`).join('') : '');
    stEl('stLooseN').textContent = loose || ''; stEl('stAllN').textContent = tts.takes.length || '';
    document.querySelectorAll('[data-railf]').forEach(x => x.classList.toggle('is-on', x.dataset.railf === ttsRailF));
    stEl('stAuto').style.display = tts.takes.length && stIsCut() ? '' : 'none';
}

// ---------- полоска таблицы: одна черта — одна фраза ----------
function stStripRender(groups, st, cur) {
    let el = stEl('stStrip'), n = groups.length;
    el.classList.toggle('is-tight', n > 260);
    stSet(el, groups.map(g => `<i class="is-${st.get(g.unit)} ${g.unit === cur ? 'is-current' : ''}" data-u="${g.unit}"></i>`).join(''));
}
document.addEventListener('click', e => {
    let c = e.target.closest && e.target.closest('#stStrip [data-u]');
    if (!c || !tts) return;
    let g = ttsTableGroups().find(x => x.unit === +c.dataset.u);
    if (!g) return;
    if (g.takes.length) ttsRailClick(ttsGroupRep(g.takes).i);
    else if (stGroupState(g) === 's') ttsPlayUnit(g.unit);
    else stOpenEmpty(g.unit);
});
document.addEventListener('mouseover', e => {
    let c = e.target.closest && e.target.closest('#stStrip [data-u]');
    if (!c || c.title || !tts) return;
    let u = ttsUnit(+c.dataset.u); if (u) c.title = `${stRow(u)} · ${u.name}`;
});

function ttsRenderStats() {
    if (!tts) return;
    let vp = tts.vars_progress, s = tts.stats;            // «только переменные»: считаем значения листа
    let done = vp ? vp.done : s.saved, total = vp ? vp.total : s.units, b = stEl('stSaved');
    if (b.textContent !== String(done)) {
        let up = b.dataset.on && done > +b.textContent;
        b.textContent = done; b.dataset.on = '1';
        if (up && motionOK()) b.animate([{ transform: 'translateY(35%)', opacity: 0 }, { transform: 'none', opacity: 1 }], { duration: 260, easing: 'cubic-bezier(.2,.8,.25,1)' });
    }
    stSet(stEl('stOf'), tts.loaded ? `из ${total}<br>${vp ? escapeHtml(vp.label.toLowerCase()) : 'сохранено'}` : 'фраз<br>нет');
    let ru = stEl('ttsReuseBtn'), tw = stEl('ttsTwinsBtn');
    ru.style.display = tts.reuse_n ? '' : 'none'; stEl('ttsReuseN').textContent = tts.reuse_n || 0;
    tw.style.display = tts.twins_fill ? '' : 'none'; stEl('ttsTwinsN').textContent = tts.twins_fill || 0;
}

// ---------- порядок: что следующее ----------
function ttsRailOrder() {
    if (['found', 'miss', 'doubt'].includes(ttsRailF)) {
        let only = ST_FILTERS[ttsRailF];
        return ttsTableGroups().filter(g => g.takes.length || !(ttsUnit(g.unit) || {}).saved && stGroupState(g) !== 'e').filter(g => !only || stGroupState(g) === only)
            .map(g => ({ unit: g.unit, rep: g.takes.length ? ttsGroupRep(g.takes) : null, takes: g.takes }));     // rep null — «нет записи»
    }
    return (ttsRailF === 'auto' ? ttsAutoTakes() : tts.takes.filter(x => (ttsRailF === 'all' || ttsTakeLoose(x)) && ttsLgOk(x.unit)))
        .map(x => ({ unit: x.unit, rep: x, takes: [x] }));
}
function ttsNextAfterSave(t) {
    let order = ttsRailOrder(), k = order.findIndex(g => g.takes.some(x => x.i === t.i));
    let done = g => g.takes.some(x => x.unit_saved) || !!(ttsUnit(g.unit) || {}).saved;
    // сохранённая ушла из фильтра («Нет записи», «Проверить») — следующая по таблице
    return (k >= 0 ? order.slice(k + 1) : order.filter(g => g.unit > t.unit)).find(g => !done(g)) || null;
}

// ---------- плеер ----------
function ttsAsmPlayBtn(t) {
    let b = document.querySelector('#stPlayer .tts-asm-play');
    b.classList.toggle('is-active', !!t && ttsPlayingIdx === t.i);
    b.title = t && ttsPlayingIdx === t.i ? 'Стоп (Space)' : 'Слушать (Space)';
}
function stPulse(rms) { let b = document.querySelector('#stPlayer .st-pb'); if (b) b.style.setProperty('--lv', rms <= -60 ? 0 : Math.min(1, (rms + 60) / 50).toFixed(2)); }
function ttsRenderCurrent() {
    let miss = ttsMissUnit(), t = miss ? null : ttsCurTake(), box = stEl('stPlayer');
    box.classList.toggle('is-off', !t);
    box.style.display = tts.takes.length ? '' : 'none';
    ttsAsmPlayBtn(t);
    let pu = miss || (t && ttsUnit(t.unit));
    stEl('stInPhr').style.display = pu && stChainOf(pu) ? '' : 'none';
    ttsVaSaveLabel();
    let order = ttsRailOrder(), k = order.findIndex(g => miss ? g.unit === miss.id : t && g.takes.some(x => x.i === t.i));
    let at = miss ? miss.id : t ? t.unit : null;
    let near = k >= 0 ? [order[k - 1], order[k + 1]]
        : [order.slice().reverse().find(g => at !== null && g.unit < at), order.find(g => at === null || g.unit > at)];
    [['stPrev', near[0], 'Предыдущая'], ['stNext', near[1], 'Дальше']].forEach(([id, g, label]) => {
        let el = stEl(id), u = g ? ttsUnit(g.unit) : null;
        el.style.visibility = g ? '' : 'hidden';
        if (!g) return;
        el.querySelector('small').textContent = u ? `${label} · ${stRow(u)}` : label;
        el.querySelector('em').textContent = u ? u.text || u.name : ttsTakeText(g.rep);
    });
}
function ttsVaSaveLabel() {
    let b = stEl('ttsAsmSaveBtn'), t = ttsCurTake(), text = 'Сохранить';
    if (ttsAsmMode === 'var' && t) text = !ttsVa ? 'Сохранить начало и конец'
        : ttsVa.end_shared && ttsVa.end_done || !ttsVa.end ? 'Сохранить начало' : !ttsVa.start ? 'Сохранить конец' : 'Сохранить начало и конец';
    else if (t && t.unit === null) text = 'Выбрать фразу';
    else if (t && ttsRailF === 'auto') text = 'Верно';
    else if (t && t.unit_saved && t.approved) text = 'Сохранить снова';
    stSet(b, `${text} <kbd>Enter</kbd>`);
    b.title = ttsAsmMode === 'var' ? 'Финальными файлами в «Проверенные» (общий конец — один раз); переменная не сохраняется' : '';
}

// ---------- сцена дубля ----------
let stSeen = null;                             // что открыто: сменилось — фраза появляется, волна вырастает
const stTextSize = s => { let n = String(s || '').length; return n > 330 ? 'is-xs' : n > 200 ? 'is-s' : n > 95 ? 'is-m' : ''; };

function stChip(t) {
    if (ttsIsAuto(t)) return ['авто — проверьте', 'info'];
    if (t.unit_saved) return t.approved ? ['сохранено', 'good'] : ['сохранён другой повтор', 'good'];
    let p = Math.round((t.score || 0) * 100);
    return { ok: [`совпало ${p}%`, 'good'], doubt: [`проверьте · ${p}%`, 'var'], manual: ['выбрано вручную', 'info'], noise: ['тишина / шум', 'dim'] }[t.status] || ['фраза не узнана', 'dim'];
}
function ttsRailRepeats(cur) {
    if (!cur || cur.unit === null || cur.unit === undefined) return '';
    let takes = tts.takes.filter(t => t.unit === cur.unit && !t.rejected);
    return takes.length < 2 ? '' : `<span>Повторы</span>${takes.map((t, k) => `<button type="button" class="${t.i === cur.i ? 'is-on' : ''} ${t.unit_saved && t.approved ? 'is-saved' : ''}"
        onclick="ttsRailClick(${t.i})" title="Дубль ${t.chunk || t.i + 1} · ${Math.round((t.score || 0) * 100)}%${t.unit_saved && t.approved ? ' · сохранён' : ''}">${k + 1}</button>`).join('')}`;
}
// Фраза из кусочков (начало · переменная · конец): что уже сохранено, где текущий. Обычная фраза — без этого ряда.
function stChainHTML(u) {
    let chain = u.chain !== null && u.chain !== undefined ? (tts.chains || [])[u.chain] : null;
    if (!chain) return '';
    let block = p => { let tag = p.saved ? 'button' : 'span'; return `<${tag} class="st-part ${p.id === u.id ? 'is-current' : ''} ${p.saved ? 'is-saved' : ''}" ${p.saved ? `type="button" onclick="ttsPlayUnit(${p.id})" title="Слушать сохранённое"` : ''}>
        <small>${p.kind === 'value' ? escapeHtml(p.cat_label || 'значение') : escapeHtml(p.role || 'фраза')}${p.saved ? ' ✓' : ''}</small>${escapeHtml(p.text)}</${tag}>`; };
    let slot = v => v ? `<span class="st-part is-var">${escapeHtml(ttsVarLabel(v))}</span>` : '';
    let ids = chain.parts;
    if (chain.values && chain.values.length) {
        // значение из ячейки: start, это значение (или первое), продолжение
        let k = ids.indexOf(chain.inline_at) + (chain.inline_after ? 1 : 0);
        return `<div class="st-parts">${ids.slice(0, k).concat([chain.values.includes(u.id) ? u.id : chain.values[0]], ids.slice(k)).map(id => block(tts.units[id])).join('')}</div>`;
    }
    return `<div class="st-parts">${ids.map(id => tts.units[id]).map((p, k) => (k === 0 ? slot(p.var_before) : '') + block(p) + slot(p.var_after)).join('')}</div>`;
}
function stHeadHTML(name, chip, tone, right, u) {
    return `<div class="st-hd"><span class="st-fn"${copyAttr(name)} title="Клик — скопировать название">${escapeHtml(name || '—')}</span>
        <span class="st-chip is-${tone}">${escapeHtml(chip)}</span>${u && u.kind === 'piece' ? '<span class="st-chip is-var">с переменной</span>' : ''}
        <span class="st-hd__r">${u ? stChainsHTML(u) : ''}${right || ''}</span></div>`;
}
const stMapHTML = '<div class="st-map" id="stMap"></div>';

function stEmptyHTML() {
    let ready = tts.loaded && tts.stats ? tts.stats.saved : 0, free = tts.loaded && !ttsRec.on ? tts.free_chunks || 0 : 0;
    let b = (icon, label, on, main) => `<button type="button" class="${main ? 'is-main' : ''}" onclick="${on}">${iconHTML(icon)}${label}</button>`;
    let [title, text, btns] = !tts.loaded
        ? ['Загрузите таблицу', 'Лист с фразами и названиями файлов', b('file-text', 'Таблица…', 'ttsLoadExcel()', true)]
        : ['Записи пока нет', ready ? `Готовых фраз в проекте: ${ready}. Новые дубли появятся здесь` : 'Откройте готовую запись — она нарежется по таблице — или запишите с микрофона',
            b('folder', 'Запись из файла…', 'ttsLoadRecording()', true) + b('mic', 'Записать', "stMode('rec')")
            + (free ? b('undo', `Вернуть дубли (${free})`, 'ttsRestoreTakes()') : '') + (!ttsRec.on && tts.stats.pieces_saved ? b('sliders', 'Фразы с переменными — в список', 'ttsReadyToRail()') : '')];
    return `<div class="st-empty"><h2>${title}</h2><p>${text}</p><div>${btns}</div></div>`;
}

function ttsMissLaneHTML(u) {
    let src = ttsMissSrc && ttsMissSrc.uid === u.id ? ttsMissSrc : null;
    let hint = !src ? '<span id="stMissHint">Найдите фразу в исходнике — дорожка заполнится</span>'
        : `Audacity: запись ${src.prev ? `с фразы <b>${escapeHtml(src.prev)}</b> (${ttsMinSec(src.from_s)})` : 'с самого начала'}. Выделите там эту фразу`;
    return `<div class="tts-void ${src ? 'is-src' : ''}"><p>${hint}</p><i class="tts-void__line"></i>
        <div class="tts-void__btns">
            <button type="button" class="btn-ghost ${src ? '' : 'is-main'}" onclick="ttsFindMissing(${u.id})" title="Исходная запись в Audacity — с последней срезанной фразы перед этой и до конца">${iconHTML('search')}Найти в исходнике</button>
            <button type="button" class="btn-ghost ${src ? 'is-main' : ''}" onclick="ttsFindTake(${u.id})" title="Выделенное на дорожке Audacity станет записью этой фразы. Исходник уже открыт — заново отправлять не нужно">Вставить выделенное</button>
            <button type="button" class="btn-ghost" onclick="ttsGotoUnit(${u.id})" title="Записать заново: суфлёр на эту фразу">${iconHTML('mic')}Записать</button>
        </div></div>`;
}

function stAudacityMenu() {
    let v = ttsAsmMode === 'var', b = (label, on, title) => `<button type="button" class="btn-ghost" onclick="ttsDdClose(); ${on}" title="${title}">${label}</button>`;
    return `<div class="tts-dd tts-dd--up tts-dd--left"><button type="button" class="st-b tts-dd__btn" onclick="ttsDd(this, event)">Audacity ${iconHTML('chevron')}</button><div class="tts-dd__menu">
        ${v ? `<div class="tts-dd__head">Фраза с переменной</div>${b('Сборку — в Audacity', 'ttsVaToAudacity()', 'Начало · переменная · конец — клипами на одной дорожке')}
            ${b('Забрать начало и конец', 'ttsVaFromAudacity(false)', 'Поправленные «начало» и «конец» — в их дубли (переменная не берётся)')}
            ${b('Забрать и сохранить', 'ttsVaFromAudacity(true)', 'Забрать и сразу сохранить в «Проверенные»')}<hr><div class="tts-dd__head">Этот дубль</div>` : ''}
        ${b('Открыть в Audacity', 'ttsSendToAudacity()', 'Открыть дубль в Audacity')}
        ${b('Забрать правку', 'ttsTakeFromAudacity()', 'Забрать правку из Audacity в этот дубль')}
        ${v ? '' : b('Забрать и сохранить', 'ttsSaveFromAudacity()', 'Забрать дорожку из Audacity (как склеили там) и сразу сохранить фразу')}
        <hr><div class="tts-dd__head">Из исходника</div>
        ${b('Найти в исходнике', 'ttsFindInSource()', 'Вся исходная запись в Audacity: выделено место этого дубля и продолжение после него — там правильный повтор диктора')}
        ${b('Заменить выделенным', 'ttsFindReplace()', 'Звук этого дубля — то, что выделено на дорожке исходника. Прежний — в «_Корзина»')}
        ${b('Добавить повтором', 'ttsCurTake() && ttsFindTake(ttsCurTake().unit)', 'Выделенное в Audacity — ещё одним повтором этой фразы, прежний останется')}
    </div></div>`;
}
function stMoreMenu(t, u) {
    let b = (label, on, title, x = '') => `<button type="button" class="btn-ghost" ${x} onclick="ttsDdClose(); ${on}" title="${title}">${label}</button>`;
    return `<div class="tts-dd tts-dd--up tts-dd--left"><button type="button" class="st-b tts-dd__btn" onclick="ttsDd(this, event)">Ещё ${iconHTML('chevron')}</button><div class="tts-dd__menu">
        ${b(ttsAsmMode === 'var' ? 'Цельная фраза' : 'Фраза с переменной', `ttsAsmModeSet('${ttsAsmMode === 'var' ? 'whole' : 'var'}')`, 'Начало · переменная · конец — собрать и послушать вместе')}
        ${b('Другая фраза <kbd>F</kbd>', "ttsOpenUnits('assign')", 'Привязать дубль к другой фразе таблицы')}
        ${u && u.kind === 'value' ? b('Послушать в фразе', `ttsCtxPlay('whole', ${t.i})`, 'Начало + этот дубль + продолжение') : ''}
        <hr>
        ${b('Вернуть отменённое <kbd>Ctrl+Y</kbd>', 'ttsEdUndo(true)', '', 'id="ttsEdRedo" disabled')}
        ${b('Сбросить правки', 'ttsEditorReset()', 'Вернуть дубль, как его нарезала программа (тоже отменяется Ctrl+Z)')}
        ${b('Звук по умолчанию', 'ttsSoundReset()', 'Громкость 0 дБ, темп 100%')}
        ${b('Вся волна в окне', 'ttsEdFit(); ttsEditorDraw()', 'Приблизить и отдалить — Ctrl + колесо мыши')}
        <hr>
        ${b('Синтез слов «с… по…»', 'ttsTsynToggle()', 'Образец — этот дубль, как прослушали; ляжет новой дорожкой под этими словами')}
        ${b('Новая дорожка', 'ttsEdAddLane()', 'Пустая дорожка (Ctrl+D — копия текущей, Ctrl+C / Ctrl+V — кусок с дорожки на дорожку)')}
        <hr>
        ${b('Удалить дубль <kbd>Del</kbd>', 'ttsReject()', 'Ctrl+Z — вернуть', 'data-danger')}
    </div></div>`;
}
function ttsSoundBarHTML(t) {
    let g = +(t.gain_db || 0), k = Math.round((t.tempo || 1) * 100);
    let sl = (icon, label, id, txt, min, max, step, v, val, title) => `<label class="st-sl" title="${title}">${iconHTML(icon)}<span>${label}</span>
        <input type="range" id="${id}" min="${min}" max="${max}" step="${step}" value="${v}" style="--p:${(v - min) / (max - min) * 100}%" oninput="ttsSoundLabel()" onchange="ttsSoundApply(this)"><b id="${txt}">${val}</b></label>`;
    return `<div class="st-sls">${sl('volume-2', 'Громкость', 'ttsGain', 'ttsGainTxt', -12, 12, 0.5, g, ttsGainText(g), 'Громче / тише относительно выровненного уровня (−18 дБ). Пики не перегружаются')}
        ${sl('speed', 'Темп', 'ttsTempo', 'ttsTempoTxt', 70, 140, 1, k, k + '%', 'Темп речи без изменения высоты голоса')}
        <span class="tts-meter" title="Громкость проигрывания: полоса — средняя (RMS), метка и число — пик в дБ. Красное — близко к перегрузу"><span class="tts-meter__track"><i class="tts-meter__bar"></i><i class="tts-meter__peak"></i></span><b>— дБ</b></span></div>`;
}
function ttsSoundLabel() {
    let g = stEl('ttsGain'), k = stEl('ttsTempo');
    if (g) stEl('ttsGainTxt').innerText = ttsGainText(+g.value);
    if (k) stEl('ttsTempoTxt').innerText = k.value + '%';
    [g, k].forEach(x => x && x.style.setProperty('--p', (x.value - x.min) / (x.max - x.min) * 100 + '%'));
}

function ttsRenderAssembly() {
    let el = stEl('ttsAssembly'), miss = ttsMissUnit(), t = miss ? null : ttsCurTake();
    if (!tts) return;
    ttsRenderCurrent();
    stStage().classList.toggle('is-miss', !!miss);
    if (stTier.open) setTimeout(() => { if (stTier.open) stTierPlace(); }, 0);
    let put = (key, html, seen) => {
        el.dataset.key = key;
        el.innerHTML = html;
        let fresh = stSeen !== seen;
        stSeen = seen;
        if (fresh && motionOK()) el.querySelectorAll('.st-hd, .st-text, .st-empty').forEach(x =>
            x.animate([{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'none' }], { duration: 240, easing: 'cubic-bezier(.2,.8,.25,1)' }));
    };
    if (!t && !miss) {
        let key = 'empty|' + stEmptyHTML();
        if (el.dataset.key !== key || !el.firstElementChild) put(key, stEmptyHTML(), 'empty');
        return;
    }
    if (miss) {
        let phr = stPhraseHTML(miss), key = JSON.stringify(['miss', miss.id, ttsMissSrc, phr]);
        if (el.dataset.key === key && el.firstElementChild) return;
        put(key, `<div class="st-sc">${stHeadHTML(miss.name, 'нет записи', 'miss', '', miss)}
            ${phr || `<h1 class="st-text ${stTextSize(miss.text)}"${copyAttr(miss.text)} title="Клик — скопировать текст">${ttsUnitTextHTML(miss)}</h1>${stChainHTML(miss)}`}
            <div class="st-wv">${ttsMissLaneHTML(miss)}</div>${stMapHTML}</div>`, 'm' + miss.id);
        stMap(null, miss.id);
        return;
    }
    let u = ttsUnit(t.unit), va = ttsAsmMode === 'var', back = ttsTierBackHere(t), [chip, tone] = stChip(t);
    let phr = u && !va ? stPhraseHTML(u) : '', chain = u && !phr ? stChainHTML(u) : '';
    let reps = ttsRailRepeats(t);
    let right = `${back ? `<button type="button" class="st-b st-back" onclick="ttsTierReturn()" title="Вернуться к строке переменных, из которой открыли эту фразу. Сохранили фразу — вернётся само">${iconHTML('back')}К строке ${escapeHtml(ttsTierBack.name)} <kbd>Esc</kbd></button>` : ''}
        ${va ? `<span class="tts-lang"><button type="button" onclick="ttsAsmModeSet('whole')">Цельная</button><button type="button" class="is-on">С переменной</button></span>` : ''}
        ${reps ? `<span class="st-reps">${reps}</span>` : ''}`;
    // Ничего своего не поменялось (например, только кончилась прослушка) — не перерисовываем:
    // иначе волны пропадают и загружаются заново (мигают).
    let key = JSON.stringify([t.i, t.file, t.ms, t.unit, t.approved, t.unit_saved, !!t.auto_ok, t.status, t.gain_db, t.tempo,
        t.audacity, !!t.reuse, t.clips || null, t.edit || null, chain, phr, u ? stChainsHTML(u) : '', right, ttsAsmMode]);
    if (el.dataset.key === key && el.firstElementChild) return;
    if (va) setTimeout(ttsVaLoad, 0);
    let text = u ? u.text : ttsTakeText(t);
    put(key, `<div class="st-sc">${stHeadHTML(u ? u.name : `дубль ${t.chunk || t.i + 1}`, chip, tone, right, u)}
        ${phr || `<h1 class="st-text ${stTextSize(text)} ${u ? '' : 'is-heard'}"${copyAttr(text)} title="Клик — скопировать текст">${u ? ttsUnitTextHTML(u) : escapeHtml(text)}</h1>`}
        ${u && t.heard && (t.status === 'doubt' || t.status === 'manual') && !t.unit_saved ? `<div class="st-heard">Услышано: ${escapeHtml(t.heard)}</div>` : ''}
        ${va ? '<div class="tts-va" id="ttsVa"></div>' : chain}
        ${u && u.tiers ? '<div class="tts-tiers" id="ttsTiers"></div>' : ''}
        <div class="tts-tsyn" id="ttsTsyn" style="display:none"></div>
        ${t.reuse ? `<div class="st-reuse"><span>Собрано из записанного: ${(t.reuse.srcs || [t.reuse.src]).map(n => '«' + escapeHtml(n) + '»').join(', ')}${t.reuse.rec ? ` + ${t.reuse.rec === 1 ? 'новый кусок' : 'новые куски'} из этой записи` : ''}. Склейте куски в Audacity и заберите.</span>
            <button type="button" class="st-b" onclick="ttsSendToAudacity()">Куски — в Audacity</button>
            <button type="button" class="st-b" onclick="ttsSaveFromAudacity()">Забрать и сохранить</button></div>` : ''}
        <div class="st-wv"><div class="tts-ed__row"><div class="tts-ed__lanes" id="ttsEdLanes"></div><canvas class="tts-ed__canvas" id="ttsEdCanvas"></canvas></div><span class="st-time" id="ttsEdTime"></span></div>
        ${stMapHTML}
        <div class="st-tools">
            <button type="button" class="st-b" id="ttsEdUndo" onclick="ttsEdUndo()" disabled>${iconHTML('undo')}<span>Отменить</span></button>
            <button type="button" class="st-b" id="ttsEdCutBtn" onclick="ttsEditorCut()" disabled title="Вырезать выделенное: выделите мышью на волне (X)">${iconHTML('scissors')}<span>Вырезать</span></button>
            <button type="button" class="st-b tts-ed-bil" data-lang="ru" onclick="ttsEdBilSet('ru')" disabled style="display:none" title="Выделенное — русский (кусок RU)"><em class="tts-tiers__lang is-ru">RU</em> выделенное</button>
            <button type="button" class="st-b tts-ed-bil" data-lang="kz" onclick="ttsEdBilSet('kz')" disabled style="display:none" title="Выделенное — казахский (кусок KZ)"><em class="tts-tiers__lang is-kz">KZ</em> выделенное</button>
            ${stAudacityMenu()}${stMoreMenu(t, u)}${ttsSoundBarHTML(t)}
        </div></div>`, t.file);
    stWatch();
    ttsEditorLoad();
    stMap(t.i, null);
    if (u && u.tiers) ttsTiersLoad(t.i);
    if (ttsTS && ttsTS.i === t.i) ttsTsynRender(); else ttsTS = null;
}
// Размер волны — от окна: поменялся — вписать заново.
const stSizer = window.ResizeObserver ? new ResizeObserver(() => { if (ttsEd && stEl('ttsEdCanvas') && !ttsEd.drag) { if (ttsEd.fitW !== tlW()) { ttsEd.fitW = tlW(); ttsEdFit(); } ttsEditorDraw(); } }) : null;
function stWatch() { let r = stEl('ttsEdCanvas'); if (stSizer) { stSizer.disconnect(); if (r) stSizer.observe(r); } }

// ---------- фраза с переменной: кусочки, значения, прослушивание целиком ----------
let stVars = null, stVarsFor = null;           // записи переменных проекта (tts_var_samples); для какой таблицы загружены
const stVals = {};                             // какое значение звучит: «название|язык» → номер
const stPick = {};                             // кусочек стоит в нескольких фразах — какая открыта
const stSeq = c => c.seq || (c.values ? null : c.parts.flatMap((id, k) => { let u = tts.units[id]; return [...(k === 0 && u.var_before ? [{ var: u.var_before }] : []), { unit: id }, ...(u.var_after ? [{ var: u.var_after }] : [])]; }));
const stChainsOf = u => u.kind === 'piece' ? (tts.chains || []).filter(c => (stSeq(c) || []).some(x => x.unit === u.id) && (!c.extra || c.id === u.chain)) : [];
function stChainOf(u) { let all = stChainsOf(u); return all.find(c => c.id === stPick[u.id]) || all.find(c => c.id === u.chain) || null; }
const stLangOf = (c, u) => c.lang || (u && u.lg) || 'ru';
function stValues(name, lang) { let v = stVars && stVars.vars[name]; return v ? v.values[lang] || [] : []; }
const stValN = (name, lang) => { let n = stValues(name, lang).length; return n ? (((stVals[name + '|' + lang] || 0) % n) + n) % n : 0; };
// Сумма / дата собирается из ярусов (tts_sums.py): значение — числа по слотам, а не номер записи.
const stTiers = (name, lang) => { let v = stVars && stVars.vars[name]; return v && v.tiers ? { kind: v.tiers.kind, ...v.tiers[lang] } : null; };
const stTierParts = {};                        // собрано в конструкторе: «название|язык» → числа по слотам
function stTierVal(name, lang) {
    let t = stTiers(name, lang), key = name + '|' + lang;
    if (!t || !t.slots.length) return null;
    return stTierParts[key] || t.slots.map(s => { let nums = s.nums.filter(n => n), all = nums.length ? nums : s.nums, i = stVals[key] || 0; return all.length ? all[((i % all.length) + all.length) % all.length] : null; });
}
const stVal = (name, lang) => stTierVal(name, lang) || stValN(name, lang);
const ST_MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];
function stTierText(name, lang, v = stTierVal(name, lang)) {
    let t = stTiers(name, lang);
    if (t.kind === 'date') return t.slots.map((s, k) => v[k] === null ? '' : s.cat.endsWith('|month') ? ST_MONTHS[v[k] - 1] : v[k]).filter(x => x !== '').join(' ');
    let [m, h1, th, h2, tg] = v.map(x => x || 0);
    return (m * 1e6 + (h1 + th) * 1e3 + h2 + tg).toLocaleString('ru-RU') + ' ₸';
}
const stPieceText = u => [u.var_before && `<i>${escapeHtml(ttsVarLabel(u.var_before))}</i>`, `<span>${escapeHtml(u.text)}</span>`, u.var_after && `<i>${escapeHtml(ttsVarLabel(u.var_after))}</i>`].filter(Boolean).join(' ');

async function stVarsLoad(r) {
    let key = `${tts.project}|${tts.excel_name}`;
    if (!r && stVarsFor === key) return;
    stVarsFor = key;
    stNear = {};
    stVars = r || await pywebview.api.tts_var_samples();
    ttsRenderAssembly();
    let t = ttsCurTake(); if (t) stNearLoad(t, true, true);
}
function stChainsHTML(u) {
    let all = stChainsOf(u), c = all.length > 1 && stChainOf(u);
    if (!c) return '';
    let k = all.indexOf(c);
    return `<button type="button" class="st-b" onclick="stPick[${u.id}] = ${all[(k + 1) % all.length].id}; ttsRenderAssembly(); stNearLoad(ttsCurTake(), true, true)" title="Этот кусочек стоит в нескольких фразах — показать следующую">фраза ${k + 1} из ${all.length} ${iconHTML('next')}</button>`;
}
// Вся фраза текстом: открытый кусочек — ярко, остальные — бледно (клик — открыть), переменные — плашками со значением.
function stPhraseHTML(u) {
    let c = stChainOf(u), seq = c && stSeq(c);
    if (!seq) return '';
    if (stVarsFor !== `${tts.project}|${tts.excel_name}`) setTimeout(stVarsLoad, 0);
    let lang = stLangOf(c, u), len = 0;
    let html = seq.map((x, k) => {
        if (x.var) {
            let vs = stValues(x.var, lang), v = stVars && stVars.vars[x.var], n = stValN(x.var, lang), js = jsAttr(x.var);
            let step = d => vs.length > 1 ? `<button type="button" onclick="stVarStep(${js}, '${lang}', ${d})" title="${d < 0 ? 'Прежнее' : 'Следующее'} значение">${iconHTML(d < 0 ? 'prev' : 'next')}</button>` : '';
            let own = v && v.sample, tier = v && v.tiers && (stTiers(x.var, lang).slots.length || v.tiers.kind === 'sum' && !vs.length && !v.ready);
            if (tier) {                                                // сумма / дата: по клику — конструктор
                let has = stTiers(x.var, lang).slots.length, st = d => has ? `<button type="button" onclick="stVarStep(${js}, '${lang}', ${d})" title="${d < 0 ? 'Прежняя' : 'Следующая'} ${v.tiers.kind === 'date' ? 'дата' : 'сумма'}">${iconHTML(d < 0 ? 'prev' : 'next')}</button>` : '';
                return `<span class="st-v" data-seq="${k}" data-var="${escapeHtml(x.var)}">${st(-1)}<button type="button" class="tts-dd__btn" onclick="stTierOpen(${js}, '${lang}')" title="Собрать ${v.tiers.kind === 'date' ? 'дату' : 'сумму'} из кусков">${escapeHtml(ttsVarLabel(x.var))}<small>${has ? stTierText(x.var, lang) : 'суммы не готовы'}</small></button>${st(1)}</span>`;
            }
            let item = (label, what, on) => `<button type="button" class="btn-ghost ${on ? 'is-on' : ''}" onclick="ttsDdClose(); stVarSet(${js}, ${jsAttr(what)})">${escapeHtml(label)}</button>`;
            return `<span class="tts-dd tts-dd--left st-v" data-seq="${k}">${step(-1)}<button type="button" class="tts-dd__btn" onclick="ttsDd(this, event)" title="Что звучит на месте переменной">${escapeHtml(ttsVarLabel(x.var))}<small>${vs.length ? escapeHtml(vs[n]) : v && v.ready ? 'из «Значений»' : 'пауза'}</small></button>${step(1)}
                <span class="tts-dd__menu"><span class="tts-dd__head">Записи «${escapeHtml(x.var)}»</span>${(stVars ? stVars.dirs : []).map(d => item(d, 'dir:' + d, own === d)).join('')}
                <button type="button" class="btn-ghost" onclick="ttsDdClose(); stVarRoot()" title="Общая папка: внутри — папка на каждую переменную, подставятся сами по названию">Папка переменных…</button>
                ${item('Другая папка…', 'folder')}${item('Один файл…', 'file')}${item('Собирать из ярусов', 'tiers')}${own ? item('Убрать — пауза', null) : ''}</span></span>`;
        }
        if (x.text !== undefined) { len += x.text.length; return `<span class="st-ph is-lost" data-seq="${k}" title="В листах ТТС такого текста нет">${escapeHtml(x.text)}</span>`; }
        let p = tts.units[x.unit], me = p.id === u.id, has = p.saved || tts.takes.some(t => t.unit === p.id && !t.rejected);
        len += p.text.length;
        return me ? `<span class="st-ph is-current" data-seq="${k}"${copyAttr(p.text)} title="Клик — скопировать текст">${escapeHtml(p.text)}</span>`
            : `<span class="st-ph ${p.saved ? 'is-saved' : has ? '' : 'is-none'}" data-seq="${k}" onclick="stPieceOpen(${p.id})" title="${escapeHtml(p.name)} — ${p.saved ? 'сохранён' : has ? 'ещё не сохранён' : 'нет записи'}. Клик — открыть">${escapeHtml(p.text)}</span>`;
    }).join(' ');
    return `<h1 class="st-text st-phr ${stTextSize('x'.repeat(len + seq.length * 8))}">${html}</h1>`;
}
async function stPieceOpen(uid) {
    let g = ttsTableGroups().find(x => x.unit === uid);
    if (g && g.takes.length) await ttsRailClick(ttsGroupRep(g.takes).i);
    else if (tts.units[uid].saved) await ttsPlayUnit(uid);
    else await ttsMissOpen(uid);
}
function stVarStep(name, lang, d) {
    let key = name + '|' + lang;
    if (stTierVal(name, lang)) { delete stTierParts[key]; stVals[key] = (stVals[key] || 0) + d; }
    else stVals[key] = stValN(name, lang) + d;
    stValShow();
}
function stValShow() {
    ttsRenderAssembly();
    let t = ttsCurTake(); if (t) stNearLoad(t, true, true);
    if (stTier.open) stTierRender();
}

// Конструктор суммы на месте переменной: ярусы, кубик, послушать отдельно и во всей фразе.
const stTier = { open: null };
function stTierOpen(name, lang) {
    if (stTier.open && stTier.open[0] === name) { stTierClose(); return; }
    ttsDdClose();
    stTier.open = [name, lang];
    stTierRender();
}
function stTierClose() { stTier.open = null; stEl('stTier').classList.remove('is-on'); }
document.addEventListener('mousedown', e => { if (stTier.open && !e.target.closest('#stTier, .st-v, .st-play')) stTierClose(); });
window.addEventListener('resize', () => { if (stTier.open) stTierPlace(); });
function stTierPlace() {
    let at = [...document.querySelectorAll('.st-phr .st-v[data-var]')].find(e => e.dataset.var === stTier.open[0]), el = stEl('stTier');
    if (!at) { stTierClose(); return; }
    el.classList.add('is-on');
    let r = at.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight;
    el.style.left = Math.max(12, Math.min(innerWidth - w - 12, r.left + r.width / 2 - w / 2)) + 'px';
    el.style.top = Math.max(12, Math.min(innerHeight - h - 12, r.bottom + 8)) + 'px';
}
function stTierRender() {
    let [name, lang] = stTier.open, t = stTiers(name, lang), js = jsAttr(name), date = t.kind === 'date', v = stTierVal(name, lang);
    let what = date ? 'дат' : 'сумм', raw = false;
    let slots = t.slots.map((s, k) => {
        let isRaw = new Set(s.raw);
        if (isRaw.has(v[k])) raw = true;
        return `<label class="rsum-ctor__slot rsum-chip--${s.cat.split('|').pop()}"><i>${escapeHtml(s.label)}</i><select onchange="stTierPick(${k}, this.value); this.blur()"><option value="">—</option>${s.nums.map(n =>
            `<option value="${n}" ${n === v[k] ? 'selected' : ''}>${s.cat.endsWith('|month') ? ST_MONTHS[n - 1] : n}${isRaw.has(n) ? ' *' : ''}</option>`).join('')}</select></label>`;
    }).join('');
    let src = `<div class="st-tier__src">${lang === 'ru' && t.slots.length ? `<button type="button" onclick="stSums(true, '${t.kind}')">${date ? 'Даты' : 'Суммы'} →</button>` : ''}
        <button type="button" onclick="stTierDo('tts_sum_folder', ${js}, '${lang}')" title="Папка, где куски уже разложены по ярусам">Папка кусков…</button>
        <button type="button" onclick="stTierDo('tts_var_sample_set', ${js}, 'file')" title="Не собирать: на месте переменной звучит один файл">Один файл…</button></div>`;
    stEl('stTier').innerHTML = t.slots.length ? `<div class="st-tier__top"><b>${stTierText(name, lang)}</b><span>${lang.toUpperCase()} · поправлено ${t.ready} из ${t.have}</span></div>
        <div class="rsum-ctor__slots ${date ? 'is-date' : ''}">${slots}</div>
        <div class="st-tier__go"><button type="button" class="st-b" onclick="stTierDice()" title="Случайная ${date ? 'дата' : 'сумма'}">Случайная</button>
            <button type="button" class="st-b" onclick="stTierPlay()">${iconHTML('play')}Отдельно</button>
            <button type="button" class="st-b is-main" onclick="stPhrasePlay()">Во фразе <kbd>C</kbd></button></div>
        ${raw ? `<div class="st-tier__raw">* — кусок ещё не поправлен</div>` : ''}${src}`
        : `<div class="st-tier__top"><b>Кусков ${what} ${lang === 'ru' ? '' : 'на казахском '}пока нет</b></div>
        <p>${lang === 'ru' ? `Сначала закончите ${date ? 'даты' : 'суммы'}: разберите запись на ярусы и сохраните куски — здесь они соберутся сами.`
            : 'Укажите папку, где они разложены по ярусам: миллионы, 100–900, тысячи, тенге.'}</p>${lang === 'ru' ? `<button type="button" class="st-b" onclick="stSums(true, '${t.kind}')">Перейти к ${date ? 'датам' : 'суммам'}</button>` : ''}${src}`;
    stTierPlace();
}
function stTierSet(v) { stTierParts[stTier.open.join('|')] = v; stValShow(); }
function stTierPick(k, n) { let v = [...stTierVal(...stTier.open)]; v[k] = n === '' ? null : +n; stTierSet(v); }
function stTierDice() {
    let t = stTiers(...stTier.open);
    stTierSet(t.slots.map(s => { let nums = s.nums.filter(n => n); return nums.length ? nums[Math.floor(Math.random() * nums.length)] : null; }));
    stTierPlay();
}
async function stTierPlay() {
    if (ttsPlayingIdx >= 0) await ttsStopPlay();
    let r = await pywebview.api.tts_sum_play(...stTier.open, stTierVal(...stTier.open));
    if (!r || !r.playing) showToast(r && r.error || 'Не получилось');
}
async function stTierDo(api, ...x) {
    let r = await pywebview.api[api](...x);
    if (!r || r.error) { if (r && r.error !== 'cancel') showBeautifulAlert('⚠️ ' + escapeHtml(r.error)); return; }
    let open = stTier.open;
    await stVarsLoad(r);
    if (open && stTiers(...open)) stTierRender(); else stTierClose();
}
// V — следующее значение у открытого кусочка (Shift — прежнее).
function stVarNext(d) {
    let t = ttsCurTake(), u = ttsMissUnit() || (t && ttsUnit(t.unit)), c = u && stChainOf(u);
    if (!c) return;
    let name = [u.var_after, u.var_before, ...c.vars].find(v => v && (stTierVal(v, stLangOf(c, u)) || stValues(v, stLangOf(c, u)).length > 1));
    if (name) stVarStep(name, stLangOf(c, u), d);
}
async function stVarTake(r) {
    if (!r || r.error) { if (r && r.error !== 'cancel') showToast(r.error); return; }
    await stVarsLoad(r);
}
async function stVarSet(name, what) { await stVarTake(await pywebview.api.tts_var_sample_set(name, what)); }
async function stVarRoot() { await stVarTake(await pywebview.api.tts_var_root()); }

// Волна переменной вплотную к краю дубля — в том же масштабе: видно и слышно стык.
let stNear = {};                               // «название|язык|номер» → волна
function stNearKeys(t) {
    let u = t && t.unit !== null && ttsUnit(t.unit), c = u && stChainOf(u), seq = c && stSeq(c);
    if (!seq) return [null, null];
    let k = seq.findIndex(x => x.unit === u.id), lang = stLangOf(c, u);
    return [seq[k - 1], seq[k + 1]].map(x => x && x.var ? [x.var, lang, stVal(x.var, lang)] : null);
}
const stNearKeep = t => stNearKeys(t).map(k => (k && stNear[k.join('|')]) || null);
async function stNearLoad(t, fit) {
    let keys = stNearKeys(t);
    for (let k of keys) if (k && stNear[k.join('|')] === undefined) stNear[k.join('|')] = await pywebview.api.tts_var_wave(...k) || null;
    if (!ttsEd || ttsEd.i !== t.i) return;
    let was = JSON.stringify((ttsEd.near || []).map(n => n && n.dur));
    ttsEd.near = stNearKeep(t);
    if (fit && was !== JSON.stringify(ttsEd.near.map(n => n && n.dur))) ttsEdFit();
    ttsEditorDraw();
}
function stNearDraw(ctx, W, H, base, end, grow) {
    (ttsEd.near || []).forEach((n, side) => {
        if (!n) return;
        let from = side ? end + n.join : base - n.join - n.dur, ms = ST_BAR / ttsEd.zoom, mid = TTS_ED_RULER + (H - TTS_ED_RULER) / 2, half = (H - TTS_ED_RULER) / 2 * 0.7 * grow;
        ctx.fillStyle = '#f2a93b';
        for (let q = Math.max(Math.floor(from / ms), Math.floor(tlT(-ST_BAR) / ms)); q * ms < Math.min(from + n.dur, tlT(W)); q++) {
            let b0 = Math.max(0, Math.floor((q * ms - from) / n.bucket)), b1 = Math.max(b0 + 1, Math.ceil(((q + 1) * ms - from) / n.bucket)), amp = 0;
            for (let b = b0; b < b1; b++) amp = Math.max(amp, n.peaks[b] || 0);
            let h = Math.max(1.5, amp * half);
            ctx.globalAlpha = 0.62; ctx.beginPath(); ctx.roundRect(tlX(q * ms), mid - h, 3.2, h * 2, 1.6); ctx.fill();
        }
        ctx.globalAlpha = 1;
    });
}

// C — вся фраза с переменной (Shift+C — только стык): звучащий кусок подсвечен, на волне идёт головка.
async function stPhrasePlay(near) {
    let miss = ttsMissUnit(), t = miss ? null : ttsCurTake(), u = miss || (t && ttsUnit(t.unit)), c = u && stChainOf(u), seq = c && stSeq(c);
    if (!seq) { showToast('Это цельная фраза'); return; }
    if (stPhrasePlay.on) { await ttsStopPlay(); ttsRender(); return; }
    await ttsStopPlay();
    let g = ++ttsPlayGen, lang = stLangOf(c, u), vals = {};
    seq.forEach(x => { if (x.var) vals[x.var] = stVal(x.var, lang); });
    ttsPlayPending = true;
    let r = await pywebview.api.tts_phrase_play(c.id, u.id, t ? t.i : null, vals, !!near);
    if (g !== ttsPlayGen) return;
    ttsPlayPending = false;
    if (!r || !r.playing) { showToast(r && r.error || 'Не получилось'); return; }
    ttsPlayingIdx = t ? t.i : 1e9;
    stPhrasePlay.on = true; stEl('stInPhr').classList.add('is-on');
    ttsRenderRail(); ttsRenderCurrent(); ttsMeterStart(r);
    let t0 = performance.now(), head = false;
    let step = () => {
        let now = performance.now() - t0, over = g !== ttsPlayGen || now > r.duration * 1000 + 60;
        let k = over ? -1 : r.marks.findIndex(([a, n]) => n && now >= a && now < a + n);
        document.querySelectorAll('.st-phr [data-seq]').forEach(e => e.classList.toggle('is-playing', +e.dataset.seq === k));
        if (over) {
            stPhrasePlay.on = false; stEl('stInPhr').classList.remove('is-on');
            if (g === ttsPlayGen) { ttsPlayingIdx = -1; ttsRenderRail(); ttsRenderCurrent(); }
            return;
        }
        if (!head && t && r.me !== null && now >= r.marks[r.me][0]) { head = true; ttsEditorPlayhead(r.marks[r.me][1] / 1000, 0, g, t.tempo); }
        requestAnimationFrame(step);
    };
    step();
}

// ---------- где это в исходной записи ----------
let stMapSeq = 0;
async function stMap(i, uid) {
    let my = ++stMapSeq, r = null;
    try { r = await pywebview.api.tts_rec_map(i, uid); } catch (e) {}
    let el = stEl('stMap');
    if (my !== stMapSeq || !el) return;
    if (!r || r.error || !r.total) { el.innerHTML = ''; return; }
    let p = ms => (ms / r.total * 100).toFixed(3), miss = uid !== null, [a, b] = r.cur;
    let bar = (s, e, cls, x = '') => `<i class="${cls}" style="left:${p(s)}%;width:${p(Math.max(0, e - s))}%" ${x}></i>`;
    el.innerHTML = `<span>Запись</span><div>${r.spans.map(([s, e, ok, k]) => k === i ? '' : bar(s, e, ok ? 'is-s' : '', `data-take="${k}"`)).join('')}${bar(a, b, miss ? 'is-gap' : 'is-cur')}</div>
        <span>${ttsMinSec(a / 1000)} из ${ttsMinSec(r.total / 1000)}</span>`;
    el.title = r.name;
    let hint = stEl('stMissHint');
    if (hint) hint.innerHTML = r.after ? `Фраза должна быть после <b>${escapeHtml(r.after)}</b>, примерно на ${ttsMinSec(a / 1000)}` : 'Фраза должна быть в начале записи';
}
document.addEventListener('click', e => { let x = e.target.closest && e.target.closest('#stMap [data-take]'); if (x) ttsRailClick(+x.dataset.take); });

// ---------- волна ----------
let stInkKey = '', stInkVal = {};
function stInk() {
    let k = document.documentElement.dataset.theme || '';
    if (k !== stInkKey || !stInkVal.a) {
        let cs = getComputedStyle(document.documentElement), v = n => cs.getPropertyValue(n).trim();
        stInkKey = k; stInkVal = { a: v('--accent-primary'), b: v('--accent-info'), text: v('--text'), dim: v('--text-dim'), good: v('--accent-good'), bg: v('--screen') };
    }
    return stInkVal;
}
const ST_BAR = 5;                              // столбик волны + просвет, px
function ttsEditorDraw() {
    let canvas = stEl('ttsEdCanvas');
    if (!canvas || !ttsEd) return;
    let lanes = tlMultiLane(), wantH = lanes ? `${TTS_ED_RULER + tlLanesN() * TTS_LANE_H}px` : '';
    if (canvas.style.height !== wantH) { canvas.style.height = wantH; ttsEdLanesRender(); }
    let dpr = window.devicePixelRatio || 1, W = canvas.clientWidth, H = canvas.clientHeight;
    if (!W || !H) return;
    if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) { canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr); }
    let ctx = canvas.getContext('2d'), C = stInk(), play = ttsEd.play;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    // новая фраза — волна вырастает из середины
    let id = (tts.takes[ttsEd.i] || {}).file;
    if (ttsEditorDraw.id !== id) { ttsEditorDraw.id = id; ttsEditorDraw.t0 = motionOK() ? performance.now() : 0; }
    let gx = Math.min(1, (performance.now() - ttsEditorDraw.t0) / 340), grow = 1 - (1 - gx) ** 3;
    if (gx < 1 && play == null) requestAnimationFrame(ttsEditorDraw);
    // линейка времени (от начала дорожки)
    let base = tlBase(), stepMs = [100, 250, 500, 1000, 2000, 5000, 10000, 30000].find(v => v * ttsEd.zoom >= 62) || 60000;
    ctx.font = '500 11px "Segoe UI Variable Text", "Segoe UI", Inter, system-ui, sans-serif'; ctx.textBaseline = 'top';
    for (let k = Math.ceil((tlT(0) - base) / stepMs); base + k * stepMs < tlT(W); k++) {
        let x = tlX(base + k * stepMs);
        ctx.fillStyle = ink(0.16); ctx.fillRect(x, 0, 1, 8);
        if (k >= 0) { ctx.fillStyle = C.dim; ctx.fillText(String(k * stepMs / 1000).replace('.', ','), x + 4, 3); }
    }
    if (lanes) ttsEd.lanes.forEach((ln, l) => {                 // полосы дорожек
        let { top, h } = tlLaneRect(l);
        ctx.fillStyle = l === ttsEd.cur.lane ? 'rgba(91, 140, 255, .07)' : ink(l % 2 ? 0.018 : 0); ctx.fillRect(0, top, W, h);
        ctx.fillStyle = ink(0.07); ctx.fillRect(0, top + h - 1, W, 1);
    });
    let colors = [C.a, C.b, '#8b7bff', '#f2a93b'], multi = ttsEd.clips.length > 1 || lanes, round = (x, y, w, h, r) => { ctx.beginPath(); ctx.roundRect(x, y, w, h, r); ctx.fill(); };
    if (!multi) {                                                              // тишина за краями — точками
        let mid = TTS_ED_RULER + (H - TTS_ED_RULER) / 2, x0 = tlX(base), x1 = tlX(tlTotal());
        ctx.fillStyle = ink(0.16);
        for (let x = ((x0 % ST_BAR) + ST_BAR) % ST_BAR; x < W; x += ST_BAR) if (x < x0 - 4 || x > x1 + 2) ctx.fillRect(x, mid - 1.5, 3, 3);
        stNearDraw(ctx, W, H, base, tlTotal(), grow);
        if (play != null) {                                                    // прозвучавшее — подсвечено
            let g = ctx.createLinearGradient(x0, 0, tlX(play), 0);
            g.addColorStop(0, 'rgba(91, 140, 255, 0)'); g.addColorStop(1, 'rgba(91, 140, 255, .18)');
            ctx.fillStyle = g; ctx.fillRect(x0, TTS_ED_RULER, Math.max(0, tlX(play) - x0), H);
        }
    }
    tlOrder().forEach((k, j) => {
        let c = ttsEd.clips[k], len = tlLen(c), limit = tlLimit(k), x0 = tlX(c.pos), x1 = tlX(c.pos + len);
        let { top, h: laneH } = tlLane(k), bot = top + laneH, muted = lanes && (ttsEd.lanes[c.lane || 0] || {}).mute, alpha = muted ? 0.35 : 1;
        let col = colors[(lanes ? (c.lane || 0) : j) % colors.length];
        if (multi) {                                                           // тело и полоска для перетаскивания
            ctx.globalAlpha = alpha;
            ctx.fillStyle = ink(0.045); ctx.fillRect(x0, top, x1 - x0, laneH);
            ctx.globalAlpha = alpha * 0.6; ctx.fillStyle = col; round(x0, top, x1 - x0, TTS_ED_HEAD, 4);
            ctx.globalAlpha = alpha; ctx.fillStyle = '#fff'; ctx.font = '600 11px "Segoe UI", Inter, system-ui, sans-serif'; ctx.textBaseline = 'middle';
            ctx.save(); ctx.beginPath(); ctx.rect(x0, top, Math.max(0, x1 - x0), TTS_ED_HEAD); ctx.clip();
            ctx.fillText(`клип ${j + 1}  ⇔`, x0 + 8, top + TTS_ED_HEAD / 2 + 0.5); ctx.restore();
        } else { let g = ctx.createLinearGradient(x0, 0, x1, 0); g.addColorStop(0, C.a); g.addColorStop(1, C.b); col = g; }
        // волна по звучащим кускам: столбик — самый громкий отсчёт под ним
        let wTop = top + (multi ? TTS_ED_HEAD : 0), mid = wTop + (bot - wTop) / 2, half = (bot - wTop) / 2 * (multi ? 0.9 : 0.86) * grow, ms = ST_BAR / ttsEd.zoom, off = 0;
        for (let [r0, r1] of tlRanges(c)) {
            let from = c.pos + off, to = from + r1 - r0;
            for (let q = Math.max(Math.floor(from / ms), Math.floor(tlT(-ST_BAR) / ms)); q * ms < Math.min(to, tlT(W)); q++) {
                let t0 = Math.max(from, q * ms), t1 = Math.min(to, (q + 1) * ms), x = tlX(q * ms), amp = 0;
                if (x < x0 - 1) continue;
                let b0 = Math.floor((r0 + t0 - from - c.lo) / ttsEd.bucket), b1 = Math.max(b0 + 1, Math.ceil((r0 + t1 - from - c.lo) / ttsEd.bucket));
                for (let b = b0; b < b1; b++) amp = Math.max(amp, c.peaks[b] || 0);
                let h = Math.max(1.5, amp * half);
                ctx.globalAlpha = alpha * (t0 >= limit ? 0.2 : play != null && t0 > play ? 0.42 : 1);
                ctx.fillStyle = col; round(x, mid - h, 3.2, h * 2, 1.6);
            }
            off += r1 - r0;
        }
        ctx.globalAlpha = alpha;
        // хвост под следующим клипом — не звучит
        if (limit < c.pos + len) { let xl = tlX(limit); ctx.fillStyle = shade(0.6); ctx.fillRect(xl, wTop, x1 - xl, bot - wTop); }
        // метки вырезов (клик — вернуть)
        (c.cuts || []).forEach(([c0]) => {
            let x = tlX(tlTimeOfRaw(c, c0));
            ctx.fillStyle = '#ef5a5f'; ctx.fillRect(x - 1, wTop, 2, bot - wTop);
            ctx.beginPath(); ctx.moveTo(x - 6, wTop); ctx.lineTo(x + 6, wTop); ctx.lineTo(x, wTop + 8); ctx.fill();
        });
        // ручки краёв
        [x0, x1].forEach(x => {
            ctx.fillStyle = C.text; ctx.fillRect(x - 1, top, 2, laneH);
            if (x1 - x0 < 40) return;
            let hh = Math.min(38, laneH * 0.45), hw = multi ? 10 : 15;
            round(x - hw / 2, mid - hh / 2, hw, hh, hw / 2);
            ctx.fillStyle = C.bg;
            if (!multi) [-2.5, 1].forEach(d => ctx.fillRect(x + d, mid - 7, 1.5, 14));
        });
        ctx.globalAlpha = 1;
    });
    if (ttsEd.cur.t != null) {                                                 // курсор вставки (Ctrl+V)
        let r = lanes ? tlLaneRect(ttsEd.cur.lane) : { top: TTS_ED_RULER, h: H - TTS_ED_RULER };
        ctx.fillStyle = C.a; ctx.fillRect(tlX(ttsEd.cur.t) - 0.5, r.top, 1, r.h);
    }
    if (ttsEd.sel) {
        let c = ttsEd.clips[ttsEd.sel.k], a = Math.max(c.pos, Math.min(ttsEd.sel.t0, ttsEd.sel.t1)), b = Math.min(c.pos + tlLen(c), Math.max(ttsEd.sel.t0, ttsEd.sel.t1)), ln = tlLane(ttsEd.sel.k);
        ctx.fillStyle = 'rgba(122, 162, 255, .28)'; ctx.fillRect(tlX(a), ln.top, tlX(b) - tlX(a), ln.h);
        ctx.fillStyle = '#7aa2ff';                                             // края выделения — тянуть мышью
        [a, b].forEach(t => { ctx.fillRect(tlX(t) - 1, ln.top, 2, ln.h); ctx.fillRect(tlX(t) - 4, ln.top, 8, 6); ctx.fillRect(tlX(t) - 4, ln.top + ln.h - 6, 8, 6); });
    }
    if (play != null) { let x = tlX(play); ctx.fillStyle = C.text; ctx.fillRect(x - 1, 10, 2, H); ctx.beginPath(); ctx.arc(x, 13, 6, 0, 7); ctx.fill(); }
    let time = stEl('ttsEdTime');
    if (time) {
        let cuts = ttsEd.clips.reduce((acc, c) => acc + (c.cuts || []).length, 0), tk = ((tts.takes[ttsEd.i] || {}).tempo) || 1, sec = (tlTotal() - base) / 1000, f = v => v.toFixed(2).replace('.', ',');
        time.innerText = `${f(sec)} с${Math.abs(tk - 1) > 0.004 ? ` · в темпе ${f(sec / tk)} с` : ''}${ttsEd.clips.length > 1 ? ` · клипов ${ttsEd.clips.length}` : ''}${cuts ? ` · вырезов ${cuts}` : ''}${ttsEd.audacity ? ' · правлен в Audacity' : ''}`;
    }
    let cut = stEl('ttsEdCutBtn');
    if (cut) cut.disabled = !ttsEd.sel;
    ttsEdBilBtns();
    ttsEdHistButtons();
}

// ---------- голос во время записи ----------
const stLevel = { db: -90, v: 0, raf: 0, bars: Array.from({ length: 96 }, (_, i) => ({ d: Math.abs(i - 47.5) / 48, h: 0, k: Math.random() })) };
function stLevelRun() {
    if (stLevel.raf) return;
    let step = now => {
        let cv = stEl('stLevel'), on = ttsRec.on && !stIsCut() && isShown('stage4-tts');
        let want = on ? Math.max(0, Math.min(1, (stLevel.db + 52) / 44)) : 0;
        stLevel.v += (want - stLevel.v) * 0.2;
        let W = cv.clientWidth, H = cv.clientHeight, dpr = window.devicePixelRatio || 1;
        if (W && H) {
            if (cv.width !== Math.round(W * dpr)) cv.width = Math.round(W * dpr);
            if (cv.height !== Math.round(H * dpr)) cv.height = Math.round(H * dpr);
            let ctx = cv.getContext('2d'), C = stInk(), n = stLevel.bars.length, x = (W - n * 8) / 2, hot = stLevel.db > -3;
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
            let g = ctx.createLinearGradient(0, 0, 0, H); g.addColorStop(0, hot ? '#ef5a5f' : C.a); g.addColorStop(1, hot ? '#ef5a5f' : C.b);
            ctx.fillStyle = g;
            stLevel.bars.forEach((b, i) => {
                let wave = 0.45 + 0.55 * Math.abs(Math.sin(now / 190 + i * 0.55 + b.k * 5));
                b.h += (stLevel.v * wave * (1 - b.d) ** 1.1 - b.h) * 0.35;
                let h = Math.max(4, b.h * H);
                ctx.globalAlpha = (on ? 1 : 0.35) * (1 - 0.75 * b.d);
                ctx.beginPath(); ctx.roundRect(x + i * 8, (H - h) / 2, 4, h, 2); ctx.fill();
            });
        }
        stLevel.raf = on && motionOK() || stLevel.v > 0.01 ? requestAnimationFrame(step) : 0;
    };
    stLevel.raf = requestAnimationFrame(step);
}
window.addEventListener('resize', () => { if (!isShown('stage4-tts')) return; stLevelRun(); ttsEditorDraw(); });      // и смена темы
