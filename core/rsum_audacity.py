"""«В Audacity» в окне «Разбор записи сумм»: новый проект из трёх дорожек — «Сырая запись» (исходник целиком, как есть),
«Сборка» (start и end — рабочее место) и «Обмен» (первая сборка для срезки). Дальше — `core/rsum_asm.py` (сохранить сборку → следующая).
Ничего больше в проект не добавляется: куски сумм лежат в папке, в Audacity их брать не нужно."""
import json
import os
import time

from core.rsum_asm import TRACK_DESK, TRACK_RAW, TRACK_XCHG


def aud_project_path(out):
    base = os.path.join(out, 'Суммы в Audacity')
    p, n = base + '.aup3', 1
    while os.path.exists(p):
        n += 1
        p = f'{base} {n}.aup3'
    return p


class RsumAudacityMixin:
    """«В Audacity» в окне «Разбор записи сумм»."""

    def _aud_tracks_n(self):
        r = self.audacity.send_command('GetInfo: Type=Tracks Format=JSON')
        try:
            return len(json.loads(r[r.find('['):r.rfind(']') + 1]))
        except Exception:
            return None

    def _aud_import(self, path):
        """Импорт файла — номер новой дорожки (ждём, пока Audacity её добавит)."""
        before = self._aud_tracks_n() or 0
        self.audacity.send_command('SelectNone:')
        self.audacity.send_command(f'Import2: Filename="{os.path.abspath(path).replace(chr(92), "/")}"')
        for _ in range(50):
            n = self._aud_tracks_n()
            if n is not None and n > before:
                return n - 1
            time.sleep(0.1)
        return before

    def _aud_info(self, what):
        """GetInfo в виде списка (JSON) или None."""
        try:
            r = self.audacity.send_command(f'GetInfo: Type={what} Format=JSON')
            return json.loads(r[r.find('['):r.rfind(']') + 1])
        except Exception:
            return None

    def rsum_to_audacity(self):
        st = self._rsum()
        out = st.get("out") if st.get("out") and os.path.isdir(st["out"]) else None
        if not out or not st.get("tdata"):
            return {"error": "Нужны разобранные куски и таблица: сначала «Разобрать» (или укажите готовую папку кусков)."}
        if not self._ensure_audacity_ready():
            return {"error": "Audacity не отвечает. Откройте его вручную и нажмите ещё раз."}
        self._asm_pin_set()                                  # этот проект Audacity привязан к выбранной сейчас записи (окно можно переключить на другую)
        self.player.stop()
        a = self.audacity
        # новый чистый проект — открытые в Audacity не трогаем; команды дальше идут в новое (активное) окно
        a.send_command('New:')
        for _ in range(50):
            if self._aud_tracks_n() == 0:
                break
            time.sleep(0.1)
        else:
            return {"error": "Audacity не открыл новый проект (команда «New»). Открытые проекты не тронуты — "
                             "откройте в Audacity «Файл → Создать» и нажмите ещё раз."}
        if self._loop_logic() == 2:
            r, pieces = self._l2_pick()
        else:
            r, pieces = self._loop_pick(set(self._loop_load().get("done", [])))
        if r is not None:                                   # частота проекта — как у кусков сборки
            try:
                from pydub import AudioSegment
                a.send_command(f'SetProject: Rate={AudioSegment.from_file(pieces[0][2]).frame_rate}')
            except Exception:
                pass
        raw = st.get("audio")
        try:                                                # есть время сборок — на дорожке 1 будет кусок записи текущей сборки, а не вся запись
            if self._loop_logic() == 2 and r is not None:   # логика 2: r — число N, строка таблицы «N тысяч»
                from core.rsum_asm import l2_is_row
                ph_ = (st.get("tdata") or {}).get("phrases", [])
                r2 = next((k for k, ph in enumerate(ph_) if l2_is_row(ph) and any((c.get("cat") or [None, None])[1] == r for c in ph["cells"])), None)
                per_row = self._raw_row_ok(r2)
            else:
                per_row = r is not None and self._raw_row_ok(r)
        except Exception:
            per_row = False
        if per_row:
            a.send_command('NewMonoTrack:')
            a.send_command(f'SetTrack: Track={self._aud_tracks_n() - 1} Name="{TRACK_RAW}"')
        elif raw and os.path.exists(raw):                   # 1 — исходник как есть (не перекодируем)
            idx = self._aud_import(raw)
            a.send_command(f'SetTrack: Track={idx} Name="{TRACK_RAW}"')
        else:
            a.send_command('NewMonoTrack:')
            a.send_command(f'SetTrack: Track={self._aud_tracks_n() - 1} Name="{TRACK_RAW}"')
        warn, first = None, None
        try:
            self._loop_desk(create=True)                    # 2 — «Сборка»: start, затем end
            first = self.rsum_loop_prepare(create=True)     # 3 — «Обмен»: первая сборка
            if first.get("error"):
                warn, first = first["error"], None
            elif first.get("finished"):
                warn, first = first["message"], None
            elif first.get("warn"):
                warn = first["warn"]
        except Exception as e:
            warn = str(e)
        if TRACK_XCHG not in [str(x.get("name", '')) for x in (self._aud_info('Tracks') or []) if isinstance(x, dict)]:
            a.send_command('NewMonoTrack:')                 # сборок пока нет — пустой «Обмен», чтобы дорожек было три
            a.send_command(f'SetTrack: Track={self._aud_tracks_n() - 1} Name="{TRACK_XCHG}"')
        a.send_command('SelectNone:')
        a.send_command('SelectTime: Start=0 End=20 RelativeTo=ProjectStart')
        a.send_command('ZoomSel:')
        a.send_command('SelectNone:')
        project = aud_project_path(out)
        a.send_command(f'SaveProject2: Filename="{project.replace(chr(92), "/")}"')
        for _ in range(30):
            if os.path.exists(project):
                break
            time.sleep(0.1)
        else:
            warn = ((warn + ' ') if warn else '') + 'Файл .aup3 не появился — сохраните проект в Audacity вручную (Ctrl+S).'
            project = None
        if hasattr(self, 'get_audacity_windows'):
            try:
                w = self.get_audacity_windows()
                if w:
                    self._force_foreground(w[0]['hwnd'])
            except Exception:
                pass
        if st.get("run"):
            warn = ((warn + ' ') if warn else '') + 'Разбор ещё идёт: в сборки попадут только строки, у которых все куски уже нарезаны.'
        return {"ok": True, "project": project, "warn": warn, "first": first, "running": bool(st.get("run")),
                "tracks": [TRACK_RAW, TRACK_DESK, TRACK_XCHG]}
