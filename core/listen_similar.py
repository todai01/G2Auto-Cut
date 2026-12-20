"""Прослушка: похожие фамилии в таблице — та же фамилия в другом написании / на другом языке
(«Мырзагазы» · «Мырзағазы» · «Мирзагазы», «Умит» · «Үмит»). Для каждой — процент совпадения,
прослушка в фразе (начало → вариант → конец), синтез; «Сохранить все версии» — оригинал и все варианты разом."""
import os
import re
from difflib import SequenceMatcher

from core.listen_mode import listen_norm

# Казахские буквы → близкие русские; гласные, которые пишут по-разному, — к одной
_FOLD = str.maketrans({'ә': 'а', 'ғ': 'г', 'қ': 'к', 'ң': 'н', 'ө': 'о', 'ұ': 'у', 'ү': 'у', 'һ': 'х', 'і': 'и',
                       'ы': 'и', 'й': 'и', 'э': 'е', 'ё': 'е', 'ъ': None, 'ь': None})
SIMILAR_MIN = 0.8          # порог по «сложенному» написанию
SIMILAR_MAX = 8            # сколько показывать


def listen_fold(name):
    """Написание без различий языка: «Мырзағазы» и «Мирзагазы» → «мирзагази»; двойные буквы — одной."""
    s = listen_norm(name).translate(_FOLD)
    s = re.sub(r'[^a-zа-я]', '', s)
    return re.sub(r'(.)\1+', r'\1', s)


def listen_similar_pct(a, b):
    """Процент совпадения написаний как есть (без регистра): «Умит» / «Үмит» — 75, «Мырзагазы» / «Мырзағазы» — 89."""
    a, b = listen_norm(a), listen_norm(b)
    return round(100 * SequenceMatcher(None, a, b).ratio()) if a and b else 0


def listen_similar_find(name, names, skip=None):
    """Похожие на name среди names (список названий): [(индекс, процент)] — от самых похожих.
    Своё же название (то же написание) и skip — мимо."""
    key, f = listen_norm(name), listen_fold(name)
    if not f:
        return []
    out = []
    for j, other in enumerate(names):
        if j == skip:
            continue
        k2 = listen_norm(other)
        if not k2 or k2 == key:
            continue
        g = listen_fold(other)
        if abs(len(g) - len(f)) > 3 or (g[:1] != f[:1] and g[1:2] != f[1:2]):
            continue
        sm = SequenceMatcher(None, f, g)
        if sm.real_quick_ratio() < SIMILAR_MIN or sm.quick_ratio() < SIMILAR_MIN:
            continue
        r = sm.ratio()
        if r >= SIMILAR_MIN:
            out.append((j, r, listen_similar_pct(name, other)))
    out.sort(key=lambda x: (-x[1], -x[2]))
    return [(j, pct) for j, _r, pct in out[:SIMILAR_MAX]]


class ListenSimilarMixin:
    def listen_similar(self, k=None):
        """Похожие фамилии строки k (по умолчанию — текущей) в том же виде таблицы (RU / KZ / УНИВ)."""
        ls = self._ls()
        rows = ls["rows"]
        if not rows:
            return {"k": None, "items": []}
        k = ls["pos"] if k is None else max(0, min(int(k), len(rows) - 1))
        hits = listen_similar_find(rows[k]["name"], [r["name"] for r in rows], skip=k)
        items = []
        for j, pct in hits:
            r = rows[j]
            s = ls["synth"].get(j) or {}
            items.append({"k": j, "name": r["name"], "pct": pct, "path": r["path"], "file": os.path.basename(r["path"]) if r["path"] else None,
                          "done": bool(r["path"]) and os.path.exists(self._listen_meta(r["path"])), "synth": s.get("status")})
        return {"k": k, "name": rows[k]["name"], "items": items}

    def _listen_similar_audio(self, j):
        ls = self._ls()
        s = ls["synth"].get(j) or {}
        if s.get("status") == 'ready' and os.path.exists(s.get("file") or ''):
            return s["file"]
        p = ls["rows"][j]["path"]
        return p if p and os.path.exists(p) else None

    def listen_similar_play(self, j):
        """Вариант в фразе: начало → вариант (готовый синтез, иначе его запись) → конец."""
        ls = self._ls()
        j = int(j)
        if not (0 <= j < len(ls["rows"])):
            return {"error": "Нет такой строки."}
        a = self._listen_similar_audio(j)
        if not a:
            return {"error": f"У «{ls['rows'][j]['name']}» нет ни записи, ни синтеза — сначала «Синтез»."}
        return self.listen_play(var={"path": a})

    def listen_similar_synth(self, j, k=None, ref=None, lang=None):
        """Синтез варианта j. Голос «по образцу» — эталон — запись оригинала k (с правкой на экране), его текст — название оригинала."""
        ls = self._ls()
        j = int(j)
        if not (0 <= j < len(ls["rows"])):
            return {"error": "Нет такой строки."}
        k = ls["pos"] if k is None else int(k)
        if ref is None and 0 <= k < len(ls["rows"]) and ls["rows"][k]["path"]:
            ref = {"path": ls["rows"][k]["path"]}
        if ref is not None and 0 <= k < len(ls["rows"]):
            ref = {**ref, "text": ls["rows"][k]["name"]}
        return self.listen_synth(j, ls["rows"][j]["name"], lang, take=False, ref=ref, front=True)

    def listen_similar_save(self, ids):
        """«Сохранить все версии»: каждый вариант — готовый синтез встаёт на место записи этой фамилии (прежняя запись —
        в «_до_правок») и отмечается сохранённым; есть запись без синтеза — отмечается сохранённой как есть.
        Нет ни записи, ни синтеза — пропуск (в ответе). Оригинал сохраняет обычное «Сохранить» (JS — перед этим вызовом)."""
        ls = self._ls()
        saved, skipped, errors = [], [], []
        self.player.stop()
        for j in [int(x) for x in ids or []]:
            if not (0 <= j < len(ls["rows"])):
                continue
            name = ls["rows"][j]["name"]
            s = ls["synth"].get(j) or {}
            if s.get("status") == 'busy':
                skipped.append(f"{name} — синтез ещё идёт")
                continue
            if s.get("status") == 'ready':
                r = self.listen_synth_take(j, stop=False)
                if r.get("error"):
                    errors.append(f"{name}: {r['error']}")
                    continue
                path = r["path"]
            else:
                path = ls["rows"][j]["path"]
                if not path or not os.path.exists(path):
                    skipped.append(f"{name} — нет ни записи, ни синтеза")
                    continue
            r = self.listen_mark_done(path, light=True)
            if r.get("error"):
                errors.append(f"{name}: {r['error']}")
            else:
                saved.append(name)
        return {"ok": True, "saved": saved, "skipped": skipped, "errors": errors, "state": self.listen_state()}
