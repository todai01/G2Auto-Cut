"""Аудит кусков сумм («Разбор записи сумм» → вкладка «Аудит»): каких сумм не хватает и быстрый плеер по классам.

Что нужно — по таблице (все числа каждого класса, которые в ней встречаются), нет таблицы — стандартный набор (1–100 млн, 1–99 тыс,
100…900, 100…900 тыс, 1–100 тенге). Что есть — куски разбора («1 - 100 млн/52.wav» …); поправленный («Финал») стоит вместо сырого, как в сборках.
Плеер: каждый класс списком — число, название файла, число словами, откуда файл (сырой / «Финал»): на слух видно, то ли аудио стоит под названием."""
import os
import wave

from core.raw_sums import RS_CAT_DIRS, RS_DATE_CATS, RS_MONTHS, rs_date_key, rs_final_dir, rs_final_dirs, rs_find_sum_dirs, rs_sum_files

AUD_DATE_LABEL = {'day': 'дни', 'month': 'месяцы', 'year': 'годы'}

AUD_ZERO = 'tenge0'                              # особый класс «0 тенге и тенге»: 0 — «ноль тенге» (0.wav), 1 — просто слово «тенге» (тенге.wav)
AUD_CATS = ('million', 'hundred', 'thousand', 'hundred_thousand', 'tenge', AUD_ZERO)
AUD_LABEL = {'million': 'млн', 'hundred': 'сотни', 'thousand': 'тыс', 'hundred_thousand': 'сот. тыс', 'tenge': 'тенге', AUD_ZERO: '0 тенге'}
AUD_STD = {'million': range(1, 101), 'hundred': range(100, 1000, 100), 'thousand': range(1, 100),
           'hundred_thousand': range(100, 1000, 100), 'tenge': range(1, 101)}
AUD_ZERO_FILES = {0: ('0.wav', 'ноль тенге.wav'), 1: ('тенге.wav',)}     # имена файлов; поиск без учёта регистра: «Финал» (тенге), папка тенге, корень папки кусков


def aud_expected(tdata):
    """{класс: {числа}} — что нужно по таблице; таблицы нет (или в ней нет сумм) — стандартный набор."""
    out = {}
    for ph in (tdata or {}).get("phrases", []):
        for c in ph.get("cells", []):
            cat = c.get("cat")
            if c.get("num", True) and cat and cat[0] in AUD_LABEL:
                out.setdefault(cat[0], set()).add(int(cat[1]))
            elif c.get("num", True) and cat and cat[0] in RS_DATE_CATS:     # даты — по блокам таблицы: «DATE_FIRST|day»
                out.setdefault(rs_date_key(c.get("group"), cat[0]), set()).add(int(cat[1]))
    res = out or {c: set(r) for c, r in AUD_STD.items()}
    if "tenge" in res:
        res["tenge"] = {n for n in res["tenge"] if n != 0}        # 0 — в отдельном классе «0 тенге»
    if any(c in AUD_STD for c in res):                            # «ноль тенге» и «тенге» нужны всегда, если в таблице есть суммы
        res[AUD_ZERO] = set(AUD_ZERO_FILES)
    return res


def aud_label(cat):
    if '|' in str(cat):
        g, cl = str(cat).split('|', 1)
        return f'{g} · {AUD_DATE_LABEL.get(cl, cl)}'
    return AUD_LABEL.get(cat, cat)


def aud_cats(keys):
    """Порядок классов: суммы, «0 тенге», потом даты по блокам (дни, месяцы, годы)."""
    keys = list(dict.fromkeys(keys))                    # порядок блоков — как в таблице (первое появление)
    groups = list(dict.fromkeys(str(k).split('|')[0] for k in keys if '|' in str(k)))
    dates = sorted((k for k in keys if '|' in str(k)),
                   key=lambda k: (groups.index(k.split('|')[0]), RS_DATE_CATS.index(k.split('|')[1]) if k.split('|')[1] in RS_DATE_CATS else 9))
    return [c for c in AUD_CATS if c in keys] + dates


def aud_words(cat, n):
    """Число словами с классом: 52 млн → «пятьдесят два миллиона», 21 тыс → «двадцать одна тысяча»."""
    from core.num_words import ru_day_genitive, ru_plural, ru_words, ru_year_genitive
    cl = str(cat).split('|', 1)[1] if '|' in str(cat) else cat
    if cl == 'day':
        return ru_day_genitive(n).replace('ё', 'е')
    if cl == 'month':
        return RS_MONTHS[n - 1] if 1 <= n <= 12 else str(n)
    if cl == 'year':
        return ru_year_genitive(n)
    if cat == 'million':
        return f'{ru_words(n)} {ru_plural(n, "миллион", "миллиона", "миллионов")}'
    if cat == 'thousand':
        return f'{ru_words(n, fem=True)} {ru_plural(n, "тысяча", "тысячи", "тысяч")}'
    if cat == 'hundred_thousand':
        return f'{ru_words(n)} тысяч'
    if cat == AUD_ZERO:
        return 'ноль тенге' if n == 0 else 'тенге'
    if cat == 'tenge':
        return f'{ru_words(n, fem=True)} тенге'
    return ru_words(n)


def aud_dur(path):
    """Длина wav в секундах (по заголовку) или None."""
    try:
        with wave.open(path, 'rb') as w:
            return round(w.getnframes() / float(w.getframerate()), 2)
    except Exception:
        return None


class RsumAuditMixin:
    """Вкладка «Аудит» окна разбора сумм: недостающие суммы и плеер по классам."""

    def _aud_files(self):
        """{класс: {число: (путь, 'final' | 'raw')}} — как в сборках: «Финал» поверх сырых. Папка — та, что выбрана в окне разбора."""
        out = self._rsum().get("out")
        if not out or not os.path.isdir(out):
            return {}
        res = {c: {n: (p, 'raw') for n, p in d.items()} for c, d in rs_sum_files(rs_find_sum_dirs(out)).items()}
        fin = rs_sum_files(rs_final_dirs(out))
        for c, d in fin.items():
            res.setdefault(c, {}).update({n: (p, 'final') for n, p in d.items()})
        if 0 in res.get('tenge', {}):                                # «ноль тенге» (0.wav) — в класс «0 тенге»
            res.setdefault(AUD_ZERO, {})[0] = res['tenge'].pop(0)
        tg = rs_find_sum_dirs(out).get('tenge')
        dirs = [(os.path.join(rs_final_dir(out), RS_CAT_DIRS['tenge']), 'final'), (rs_final_dir(out), 'final'), (tg, 'raw'), (out, 'raw')]
        for k, names in AUD_ZERO_FILES.items():                      # «ноль тенге» и слово «тенге» — отдельными файлами; «Финал» важнее, потом папка тенге, потом корень
            have = res.get(AUD_ZERO, {}).get(k)
            if have and have[1] == 'final':
                continue
            for d, src in dirs:
                try:
                    low = {f.lower(): f for f in os.listdir(d)} if d else {}
                except OSError:
                    continue
                hit = next((low[n.lower()] for n in names if n.lower() in low), None)
                if hit:
                    res.setdefault(AUD_ZERO, {})[k] = (os.path.join(d, hit), src)
                    break
        return res

    def rsum_audit(self):
        """Что нужно, что есть, чего нет — по классам, со списком для плеера."""
        st = self._rsum()
        if not st.get("out") or not os.path.isdir(st["out"]):
            return {"error": "Куски ещё не нарезаны: выберите запись и таблицу на вкладке «Разбор» (или укажите готовую папку кусков)."}
        need, have = aud_expected(st.get("tdata")), self._aud_files()
        try:
            auto = self._auto_pieces()                                     # автопринятые («Принять всё подрезанное») — метка «авто», X возвращает
        except Exception:
            auto = set()
        from core.rsum_synth import rsum_synth_marks
        synth = rsum_synth_marks(st["out"])                               # синтезированные куски дат — метка «синтез»
        classes, miss_total, have_total, date_miss = [], 0, 0, 0
        for cat in aud_cats(list(need) + list(have)):
            want, got = need.get(cat, set()), have.get(cat, {})
            if not want and not got:
                continue
            if '|' in str(cat) and not want:                # даты: класса нет в таблице (дни / месяцы DATE_END — общие с DATE_FIRST)
                continue
            nums = sorted(want | set(got), key=(lambda n: n) if cat == AUD_ZERO else (lambda n: (n == 0, n)))
            items = []
            for n in nums:
                it = {"n": n, "words": aud_words(cat, n), "miss": n not in got, "extra": n not in want}
                if cat == AUD_ZERO:
                    it["label"] = '0' if n == 0 else 'тенге'     # в списке вместо числа
                if n in got:
                    p, src = got[n]
                    it.update({"name": os.path.basename(p), "src": src, "dur": aud_dur(p), "auto": src == 'final' and (cat, n) in auto,
                               "synth": src == 'raw' and (cat, n) in synth})
                items.append(it)
            missing = [n for n in sorted(want) if n not in got]
            have_total += len([n for n in want if n in got])
            miss_total += len(missing)
            if '|' in str(cat):
                date_miss += len(missing)
            classes.append({"cat": cat, "label": aud_label(cat), "need": len(want), "have": len([n for n in want if n in got]),
                            "missing": missing, "extra": [n for n in sorted(got) if n not in want],
                            "final": len([1 for n in got if got[n][1] == 'final']), "items": items})
        return {"ok": True, "out": st["out"], "from_table": bool(st.get("tdata")), "classes": classes,
                "missing_total": miss_total, "have_total": have_total, "date_missing": date_miss}

    def rsum_audit_play(self, cat, n):
        """Сыграть кусок класса cat с числом n (тот, что стоит в сборках: «Финал» или сырой)."""
        got = (self._aud_files().get(str(cat)) or {}).get(int(n))
        if not got or not os.path.exists(got[0]):
            return {"error": "Файла нет."}
        self.player.stop()
        self.player.play(got[0])
        return {"ok": True, "name": os.path.basename(got[0]), "src": got[1], "dur": aud_dur(got[0])}

    def rsum_audit_stop(self):
        try:
            self.player.stop()
        except Exception:
            pass
        return {"ok": True}
