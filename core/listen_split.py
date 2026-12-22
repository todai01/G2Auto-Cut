"""Прослушка: «Разделить таблицу» — части на сотрудников. Похожие фамилии («Умит» · «Үмит», «Мырзагазы» · «Мырзағазы») —
всегда в одной части: иначе блок «Похожие фамилии» их не найдёт (он ищет только в открытой таблице).
Исходная таблица не трогается; части — новые файлы в новой папке."""
import os
from difflib import SequenceMatcher

import numpy as np
import webview

from core.listen_mode import listen_norm
from core.listen_similar import SIMILAR_MIN, listen_fold

SPLIT_MAX = 50             # больше частей не делаем
SPLIT_KEEP = 10            # группа до стольких строк не разрывается никогда


def listen_similar_links(names):
    """Пары похожих строк — по тому же правилу, что «Похожие фамилии»: [(i, j, сходство 0,8…1)].
    Одинаковые «сложенные» написания — цепочкой со сходством 1."""
    first, links = {}, []
    for i, n in enumerate(names):
        for key in {('=', listen_norm(n)), ('~', listen_fold(n))}:
            if key[1]:
                if key in first:
                    links.append((first[key], i, 1.0))
                else:
                    first[key] = i
    folds = sorted((k[1] for k in first if k[0] == '~'), key=len)
    if len(folds) < 2:
        return links
    chars = {c: x for x, c in enumerate(sorted(set(''.join(folds))))}
    cnt = np.zeros((len(folds), len(chars)), np.int16)
    for i, f in enumerate(folds):
        for c in f:
            cnt[i, chars[c]] += 1
    ln = np.array([len(f) for f in folds])
    c1 = np.array([chars[f[0]] for f in folds])
    c2 = np.array([chars[f[1]] if len(f) > 1 else -1 for f in folds])
    for i, f in enumerate(folds):
        end = int(np.searchsorted(ln, ln[i] + 3, 'right'))
        a = slice(i + 1, end)
        ok = (c1[a] == c1[i]) | (c2[a] == c2[i])
        js = np.nonzero(ok)[0] + i + 1
        if not len(js):
            continue
        common = np.minimum(cnt[js], cnt[i]).sum(1)                # больше этого совпасть не может — дешёвый отсев
        for j in js[2 * common >= SIMILAR_MIN * (ln[js] + ln[i]) - 1e-9]:
            r = SequenceMatcher(None, f, folds[j]).ratio()
            if r < SIMILAR_MIN:
                r = SequenceMatcher(None, folds[j], f).ratio()     # сходство зависит от порядка — смотрим оба
            if r >= SIMILAR_MIN:
                links.append((first[('~', f)], first[('~', folds[j])], r))
    return links


def _group(idx, links, cap=None):
    """Строки idx, связанные links, — группами. cap — группы не больше cap: сначала самые похожие пары,
    одинаковые по звучанию (сходство 1) соединяются всегда."""
    up, size = {i: i for i in idx}, dict.fromkeys(idx, 1)

    def root(i):
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    for i, j, r in sorted(links, key=lambda x: -x[2]):
        a, b = sorted((root(i), root(j)))
        if a != b and (cap is None or r >= 1 or size[a] + size[b] <= cap):
            up[b] = a
            size[a] += size[b]
    out = {}
    for i in sorted(idx):
        out.setdefault(root(i), []).append(i)
    return list(out.values())


def listen_split_rows(columns, n):
    """columns — названия строк по языкам ([ru…], [kz…]). → (части: списки номеров строк,
    пары, которые пришлось развести, — от самых похожих).
    Порядок таблицы сохраняется, части примерно равны. Цепочка похожих больше целой части
    («А» похожа на «Б», «Б» на «В»…) делится по самым слабым связям; одинаковые по звучанию не разводятся никогда."""
    total = len(columns[0])
    best = {}
    for c in columns:
        for i, j, r in listen_similar_links(c):
            k = (min(i, j), max(i, j))
            best[k] = max(r, best.get(k, 0))
    links = [(i, j, r) for (i, j), r in best.items()]
    cap = max(SPLIT_KEEP, total / n)
    groups = _group(range(total), links)
    of = {i: k for k, g in enumerate(groups) for i in g}
    inner = {}
    for x in links:
        inner.setdefault(of[x[0]], []).append(x)
    parts, at = [[] for _ in range(n)], 0
    for k, comp in enumerate(groups):
        for g in [comp] if len(comp) <= cap else _group(comp, inner[k], max(SPLIT_KEEP, cap / 2)):   # куски цепочки — подряд
            parts[min(n - 1, (2 * at + len(g)) * n // (2 * total))] += g
            at += len(g)
    parts = [sorted(p) for p in parts if p]
    where = {i: k for k, p in enumerate(parts) for i in p}
    return parts, [(i, j) for i, j, _r in sorted(links, key=lambda x: (-x[2], x[0], x[1])) if where[i] != where[j]]


class ListenSplitMixin:
    def listen_split_table(self, n, folder=None):
        """Открытая таблица → n новых файлов «<таблица> — часть k.xlsx» в новой папке «<таблица>_части» внутри выбранной."""
        import openpyxl
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter
        ls = self._ls()
        src, names = ls.get("table_src"), ls.get("table_names") or {}
        if not ls["table"] or not src or not names.get("ru"):
            return {"error": "Сначала откройте таблицу с фамилиями."}
        try:
            n = int(n)
        except (TypeError, ValueError):
            return {"error": "Введите число сотрудников."}
        total = len(names["ru"])
        if not 2 <= n <= min(SPLIT_MAX, total):
            return {"error": f"Число частей — от 2 до {min(SPLIT_MAX, total)}."}
        try:
            wb = openpyxl.load_workbook(ls["table"], read_only=True, data_only=True)
            grid = [list(r) for r in wb[src["sheet"]].iter_rows(values_only=True)]
            wb.close()
        except Exception as e:
            return {"error": f"Не удалось прочитать таблицу: {e}"}
        rows = src["rows"]
        cell = lambda v: str(v).strip() if v is not None else ''
        if len(rows) != total or rows[-1] >= len(grid) or any(names["ru"][k] not in map(cell, grid[r]) for k, r in enumerate(rows)):
            return {"error": "Файл таблицы изменился с тех пор, как его открыли, — откройте таблицу заново."}
        if folder is None:
            picked = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER, directory=os.path.dirname(ls["table"]))
            if not picked:
                return {"error": "cancel"}
            folder = picked if isinstance(picked, str) else picked[0]
        columns = [names["ru"]] + ([names["kz"]] if names.get("kz") and names["kz"] != names["ru"] else [])
        parts, torn = listen_split_rows(columns, n)
        stem = os.path.splitext(os.path.basename(ls["table"]))[0]
        out, k = os.path.join(folder, f"{stem}_части"), 2
        while os.path.exists(out):
            out, k = os.path.join(folder, f"{stem}_части_{k}"), k + 1
        head = [r for r in grid[:rows[0]]]                          # всё над первой фамилией — шапка, в каждую часть
        used = set(rows)
        lost = sum(1 for r in range(rows[0], len(grid)) if r not in used and any(cell(v) for v in grid[r]))
        try:
            os.makedirs(out)
            for p, idx in enumerate(parts, 1):
                nb = openpyxl.Workbook()
                ws = nb.active
                ws.title = src["sheet"]
                width = {}
                for r, line in enumerate(head + [grid[rows[i]] for i in idx], 1):
                    for c, v in enumerate(line, 1):
                        if v is None:
                            continue
                        x = ws.cell(r, c, v)
                        if isinstance(v, str):
                            x.data_type = 's'                       # «=…» из текста не должно стать формулой
                        if r <= len(head):
                            x.font = Font(bold=True)
                        width[c] = max(width.get(c, 8), min(60, len(str(v)) + 2))
                for c, w in width.items():
                    ws.column_dimensions[get_column_letter(c)].width = w
                nb.save(os.path.join(out, f"{stem} — часть {p}.xlsx"))
            if torn:
                with open(os.path.join(out, '_разошлись.txt'), 'w', encoding='utf-8') as f:
                    f.write('Похожие, попавшие в разные части (от самых похожих):\n'
                            + '\n'.join(f"{names['ru'][i]} — {names['ru'][j]}" for i, j in torn) + '\n')
        except OSError as e:
            return {"error": f"Не удалось записать части: {e}"}
        show = lambda i: names["ru"][i]
        return {"ok": True, "dir": out, "total": total, "parts": [len(p) for p in parts], "asked": n, "no_name": lost,
                "torn": len(torn), "torn_names": [f"{show(i)} — {show(j)}" for i, j in torn[:8]]}
