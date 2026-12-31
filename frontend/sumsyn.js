// ===== Студия → «Суммы» → «Синтез»: ярусы суммы по очереди (core/listen_sums.py) =====
// Рабочий экран — тот же, что в Прослушке (#stage5-listen переезжает сюда на время работы, listen.js): R — синтез, Enter — сохранить
// и дальше. Здесь только своё: начальная фраза, папка, полоса ярусов и что звучит вокруг.
const sumSyn = { st: null, setup: false, home: null };
const sumSynOn = () => !!sumSyn.home;
const SUM_NAMES = { million: 'Миллионы', hundred: 'Сотни', thousand: 'Тысячи', tenge: 'Тенге', hundred_thousand: 'Сотни тысяч' };

function sumSynMount() {
    if (sumSyn.home) return;
    let el = lEl('stage5-listen');
    sumSyn.home = document.createComment('stage5-listen');
    el.replaceWith(sumSyn.home);
    lEl('sumSynHost').append(el);
    el.style.display = 'flex';
}
function sumSynUnmount() {
    if (!sumSyn.home) return;
    let el = lEl('stage5-listen');
    listenAutoSet(false); listenStopHead();
    el.style.display = 'none';
    sumSyn.home.replaceWith(el);
    sumSyn.home = null; lEd = null; lAsm = {}; lTarget = 'var';
    pywebview.api.lsum_close().then(s => { LS = s; });
}
// Уйти с вкладки: правка не сохранена — спросить
async function sumSynLeave() { return !sumSynOn() || await listenLeave(); }

async function sumSynShow() {
    let lang = null; try { lang = localStorage.getItem('gvox_sumsyn_lang'); } catch (e) {}
    let s = sumSyn.st = await pywebview.api.lsum_state(lang);
    if (s.start && s.start.ok && !sumSyn.setup) await sumSynOpen(s.lang, s.cat);
    else sumSynRender();
}
async function sumSynOpen(lang, cat) {
    if (!(await sumSynLeave())) return;
    if (lSaving) await lSaving;                                  // первое значение яруса звучит в следующем — дождаться записи файла
    listenStopHead();
    let r = await pywebview.api.lsum_open(lang, cat || null);
    if (!r || r.error) { showBeautifulAlert('⚠️ ' + escapeHtml(r && r.error || 'Не получилось')); return; }
    sumSyn.setup = false; sumSyn.st = r.sum;
    if (!stSumsOn()) return;
    LS = r.state; lEd = null; lAsm = {}; lTarget = 'var';
    try { let c = localStorage.getItem('gvox_listen_ctx'); if (c && +c !== LS.ctx_ms) { LS.ctx_ms = +c; pywebview.api.listen_set(null, null, null, +c); } } catch (e) {}
    lEl('listenFilter').value = '';
    sumSynMount();
    sumSynRender();
    listenRender();
    await listenLoadEditor();
}
async function sumSynLang(lang) {
    if (sumSyn.st && sumSyn.st.lang === lang || !(await sumSynLeave())) return;
    try { localStorage.setItem('gvox_sumsyn_lang', lang); } catch (e) {}
    sumSynUnmount(); sumSyn.setup = false;
    await sumSynShow();
}
async function sumSynSetup(on) {
    if (on) { if (!(await sumSynLeave())) return; sumSynUnmount(); sumSyn.setup = true; sumSyn.st = await pywebview.api.lsum_state(sumSyn.st.lang); sumSynRender(); }
    else await sumSynOpen(sumSyn.st.lang, sumSyn.st.cat);
}
async function sumSynSet(what, value, text) {
    let r = await pywebview.api.lsum_set(sumSyn.st.lang, what, value || null, text || null);
    if (!r || r.error) { if (r && r.error !== 'cancel') showBeautifulAlert('⚠️ ' + escapeHtml(r.error)); return; }
    sumSyn.st = r; sumSynRender();
}
async function sumSynFile(what) {
    let r = await pywebview.api.lsum_set(sumSyn.st.lang, what, 'pick');
    if (!r || r.error) return;
    let ok = await showBeautifulConfirm(`<b>${what === 'start' ? 'Начальная' : 'Конечная'} фраза</b><br><br><span class="tts-dim">${escapeHtml(r.path.split(/[\\/]/).pop())}</span><br>`
        + 'Что в ней сказано — слово в слово:<br><br><textarea id="sumSynText" rows="3" style="width:100%"></textarea>', 'Сохранить', 'Отмена');
    if (ok) await sumSynSet(what, r.path, (lEl('sumSynText') || {}).value || '');
}

// Всё в ярусе сохранено — следующий, где ещё есть работа
async function sumSynDone() {
    if (lSaving) await lSaving;
    let s = sumSyn.st = await pywebview.api.lsum_state(sumSyn.st.lang), at = s.stages.findIndex(x => x.cat === s.cat),
        next = [...s.stages.slice(at + 1), ...s.stages.slice(0, at + 1)].find(x => x.done < x.n);
    if (!next) { sumSynRender(); showToast('Все ярусы суммы сохранены — во фразах с суммой уже звучат они', 7000); return; }
    showToast(`${SUM_NAMES[s.cat]} готовы → ${SUM_NAMES[next.cat].toLowerCase()}`, 5000);
    await sumSynOpen(s.lang, next.cat);
}
function sumSynCount() {
    let s = sumSyn.st, x = s && s.stages.find(q => q.cat === s.cat);
    if (!x || !sumSynOn()) return;
    let done = LS.rows.filter(r => r.done).length;
    if (done !== x.done) { x.done = done; sumSynRender(); }
}
function sumSynEvent(p) {                                        // «сто» после миллионов синтезировалось — собрать начало / конец заново
    if (!sumSynOn() || !p.state) return;
    let pos = LS.pos; LS = p.state; LS.pos = pos;
    sumSyn.st = p.sum;
    sumSynRender(); listenRender(true); lAsm = {}; listenAsmEnsure();
}

function sumSynRender() {
    let s = sumSyn.st, box = lEl('sumSyn');
    if (!s || !box) return;
    let langs = `<span class="listen-lang listen-lang--sm">${['ru', 'kz'].map(l => `<button type="button" class="${s.lang === l ? 'is-on' : ''}" onclick="sumSynLang('${l}')">${l.toUpperCase()}</button>`).join('')}</span>`;
    if (sumSynOn()) {
        let a = s.around || {}, cut = (t, n) => t.length > n ? '…' + t.slice(-n) : t;
        box.innerHTML = `<div class="ss-bar">${langs}<div class="ss-stages">${s.stages.map(x => `<button type="button" class="${x.cat === s.cat ? 'is-on' : ''} ${x.done >= x.n ? 'is-ok' : ''}" onclick="sumSynOpen('${s.lang}', '${x.cat}')"
                style="--p:${x.done / x.n}">${x.label}<b>${x.done >= x.n ? '✓' : `${x.done}/${x.n}`}</b></button>`).join('')}</div>
            <button type="button" class="st-b" onclick="sumSynSetup(true)">Фраза и папка…</button></div>
            <div class="ss-ctx" title="Так звучит: до и после яруса — первые готовые значения">${escapeHtml(cut(a.before || '', 90))} <b id="ssNow">${escapeHtml((lRow() || {}).name || '')}</b> ${escapeHtml(a.after || '')}</div>`;
        return;
    }
    let tile = (what, title, x, empty, run) => `<div class="rsum-file ${x && x.ok !== false ? 'is-set' : ''}" role="button" tabindex="0" onclick="${run}" title="${escapeHtml(x ? x.text || x.name : empty)}">
        <span class="rsum-file__txt"><i>${title}</i><b>${x ? escapeHtml(x.name) + (x.ok === false ? ' <small>записи нет</small>' : '') : `<span class="rsum-file__empty">${empty}</span>`}</b></span>
        ${what === 'end' && x ? `<button type="button" class="rsum-file__x" title="Убрать" onclick="event.stopPropagation(); sumSynSet('end')">✕</button>` : ''}</div>`;
    box.innerHTML = `<div class="ss-bar">${langs}</div>
        <div class="ss-setup">
            <h2>Синтез сумм по ярусам</h2>
            <p>Голос берётся из начальной фразы. Сначала миллионы, потом сотни, тысячи и тенге: каждый ярус звучит между соседними.</p>
            ${s.phrases.length ? `<div class="ss-phr">${s.phrases.map(o => `<button type="button" class="${s.start && s.start.name === o.name ? 'is-on' : ''}" ${o.ready ? '' : 'disabled'} onclick="sumSynSet('start', ${jsAttr(o.name)})">
                <span>${escapeHtml(o.text)} <i>сумма</i> ${o.end ? escapeHtml(o.end.text) : ''}</span><small>${escapeHtml(o.name)}${o.ready ? '' : ' · нет записи'}</small></button>`).join('')}</div>` : ''}
            <div class="rsum-files">${tile('start', 'Начальная фраза', s.start, 'Файл и его текст', "sumSynFile('start')")}
                ${tile('end', 'Конечная фраза', s.end, 'Необязательно', "sumSynFile('end')")}
                ${tile('out', 'Папка кусков', s.out && { name: s.out_name, text: s.out }, 'Куда складывать', "sumSynSet('out')")}</div>
            <button type="button" class="st-b ss-go" ${s.start && s.start.ok && s.out ? '' : 'disabled'} onclick="sumSynSetup(false)">${s.stages.some(x => x.done) ? 'Продолжить' : 'Начать с миллионов'}</button>
        </div>`;
}
