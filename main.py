import os
import subprocess
import sys


def _no_console_windows():
    """Windows: служебные консольные программы (ffmpeg/ffprobe — их зовёт
    pydub при каждом экспорте и прослушке, драйвер синтеза и т.п.) не
    показывают чёрное окно на долю секунды. Флаг CREATE_NO_WINDOW ставится
    всем запускам, где вызывающий сам флагов не задал; на окна обычных
    программ (Audacity) он не влияет — касается только консольных."""
    if os.name != 'nt' or getattr(subprocess.Popen.__init__, '_gvox_nowin', False):
        return
    orig = subprocess.Popen.__init__

    def init(self, *args, **kwargs):
        if len(args) < 13 and not kwargs.get('creationflags'):
            kwargs['creationflags'] = 0x08000000          # CREATE_NO_WINDOW
        orig(self, *args, **kwargs)
    init._gvox_nowin = True
    subprocess.Popen.__init__ = init


_no_console_windows()

import time
import webview
from pydub import AudioSegment

# 🧠 Основная логика (миксины из папки core)
from core.variables_handler import VariablesMixin
from core.phrase_handler import PhrasesMixin
from core.project_handler import ProjectMixin
from core.audacity_montage import MontageMixin
from core.converter import ConverterMixin
from core.constructor_handler import ConstructorMixin
from core.filename_match_handler import FilenameMatchMixin
from core.table_to_pptx_handler import TableToPptxMixin
from core.timing_editor import TimingEditorMixin
from core.auto_check import AutoCheckMixin
from core.audit_asr import AuditAsrMixin
from core.tts_flow import TtsFlowMixin
from core.tts_live import TtsLiveMixin
from core.tts_synth import TtsSynthMixin
from core.clone_prep import ClonePrepMixin
from core.audit_fix import AuditFixMixin
from core.listen_mode import ListenMixin
from core.listen_similar import ListenSimilarMixin
from core.listen_split import ListenSplitMixin
from core.batch_synth import BatchSynthMixin
from core.raw_sums import RawSumsMixin
from core.rsum_audacity import RsumAudacityMixin
from core.rsum_asm import RsumAsmMixin, RsumCtorMixin
from core.rsum_audit import RsumAuditMixin
from core.rsum_synth import RsumSynthMixin
from core.tts_varasm import TtsVarAsmMixin
from core.tts_find import TtsFindMixin
from core.asr_device import AsrDeviceMixin
from core.tts_auto import TtsAutoMixin
from core.home import HomeMixin
from core.var_phrases import VarPhrasesMixin
from core.tts_script import TtsScriptMixin
from core.tts_sums import TtsSumsMixin
from core.listen_sums import ListenSumsMixin
from core.tts_match import TtsMatchMixin
from core import project_state

# 🛠 Вспомогательные утилиты (из папки utils)
from utils.audacity_client import AudacityClient
from utils.audio_player import AudioPlayer
from utils.file_utils import FileUtils
from utils.ffmpeg_setup import ensure_ffmpeg

# Папка, где реально лежит main.py — а не «текущая рабочая папка» (cwd),
# которая зависит от того, откуда программу запустили.
APP_DIR = os.path.dirname(os.path.abspath(__file__))


class Api(VariablesMixin, PhrasesMixin, ProjectMixin, MontageMixin, ConverterMixin, ConstructorMixin, FilenameMatchMixin, TableToPptxMixin, TimingEditorMixin, AutoCheckMixin, AuditAsrMixin, TtsFlowMixin, TtsLiveMixin, TtsSynthMixin, ClonePrepMixin, AuditFixMixin, ListenMixin, ListenSimilarMixin, ListenSplitMixin, BatchSynthMixin, RawSumsMixin, RsumAudacityMixin, RsumAsmMixin, RsumCtorMixin, RsumAuditMixin, RsumSynthMixin, TtsVarAsmMixin, TtsFindMixin, AsrDeviceMixin, TtsAutoMixin, HomeMixin, VarPhrasesMixin, TtsScriptMixin, TtsSumsMixin, ListenSumsMixin, TtsMatchMixin):
    def __init__(self):
        super().__init__()

        self.phrases_data = []
        self.chunks_data = []
        self.phrase_index = 0
        self.chunk_index = 0
        self.work_dir = ""

        self.raw_audio_full = None
        self.current_mode = 'Chunks'
        self.state_memory = {'Chunks': [0, 0], 'Переменные': [0, 0], 'Проверенные': [0, 0]}

        self.excel_name = ""
        self.project_name = ""
        self.variables = {'date': None, 'name': None, 'amount': None}
        self.last_montage_sequence = []

        self.audacity = AudacityClient()
        self.player = AudioPlayer()

    def sync_and_play(self):
        """Синхронизирует зум в Audacity и запускает воспроизведение"""
        self._sync_audacity_selection()
        return self.play_audio()

    def play_audio(self, toggle=False):
        """Логика воспроизведения: приоритет отдается сохраненным (Проверенным) файлам"""

        # Останавливаем, если уже играет и запрошен toggle
        if toggle and self.player.is_playing:
            self.player.stop()
            return {"playing": False, "duration": 0}

        file_to_play = None

        # Раньше здесь был отдельный блок для режима «Суммы»: Space/A/D
        # проигрывали не текущий дубль, а склеенную цепочку из уже
        # сохранённых ярусов — и пока не сохранён ни один ярус (самое
        # начало разбора), играть было нечего, поэтому клавиши листали
        # дубли молча. Прослушать собранную цепочку по-прежнему можно —
        # кнопкой «Играть выбранное на рулетках» (constructor_play), у неё
        # свой путь. Здесь же дубль должен звучать как в любом другом
        # режиме — именно тот, что сейчас на экране.

        # 1. ЛОГИКА ДЛЯ РЕЖИМА ПЕРЕМЕННЫХ (VarBatch)
        if self.current_mode == 'VarBatch':
            active_cat = self.cascade_ordered_cats[self.cascade_active_cat_idx]
            active_idx = self.cascade_ptrs[active_cat]
            if active_idx >= len(self.cascade_files[active_cat]):
                return {"playing": False, "duration": 0}
            active_file = self.cascade_files[active_cat][active_idx]

            # «Суммы»: своя склейка — start + уже сохранённые референсы
            # с других ярусов (в порядке Миллионы→Сотни→Тысячи→Тенге) +
            # активный ярус + end, а не просто start+фраза+end.
            if active_cat in getattr(self, 'sum_category_names', set()):
                meta = self.sum_meta[active_cat][active_idx]
                tier_dir = self.sum_tier_dirs[active_cat][meta['tier']]
                file_to_play = active_file
                if hasattr(self, 'cascade_checked_files') and active_file in self.cascade_checked_files:
                    save_name = os.path.basename(active_file)
                    saved_path = os.path.join(self.work_dir, 'Проверенные', active_cat, tier_dir, save_name)
                    if os.path.exists(saved_path):
                        file_to_play = saved_path

                if not os.path.exists(file_to_play):
                    return {"playing": False, "duration": 0}

                try:
                    segments = self._sum_ordered_segments(active_cat, file_to_play, active_idx)
                    self.player.stop()
                    combined = None
                    for _, path in segments:
                        seg = AudioSegment.from_file(path).set_frame_rate(8000)
                        combined = seg if combined is None else combined + seg
                    if combined is not None:
                        temp_path = os.path.join(self.work_dir, "temp_var_preview.wav")
                        combined.export(temp_path, format="wav")
                        file_to_play = temp_path
                except Exception as e:
                    print(f"Ошибка склейки превью (Суммы): {e}")

                duration = FileUtils.get_exact_audio_duration(file_to_play)
                self.player.play(file_to_play)
                return {"playing": True, "duration": duration, "source": "chain"}

            file_to_play = active_file  # По умолчанию берем черновик

            # Если файл уже "Проверен" (сохранен), ищем его финальное имя
            if hasattr(self, 'cascade_checked_files') and active_file in self.cascade_checked_files:
                curr_phrase_idx = getattr(self, 'phrase_index', 0)
                save_name = os.path.basename(active_file)
                if getattr(self, 'phrases_data', None) and curr_phrase_idx < len(self.phrases_data):
                    excel_filename = self.phrases_data[curr_phrase_idx].get("filename")
                    if excel_filename:
                        save_name = str(excel_filename) if str(excel_filename).lower().endswith(
                            '.wav') else f"{excel_filename}.wav"

                target_dir = os.path.join(self.work_dir,
                                          'Проверенные') if active_cat == "Имена (Плоский список)" else os.path.join(
                    self.work_dir, 'Проверенные', active_cat)
                saved_path = os.path.abspath(os.path.join(target_dir, save_name)).replace('\\', '/')
                if os.path.exists(saved_path):
                    file_to_play = saved_path

            if not os.path.exists(file_to_play):
                return {"playing": False, "duration": 0}

            # Источник для подсветки на экране: «saved» — уже сохранённая,
            # проверенная версия, «draft» — черновик прямо из дублей, ещё
            # не сохранённый. Раньше отличить на слух/на экране было нечем —
            # обе подсвечивались одинаково жёлтым.
            play_source = "saved" if file_to_play != active_file else "draft"

            # === МАГИЯ БЕСШОВНОЙ СКЛЕЙКИ START + PHRASE + END НА ЛЕТУ ===
            # end может отсутствовать (режим «только start») — тогда просто
            # не приклеиваем его, а не отказываемся от склейки целиком.
            has_start = bool(getattr(self, 'var_start_phrase', None)) and os.path.exists(self.var_start_phrase)
            has_end = bool(getattr(self, 'var_end_phrase', None)) and os.path.exists(self.var_end_phrase)
            try:
                if has_start or has_end:
                    # Тормозим плеер перед генерацией новой склейки
                    self.player.stop()

                    # Приводим все куски к одной частоте (8000 Гц) перед склейкой.
                    # Раньше это не делалось: start.wav часто уже был 8000 Гц (создан
                    # программой), а сама фраза — в частоте исходной записи (обычно
                    # 44100/48000 Гц). При склейке кусков с разной частотой без
                    # приведения к одной середина трека звучала искажённо.
                    combined = AudioSegment.from_file(file_to_play).set_frame_rate(8000)
                    if has_start:
                        combined = AudioSegment.from_file(self.var_start_phrase).set_frame_rate(8000) + combined
                    if has_end:
                        combined = combined + AudioSegment.from_file(self.var_end_phrase).set_frame_rate(8000)

                    temp_path = os.path.join(self.work_dir, "temp_var_preview.wav")
                    combined.export(temp_path, format="wav")

                    # Перенаправляем плеер на наш склеенный идеальный файл
                    file_to_play = temp_path
            except Exception as e:
                print(f"Ошибка склейки превью: {e}")
                pass

            duration = FileUtils.get_exact_audio_duration(file_to_play)
            self.player.play(file_to_play)
            return {"playing": True, "duration": duration, "source": play_source}

        # 2. ЛОГИКА ДЛЯ ОСНОВНЫХ РЕЖИМОВ (Chunks, Проверенные и т.д.)
        if not self.chunks_data or self.chunk_index >= len(self.chunks_data):
            return {"playing": False, "duration": 0}

        item = self.chunks_data[self.chunk_index]
        source_path = item['filepath']
        current_chunk_name = item['filename']

        file_to_play = source_path  # Сырой файл по умолчанию

        # Определяем идеальное имя для поиска в готовых папках (из Excel)
        check_name = current_chunk_name
        if self.phrases_data and self.phrase_index < len(self.phrases_data):
            custom = self.phrases_data[self.phrase_index].get("filename")
            if custom:
                check_name = custom if custom.lower().endswith('.wav') else f"{custom}.wav"

        # Ищем сохраненный файл по приоритетам (Проверенные -> Переменные)
        if self.work_dir:
            checked_path = os.path.join(self.work_dir, 'Проверенные', check_name)
            var_path = os.path.join(self.work_dir, 'Переменные', check_name)

            # Если файл есть в Проверенных - играем его!
            if os.path.exists(checked_path):
                file_to_play = checked_path
            # Иначе если он есть в Переменных - играем его
            elif os.path.exists(var_path):
                file_to_play = var_path

        # Источник для подсветки на экране (см. пометку выше в VarBatch):
        # «saved» — нашли уже сохранённую версию, «draft» — играем сырой
        # дубль как есть.
        play_source = "saved" if file_to_play != source_path else "draft"

        # Если файл так и не готов, и мы в режиме "Chunks" - вырезаем динамический кусок (черновик)
        if file_to_play == source_path and self.current_mode == 'Chunks' and 'start' in item and 'end' in item and self.raw_audio_full is not None:
            try:
                start_ms, end_ms = int(item['start'] * 1000), int(item['end'] * 1000)
                temp_audio = self.raw_audio_full[start_ms:end_ms].set_frame_rate(8000)
                temp_path = os.path.join(self.work_dir, "temp_play.wav")
                temp_audio.export(temp_path, format="wav")
                file_to_play = temp_path
            except:
                pass

        if not os.path.exists(file_to_play):
            return {"playing": False, "duration": 0}

        duration = FileUtils.get_exact_audio_duration(file_to_play)
        self.player.play(file_to_play)
        return {"playing": True, "duration": duration, "source": play_source}

    def play_specific_file(self, filepath):
        """Проигрывание конкретного файла (используется для переменных).
        Всегда уже сохранённый/проверенный файл — вызывается только когда
        state.completed_filepath есть."""
        self.player.stop()
        if filepath and os.path.exists(filepath):
            duration = FileUtils.get_exact_audio_duration(filepath)
            self.player.play(filepath)
            return {"playing": True, "duration": duration, "source": "saved"}
        return {"playing": False, "duration": 0}

    def toggle_fullscreen(self):
        """Полный экран (F11 или кнопка ⛶) — и обратно."""
        try:
            webview.windows[0].toggle_fullscreen()
            self._fullscreen = not getattr(self, '_fullscreen', False)
        except Exception as e:
            return {"error": f"Не удалось переключить полный экран: {e}"}
        return {"fullscreen": self._fullscreen}

    def stop_audio(self):
        """Остановка плеера"""
        self.player.stop()
        return {"playing": False, "duration": 0}

    @staticmethod
    def _count_audio(folder):
        """Сколько аудиофайлов лежит в папке (вместе с подпапками)."""
        if not folder or not os.path.exists(folder):
            return 0
        return sum(len([f for f in files if f.lower().endswith(('.wav', '.mp3'))])
                   for _, _, files in os.walk(folder))

    def get_ui_state(self):
        """Сборка состояния приложения для фронтенда (JS)"""

        # НОВОВВЕДЕНИЕ: Полная блокировка стандартного UI во время работы конвейера.
        # Это предотвратит любую попытку бекенда сбросить экран переменных на стандартный.
        if getattr(self, 'current_mode', '') == 'VarBatch':
            state = self._get_var_batch_ui_state()
            # Режим «Суммы» работает и внутри конвейера — панель должна
            # обновляться и здесь, иначе счётчики застывают.
            if getattr(self, 'sum_manual_active', False) and isinstance(state, dict):
                state["sum_mode"] = self.get_sum_manual_state()
            return state

        # «Готово» — это файлы в «Проверенных». Папка Good — наследие
        # двухступенчатого отбора, которого в программе больше нет.
        done_dir = os.path.join(self.work_dir, 'Проверенные') if self.work_dir else ""
        var_dir = os.path.join(self.work_dir, 'Переменные') if self.work_dir else ""

        state = {
            "mode": self.current_mode,
            "screen": "main",
            "phrase_text": "Загрузите Excel" if not self.phrases_data else "Все фразы удалены",
            "phrase_counter": f"0 / {len(self.phrases_data)}",
            "custom_filename": "",
            "chunk_name": "Загрузите аудио",
            "chunk_counter": f"0 / {len(self.chunks_data)}",
            "has_audio": False, "is_done": False, "is_var": False, "is_checked": False,
            "raw_chunk_name": "", "filepath": "", "completed_filepath": None,
            "excel_loaded": bool(self.phrases_data),
            "stats": {
                "total": len(self.phrases_data),
                "good": self._count_audio(done_dir),
                "var": self._count_audio(var_dir),
                "checked": sum(1 for p in self.phrases_data if p.get("checked", False)),
                "excel_name": getattr(self, 'excel_name', ""),
                "project_name": getattr(self, 'project_name', "")
            }
        }

        # Привязка текста из Excel
        if self.phrases_data and self.phrase_index < len(self.phrases_data):
            state["phrase_text"] = self.phrases_data[self.phrase_index]["text"]
            state["phrase_counter"] = f"{self.phrase_index + 1} / {len(self.phrases_data)}"
            state["custom_filename"] = self.phrases_data[self.phrase_index]["filename"]
            state["is_checked"] = self.phrases_data[self.phrase_index].get("checked", False)

        # Привязка текущего аудиофайла
        if self.chunks_data and self.chunk_index < len(self.chunks_data):
            current_chunk = self.chunks_data[self.chunk_index]['filename']
            state["filepath"] = self.chunks_data[self.chunk_index]['filepath']
            state["chunk_name"] = current_chunk
            state["raw_chunk_name"] = current_chunk.replace('.wav', '').replace('.mp3', '')
            state["chunk_counter"] = f"{self.chunk_index + 1} / {len(self.chunks_data)}"
            state["has_audio"] = True

            # Синхронизация имени чанка с Excel-базой в отсортированных папках
            if self.current_mode in ['Переменные', 'Проверенные'] and self.phrases_data:
                name_no_ext = current_chunk.replace('.wav', '').replace('.mp3', '')
                for i, p in enumerate(self.phrases_data):
                    if p["filename"] == name_no_ext or f"фраза_{i + 1:04d}" == name_no_ext:
                        state["phrase_text"] = p["text"]
                        state["custom_filename"] = p["filename"]
                        state["phrase_counter"] = f"{i + 1} / {len(self.phrases_data)}"
                        state["is_checked"] = p.get("checked", False)
                        state["raw_chunk_name"] = f"фраза_{i + 1:04d}"
                        self.phrase_index = i
                        break

            # Проверка готовности файла
            check_name = f"{state['custom_filename']}.wav" if state['custom_filename'] and not state[
                'custom_filename'].lower().endswith('.wav') else (state['custom_filename'] or current_chunk)

            var_path = os.path.join(self.work_dir, 'Переменные', check_name)
            checked_path = os.path.join(self.work_dir, 'Проверенные', check_name)

            state["completed_filepath"] = None

            if os.path.exists(checked_path):
                state["completed_filepath"] = checked_path
                state["is_checked"] = True
                state["is_done"] = True
            elif os.path.exists(var_path):
                state["is_var"] = True
                state["completed_filepath"] = var_path

        # Лента дублей: статусы соседних дублей для полоски под счётчиком
        state["strip"] = self._build_chunk_strip()

        # Режим «Суммы»: счётчики ярусов и то, куда уйдёт текущая строка
        if getattr(self, 'sum_manual_active', False):
            state["sum_mode"] = self.get_sum_manual_state()

        # Автосохранение: снимок проекта пишется на диск при каждом обновлении
        # экрана, поэтому закрытие программы больше не стирает прогресс.
        project_state.save(self)

        # ВАЖНО: состояние возвращается всегда, даже если аудио ещё не загружено.
        # Раньше return стоял внутри блока "если есть чанки", и после загрузки
        # одного только Excel фронтенд получал пустой ответ (None) и ничего не обновлял.
        return state

    # Регистр действий основного рабочего экрана для dispatch(). Каждая
    # запись — это имя действия и функция, которая достаёт аргументы из
    # payload и вызывает уже существующий, проверенный метод. Сами методы
    # (navigate_chunk, process_action и т.д.) не меняются ни на строку —
    # dispatch() лишь даёт им одну общую дверь.
    _MAIN_SCREEN_ACTIONS = {
        "navigate":    lambda api, p: api.navigate_chunk(p.get("direction", 1), p.get("auto_play", True)),
        "jump":        lambda api, p: api.jump_to_chunk(p.get("index", 0)),
        "save":        lambda api, p: api.process_action(p.get("kind"), p.get("add_silence", False)),
        "play":        lambda api, p: api.play_audio(p.get("toggle", False)),
        "play_sync":   lambda api, p: api.sync_and_play(),
        "stop":        lambda api, p: api.stop_audio(),
        "switch_mode": lambda api, p: api._switch_mode(p.get("mode")),
    }

    # Папки проекта, между которыми переключается основной экран. Отдельная
    # точка, а не условия внутри dispatch(), чтобы регистр действий выше
    # оставался плоским и читаемым.
    _MODE_SWITCHERS = {
        "chunks":  lambda api: api.load_main_mode(),
        "checked": lambda api: api.load_checked_mode(),
    }

    def _switch_mode(self, mode):
        fn = self._MODE_SWITCHERS.get(mode)
        if fn is None:
            return {"error": f"Неизвестный режим: {mode}"}
        return fn(self)

    def dispatch(self, action, payload=None):
        """Единая точка входа для действий основного экрана: навигация по
        дублям, сохранение (Проверено/В переменные), воспроизведение.

        Это дополнительный слой поверх существующих методов — они и сами
        по себе продолжают работать, ничего не удалено. Фронтенд можно
        переводить на dispatch() постепенно, кнопка за кнопкой, вместо
        одной рискованной правки сразу везде."""
        payload = payload or {}
        handler = self._MAIN_SCREEN_ACTIONS.get(action)
        if handler is None:
            return {"error": f"Неизвестное действие: {action}"}
        return handler(self, payload)


def resource_path(relative_path):
    """
    Помогает .exe файлу найти папку frontend во временной директории Windows.
    Без этой функции будет белый экран.
    """
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)


def _startup(window):
    """Выполняется уже после того, как окно поднялось — можно показывать
    прогресс через тот же progressContainer, что и вырезка/конвертация.

    Собранный .exe (PyInstaller) везёт ffmpeg.exe/ffprobe.exe прямо внутри
    себя — скачивать тут нечего, коллеги без интернета/за блокировками
    получают рабочий софт из коробки. Автоскачивание нужно только когда
    запускают main.py напрямую (не из собранного .exe) и файлов рядом ещё
    нет — например, на компьютере разработчика при первой настройке."""
    if getattr(sys, 'frozen', False):
        AudioSegment.converter = resource_path("ffmpeg.exe")
        AudioSegment.ffprobe = resource_path("ffprobe.exe")
        _ffmpeg_on_path(resource_path(""))
        return

    def report(percent, text):
        try:
            window.evaluate_js(
                f"document.getElementById('progressContainer').style.display='block';"
                f"updateProgress({percent}, {text!r});"
            )
        except Exception:
            pass

    ok = ensure_ffmpeg(APP_DIR, on_progress=report)

    try:
        window.evaluate_js("document.getElementById('progressContainer').style.display='none';")
    except Exception:
        pass

    if not ok:
        try:
            window.evaluate_js(
                "showBeautifulAlert('⚠️ <b>Не удалось скачать ffmpeg автоматически</b>"
                "<br><br>Проверьте интернет-соединение или положите ffmpeg.exe и "
                "ffprobe.exe в папку программы вручную (рядом с main.py) и перезапустите.');"
            )
        except Exception:
            pass

    AudioSegment.converter = os.path.join(APP_DIR, "ffmpeg.exe")
    AudioSegment.ffprobe = os.path.join(APP_DIR, "ffprobe.exe")
    _ffmpeg_on_path(APP_DIR)


def _unblock_downloaded():
    """Скачанный из интернета zip Windows помечает (Zone.Identifier), и
    после распаковки метка у каждого файла. .NET (окно программы —
    pythonnet) такие DLL не грузит: «Failed to resolve
    Python.Runtime.Loader.Initialize». Снимаем метку со своих файлов сами —
    один раз, пока она есть."""
    if os.name != 'nt' or not getattr(sys, 'frozen', False):
        return
    base = resource_path("")
    probe = os.path.join(base, 'pythonnet', 'runtime', 'Python.Runtime.dll')
    if not os.path.exists(probe + ':Zone.Identifier'):
        return
    for root in (base, os.path.dirname(sys.executable)):
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                if f.lower().endswith(('.dll', '.pyd', '.exe', '.config')):
                    try:
                        os.remove(os.path.join(dirpath, f) + ':Zone.Identifier')
                    except OSError:
                        pass


def _ffmpeg_on_path(folder):
    """pydub ищет ffprobe (а местами и ffmpeg) по PATH, а не по своим
    настройкам, — папку с ними ставим первой в PATH этого процесса."""
    folder = os.path.abspath(folder)
    if folder not in os.environ.get('PATH', '').split(os.pathsep):
        os.environ['PATH'] = folder + os.pathsep + os.environ.get('PATH', '')


def _selftest():
    """GVox.exe --selftest: проверить, что всё нужное на месте, — без окна.
    Отчёт — в «GVox_проверка.txt» рядом с программой (и в консоль)."""
    import subprocess
    import traceback
    frozen = getattr(sys, 'frozen', False)
    base = os.path.dirname(sys.executable) if frozen else APP_DIR
    ff_dir = resource_path("") if frozen else APP_DIR
    _ffmpeg_on_path(ff_dir)
    lines, ok_all = [], True

    def check(name, fn):
        nonlocal ok_all
        try:
            info = fn()
            lines.append(f"[OK]   {name}{': ' + info if info else ''}")
        except Exception as e:
            ok_all = False
            lines.append(f"[FAIL] {name}: {e}")
            lines.append('       ' + traceback.format_exc().strip().splitlines()[-1])

    def ff(exe):
        path = os.path.join(ff_dir, exe + ('.exe' if os.name == 'nt' else ''))
        if not os.path.exists(path):
            path = exe
        out = subprocess.run([path, '-version'], capture_output=True, text=True, timeout=20).stdout
        return out.splitlines()[0] if out else '?'
    check("ffmpeg", lambda: ff('ffmpeg'))
    check("ffprobe", lambda: ff('ffprobe'))
    check("интерфейс (frontend)", lambda: '' if os.path.exists(resource_path('frontend/index.html')) else 1 / 0)
    for mod in ('numpy', 'pydub', 'openpyxl', 'pptx', 'webview'):
        check(f"модуль {mod}", lambda m=mod: __import__(m) and '')
    check("запись с микрофона (sounddevice)",
          lambda: f"устройств ввода: {sum(1 for d in __import__('sounddevice').query_devices() if d['max_input_channels'] > 0)}")

    def asr(dirname):
        from faster_whisper import WhisperModel
        import numpy as np
        path = os.path.join(base, dirname)
        if not os.path.isfile(os.path.join(path, 'model.bin')):
            raise RuntimeError(f"нет папки модели «{path}»")
        m = WhisperModel(path, device='cpu', compute_type='int8', cpu_threads=2)
        segs, _ = m.transcribe(np.zeros(16000, dtype=np.float32), language='ru')
        list(segs)
        return path
    if os.name == 'nt':
        check("окно программы (.NET / pythonnet)", lambda: __import__('clr') and '')
        check("ffmpeg и др. — без всплывающих окон консоли",
              lambda: '' if getattr(subprocess.Popen.__init__, '_gvox_nowin', False) else 1 / 0)
    try:
        __import__('faster_whisper')
        has_asr = True
    except ImportError:
        has_asr = False
    if not has_asr and frozen and not os.path.isdir(os.path.join(base, 'whisper-model')):
        lines.append("[--]   распознавание речи: не входит в эту сборку (облегчённая, без whisper) — "
                     "запись в режиме «Без распознавания»")
    else:
        check("модуль распознавания (faster-whisper, ctranslate2, VAD)",
              lambda: __import__('faster_whisper') and __import__('ctranslate2') and __import__('onnxruntime') and '')
        check("распознавание речи RU (whisper-model)", lambda: asr('whisper-model'))
    if has_asr and os.path.isdir(os.path.join(base, 'whisper-model-kz')):
        check("распознавание речи KZ (whisper-model-kz)", lambda: asr('whisper-model-kz'))

    def pw():
        from playwright._impl._driver import compute_driver_executable
        drv = compute_driver_executable()
        drv = drv[0] if isinstance(drv, tuple) else drv
        if not os.path.exists(drv):
            raise RuntimeError(f"нет драйвера {drv}")
        return "драйвер на месте (браузер — установленный Edge/Chrome)"
    check("синтез (playwright)", pw)
    report = "Проверка GVox\n" + "\n".join(lines) + ("\n\nВсё готово к работе." if ok_all else "\n\nЕсть проблемы — см. [FAIL].")
    try:
        with open(os.path.join(base, 'GVox_проверка.txt'), 'w', encoding='utf-8') as f:
            f.write(report)
    except OSError:
        pass
    try:
        print(report)
    except Exception:
        pass
    return 0 if ok_all else 1


def _crash_log():
    """Журнал вылетов: ~/.gvox/gvox_crash.log. faulthandler пишет стек всех потоков при падении внутри библиотек
    (распознавание, звук — окно закрывается без сообщения), excepthook — необработанные ошибки потоков.
    Каждый запуск — строка с временем и версией; файл не растёт больше ~1 МБ."""
    import datetime
    import faulthandler
    import platform
    import threading
    import traceback
    try:
        d = os.path.join(os.path.expanduser('~'), '.gvox')
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, 'gvox_crash.log')
        if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
            os.replace(path, path + '.old')
        f = open(path, 'a', encoding='utf-8', buffering=1)
        f.write(f'\n=== запуск {datetime.datetime.now():%Y-%m-%d %H:%M:%S} · {" ".join(sys.argv[1:]) or "окно"} · '
                f'{platform.platform()} · python {platform.python_version()}\n')
        faulthandler.enable(f, all_threads=True)

        def hook(args):
            f.write(f'\n--- ошибка в потоке {getattr(args.thread, "name", "?")} {datetime.datetime.now():%H:%M:%S}\n')
            traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback, file=f)
        threading.excepthook = hook
        sys.excepthook = lambda t, v, tb: (f.write(f'\n--- ошибка {datetime.datetime.now():%H:%M:%S}\n'),
                                           traceback.print_exception(t, v, tb, file=f))
        return f
    except Exception:
        return None


if __name__ == '__main__':
    _CRASH_LOG = _crash_log()
    _unblock_downloaded()
    if '--selftest' in sys.argv:
        sys.exit(_selftest())
    if '--gpu-probe' in sys.argv:              # проба видеокарты — отдельным процессом (core/asr_device.py)
        from core.asr_device import probe_main
        k = sys.argv.index('--gpu-probe')
        sys.exit(probe_main(sys.argv[k + 1], sys.argv[k + 2]))
    if '--rsum-worker' in sys.argv:            # «Разбор записи сумм» — отдельный фоновый процесс, без окна
        from core.raw_sums import rs_worker_main
        sys.exit(rs_worker_main(sys.argv[sys.argv.index('--rsum-worker') + 1]))
    api = Api()

    html_path = resource_path('frontend/index.html')

    window = webview.create_window('GVox | Автосрезка', html_path, js_api=api, width=1600, height=980)
    # Если Audacity был вживлён в окно софта, при закрытии его нужно вернуть
    # обратно отдельным окном — иначе он останется «сиротой» без родителя.
    window.events.closing += lambda: api.unembed_audacity()
    webview.start(_startup, window)