"""Korean Tkinter desktop manager for a local Ollama installation."""
import json
import os
import platform
import queue
import shlex
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from urllib.parse import quote

from core import ENGINE_LABELS, find_lemonade, effective_performance, model_placement, running_model_change, PERFORMANCE_DEFAULTS, validate_performance, gpu_preference_environment, preferred_nvidia_gpu, chat_performance, Client, NO_WINDOW, fetch_tag_models, search_catalog, find_ollama, model_name, models_directory, search_models
from resource_monitor import (ResourcePanel, ResourceSampler, hardware_capacity,
                              model_fit, model_size_gb)
from memory_cleanup import clean_memory
from windows_desktop import TrayIcon, startup_enabled, set_startup
from model_loader import run_ollama_model
from dark_theme import apply_dark_theme
from console_runner import ANSI, ConsoleRunner
from installer_download import DownloadCancelled, download_installer
from install_commands import COMMANDS, install_args
from install_terminal import InstallTerminalRunner
from CHAT.serve_ollama_say import create_server as create_chat_server, CLIENTS as chat_clients
from open_webui_runner import start as start_open_webui, executable as open_webui_executable, install as install_open_webui
from lemonade_installer import find_lemonade_cli, lemonade_install_args, fastflowlm_install_args
from chat_workspace import DesktopChat, ChatView

SOURCE_ROOT = Path(__file__).resolve().parent
RESOURCE_ROOT = Path(getattr(sys, '_MEIPASS', SOURCE_ROOT))
DATA = ((Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'OllamaDesk')
        if getattr(sys, 'frozen', False) else SOURCE_ROOT / '.data')
MDPRO_URL = 'https://mdproviewer.vercel.app/'
DEFAULT_MODELS = {'ollama': 'gemma4:e4b', 'lemonade': 'Gemma-4-E4B-it-GGUF:latest'}
RECOMMENDED_MODELS = {
    'lemonade': [
        ('Gemma 4 E2B', 'Gemma-4-E2B-it-GGUF', 'CPU/GPU · 가벼운 권장 모델'),
        ('Gemma 4 E4B', 'Gemma-4-E4B-it-GGUF', 'CPU/GPU · 품질/속도 균형'),
        ('Gemma 4 12B', 'Gemma-4-12B-it-GGUF', 'CPU/GPU · 고품질 · 약 7.3 GB 다운로드'),
    ],
    'ollama': [
        ('Gemma 4 E2B', 'gemma4:e2b', 'CPU/GPU · 가벼운 권장 모델'),
        ('Gemma 4 E4B', 'gemma4:e4b', 'CPU/GPU · 품질/속도 균형'),
        ('Gemma 4 12B', 'gemma4:12b', 'CPU/GPU · 고품질 · 약 8 GB 다운로드'),
        ('Gemma 4 26B', 'gemma4:26b', 'CPU/GPU · MoE · 활성 파라미터 4B'),
    ],
}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Ollama Desk · 로컬 AI 매니저')
        icon_path = RESOURCE_ROOT / 'Icon' / 'Ollama.png'
        if icon_path.is_file():
            try:
                self.app_icon = tk.PhotoImage(file=icon_path)
                self.iconphoto(True, self.app_icon)
            except tk.TclError:
                self.app_icon = None
        self.geometry('1380x780')
        self.minsize(1100, 650)
        self.overrideredirect(False)
        self.resizable(True, True)
        self.fullscreen = False
        self.bind('<F11>', self.toggle_fullscreen)
        self.bind('<Escape>', self.leave_fullscreen)
        apply_dark_theme(self)
        self.events = queue.Queue()
        self.client = Client()
        self.engine = 'ollama'
        self.process = None
        self.chat_process = None
        self.chat_server = None
        self.console_runner = ConsoleRunner()
        self.install_terminal_active = False
        self.command_history = []
        self.command_index = 0
        self.last_pull_log = None
        self.busy = set()
        self.cancel = threading.Event()
        self.installer_cancel = threading.Event()
        self.installer_path = DATA / 'OllamaSetup.exe'
        self.history = []
        self.running_models_snapshot = {}
        self.safe_draft_models = set()
        self.online = False
        self.closed = False
        self.tag_request = 0
        self.catalog_parent = None
        self.catalog_restoring = False
        self.status = tk.StringVar(value='서버 확인 중…')
        self.install_status = tk.StringVar(value='Ollama 설치 확인 중…')
        self.download_status = tk.StringVar(value='설치 파일 다운로드 대기')
        self.webui_install_status = tk.StringVar(value='설치됨' if open_webui_executable(self.webui_root()).is_file() else '미설치')
        self.lemonade_install_status = tk.StringVar(value='설치됨' if find_lemonade() else '미설치')
        self.fastflowlm_install_status = tk.StringVar(value='Lemonade Server 설치 후 설치 가능')
        self.selected = tk.StringVar()
        self.model_loading = None
        self.model_loading_timer = None
        self.model_loading_text = tk.StringVar(value='로딩 대기 · 모델 선택 후 선택 모델 로딩을 누르세요.')
        self.target = tk.StringVar(value='gemma3:1b')
        self.query = tk.StringVar()
        self.progress_text = tk.StringVar(value='설치할 모델을 검색하거나 이름:태그를 직접 입력하세요.')
        self.model_profiles = {}
        self.ui_theme = 'dark'
        self.performance = dict(PERFORMANCE_DEFAULTS)
        self.tray_icon = None
        self.tray_enabled = tk.BooleanVar(value=False)
        self.startup_enabled = tk.BooleanVar(value=startup_enabled())
        try:
            saved = json.loads((DATA / 'settings.json').read_text('utf-8'))
            self.engine = saved.get('engine', 'ollama') if saved.get('engine') in ENGINE_LABELS else 'ollama'
            self.client = Client(self.engine)
            self.ui_theme = 'light' if saved.get('theme') == 'light' else 'dark'
            self.performance = validate_performance(saved.get('performance', {}))
            self.model_profiles = saved.get('model_profiles', {})
            self.selected.set(saved.get('model', ''))
            self.tray_enabled.set(bool(saved.get('tray_enabled', False)))
        except (OSError, ValueError):
            pass
        if not self.selected.get():
            self.selected.set(DEFAULT_MODELS[self.engine])
        self.server_sample = (False, '서버 확인 중…')
        self.cached_models = []
        self.cached_version = None
        self.catalog_checked_at = 0
        self.startup_model_pending = False
        chat_clients[self.engine] = self.client
        self.build()
        apply_dark_theme(self, self.ui_theme)
        self.monitor_stop = threading.Event()
        threading.Thread(target=self.monitor_resources, daemon=True).start()
        self.protocol('WM_DELETE_WINDOW', self.hide_or_close)
        if os.name == 'nt' and self.tray_enabled.get():
            self.after(100, self.initialize_tray)
        self.after(80, self.drain)
        self.refresh()
        self.after(100, self.start_bridge)
        self.after(5000, self.poll)
        self.after(60000, self.auto_clean_memory)

    def build(self):
        # Keep window actions available on every workspace page, even when
        # the operating system's title bar is hidden by full-screen mode.
        window_bar = ttk.Frame(self, padding=(8, 3))
        window_bar.pack(side='top', fill='x')
        ttk.Label(window_bar, text='Ollama Desk').pack(side='left')
        self.close_button = ttk.Button(window_bar, text='닫기 ✕', command=self.hide_or_close)
        self.close_button.pack(side='right', padx=(4, 0))
        self.fullscreen_button = ttk.Button(window_bar, text='전체화면 (F11)', command=self.toggle_fullscreen)
        self.fullscreen_button.pack(side='right', padx=(4, 0))
        self.maximize_button = ttk.Button(window_bar, text='최대화 / 복원', command=self.toggle_maximize)
        self.maximize_button.pack(side='right', padx=(4, 0))
        self.minimize_button = ttk.Button(window_bar, text='최소화', command=self.iconify)
        self.minimize_button.pack(side='right')
        self.resize_bar = ttk.Frame(self)
        self.resize_bar.pack(side='bottom', fill='x')
        self.resize_grip = ttk.Sizegrip(self.resize_bar)
        self.resize_grip.pack(side='right')
        self.workspace_tabs = ttk.Notebook(self, style='Workspace.TNotebook')
        ttk.Style(self).layout('Workspace.TNotebook.Tab', [])
        self.workspace_tabs.pack(fill='both', expand=True)
        self.main_page = ttk.Frame(self.workspace_tabs)
        self.workspace_tabs.add(self.main_page, text='전체 페이지')
        shell = tk.Frame(self.main_page, bg='#111827')
        shell.pack(fill='both', expand=True)

        # Keep the brand visible beside the workspace, matching the desktop
        # layout while leaving all controls in the main panel on the right.
        brand = tk.Frame(shell, width=255, bg='#1f2937', highlightthickness=0)
        brand._theme_surface = True
        brand.pack(side='left', fill='y')
        brand.pack_propagate(False)
        brand_icon_path = RESOURCE_ROOT / 'Icon' / 'Ollama-sidebar.png'
        if brand_icon_path.is_file():
            try:
                self.brand_icon = tk.PhotoImage(file=brand_icon_path)
                tk.Label(brand, image=self.brand_icon, bg='#1f2937', borderwidth=0).pack(
                    anchor='n', pady=(62, 0), padx=9)
            except tk.TclError:
                self.brand_icon = None
        portrait_path = RESOURCE_ROOT / 'Icon' / 'parkjoonghee.png'
        if portrait_path.is_file():
            try:
                portrait = tk.PhotoImage(file=portrait_path)
                # Fit the sidebar without stretching the original portrait.
                scale = max(1, (portrait.width() + 179) // 180,
                            (portrait.height() + 199) // 200)
                self.professor_portrait = portrait.subsample(scale, scale)
                tk.Label(brand, image=self.professor_portrait, bg='#1f2937',
                         borderwidth=0).pack(anchor='n', pady=(20, 0), padx=10)
            except tk.TclError:
                self.professor_portrait = None
        tk.Label(
            brand,
            text='제작: 박중희 (연세대 인지공학 박사,\n심리학과 겸임교수)\nshoutjoy1@yonsei.ac.kr',
            bg='#1f2937', fg='#e5e7eb', font=('맑은 고딕', 9),
            justify='center', wraplength=235,
        ).pack(anchor='n', pady=(18, 0), padx=10)

        for child in brand.winfo_children():
            child._theme_surface = True
        self.theme_button = ttk.Button(brand, text='일반모드로 전환' if self.ui_theme == 'dark' else '다크모드로 전환', command=self.toggle_theme)
        self.theme_button.pack(side='bottom', pady=24)
        desktop_options = ttk.Frame(brand, padding=8)
        desktop_options.pack(side='bottom', fill='x')
        for label, variable, command in [
                ('Windows 시작 시 실행', self.startup_enabled, self.toggle_startup),
                ('시스템 트레이 사용 (닫아도 유지)', self.tray_enabled, self.toggle_tray)]:
            ttk.Checkbutton(desktop_options, text=label, variable=variable,
                            command=command, state='normal' if os.name == 'nt' else 'disabled').pack(anchor='w', pady=4)

        outer = ttk.Frame(shell, padding=14)
        outer.pack(side='left', fill='both', expand=True)
        title_row = ttk.Frame(outer)
        title_row.pack(fill='x')
        self.management_collapsed = False
        self.management_toggle = ttk.Button(
            title_row, text='▲ 상단 접기', command=self.toggle_management_panel)
        self.management_toggle.pack(side='right')
        ttk.Label(title_row, text='Ollama Desk', style='Title.TLabel').pack(side='left')
        ttk.Label(outer, text='설치부터 모델 탐색, 로컬 대화까지 한 곳에서').pack(anchor='w', pady=(2, 8))
        self.engine_choice = tk.StringVar(value=ENGINE_LABELS[self.engine])
        engine_row = ttk.Frame(outer)
        engine_row.pack(fill='x', pady=(0, 6))
        ttk.Label(engine_row, text='AI 실행 엔진').pack(side='left', padx=(0, 8))
        self.engine_selector = ttk.Combobox(engine_row, textvariable=self.engine_choice,
                                            values=list(ENGINE_LABELS.values()), state='readonly', width=36)
        self.engine_selector.pack(side='left')
        self.engine_selector.bind('<<ComboboxSelected>>', self.change_engine)
        ttk.Label(engine_row, text='Lemonade: CPU/GPU GGUF 또는 지원되는 XDNA 2 NPU의 FLM 모델').pack(side='left', padx=12)
        self.management_panel = management = ttk.Frame(outer)
        management.pack(fill='x')
        server = ttk.LabelFrame(management, text='로컬 서버 · ' + self.client.base_url, padding=8)
        self.server_frame = server
        server.pack(fill='x')
        self.server_light = tk.Canvas(server, width=22, height=24, bg='#111827', highlightthickness=0)
        self.server_light.pack(side='left', padx=(0, 5))
        self.server_light_dot = self.server_light.create_oval(4, 5, 18, 19, fill='#94a3b8', outline='')
        self.server_status_label = ttk.Label(server, textvariable=self.status)
        self.server_status_label.pack(side='left', padx=(0, 14))
        for label, command in [('서버 시작', self.start_server), ('서버 정지', self.stop_server),
                               ('서버 재시작', self.restart_server),
                               ('새로고침', self.refresh), ('챗 열기', self.open_chat),
                               ('Open WebUI', self.open_webui),
                               ('MDpro', self.open_mdpro)]:
            ttk.Button(server, text=label, command=command).pack(side='left', padx=3)
        self.install_nav_button = ttk.Button(server, text='Ollama 설치', command=self.show_install_tab)
        self.install_nav_button.pack(side='right', padx=3)
        self.manager_details = ttk.Frame(management)
        self.manager_details.pack(fill='x')
        self.resource_panel = ResourcePanel(self.manager_details)
        self.resource_panel.pack(fill='x', pady=(8, 0))
        memory_row = ttk.Frame(self.manager_details)
        memory_row.pack(fill='x', pady=(4, 0))
        ttk.Button(memory_row, text='앱 RAM 정리', command=self.clean_app_memory).pack(side='left')
        self.auto_memory = tk.BooleanVar(value=True)
        ttk.Checkbutton(memory_row, text='유휴 시 자동 정리 (1분 간격)', variable=self.auto_memory).pack(side='left', padx=8)
        self.memory_status = tk.StringVar(value='앱 미사용 객체 정리 · 로그 화면 최대 20만 자 · 대화 유지')
        ttk.Label(memory_row, textvariable=self.memory_status, wraplength=650).pack(side='left', padx=4)
        folders = ttk.Frame(self.manager_details)
        folders.pack(fill='x', pady=(0, 8))
        ttk.Button(folders, text='Ollama 설치 폴더 열기',
                   command=lambda: self.open_ollama_folder('install')).pack(side='left')
        ttk.Button(folders, text='모델 다운로드 폴더 열기',
                   command=lambda: self.open_ollama_folder('models')).pack(side='left', padx=(8, 0))
        ttk.Label(folders, textvariable=self.install_status, wraplength=600).pack(side='left', padx=8)
        self.model_selection_frame = ttk.Frame(outer)
        self.model_selection_frame.pack(fill='x', pady=(0, 6))
        self.model_modes = ttk.Notebook(self.model_selection_frame)
        self.model_modes.pack(fill='x')
        self.inventory_tab = inventory = ttk.Frame(self.model_modes, padding=6)
        self.model_load_tab = load_tab = ttk.Frame(self.model_modes, padding=6)
        self.model_modes.add(inventory, text='  설치된 모델 확인 (조회 전용)  ')
        self.model_modes.add(load_tab, text='  모델 선택 · 로딩  ')
        inventory_row = ttk.Frame(inventory)
        inventory_row.pack(fill='x')
        ttk.Label(inventory_row, text='설치된 모델').pack(side='left', padx=(0, 10))
        self.inventory_selected = tk.StringVar()
        self.inventory_models = ttk.Combobox(inventory_row, textvariable=self.inventory_selected,
                                              state='readonly', width=42)
        self.inventory_models.pack(side='left', fill='x', expand=True)
        ttk.Button(inventory_row, text='설치 목록 조회', command=self.refresh_installed_inventory).pack(side='left', padx=(8, 0))
        ttk.Button(inventory_row, text='전체 목록 · 크기', command=self.show_installed_models).pack(side='left', padx=(8, 0))
        self.inventory_status = tk.StringVar(value='설치 목록 확인 중… · 모델을 로딩하려면 옆의 모델 선택 · 로딩 탭을 여세요.')
        ttk.Label(inventory, textvariable=self.inventory_status).pack(anchor='w', pady=(6, 0))
        row = ttk.Frame(load_tab)
        self.model_row = row
        row.pack(fill='x')
        ttk.Label(row, text='로딩할 모델').pack(side='left', padx=(0, 10))
        self.models = ttk.Combobox(row, textvariable=self.selected, state='readonly', width=42)
        self.models.pack(side='left', fill='x', expand=True)
        self.models.bind('<<ComboboxSelected>>', self.select_model)
        ttk.Button(row, text='선택 목록 갱신', command=self.refresh).pack(side='left', padx=(8, 0))
        self.load_model_button = ttk.Button(row, text='선택 모델 로딩', command=self.load_model)
        self.load_model_button.pack(side='left', padx=(8, 0))
        loading = ttk.Frame(load_tab)
        loading.pack(fill='x', pady=(6, 0))
        self.model_loading_bar = ttk.Progressbar(loading, maximum=100, length=150)
        self.model_loading_bar.pack(side='left', padx=(0, 10))
        ttk.Label(loading, textvariable=self.model_loading_text, wraplength=650).pack(side='left', fill='x', expand=True)
        notebook = ttk.Notebook(outer)
        performance_tab = ttk.Frame(notebook, padding=14)
        notebook.add(performance_tab, text='  성능 설정  ')
        self.build_performance(performance_tab)
        self.notebook = notebook
        notebook.pack(fill='both', expand=True)
        recommendations = ttk.Frame(notebook, padding=14)
        catalog = ttk.Frame(notebook, padding=14)
        self.catalog_tab = catalog
        chat = ttk.Frame(notebook, padding=14)
        logs = ttk.Frame(notebook, padding=14)
        notebook.add(recommendations, text='  추천 모델 설치  ')
        notebook.add(catalog, text='  공식 모델 검색  ')
        notebook.add(chat, text='  대화  ')
        notebook.add(logs, text='  작업 로그  ')
        self.build_install_tab()
        self.console_tab = ttk.Frame(notebook, padding=14)
        notebook.add(self.console_tab, text='  CONSOLE  ')
        ttk.Label(self.console_tab, text='Ollama 명령 실행 · Enter 전송 · ↑/↓ 명령 기록 · 실행 중 입력은 표준 입력으로 전달').pack(anchor='w', pady=(0, 8))
        self.console_view = ScrolledText(self.console_tab, state='disabled', wrap='word',
                                        bg='#101827', fg='#d6e4f0', insertbackground='white',
                                        font=('Consolas', 11), relief='flat', padx=12, pady=12)
        self.console_view._theme_terminal = True
        self.console_view.pack(fill='both', expand=True)
        console_row = ttk.Frame(self.console_tab)
        console_row.pack(fill='x', pady=(10, 0))
        self.command = tk.StringVar()
        self.command_entry = ttk.Entry(console_row, textvariable=self.command)
        self.command_entry.pack(side='left', fill='x', expand=True)
        self.command_entry.bind('<Return>', self.console_execute)
        self.command_entry.bind('<Up>', lambda e: self.console_history(-1))
        self.command_entry.bind('<Down>', lambda e: self.console_history(1))
        ttk.Button(console_row, text='실행 / 입력', command=self.console_execute).pack(side='left', padx=5)
        ttk.Button(console_row, text='명령 중지', command=self.console_stop).pack(side='left')
        ttk.Button(console_row, text='지우기', command=self.console_clear).pack(side='left', padx=(5, 0))
        self.console_write('Ollama Desk Console\n예: ollama list / ollama ps / ollama show gemma3:1b\n'
                           'ollama pull gemma3:1b / ollama run gemma3:1b "안녕하세요"\n'
                           '서버 시작: ollama serve · 서버 정지: /server-stop\n'
                           '일반 CMD/PowerShell 셸이 아닌 Ollama 전용 콘솔입니다.\n\n')
        self.access_log_tab = ttk.Frame(notebook, padding=14)
        notebook.add(self.access_log_tab, text='  접속 LOG  ')
        access_header = ttk.Frame(self.access_log_tab)
        access_header.pack(fill='x', pady=(0, 8))
        ttk.Label(access_header, text='AI 접속 및 사용 기록 · 서버 연결, 모델, 질문, 응답, 오류').pack(side='left')
        ttk.Button(access_header, text='기록 지우기', command=self.clear_access_log).pack(side='right')
        self.access_log_view = ScrolledText(
            self.access_log_tab, state='disabled', wrap='word', bg='#101827', fg='#d6e4f0',
            insertbackground='white', font=('Consolas', 10), relief='flat', padx=12, pady=12)
        self.access_log_view.pack(fill='both', expand=True)
        self.load_access_log()
        self.access_log('APP', 'Ollama Desk 실행')
        self.recommendations_tab = recommendations
        ttk.Label(recommendations, text='선택한 AI 엔진에서 바로 사용할 수 있는 추천 모델입니다. 설치 버튼을 누르면 앱 내부에서 다운로드합니다.').pack(anchor='w', pady=(0, 10))
        self.recommended_frame = ttk.LabelFrame(recommendations, padding=8)
        self.recommended_frame.pack(fill='x', pady=(0, 10))
        self.refresh_recommended_models()
        self.recommended_progress = ttk.Progressbar(recommendations, maximum=100)
        self.recommended_progress.pack(fill='x', pady=(8, 7))
        ttk.Label(recommendations, textvariable=self.progress_text, wraplength=900).pack(anchor='w')
        row = ttk.Frame(catalog)
        row.pack(fill='x')
        entry = ttk.Entry(row, textvariable=self.query)
        entry.pack(side='left', fill='x', expand=True)
        entry.bind('<Return>', lambda _: self.search())
        ttk.Button(row, text='앱 내부 공식 검색', command=self.search).pack(side='left', padx=(6, 0))
        ttk.Button(row, text='Ollama 공식 사이트',
                   command=lambda: webbrowser.open('https://ollama.com/search')).pack(side='left', padx=(6, 0))
        ttk.Button(row, text='선택 모델 설치',
                   command=self.install_catalog_model).pack(side='left', padx=(6, 0))
        self.catalog_source_text = tk.StringVar()
        self.update_catalog_source_text()
        ttk.Label(catalog, textvariable=self.catalog_source_text).pack(anchor='w', pady=8)
        self.hardware_text = tk.StringVar(value='PC 메모리 확인 중…')
        catalog_navigation = ttk.Frame(catalog)
        catalog_navigation.pack(fill='x', pady=(0, 6))
        self.catalog_back_button = ttk.Button(
            catalog_navigation, text='← 이전 목록', command=self.back_catalog, state='disabled')
        self.catalog_back_button.pack(side='right', padx=(8, 0))
        ttk.Label(catalog_navigation, textvariable=self.hardware_text).pack(side='left', fill='x', expand=True)
        holder = ttk.Frame(catalog)
        holder.pack(fill='both', expand=True)
        self.results = ttk.Treeview(holder, columns=('name', 'fit', 'description', 'install'), show='headings', selectmode='browse')
        self.results.heading('name', text='모델')
        self.results.heading('fit', text='PC 적합도')
        self.results.heading('description', text='설명 / 크기 / 정보')
        self.results.column('name', width=280, stretch=False)
        self.results.column('fit', width=190, stretch=False)
        self.results.column('description', width=480)
        self.results.heading('install', text='설치')
        self.results.column('install', width=110, stretch=False, anchor='center')
        self.catalog_buttons = {}
        self.after(150, self.refresh_catalog_buttons)
        scroll = ttk.Scrollbar(holder, command=self.results.yview)
        self.results.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.results.pack(fill='both', expand=True)
        self.results.bind('<<TreeviewSelect>>', self.pick_result)
        self.results.bind('<Double-1>', self.show_model_details)
        self.results.bind('<Return>', self.show_model_details)
        actions = ttk.Frame(catalog)
        actions.pack(fill='x', pady=(6, 0))
        ttk.Button(actions, text='전체 설명 · 새 창', command=self.show_model_details).pack(side='left')
        ttk.Button(actions, text='선택 모델 공식 사이트', command=self.open_model_site).pack(side='left', padx=6)
        ttk.Button(actions, text='콘솔에서 pull', command=self.pull_in_console).pack(side='left')
        row = ttk.Frame(catalog)
        row.pack(fill='x', pady=(14, 6))
        ttk.Label(row, text='설치 모델').pack(side='left', padx=(0, 8))
        ttk.Entry(row, textvariable=self.target, width=28).pack(side='left', fill='x', expand=True)
        self.tags = ttk.Combobox(row, state='readonly', width=19)
        self.tags.pack(side='left', padx=6)
        self.tags.bind('<<ComboboxSelected>>', self.pick_tag)
        ttk.Button(row, text='모델 설치', command=self.pull).pack(side='left')
        ttk.Button(row, text='설치 취소', command=self.cancel_pull).pack(side='left', padx=(6, 0))
        self.progress = ttk.Progressbar(catalog, maximum=100)
        self.progress.pack(fill='x', pady=7)
        ttk.Label(catalog, textvariable=self.progress_text, wraplength=900).pack(anchor='w')
        notebook.bind('<<NotebookTabChanged>>', self.on_main_tab_changed, add='+')
        self.chat_page = chat
        self.desktop_chat = DesktopChat(self, DATA / 'chats')
        self.chat_view = ChatView(chat, self.desktop_chat)
        self.chat_view.pack(fill='both', expand=True)
        self.transcript = self.chat_view.preview
        self.prompt = self.chat_view.prompt
        self.send_button = self.chat_view.send_button
        self.desktop_chat.refresh_history()
        self.log_view = ScrolledText(logs, state='disabled', wrap='word', font=('맑은 고딕', 10))
        self.log_view.pack(fill='both', expand=True)

    def toggle_theme(self):
        self.ui_theme = 'light' if self.ui_theme == 'dark' else 'dark'
        apply_dark_theme(self, self.ui_theme)
        self.theme_button.configure(text='일반모드로 전환' if self.ui_theme == 'dark' else '다크모드로 전환')
        for view in self.desktop_chat.views:
            view.update_controls()
        self.desktop_chat.render()
        self.server_status_label.configure(foreground=('#4ade80' if self.ui_theme == 'dark' else '#15803d') if self.online else '#64748b')
        try:
            DATA.mkdir(exist_ok=True)
            path = DATA / 'settings.json'
            saved = json.loads(path.read_text('utf-8')) if path.exists() else {}
            saved['theme'] = self.ui_theme
            path.write_text(json.dumps(saved, ensure_ascii=False), 'utf-8')
        except (OSError, ValueError) as exc:
            messagebox.showerror('테마 저장 실패', str(exc), parent=self)

    def toggle_management_panel(self):
        self.management_collapsed = not self.management_collapsed
        if self.management_collapsed:
            self.management_panel.pack_forget()
            self.management_toggle.configure(text='▼ 상단 펼치기')
        else:
            self.management_panel.pack(fill='x', before=self.model_selection_frame)
            self.management_toggle.configure(text='▲ 상단 접기')

    def change_engine(self, _=None):
        if self.busy - {'refresh', 'bridge'}:
            self.engine_choice.set(ENGINE_LABELS[self.engine])
            self.log('진행 중인 작업이 끝난 뒤 실행 엔진을 변경하세요.')
            return
        engine = next(key for key, label in ENGINE_LABELS.items() if label == self.engine_choice.get())
        if engine == self.engine:
            return
        self.engine = engine
        self.tag_request += 1
        self.catalog_parent = None
        self.catalog_back_button.configure(state='disabled')
        self.client = Client(engine)
        chat_clients[engine] = self.client
        self.process = None
        self.online = False
        self.running_models_snapshot = {}
        self.cached_version = None
        self.cached_models = []
        self.catalog_checked_at = 0
        self.server_sample = (False, '서버 확인 중…')
        self.selected.set('')
        self.target.set('Gemma-4-E2B-it-GGUF' if engine == 'lemonade' else 'gemma3:1b')
        self.models.configure(values=[])
        self.inventory_models.configure(values=[])
        self.inventory_selected.set('')
        self.inventory_status.set('설치 목록 확인 중…')
        self.results.delete(*self.results.get_children())
        self.server_frame.configure(text='로컬 서버 · ' + self.client.base_url)
        self.refresh_recommended_models()
        self.update_catalog_source_text()
        self.select_model()
        self.refresh()
        self.log('실행 엔진 변경: ' + ENGINE_LABELS[engine])

    def update_catalog_source_text(self):
        if not hasattr(self, 'catalog_source_text'):
            return
        self.catalog_source_text.set(
            '검색 결과는 Lemonade 공식 카탈로그에서 가져옵니다. CPU/GPU와 지원되는 NPU 챗 모델을 모두 검색합니다.'
            if self.engine == 'lemonade' else
            '검색 결과는 Ollama 공식 라이브러리에서 앱 내부로 가져옵니다. 모델군을 검색·선택하면 전체 태그와 크기를 표시합니다. 오른쪽 설치 버튼으로 해당 태그를 설치하세요.')

    def refresh_recommended_models(self):
        if not hasattr(self, 'recommended_frame'):
            return
        for child in self.recommended_frame.winfo_children():
            child.destroy()
        title = 'Lemonade · CPU/GPU 추천 모델' if self.engine == 'lemonade' else 'Ollama 추천 모델'
        self.recommended_frame.configure(text=title)
        for column, (label, model, description) in enumerate(RECOMMENDED_MODELS[self.engine]):
            card = ttk.Frame(self.recommended_frame, padding=4)
            card.grid(row=0, column=column, sticky='ew', padx=3)
            self.recommended_frame.columnconfigure(column, weight=1)
            ttk.Button(card, text=label + ' 설치',
                       command=lambda value=model: self.install_recommended_model(value)).pack(fill='x')
            ttk.Label(card, text=description).pack(anchor='center', pady=(3, 0))

    def install_recommended_model(self, name):
        allowed = {model for models in RECOMMENDED_MODELS.values() for _, model, _ in models}
        if name not in allowed:
            raise ValueError('추천 모델 목록에 없는 모델입니다.')
        self.target.set(name)
        self.tags.set(name.split(':', 1)[1] if ':' in name else 'latest')
        self.tags.configure(values=[self.tags.get()])
        self.progress_text.set(name + ' 추천 모델 설치를 시작합니다.')
        self.pull()

    def on_main_tab_changed(self, _=None):
        if hasattr(self, 'chat_page'):
            if self.notebook.select() == str(self.chat_page):
                self.manager_details.pack_forget()
            elif not self.manager_details.winfo_manager():
                self.manager_details.pack(fill='x')
        if (self.notebook.select() == str(getattr(self, 'catalog_tab', ''))
                and not self.results.get_children() and 'search' not in self.busy):
            self.search()

    def show_install_tab(self):
        self.notebook.select(self.install_tab)

    def show_ai_install_tab(self):
        self.notebook.select(self.ai_install_tab)

    def build_install_tab(self):
        self.ai_install_tab = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(self.ai_install_tab, text='  AI 엔진 · Open WebUI  ')
        self.ai_install_canvas = tk.Canvas(self.ai_install_tab, bg='#111827', highlightthickness=0)
        ai_scroll = ttk.Scrollbar(self.ai_install_tab, orient='vertical', command=self.ai_install_canvas.yview)
        ai_scroll.pack(side='right', fill='y')
        self.ai_install_canvas.configure(yscrollcommand=ai_scroll.set)
        self.ai_install_canvas.pack(side='left', fill='both', expand=True)
        ai_body = ttk.Frame(self.ai_install_canvas)
        ai_body_window = self.ai_install_canvas.create_window((0, 0), window=ai_body, anchor='nw')
        ai_body.bind('<Configure>', lambda _: self.ai_install_canvas.configure(scrollregion=self.ai_install_canvas.bbox('all')))
        self.ai_install_canvas.bind('<Configure>', lambda event: self.ai_install_canvas.itemconfigure(
            ai_body_window, width=event.width, height=max(event.height, ai_body.winfo_reqheight())))

        self.install_tab = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(self.install_tab, text='  Ollama 설치  ')
        self.install_canvas = tk.Canvas(self.install_tab, bg='#111827', highlightthickness=0)
        scroll = ttk.Scrollbar(self.install_tab, orient='vertical', command=self.install_canvas.yview)
        scroll.pack(side='right', fill='y')
        self.install_canvas.configure(yscrollcommand=scroll.set)
        self.install_canvas.pack(side='left', fill='both', expand=True)
        body = ttk.Frame(self.install_canvas)
        body_window = self.install_canvas.create_window((0, 0), window=body, anchor='nw')
        body.bind('<Configure>', lambda _: self.install_canvas.configure(scrollregion=self.install_canvas.bbox('all')))
        self.install_canvas.bind('<Configure>', lambda event: self.install_canvas.itemconfigure(
            body_window, width=event.width, height=max(event.height, body.winfo_reqheight())))
        webui = ttk.LabelFrame(ai_body, text='Open WebUI 설치', padding=8)
        webui.pack(fill='x', pady=(0, 8))
        webui_controls = ttk.Frame(webui)
        webui_controls.pack(fill='x')
        ttk.Button(webui_controls, text='Open WebUI 설치', command=self.install_webui).pack(side='left')
        ttk.Button(webui_controls, text='Open WebUI 열기', command=self.open_webui).pack(side='left', padx=8)
        ttk.Label(webui_controls, textvariable=self.webui_install_status).pack(side='left')
        ttk.Label(webui, text='Python 환경과 필요한 패키지를 자동 설치합니다. 첫 설치에는 시간이 걸릴 수 있습니다.\n설치 출력은 아래 터미널에 표시됩니다.').pack(anchor='w', pady=4)
        lemonade = ttk.LabelFrame(ai_body, text='Lemonade Server · FastFlowLM 설치 (FLM: AMD XDNA 2 NPU 전용)', padding=4)
        lemonade.pack(fill='x', pady=(0, 8))
        lemonade_controls = ttk.Frame(lemonade)
        lemonade_controls.pack(fill='x')
        self.lemonade_install_button = ttk.Button(
            lemonade_controls, text='Lemonade Server 설치', command=self.install_lemonade,
            state='normal' if platform.system() == 'Windows' else 'disabled')
        self.lemonade_install_button.pack(side='left')
        ttk.Label(lemonade_controls, textvariable=self.lemonade_install_status).pack(side='left', padx=(8, 18))
        self.fastflowlm_install_button = ttk.Button(
            lemonade_controls, text='FastFlowLM 백엔드 설치', command=self.install_fastflowlm,
            state='normal' if platform.system() == 'Windows' else 'disabled')
        self.fastflowlm_install_button.pack(side='left')
        ttk.Label(lemonade_controls, textvariable=self.fastflowlm_install_status).pack(side='left', padx=8)
        self.ai_install_terminal_view = ScrolledText(ai_body, height=9, state='disabled', wrap='word',
                                                    bg='#101827', fg='#d6e4f0', font=('Consolas', 10))
        self.ai_install_terminal_view._theme_terminal = True
        self.ai_install_terminal_view.pack(fill='both', expand=True, pady=5)
        ai_terminal_controls = ttk.Frame(ai_body)
        ai_terminal_controls.pack(fill='x')
        self.ai_stop_terminal_button = ttk.Button(
            ai_terminal_controls, text='설치 중지', command=self.stop_terminal_install, state='disabled')
        self.ai_stop_terminal_button.pack(side='right')
        self.ai_install_write('Lemonade Server 또는 FastFlowLM 설치 출력이 이곳에 표시됩니다.\n')

        download = ttk.LabelFrame(body, text='Windows 다운로드 앱으로 설치', padding=8)
        download.pack(fill='x')
        self.install_button = ttk.Button(download, text='Windows 다운로드 앱으로 설치', command=self.install,
                                         state='normal' if platform.system() == 'Windows' else 'disabled')
        self.install_button.pack(anchor='w')
        location = ttk.Entry(download)
        location.insert(0, str(self.installer_path))
        location.configure(state='readonly')
        location.pack(fill='x', pady=4)
        controls = ttk.Frame(download)
        controls.pack(fill='x')
        ttk.Button(controls, text='다운로드 폴더 열기', command=self.open_download_folder).pack(side='left')
        self.stop_download_button = ttk.Button(controls, text='다운로드 중지',
                                               command=self.stop_installer_download, state='disabled')
        self.stop_download_button.pack(side='left', padx=8)
        ttk.Label(download, textvariable=self.download_status).pack(anchor='w')
        scripts = ttk.LabelFrame(body, text='앱 내부 터미널로 설치 · 현재 OS: ' + platform.system(), padding=8)
        scripts.pack(fill='x', pady=6)
        scripts.columnconfigure(1, weight=1)
        self.script_buttons = {}
        for row, (system, label) in enumerate([('Windows', '윈도우'), ('Linux', '리눅스'), ('Darwin', '맥')]):
            button = ttk.Button(scripts, text=label + ' 터미널 설치',
                                command=lambda os_name=system: self.start_terminal_install(os_name),
                                state='normal' if system == platform.system() else 'disabled')
            button.grid(row=row, column=0, sticky='w', pady=2)
            self.script_buttons[system] = button
            command = ttk.Entry(scripts, width=40)
            command.insert(0, COMMANDS[system])
            command.configure(state='readonly')
            command.grid(row=row, column=1, sticky='ew', padx=6)
            ttk.Button(scripts, text='복사', command=lambda os_name=system: self.copy_install_command(os_name)).grid(row=row, column=2)
        ttk.Label(body, text='현재 OS만 실행 가능 · 권한 확인창은 별도로 표시될 수 있습니다.\n중지는 이미 설치된 파일을 되돌리지 않습니다.').pack(anchor='w')
        self.install_terminal_view = ScrolledText(body, height=6, state='disabled', wrap='word',
                                                bg='#101827', fg='#d6e4f0', font=('Consolas', 10))
        self.install_terminal_view._theme_terminal = True
        self.install_terminal_view.pack(fill='both', expand=True, pady=5)
        inputs = ttk.Frame(body)
        inputs.pack(fill='x')
        self.install_input = ttk.Entry(inputs, show='*')
        self.install_input.pack(side='left', fill='x', expand=True)
        self.install_input.bind('<Return>', self.send_install_input)
        ttk.Button(inputs, text='입력 전송', command=self.send_install_input).pack(side='left', padx=6)
        self.stop_terminal_button = ttk.Button(inputs, text='터미널 중지', command=self.stop_terminal_install, state='disabled')
        self.stop_terminal_button.pack(side='left')
        self.install_terminal_write('설치 방법을 선택하세요. 출력은 이곳에 표시됩니다.\n입력란은 암호를 가려 표시하며 전송한 내용을 로그에 기록하지 않습니다.\n')

    def set_ai_installer_buttons(self, state):
        self.lemonade_install_button.configure(state=state if platform.system() == 'Windows' else 'disabled')
        self.fastflowlm_install_button.configure(state=state if platform.system() == 'Windows' else 'disabled')

    def ai_install_write(self, text):
        self.append(self.ai_install_terminal_view, ANSI.sub('', text).replace('\r', '\n'), max_chars=200000)
        if int(self.ai_install_terminal_view.index('end-1c').split('.')[0]) > 6000:
            self.ai_install_terminal_view.configure(state='normal')
            self.ai_install_terminal_view.delete('1.0', '1000.0')
            self.ai_install_terminal_view.configure(state='disabled')

    def run_ai_installer(self, key, label, args, status_var, complete_text):
        if self.install_terminal_active or {'console', 'installer', 'pull', 'chat', 'server'} & self.busy:
            messagebox.showinfo('작업 진행 중', '현재 작업을 완료하거나 중지한 뒤 설치하세요.', parent=self)
            return
        self.console_runner = InstallTerminalRunner()
        runner = self.console_runner
        self.install_terminal_active = True
        self.install_button.configure(state='disabled')
        for button in self.script_buttons.values():
            button.configure(state='disabled')
        self.set_ai_installer_buttons('disabled')
        self.install_output_kind = 'ai'
        self.ai_stop_terminal_button.configure(state='normal')
        self.ai_install_canvas.yview_moveto(1)
        status_var.set('설치 중…')
        self.ai_install_write('\n> ' + ' '.join(shlex.quote(part) for part in args) + '\n')
        def work():
            try:
                code = runner.run(args, lambda text: self.emit(self.ai_install_write, text))
                if runner.cancel.is_set():
                    self.emit(status_var.set, '설치 중지됨')
                    return
                if code:
                    raise RuntimeError(f'{label} 설치 실패 · 종료 코드 {code}')
                self.emit(status_var.set, complete_text)
                self.emit(self.ai_install_write, f'\n[{complete_text}]\n')
            except Exception:
                self.emit(status_var.set, '설치 실패 · 출력 확인')
                raise
            finally:
                self.emit(self.terminal_install_finished)
        self.job(key, work, quiet=False)

    def install_lemonade(self):
        self.show_ai_install_tab()
        try:
            args = lemonade_install_args()
        except ValueError as exc:
            if messagebox.askyesno('Lemonade Server 설치', str(exc) + '\n\n공식 다운로드 페이지를 열까요?', parent=self):
                webbrowser.open('https://lemonade-server.ai/docs/server/installation/')
            return
        if not messagebox.askyesno('Lemonade Server 설치',
                'WinGet을 통해 공식 Lemonade Server 패키지를 설치하거나 업데이트합니다.\n시스템이 변경되며 설치 약관에 동의하게 됩니다. 계속할까요?', parent=self):
            return
        self.run_ai_installer('lemonade-install', 'Lemonade Server', args,
                              self.lemonade_install_status, 'Lemonade Server 설치 완료')

    def install_fastflowlm(self):
        self.show_ai_install_tab()
        try:
            args = fastflowlm_install_args(find_lemonade())
        except ValueError as exc:
            messagebox.showerror('FastFlowLM 백엔드 설치', str(exc), parent=self)
            return
        warning = ('FastFlowLM은 AMD Ryzen AI XDNA 2 NPU 전용입니다.\n'
                   'Intel NPU, NVIDIA GPU, XDNA 1 NPU에서는 동작하지 않습니다.\n'
                   '호환 NPU와 최신 AMD NPU 드라이버가 설치되어 있습니까?')
        if not messagebox.askyesno('FastFlowLM 백엔드 설치', warning, parent=self):
            return
        self.run_ai_installer('fastflowlm-install', 'FastFlowLM 백엔드', args,
                              self.fastflowlm_install_status, 'FastFlowLM 백엔드 설치 완료')

    def copy_install_command(self, system):
        self.clipboard_clear()
        self.clipboard_append(COMMANDS[system])

    def install_terminal_write(self, text):
        self.append(self.install_terminal_view, ANSI.sub('', text).replace('\r', '\n'), max_chars=200000)
        if int(self.install_terminal_view.index('end-1c').split('.')[0]) > 6000:
            self.install_terminal_view.configure(state='normal')
            self.install_terminal_view.delete('1.0', '1000.0')
            self.install_terminal_view.configure(state='disabled')

    def send_install_input(self, _=None):
        if self.install_terminal_active:
            value = self.install_input.get()
            self.install_input.delete(0, 'end')
            try:
                self.console_runner.send(value)
            except (OSError, RuntimeError) as exc:
                self.install_terminal_write(str(exc) + '\n')
        return 'break'

    def stop_terminal_install(self):
        if self.install_terminal_active:
            self.stop_terminal_button.configure(state='disabled')
            self.ai_stop_terminal_button.configure(state='disabled')
            writer = self.ai_install_write if getattr(self, 'install_output_kind', 'ollama') == 'ai' else self.install_terminal_write
            writer('\n[중지 요청 · 설치된 파일은 자동으로 제거되지 않습니다.]\n')
            runner = self.console_runner
            def stop():
                try:
                    runner.stop()
                except Exception as exc:
                    self.emit(writer, f'\n[중지 실패] {exc}\n')
                    self.emit(lambda: (self.ai_stop_terminal_button if getattr(self, 'install_output_kind', 'ollama') == 'ai'
                                       else self.stop_terminal_button).configure(state='normal')
                              if self.install_terminal_active and self.console_runner is runner else None)
            threading.Thread(target=stop, daemon=True).start()

    def terminal_install_finished(self):
        self.install_terminal_active = False
        self.install_input.delete(0, 'end')
        self.stop_terminal_button.configure(state='disabled')
        self.ai_stop_terminal_button.configure(state='disabled')
        self.install_button.configure(state='normal' if platform.system() == 'Windows' else 'disabled')
        for system, button in self.script_buttons.items():
            button.configure(state='normal' if system == platform.system() else 'disabled')
        self.set_ai_installer_buttons('normal')
        self.refresh()

    def start_terminal_install(self, system):
        self.show_install_tab()
        if {'console', 'installer', 'pull', 'chat', 'server'} & self.busy:
            messagebox.showinfo('작업 진행 중', '현재 작업을 완료하거나 중지한 뒤 설치하세요.', parent=self)
            return
        try:
            args = install_args(system)
        except ValueError as exc:
            messagebox.showerror('터미널 설치', str(exc), parent=self)
            return
        if not messagebox.askyesno('터미널 설치', '아래 공식 스크립트를 다운로드하여 이 컴퓨터에 실행합니다.\n설치 또는 업데이트로 시스템이 변경되며 관리자 권한을 요청할 수 있습니다.\n\n' + COMMANDS[system] + '\n\n실행할까요?', parent=self):
            return
        self.console_runner = InstallTerminalRunner()
        runner = self.console_runner
        self.install_terminal_active = True
        self.install_output_kind = 'ollama'
        self.install_button.configure(state='disabled')
        for button in self.script_buttons.values():
            button.configure(state='disabled')
        self.set_ai_installer_buttons('disabled')
        self.stop_terminal_button.configure(state='normal')
        self.install_canvas.yview_moveto(1)
        self.install_terminal_write('\n> ' + COMMANDS[system] + '\n')
        def work():
            try:
                code = runner.run(args, lambda text: self.emit(self.install_terminal_write, text))
                status = '중지됨' if runner.cancel.is_set() else ('스크립트 실행 완료' if code == 0 else '실패')
                self.emit(self.install_terminal_write, f'\n[{status} · 종료 코드 {code}]\n')
            except Exception as exc:
                self.emit(self.install_terminal_write, f'\n[실행 실패] {exc}\n')
            finally:
                self.emit(self.terminal_install_finished)
        self.job('console', work, quiet=True)

    def open_chat(self):
        url = 'http://127.0.0.1:8767'
        try:
            try:
                with socket.create_connection(('127.0.0.1', 8767), timeout=0.3):
                    pass
            except OSError:
                self.chat_server = create_chat_server()
                threading.Thread(target=self.chat_server.serve_forever, daemon=True).start()

            if not webbrowser.open(url, new=2):
                raise RuntimeError('기본 브라우저를 열지 못했습니다.')
            self.log(f'챗 열기: {url}')
        except (OSError, RuntimeError) as exc:
            messagebox.showerror('챗 열기', str(exc), parent=self)

    def start_bridge(self):
        def work():
            server = create_chat_server()
            threading.Thread(target=server.serve_forever, daemon=True).start()
            return server
        def done(server):
            self.chat_server = server
            self.log('MDPro 호환 연결: http://127.0.0.1:8767 · MDPro Ollama 기본 URL에 입력')
        self.job('bridge', work, done, quiet=True)

    def webui_root(self):
        root = DATA / 'open-webui'
        if getattr(sys, 'frozen', False):
            nearby = Path(sys.executable).resolve().parent / '.data' / 'open-webui'
            if open_webui_executable(nearby).is_file():
                root = nearby
        return root

    def webui_progress(self, text):
        self.webui_install_status.set(text[:100])
        self.ai_install_write(text + '\n')

    def install_webui(self):
        self.show_ai_install_tab()
        if 'open-webui' in self.busy:
            return
        root = self.webui_root()
        if open_webui_executable(root).is_file():
            self.webui_progress('Open WebUI 설치됨 · 열기 버튼으로 시작하세요.')
            return
        self.webui_progress('Open WebUI 설치 준비 중…')
        self.job('open-webui',
                 lambda: install_open_webui(root, lambda text: self.emit(self.webui_progress, text)),
                 lambda _: self.webui_progress('Open WebUI 설치 완료 · 열기 버튼으로 시작하세요.'))

    def open_webui(self):
        if 'open-webui' in self.busy:
            return
        self.log('Open WebUI 준비 중…')
        def work():
            return start_open_webui(self.webui_root(),
                                    lambda text: self.emit(self.webui_progress, text), base_url=self.client.base_url)
        def done(url):
            if not webbrowser.open(url, new=2):
                messagebox.showerror('Open WebUI', f'브라우저에서 {url} 을 열어주세요.', parent=self)
            self.log(f'Open WebUI 열기: {url}')
            self.webui_install_status.set('Open WebUI 실행 중')
            if self.engine == 'lemonade':
                self.log('Open WebUI 연결 주소: ' + self.client.base_url + ' · 이미 실행 중이라면 관리자 설정 → 연결에서 주소를 변경하세요.')
        self.job('open-webui', work, done)

    def open_mdpro(self):
        self.clipboard_clear()
        self.clipboard_append('http://127.0.0.1:8767')
        self.log('MDPro 호환 주소를 복사했습니다: http://127.0.0.1:8767 · MDPro 설정 → Ollama 기본 URL에 붙여넣으세요.')
        if webbrowser.open(MDPRO_URL, new=2):
            self.log(f'MDpro 열기: {MDPRO_URL}')
        else:
            messagebox.showerror('MDpro', '기본 브라우저를 열지 못했습니다.', parent=self)

    def emit(self, callback, *args):
        self.events.put((callback, args))

    def drain(self):
        for _ in range(200):
            try:
                fn, args = self.events.get_nowait()
            except queue.Empty:
                break
            fn(*args)
        if not self.closed:
            self.after(80, self.drain)

    def job(self, key, work, done=None, quiet=False):
        if key in self.busy:
            return
        self.busy.add(key)
        def run():
            try:
                result = work()
                if done:
                    self.emit(done, result)
            except Exception as exc:
                self.emit(self.failure, key, str(exc), quiet)
            finally:
                self.emit(self.busy.discard, key)
        threading.Thread(target=run, daemon=True).start()

    def log(self, text):
        self.append(self.log_view, time.strftime('[%H:%M:%S] ') + text + '\n', max_chars=200000)
        self.console_write(time.strftime('[%H:%M:%S] ') + text + '\n')

    @property
    def access_log_path(self):
        return DATA / 'access.log'

    def load_access_log(self):
        try:
            # UTF-8 uses at most four bytes per character. Avoid loading a
            # potentially large on-disk log into RAM just to display its tail.
            with self.access_log_path.open('rb') as source:
                source.seek(0, os.SEEK_END)
                source.seek(max(0, source.tell() - 800000))
                text = source.read().decode('utf-8', errors='replace')[-200000:]
        except FileNotFoundError:
            text = 'AI 접속 및 사용 기록이 이곳에 표시됩니다.\n\n'
        except OSError as exc:
            text = f'[기존 기록 읽기 실패] {exc}\n\n'
        self.append(self.access_log_view, text, max_chars=200000)

    def access_log(self, event, detail):
        """Write a timestamped, local-only AI activity record."""
        timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
        entry = f'[{timestamp}] [{event}] {detail}\n'
        self.append(self.access_log_view, entry, max_chars=200000)
        try:
            DATA.mkdir(exist_ok=True)
            with self.access_log_path.open('a', encoding='utf-8') as output:
                output.write(entry)
        except OSError as exc:
            self.append(self.access_log_view, f'[기록 저장 실패] {exc}\n')

    def clear_access_log(self):
        if not messagebox.askyesno('접속 LOG 지우기', '저장된 AI 접속 및 사용 기록을 모두 지울까요?', parent=self):
            return
        try:
            DATA.mkdir(exist_ok=True)
            self.access_log_path.write_text('', encoding='utf-8')
        except OSError as exc:
            messagebox.showerror('기록 지우기 실패', str(exc), parent=self)
            return
        self.access_log_view.configure(state='normal')
        self.access_log_view.delete('1.0', 'end')
        self.access_log_view.configure(state='disabled')
        self.access_log('LOG', '사용자가 기록을 지웠습니다.')

    def console_write(self, text):
        text = ANSI.sub('', text).replace('\r', '\n')
        self.append(self.console_view, text, max_chars=200000)
        if int(self.console_view.index('end-1c').split('.')[0]) > 6000:
            self.console_view.configure(state='normal')
            self.console_view.delete('1.0', '1000.0')
            self.console_view.configure(state='disabled')

    def console_clear(self):
        self.console_view.configure(state='normal')
        self.console_view.delete('1.0', 'end')
        self.console_view.configure(state='disabled')

    def console_history(self, step):
        self.command_index = max(0, min(len(self.command_history), self.command_index + step))
        self.command.set(self.command_history[self.command_index] if self.command_index < len(self.command_history) else '')
        return 'break'

    def console_execute(self, _=None):
        if self.install_terminal_active:
            self.show_ai_install_tab() if getattr(self, 'install_output_kind', 'ollama') == 'ai' else self.show_install_tab()
            return 'break'
        text = self.command.get().strip()
        if not text:
            return 'break'
        self.command.set('')
        self.console_write('> ' + text + '\n')
        if 'console' in self.busy:
            try:
                self.console_runner.send(text)
            except (OSError, RuntimeError) as exc:
                self.console_write(str(exc) + '\n')
            return 'break'
        self.command_history.append(text)
        self.command_index = len(self.command_history)
        try:
            args = shlex.split(text)
            if args == ['/server-stop']:
                self.stop_server()
                return 'break'
            if args and args[0].lower() in ('ollama', 'ollama.exe'):
                args.pop(0)
            if args == ['serve']:
                self.start_server()
                return 'break'
            if not args or args[0] not in {'list', 'ps', 'show', 'pull', 'run', 'stop', 'rm', 'cp', 'help', '--help', '--version', '-v'}:
                raise ValueError('지원 명령: ollama list, ps, show, pull, run, stop, rm, cp, help, --version')
            if {'pull', 'chat', 'server', 'installer'} & self.busy:
                raise ValueError('진행 중인 앱 작업이 끝난 뒤 명령을 실행하세요.')
            exe = find_ollama()
            if not exe:
                raise ValueError('Ollama가 설치되어 있지 않습니다. 상단의 Ollama 설치를 먼저 실행하세요.')
            if args[0] == 'rm' and not messagebox.askyesno('모델 삭제', '지정한 로컬 모델을 삭제할까요?\n' + ' '.join(args[1:])):
                return 'break'
            if self.engine == 'lemonade' and args[0] == 'cp':
                raise ValueError('Lemonade는 모델 복사(cp)를 지원하지 않습니다.')
            self.console_runner = ConsoleRunner(self.client.base_url)
            runner = self.console_runner
            def work():
                if self.engine == 'lemonade' and args[0] == 'run' and len(args) > 1:
                    self.client.prepare_chat({'model': args[1], 'options': {'num_ctx': self.performance['context_length']}})
                return runner.run([exe] + args, lambda chunk: self.emit(self.console_write, chunk))
            def done(code):
                self.console_write(f'\n[명령 종료 · 코드 {code}]\n')
                self.refresh()
            self.job('console', work, done, quiet=True)
        except ValueError as exc:
            self.console_write('[안내] ' + str(exc) + '\n')
        return 'break'

    def console_stop(self):
        if self.install_terminal_active:
            self.stop_terminal_install()
            return
        if 'console' in self.busy:
            self.console_runner.stop()
            self.console_write('\n[명령 중지 요청 — Ollama 서버는 유지됩니다.]\n')

    def follow_server_log(self, process, offset):
        def follow():
            try:
                with (DATA / 'server.log').open('r', encoding='utf-8', errors='replace') as source:
                    source.seek(offset)
                    while not self.closed:
                        chunk = source.read(8192)
                        if chunk:
                            self.emit(self.console_write, chunk)
                        elif process.poll() is not None:
                            break
                        else:
                            time.sleep(0.15)
            except OSError as exc:
                self.emit(self.console_write, f'[서버 로그 읽기 실패] {exc}\n')
        threading.Thread(target=follow, daemon=True).start()

    @staticmethod
    def append(widget, text, max_chars=None):
        widget.configure(state='normal')
        widget.insert('end', text)
        if max_chars:
            count = widget.count('1.0', 'end-1c', 'chars')
            excess = (count[0] if count else 0) - max_chars
            if excess > 0:
                widget.delete('1.0', f'1.0+{excess}c')
        widget.see('end')
        widget.configure(state='disabled')

    def trim_log_views(self):
        # Keep conversation widgets and self.history intact. Full access logs
        # remain on disk; only the displayed tail is bounded.
        for name in ('log_view', 'console_view', 'access_log_view', 'install_terminal_view', 'ai_install_terminal_view'):
            widget = getattr(self, name, None)
            if widget is None:
                continue
            count = widget.count('1.0', 'end-1c', 'chars')
            excess = (count[0] if count else 0) - 200000
            if excess > 0:
                widget.configure(state='normal')
                widget.delete('1.0', f'1.0+{excess}c')
                widget.configure(state='disabled')

    def clean_app_memory(self, automatic=False):
        if self.busy - {'refresh'}:
            if not automatic:
                self.memory_status.set('작업 완료 후 앱 RAM 정리를 실행하세요.')
            return
        self.trim_log_views()
        self.job('app-memory', lambda: clean_memory(trim=not automatic),
                 lambda text: self.memory_status.set(text), quiet=True)

    def auto_clean_memory(self):
        if self.closed:
            return
        if self.auto_memory.get():
            self.clean_app_memory(automatic=True)
        self.after(60000, self.auto_clean_memory)

    def failure(self, key, text, quiet):
        self.log(f'{key}: {text}')
        if key == 'open-webui':
            self.webui_install_status.set('실패 · 다시 시도해주세요')
            self.ai_install_write(text + '\n')
        if key == 'pull':
            self.progress_text.set(text)
        if key == 'search':
            self.progress_text.set('공식 모델 검색 실패: ' + text)
        if key == 'chat':
            self.access_log('AI 오류', text)
            self.append(self.transcript, '\n[응답 실패] ' + text + '\n')
            self.send_button.configure(state='normal')
        if not quiet:
            messagebox.showerror('작업 안내', text, parent=self)

    def open_ollama_folder(self, kind):
        try:
            if kind == 'install':
                executable = find_lemonade() if self.engine == 'lemonade' else find_ollama()
                if not executable:
                    messagebox.showinfo('설치 폴더', 'Ollama 설치 위치를 찾지 못했습니다. 먼저 설치하거나 PATH를 확인하세요.', parent=self)
                    return
                folder = Path(executable).resolve().parent
            else:
                folder = Path.home() / '.flm' / 'models' if self.engine == 'lemonade' else models_directory()
            if not folder.is_dir():
                messagebox.showinfo('폴더 없음', f'아직 폴더가 없거나 접근할 수 없습니다.\n{folder}\n\n모델 다운로드 전이라면 먼저 모델을 설치하세요.\n사용자 지정 위치는 OLLAMA_MODELS 설정 후 앱을 다시 실행하세요.', parent=self)
                return
            if os.name == 'nt':
                os.startfile(str(folder))
            else:
                webbrowser.open(folder.as_uri())
            self.log(f'폴더 열기: {folder}')
        except OSError as exc:
            messagebox.showerror('폴더 열기 실패', str(exc), parent=self)

    def monitor_resources(self):
        sampler = ResourceSampler()
        while not self.monitor_stop.is_set():
            started = time.monotonic()
            sample = sampler.sample()
            connected, placement = self.server_sample
            sample['connected'] = 100 if connected else 0
            sample['placement'] = placement
            if self.monitor_stop.is_set():
                break
            self.emit(self.resource_panel.update_sample, sample)
            self.monitor_stop.wait(max(0.1, 5 - (time.monotonic() - started)))

    def update_installed_inventory(self, models):
        names = [item['name'] for item in models]
        self.inventory_models.configure(values=names)
        if self.inventory_selected.get() not in names:
            self.inventory_selected.set(names[0] if names else '')
        self.inventory_status.set(f'설치된 모델 {len(names)}개 · 조회 전용: 목록에서 골라도 사용할 모델과 메모리 로딩은 바뀌지 않습니다.')

    def installed_models_with_connection(self, client, settings):
        try:
            return client.get('/api/tags').get('models', [])
        except (urllib.error.URLError, ConnectionRefusedError) as exc:
            reason = getattr(exc, 'reason', exc)
            if not isinstance(reason, ConnectionRefusedError):
                raise
        # An explicit inventory request may start the engine, but must never
        # select, download, or preload a model (including Lemonade FLM models).
        if self.client is not client:
            raise RuntimeError('실행 엔진이 변경되었습니다. 목록을 다시 조회하세요.')
        if 'server' in self.busy:
            raise RuntimeError('서버 연결 작업 중입니다. 잠시 후 목록을 다시 조회하세요.')
        exe = find_lemonade() if client.engine == 'lemonade' else find_ollama()
        if not exe:
            raise RuntimeError('AI 엔진이 설치되어 있지 않습니다. 엔진 설치 후 다시 조회하세요.')
        self.emit(self.inventory_status.set, '서버 시작 및 연결 중… · 모델은 로딩하지 않습니다.')
        if client.engine == 'lemonade':
            self.start_npu_server_worker(exe, settings, prepare_model=False)
        else:
            self.start_server_worker(exe, settings)
        return client.get('/api/tags').get('models', [])

    def refresh_installed_inventory(self):
        client = self.client
        settings = dict(getattr(self, 'performance', {}))
        self.inventory_status.set('설치 목록 조회 중…')

        def work():
            try:
                return App.installed_models_with_connection(self, client, settings), None
            except Exception as exc:
                return [], str(exc)

        def done(result):
            if self.client is not client:
                return
            models, error = result
            if error:
                self.inventory_status.set('조회 실패 · 서버 시작/설치 상태를 확인하세요: ' + error)
            else:
                self.update_installed_inventory(models)

        # Never use refresh/refreshed here: those also synchronize the active
        # model used by chat. Browsing this tab has its own selection variable.
        self.job('inventory', work, done)

    def show_installed_models(self):
        client = self.client
        settings = dict(getattr(self, 'performance', {}))
        window = tk.Toplevel(self)
        window.title('설치된 모델 · ' + ENGINE_LABELS[self.engine])
        window.geometry('740x420')
        window.minsize(540, 300)
        frame = ttk.Frame(window, padding=14)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='설치된 모델 조회 전용 · 행을 눌러도 사용할 모델이나 로딩 상태는 바뀌지 않습니다.',
                  wraplength=680).pack(anchor='w', pady=(0, 10))
        table_frame = ttk.Frame(frame)
        table_frame.pack(fill='both', expand=True)
        table = ttk.Treeview(table_frame, columns=('name', 'size'), show='headings', selectmode='browse')
        table.heading('name', text='설치된 모델 이름')
        table.heading('size', text='파일 크기')
        table.column('name', width=470, minwidth=250)
        table.column('size', width=120, minwidth=100, anchor='e', stretch=False)
        scrollbar = ttk.Scrollbar(table_frame, orient='vertical', command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        table.pack(side='left', fill='both', expand=True)
        status = tk.StringVar(window)
        footer = ttk.Frame(frame)
        footer.pack(fill='x', pady=(10, 0))
        ttk.Label(footer, textvariable=status, wraplength=440).pack(side='left', fill='x', expand=True)

        def refresh_list():
            refresh_button.configure(state='disabled')
            status.set('설치된 모델 조회 중…')
            # Capture this window's engine and keep this read separate from
            # refreshed(), which synchronizes the active model selection.
            def work():
                try:
                    return App.installed_models_with_connection(self, client, settings), None
                except Exception as exc:
                    return [], str(exc)

            def done(result):
                if not window.winfo_exists():
                    return
                models, error = result
                table.delete(*table.get_children())
                for item in models:
                    size = item.get('size')
                    size_text = f'{size / (1024 ** 3):.2f} GB' if isinstance(size, (int, float)) and size > 0 else '정보 없음'
                    table.insert('', 'end', values=(item['name'], size_text))
                status.set('조회 실패 · 서버 연결을 확인하세요: ' + error if error else
                           f'설치된 모델 {len(models)}개' if models else '설치된 모델이 없습니다.')
                refresh_button.configure(state='normal')

            self.job('inventory:' + str(window), work, done)

        refresh_button = ttk.Button(footer, text='목록 새로고침', command=refresh_list)
        refresh_button.pack(side='left', padx=8)
        ttk.Button(footer, text='닫기', command=window.destroy).pack(side='left')
        refresh_list()

    def refresh(self, full=True):
        if 'refresh' in self.busy:
            return
        if full and 'installer' not in self.busy:
            exe = find_lemonade() if self.engine == 'lemonade' else find_ollama()
            self.install_status.set(ENGINE_LABELS[self.engine] + ' · 설치 위치: ' + (exe or '미설치'))
        if full:
            lemonade_exe = find_lemonade()
            if 'lemonade-install' not in self.busy:
                self.lemonade_install_status.set('설치됨' if lemonade_exe else '미설치')
            if 'fastflowlm-install' not in self.busy:
                self.fastflowlm_install_status.set('설치 가능' if find_lemonade_cli(lemonade_exe) else 'Lemonade Server 설치 필요')
        client = self.client
        update_catalog = full or time.monotonic() - self.catalog_checked_at >= 30
        cached_version, cached_models = self.cached_version, self.cached_models
        def work():
            try:
                version = client.get('/api/version')['version'] if update_catalog or not cached_version else cached_version
                models = client.get('/api/tags').get('models', []) if update_catalog else cached_models
                try:
                    running = client.get('/api/ps').get('models', [])
                except Exception:
                    client.get('/api/version', timeout=1)
                    running = None
                return version, models, running
            except Exception:
                return None, [], None
        def done(result):
            if self.client is not client:
                return
            if update_catalog and result[0] is not None:
                self.catalog_checked_at = time.monotonic()
                self.cached_version, self.cached_models = result[:2]
            self.refreshed(result)
        self.job('refresh', work, done, quiet=True)

    def refreshed(self, result):
        version, models = result[:2]
        self.update_installed_inventory(models)
        running = result[2] if len(result) > 2 else None
        was_online = self.online
        self.online = version is not None
        self.server_sample = (self.online, model_placement(running, self.engine)
                              if running is not None else '모델 배치 조회 대기' if self.online else '서버 연결 안 됨')
        self.status.set(f'서버 동작 중 · {version}' if self.online else '서버 응답 없음')
        color = '#16a34a' if self.online else '#94a3b8'
        self.server_light.itemconfigure(self.server_light_dot, fill=color)
        self.server_status_label.configure(foreground=('#4ade80' if self.ui_theme == 'dark' else '#15803d') if self.online else '#64748b')
        if self.online and not was_online:
            self.log('서버 동작 확인: ' + ENGINE_LABELS[self.engine])
            self.access_log('접속', f'{ENGINE_LABELS[self.engine]} · version={version} · {self.client.base_url}')
        elif was_online and not self.online:
            self.log('서버 응답이 없어 표시등을 껐습니다.')
            self.access_log('접속 종료', '서버 응답 없음 · ' + self.client.base_url)
        if not self.online:
            self.running_models_snapshot = {}
        names = [m['name'] for m in models]
        if self.models.cget('values') != tuple(names):
            self.models.configure(values=names)
        starting = getattr(self, 'startup_model_pending', False) is True
        if names and self.selected.get() not in names and not starting and not {'chat', 'server'} & self.busy:
            self.selected.set(names[0])
            self.select_model()

        if running is not None and not starting and not {'chat', 'server'} & self.busy:
            candidate, self.running_models_snapshot = running_model_change(self.running_models_snapshot, running)
            if candidate and candidate in names and candidate != self.selected.get():
                self.selected.set(candidate)
                self.select_model(preserve_chat=True)
                self.show_external_model_ready(candidate)
                self.log('외부 앱의 모델 사용 감지: 사용할 모델을 ' + candidate + '로 변경했습니다.')

    def show_external_model_ready(self, model):
        if self.model_loading is not None:
            return
        self.model_loading_bar.stop()
        self.model_loading_bar.configure(mode='determinate', value=100)
        self.model_loading_text.set(model + ' · 외부 앱에서 모델 로딩 / 사용 확인 · 준비 완료')

    def load_startup_model(self):
        if self.closed:
            return
        if self.busy - {'refresh'}:
            self.after(250, self.load_startup_model)
            return
        self.load_model(startup=True)

    def load_model(self, startup=False):
        if self.busy - {'refresh'}:
            self.log('진행 중인 작업이 끝난 뒤 모델을 로딩하세요.')
            return
        client = self.client
        try:
            model = model_name(self.selected.get() or DEFAULT_MODELS[self.engine])
        except ValueError as exc:
            messagebox.showinfo('모델 선택', str(exc), parent=self)
            return
        settings = effective_performance({'performance': self.performance,
                                          'model_profiles': self.model_profiles}, model)
        self.selected.set(model)
        self.select_model()
        self.begin_model_loading('startup', model)
        self.load_model_button.configure(state='disabled')
        self.models.configure(state='disabled')

        def work():
            try:
                try:
                    client.get('/api/version')
                except Exception:
                    exe = find_lemonade() if client.engine == 'lemonade' else find_ollama()
                    if not exe:
                        raise RuntimeError('모델을 로딩하려면 먼저 AI 엔진을 설치하세요.')
                    if client.engine == 'lemonade':
                        self.start_npu_server_worker(exe, settings, prepare_model=False)
                    else:
                        self.start_server_worker(exe, settings)
                names = [item['name'] for item in client.get('/api/tags').get('models', [])]
                if startup:
                    running = client.get('/api/ps').get('models', [])
                    if running:
                        self.emit(self.keep_running_models, running)
                        return None
                if model not in names:
                    raise RuntimeError(f'모델 {model}이 설치되어 있지 않습니다. 먼저 모델을 설치하세요.')
                if client.engine == 'lemonade':
                    client.post('/api/v1/load', {'model_name': model.removesuffix(':latest'),
                                                'ctx_size': settings['context_length']})
                else:
                    safe_draft = run_ollama_model(None, client, model, settings,
                                                 lambda text: self.emit(self.console_write, text))
                    if safe_draft:
                        self.emit(self.safe_draft_models.add, model)
            except Exception:
                self.emit(self.finish_model_loading, 'startup', False)
                raise
            finally:
                if startup:
                    self.emit(setattr, self, 'startup_model_pending', False)
                self.emit(self.load_model_button.configure, {'state': 'normal'})
                self.emit(self.models.configure, {'state': 'readonly'})
            self.emit(self.finish_model_loading, 'startup', True)
            return model

        def done(name):
            if name:
                self.log(('시작 모델 로딩 완료: ' if startup else '선택 모델 로딩 완료: ') + name)
            self.refresh()

        self.job('server', work, done)

    def keep_running_models(self, running):
        names = [item.get('name') or item.get('model') for item in running]
        self.finish_model_loading('startup', True)
        if len(names) == 1 and names[0]:
            self.selected.set(names[0])
            self.select_model()
        self.model_loading_text.set('기존 서버 모델 유지 · ' + ', '.join(filter(None, names)))
        self.log('기존 모델을 유지하고 시작 시 추가 로딩을 생략했습니다.')

    def poll(self):
        if not self.closed:
            self.refresh(full=False)
            self.after(2000, self.poll)

    def build_performance(self, frame):
        # Actions stay visible while only the settings column scrolls.
        actions = ttk.Frame(frame, padding=(12, 0, 0, 0))
        actions.pack(side='right', fill='y')
        ttk.Label(actions, text='설정 적용 · 관리', font=('맑은 고딕', 11, 'bold')).pack(anchor='w', pady=(0, 6))
        for label, command in [
                ('성능 설정 저장', self.save_performance),
                ('선택 모델에 저장', self.save_model_profile),
                ('빠른 응답 프리셋', self.fast_performance),
                ('RAM 절약 프리셋', self.small_gpu_performance),
                ('기본값', lambda: self.set_performance_fields(PERFORMANCE_DEFAULTS)),
                ('미사용 모델 RAM 해제', self.release_idle_models),
                ('GPU / NPU 사용 확인', self.check_gpu)]:
            ttk.Button(actions, text=label, command=command, width=25).pack(fill='x', pady=3)
        settings = ttk.Frame(frame)
        settings.pack(side='left', fill='both', expand=True)
        viewport = tk.Canvas(settings, bg='#111827', highlightthickness=0)
        scrollbar = ttk.Scrollbar(settings, orient='vertical', command=viewport.yview)
        scrollbar.pack(side='right', fill='y')
        viewport.pack(side='left', fill='both', expand=True)
        viewport.configure(yscrollcommand=scrollbar.set)
        content = ttk.Frame(viewport)
        window = viewport.create_window((0, 0), window=content, anchor='nw')
        content.bind('<Configure>', lambda event: viewport.configure(scrollregion=viewport.bbox('all')))
        viewport.bind('<Configure>', lambda event: viewport.itemconfigure(window, width=event.width))
        frame = content
        ttk.Label(frame, text='Ollama 응답 속도와 메모리', font=('맑은 고딕', 16, 'bold')).pack(anchor='w')
        intro = ttk.Label(frame, text='서버 옵션은 저장 후 서버 재시작으로 적용합니다. 다른 앱의 요청 옵션이 서버 기본값보다 우선합니다.', wraplength=500)
        intro.pack(fill='x', pady=8)
        fields_frame = ttk.Frame(frame)
        fields_frame.pack(fill='x')
        for column in (0, 1):
            fields_frame.columnconfigure(column, weight=1, uniform='performance')
        self.performance_vars = {}
        fields = [('keep_alive', '모델 유지 시간', ['0', '5m', '10m', '30m', '1h', '-1']),
                  ('context_length', '컨텍스트 토큰 (512~131072)', None),
                  ('num_parallel', '동시 요청 수 (1~8)', None),
                  ('max_loaded_models', '동시 상주 모델 수 (1~8)', None),
                  ('num_gpu', '관리자 대화 GPU 레이어 (-1: 자동 / 0: CPU / 1~256: 일부 배치)', None),
                  ('kv_cache_type', 'KV 캐시 유형', ['f16', 'q8_0', 'q4_0']),
                  ('num_predict', '관리자 대화 최대 출력 토큰 (1~32768)', None),
                  ('thinking', '관리자 대화 추론 (auto: 기본 / off: 끄기 / low: 최소)', ['auto', 'off', 'low'])]
        field_labels = []
        for index, (key, label, choices) in enumerate(fields):
            row = ttk.Frame(fields_frame)
            row.grid(row=index // 2, column=index % 2, sticky='new', padx=(0, 12), pady=4)
            field_label = ttk.Label(row, text=label, wraplength=250)
            field_label.pack(fill='x', pady=(0, 3))
            field_labels.append(field_label)
            variable = tk.StringVar(value=str(self.performance[key]))
            self.performance_vars[key] = variable
            widget = (ttk.Combobox(row, textvariable=variable, values=choices, state='readonly', width=18)
                      if choices else ttk.Entry(row, textvariable=variable, width=20))
            widget.pack(fill='x')
        self.performance_vars['integrated_gpu'] = tk.BooleanVar(value=self.performance['integrated_gpu'])
        ttk.Checkbutton(frame, text='내장 GPU 활성화 (Vulkan · 재시작 필요)', variable=self.performance_vars['integrated_gpu']).pack(anchor='w', pady=4)
        self.performance_vars['flash_attention'] = tk.BooleanVar(value=self.performance['flash_attention'])
        ttk.Checkbutton(frame, text='Flash Attention 사용', variable=self.performance_vars['flash_attention']).pack(anchor='w', pady=8)
        help_text = ttk.Label(frame, wraplength=500, text='CHAT에도 유지 시간·컨텍스트·GPU 레이어를 적용합니다. 선택 모델에 저장하면 모델별 요청 설정을 유지합니다.\n서버 설정(Vulkan·KV 캐시·동시 요청)은 전역 설정 저장 후 재시작해야 적용됩니다.\n0: 답변 후 모델 해제 / -1: 계속 유지. 양자화 캐시는 Flash Attention이 필요하며 정확도에 영향을 줄 수 있습니다.\n추론 off/low는 GPT-OSS에서 low로 적용됩니다. 다른 모델은 추론을 끕니다. 미지원 모델은 auto를 사용하세요.')
        help_text.pack(fill='x', pady=8)

        def resize_settings(event):
            viewport.itemconfigure(window, width=event.width)
            for label in (intro, help_text):
                label.configure(wraplength=max(100, event.width - 12))
            for label in field_labels:
                label.configure(wraplength=max(100, event.width // 2 - 18))

        viewport.bind('<Configure>', resize_settings)

        def scroll_settings(event):
            if viewport.winfo_exists() and viewport.winfo_ismapped():
                viewport.yview_scroll(-1 if event.delta > 0 or event.num == 4 else 1, 'units')
                return 'break'

        def bind_scroll(widget):
            # Comboboxes retain their own wheel selection behavior.
            if not isinstance(widget, ttk.Combobox):
                for sequence in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
                    widget.bind(sequence, scroll_settings, add='+')
            for child in widget.winfo_children():
                bind_scroll(child)

        bind_scroll(viewport)

    def save_model_profile(self):
        model = self.selected.get()
        if not model:
            return
        try:
            settings = validate_performance({key: var.get() for key, var in self.performance_vars.items()})
            self.model_profiles[model] = settings
            DATA.mkdir(exist_ok=True)
            (DATA / 'settings.json').write_text(json.dumps({'engine': self.engine, 'theme': self.ui_theme, 'model': model, 'performance': self.performance,
                'model_profiles': self.model_profiles, 'tray_enabled': self.tray_enabled.get()}, ensure_ascii=False), 'utf-8')
            self.log(model + ' 성능 프로필 저장: 관리자 대화와 CHAT 다음 요청부터 적용')
        except (ValueError, OSError) as exc:
            messagebox.showerror('설정 저장 실패', str(exc), parent=self)

    def release_idle_models(self):
        if self.busy - {'refresh'}:
            self.log('작업 완료 후 메모리 해제를 실행하세요.')
            return
        selected = self.selected.get()
        def work():
            released = []
            for model in self.client.get('/api/ps').get('models', []):
                name = model.get('name') or model.get('model')
                if name and name != selected:
                    if self.engine == 'lemonade':
                        self.client.post('/api/v1/unload', {'model_name': name.removesuffix(':latest')})
                    else:
                        for _ in self.client.stream('/api/generate', {'model': name, 'keep_alive': 0}):
                            pass
                    released.append(name)
            return released
        self.job('memory', work, lambda names: self.log('모델 RAM 해제: ' + (', '.join(names) or '해제할 미사용 모델 없음')))

    def check_gpu(self):
        self.notebook.select(self.console_tab)
        if self.engine == 'lemonade':
            self.job('placement', lambda: self.client.get('/api/v1/health'),
                     lambda result: self.console_write(json.dumps(result, ensure_ascii=False, indent=2) + '\n'))
            return
        if 'console' in self.busy or self.install_terminal_active:
            self.console_write('실행 중인 명령을 먼저 중지하세요.\n')
            return
        self.command.set('ollama ps')
        self.console_execute()

    def set_performance_fields(self, settings):
        for key, variable in self.performance_vars.items():
            variable.set(settings[key])

    def fast_performance(self):
        self.set_performance_fields(dict(PERFORMANCE_DEFAULTS, keep_alive='30m', num_predict=1024, thinking='off'))

    def small_gpu_performance(self):
        self.set_performance_fields(dict(PERFORMANCE_DEFAULTS, integrated_gpu=True,
                                         context_length=2048, keep_alive='30m', num_predict=1024, thinking='off'))

    def save_performance(self):
        try:
            settings = validate_performance({key: var.get() for key, var in self.performance_vars.items()})
            DATA.mkdir(exist_ok=True)
            (DATA / 'settings.json').write_text(json.dumps({'engine': self.engine, 'theme': self.ui_theme, 'model': self.selected.get(), 'performance': settings, 'model_profiles': self.model_profiles, 'tray_enabled': self.tray_enabled.get()}, ensure_ascii=False), 'utf-8')
        except (ValueError, OSError) as exc:
            messagebox.showerror('설정 저장 실패', str(exc), parent=self)
            return
        self.performance = settings
        self.log('성능 설정 저장 완료. 서버 옵션: 서버 재시작 / 관리자 대화 옵션: 다음 요청부터 적용')
        messagebox.showinfo('성능 설정 저장', '서버 옵션은 서버 재시작하면 적용됩니다.\n기존 서버를 사용하는 다른 앱에도 영향을 줍니다.\n관리자 대화 옵션은 다음 요청부터 적용됩니다.', parent=self)

    def start_server(self):
        self.notebook.select(self.console_tab)
        if {'pull', 'chat', 'memory'} & self.busy:
            self.log('모델 작업이 끝난 뒤 서버를 시작하세요.')
            return
        if 'console' in self.busy:
            self.console_write('실행 중인 콘솔 명령을 먼저 중지하세요.\n')
            return
        if 'server' in self.busy:
            return
        exe = find_lemonade() if self.engine == 'lemonade' else find_ollama()
        if not exe:
            messagebox.showinfo('엔진 설치 필요', 'Lemonade Server를 설치하세요: https://lemonade-server.ai' if self.engine == 'lemonade' else '먼저 Ollama 설치 버튼으로 설치하세요.')
            return
        settings = dict(self.performance)
        self.job('server', lambda: self.start_server_worker(exe, settings), lambda text: (self.log(text), self.refresh()))

    def start_server_worker(self, exe, settings):
        if self.client.engine == 'lemonade':
            return self.start_npu_server_worker(exe, settings)
        try:
            self.client.get('/api/version')
            return '이미 실행 중인 서버에 연결했습니다. 성능 설정 적용은 서버 재시작이 필요합니다.'
        except Exception:
            pass
        DATA.mkdir(exist_ok=True)
        # The server only listens on loopback. Allow browser-based chat UIs
        # served from any local origin to call the Ollama API directly.
        env = dict(os.environ, OLLAMA_HOST='127.0.0.1:11434', OLLAMA_ORIGINS='*')
        nvidia_uuid = preferred_nvidia_gpu()
        env.update(gpu_preference_environment(settings, nvidia_uuid))
        with (DATA / 'server.log').open('ab') as output:
            offset = output.tell()
            self.process = subprocess.Popen([exe, 'serve'], env=env, stdout=output,
                                            stderr=output, creationflags=NO_WINDOW)
        gpu_note = f' · NVIDIA 외장 GPU 우선 ({nvidia_uuid})' if nvidia_uuid else ''
        self.emit(self.console_write, '> ollama serve' + gpu_note + '\n')
        self.follow_server_log(self.process, offset)
        for _ in range(30):
            try:
                self.client.get('/api/version', timeout=1)
                return '서버가 시작되었습니다.'
            except Exception:
                if self.process.poll() is not None:
                    raise RuntimeError('서버가 종료되었습니다. .data/server.log를 확인하세요.')
                time.sleep(0.5)
        raise RuntimeError('서버 시작 확인 시간이 초과되었습니다. 로그를 확인하세요.')

    def start_npu_server_worker(self, exe, settings, prepare_model=True):
        try:
            self.client.get('/api/version')
        except Exception:
            DATA.mkdir(exist_ok=True)
            with (DATA / 'lemonade.log').open('ab') as output:
                self.process = subprocess.Popen([exe], stdout=output, stderr=output, creationflags=NO_WINDOW)
            for _ in range(60):
                try:
                    self.client.get('/api/version', timeout=1)
                    break
                except Exception:
                    time.sleep(0.5)
            else:
                raise RuntimeError('Lemonade 시작 실패. .data/lemonade.log를 확인하세요.')
        if not prepare_model:
            return 'Lemonade 서버 연결 완료'
        models = self.client.get('/api/tags')['models']
        available = [m['name'] for m in models if m.get('details', {}).get('family') == 'flm']
        if not available:
            return 'Lemonade 연결 완료. 모델 검색에서 FLM 모델을 설치하세요.'
        selected = self.selected.get()
        preferred = 'qwen3-it-4b-FLM:latest'
        selected = selected if selected in available else preferred if preferred in available else available[0]
        self.emit(self.begin_model_loading, 'server', selected)
        try:
            self.client.prepare_chat({'model': selected, 'options': {'num_ctx': settings['context_length']}})
        except Exception:
            self.emit(self.finish_model_loading, 'server', False)
            raise
        self.emit(self.finish_model_loading, 'server', True)
        return 'Lemonade + FastFlowLM NPU 서버 준비 완료 · turbo · ' + selected


    def stop_server(self):
        if 'server' in self.busy:
            return
        if {'pull', 'chat', 'console'} & self.busy:
            messagebox.showinfo('작업 중', '모델 설치 또는 응답 작업이 끝난 뒤 서버를 정지하세요.')
            return
        owned = self.process is not None and self.process.poll() is None
        if not owned and not messagebox.askyesno('기존 AI 서버 정지',
                '선택한 엔진의 서버를 종료할까요?\n다른 앱에서 진행 중인 AI 작업도 중단될 수 있습니다.'):
            return
        self.job('server', lambda: self.stop_server_worker(owned), lambda text: (self.log(text), self.refresh()))

    def stop_server_worker(self, owned):
        if self.client.engine == 'lemonade':
            # A stalled/unavailable HTTP server must not prevent quitting the tray.
            try:
                self.client.post('/api/v1/unload', {}, timeout=5)
            except Exception:
                pass
            exe = find_lemonade()
            if not exe or os.name != 'nt':
                raise RuntimeError('Lemonade 실행 파일을 찾을 수 없어 종료하지 못했습니다.')
            path = str(Path(exe).resolve()).replace("'", "''")
            # Query executable paths without WMI/CIM, and limit termination to this install.
            # /T also closes the FLM/backend children owned by the server.
            script = ("$ErrorActionPreference='Stop'; $p='" + path + "'; "
                      "$targets=@(Get-Process -Name LemonadeServer -ErrorAction SilentlyContinue | "
                      "Where-Object { $_.Path -eq $p }); "
                      "foreach ($target in $targets) { "
                      "& taskkill.exe /PID $target.Id /T /F | Out-Null; "
                      "if ($LASTEXITCODE -ne 0 -and (Get-Process -Id $target.Id -ErrorAction SilentlyContinue)) "
                      "{ throw 'Lemonade process termination failed' } }; "
                      "foreach ($target in $targets) { Wait-Process -Id $target.Id -Timeout 10 -ErrorAction SilentlyContinue }; "
                      "$remaining=@(Get-Process -Name LemonadeServer -ErrorAction SilentlyContinue | "
                      "Where-Object { $_.Path -eq $p }); "
                      "if ($remaining.Count) { throw 'Lemonade tray is still running' }")
            subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
                           check=True, capture_output=True, creationflags=NO_WINDOW, timeout=20)
            self.process = None
        elif owned:
            self.process.terminate()
            self.process.wait(timeout=10)
        elif os.name == 'nt':
            exe = find_ollama()
            if not exe:
                raise RuntimeError('실행 파일 경로를 확인할 수 없습니다. 시스템 트레이에서 Ollama를 종료하세요.')
            # Only terminate binaries from the discovered Ollama installation directory.
            directory = str(Path(exe).resolve().parent).replace("'", "''")
            script = "$d='" + directory + "'; Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and ([IO.Path]::GetDirectoryName($_.ExecutablePath) -eq $d) -and ($_.Name -in @('ollama app.exe','ollama.exe')) } | Sort-Object Name | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop }"
            subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
                           check=True, capture_output=True, creationflags=NO_WINDOW, timeout=20)
        else:
            raise RuntimeError('외부에서 시작한 서버는 해당 터미널/서비스에서 종료하세요.')
        for _ in range(10):
            try:
                self.client.get('/api/version', timeout=1)
            except Exception:
                return '서버 정지를 확인했습니다.'
            time.sleep(0.5)
        raise RuntimeError('서버가 여전히 응답합니다. 시스템 트레이나 서비스 설정을 확인하세요.')


    def restart_server(self):
        if 'server' in self.busy:
            return
        if {'pull', 'chat', 'console', 'installer', 'memory'} & self.busy:
            messagebox.showinfo('작업 중', '진행 중인 작업이 끝난 뒤 서버를 재시작하세요.', parent=self)
            return
        exe = find_lemonade() if self.engine == 'lemonade' else find_ollama()
        if not exe:
            messagebox.showinfo('Ollama 설치 필요', '먼저 Ollama를 설치하세요.', parent=self)
            return
        owned = self.process is not None and self.process.poll() is None
        settings = dict(self.performance)
        self.notebook.select(self.console_tab)
        self.status.set('서버 재시작 중…')
        def work():
            try:
                self.client.get('/api/version', timeout=1)
                running = True
            except Exception:
                running = False
            if owned or running:
                self.stop_server_worker(owned)
            result = self.start_server_worker(exe, settings)
            if result.startswith('이미 실행'):
                raise RuntimeError('다른 서버가 다시 시작되어 설정 적용을 확인할 수 없습니다.')
            return '저장된 성능 설정으로 서버 재시작 완료'
        self.job('server', work, lambda text: (self.log(text), self.refresh()))

    def open_download_folder(self):
        try:
            self.installer_path.parent.mkdir(parents=True, exist_ok=True)
            os.startfile(str(self.installer_path.parent))
        except OSError as exc:
            messagebox.showerror('다운로드 폴더 열기', str(exc), parent=self)

    def stop_installer_download(self):
        self.installer_cancel.set()
        if self.chat_server is not None:
            self.chat_server.shutdown()
            self.chat_server.server_close()
            self.chat_server = None
        self.stop_download_button.configure(state='disabled')
        self.download_status.set('다운로드 중지 중… 네트워크 응답 대기 시 약 10초 걸릴 수 있습니다.')

    def installer_finished(self):
        self.stop_download_button.configure(state='disabled')
        self.install_button.configure(state='normal')

    def launch_installer(self, installer, launched):
        # The main UI thread orders a stop click against installer launch.
        try:
            if not self.installer_cancel.is_set() and not self.closed:
                self.stop_download_button.configure(state='disabled')
                self.download_status.set('다운로드 완료 · 설치 마법사에서 설치를 완료하세요.')
                launched.append(subprocess.Popen([str(installer)]))
        except Exception as exc:
            launched.append(exc)

    def install(self):
        if 'console' in self.busy:
            messagebox.showinfo('명령 실행 중', '콘솔 명령을 먼저 중지하세요.')
            return
        if os.name != 'nt':
            webbrowser.open('https://ollama.com/download')
            return
        if 'installer' in self.busy:
            return
        if not messagebox.askyesno('Ollama 설치', f'공식 Windows 설치 파일을 다운로드하고 실행합니다.\n\n저장 위치: {self.installer_path}\n\n다운로드 중에는 중지할 수 있습니다.\n설치 마법사 실행 후에는 마법사에서 취소하세요. 계속할까요?', parent=self):
            return
        self.installer_cancel.clear()
        self.install_button.configure(state='disabled')
        self.stop_download_button.configure(state='normal')
        self.download_status.set('설치 파일 다운로드 연결 중…')
        def work():
            installer = self.installer_path
            try:
                last_update = 0
                def progress(count, total):
                    nonlocal last_update
                    now = time.monotonic()
                    if now - last_update >= 0.2 or count == total:
                        last_update = now
                        text = f'설치 파일 다운로드: {count / 1048576:.1f} MB' + (f' / {total / 1048576:.1f} MB' if total else '')
                        self.emit(lambda: None if self.installer_cancel.is_set() else self.download_status.set(text))
                download_installer(installer, self.installer_cancel, progress)
                if self.installer_cancel.is_set():
                    raise DownloadCancelled()
                self.emit(self.download_status.set, '다운로드 완료 · 디지털 서명 확인 중…')
                path = str(installer).replace("'", "''")
                script = "$s=Get-AuthenticodeSignature -LiteralPath '" + path + "'; if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Ollama') { exit 1 }"
                verified = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
                                          creationflags=NO_WINDOW, timeout=60)
                if verified.returncode:
                    raise RuntimeError('공식 Ollama 디지털 서명을 검증하지 못해 실행을 중단했습니다.')
                if self.installer_cancel.is_set():
                    raise DownloadCancelled()
                launched = []
                ready = threading.Event()
                def launch():
                    try:
                        self.launch_installer(installer, launched)
                    finally:
                        ready.set()
                self.emit(launch)
                while not ready.wait(0.1):
                    if self.closed:
                        raise DownloadCancelled()
                if not launched:
                    raise DownloadCancelled()
                if isinstance(launched[0], Exception):
                    raise launched[0]
                result = launched[0].wait()
                if result != 0:
                    raise RuntimeError(f'설치가 취소되었거나 실패했습니다 (코드 {result}).')
                if not find_ollama():
                    raise RuntimeError('설치 경로를 확인하지 못했습니다. 사용자 지정 설치라면 PATH에 Ollama를 추가하세요.')
                self.emit(self.download_status.set, 'Ollama 설치 완료')
                return 'Ollama 설치를 확인했습니다.'
            except DownloadCancelled:
                self.emit(self.download_status.set, '다운로드 중지됨 · 임시 파일 삭제 완료')
                return 'Ollama 설치 파일 다운로드를 중지했습니다.'
            except Exception:
                self.emit(self.download_status.set, '설치 작업 실패 · 다시 시도할 수 있습니다.')
                raise
            finally:
                self.emit(self.installer_finished)
        self.job('installer', work, lambda text: (self.log(text), self.refresh()))

    def search(self):
        query = self.query.get().strip()
        self.tag_request += 1
        self.progress_text.set('공식 라이브러리 검색 중…')
        if self.engine == 'lemonade':
            self.job('search', lambda: self.npu_catalog(query), self.show_results)
            return
        request = self.tag_request
        def done(rows):
            if request == self.tag_request and self.engine == 'ollama':
                self.catalog_parent = None
                self.show_results(rows)
        self.job('search', lambda: search_catalog(query), done)

    def open_catalog_site(self):
        webbrowser.open('https://fastflowlm.com/models/' if self.engine == 'lemonade'
                        else 'https://ollama.com/search')

    def npu_catalog(self, query):
        data = self.client.get('/api/v1/models?show_all=true', timeout=30)
        return [(m['id'],
                 f"Lemonade · {'FastFlowLM NPU' if m.get('recipe') == 'flm' else str(m.get('recipe', 'auto')).upper()} · {m.get('size', '?')} GB")
                for m in data.get('data', [])
                if 'chat' in m.get('labels', [])
                and query.lower() in m['id'].lower()]

    def show_results(self, rows):
        rows = list(rows)
        capacity = hardware_capacity()
        self.hardware_text.set(
            f"PC 기준: CPU {capacity['cpu_threads']}스레드 · "
            f"RAM {capacity['ram_available_gb']:.1f}/{capacity['ram_total_gb']:.1f} GB 사용 가능 · "
            f"VRAM {capacity['vram_free_gb']:.1f}/{capacity['vram_total_gb']:.1f} GB 사용 가능"
            + (f" · {capacity['gpu_name']}" if capacity['gpu_name'] else ''))
        self.results.delete(*self.results.get_children())
        for name, description in rows:
            fit = model_fit(model_size_gb(description), capacity,
                            npu='FastFlowLM NPU' in description)
            if self.engine == 'ollama':
                if 'cloud' in name.split(':')[-1].lower():
                    fit = 'Cloud · 계정/로그인 필요'
                elif 'MLX' in description or '-mlx' in name.lower():
                    fit = 'MLX · Apple Silicon용'
            self.results.insert('', 'end', values=(name, fit, description))
        self.progress_text.set(f'{len(rows)}개 모델을 가져왔습니다.' if rows else '검색 결과가 없습니다. 공식 사이트를 확인하거나 모델 이름을 직접 입력하세요.')
        can_go_back = self.engine == 'ollama' and (
            self.catalog_parent is not None or any(':' in name for name, _ in rows))
        self.catalog_back_button.configure(state='normal' if can_go_back else 'disabled')

    def back_catalog(self):
        if self.engine != 'ollama':
            return
        # Invalidate outstanding tag requests so they cannot reopen a child list.
        self.tag_request += 1
        if self.catalog_parent is None:
            # An exact model search opens tags directly. Its parent is the
            # unexpanded family search, even when there is no saved previous view.
            family = self.query.get().strip().split(':', 1)[0]
            request = self.tag_request
            self.progress_text.set('상위 모델 목록 조회 중…')
            def done(rows):
                if request == self.tag_request and self.engine == 'ollama':
                    self.query.set(family)
                    self.show_results(rows)
            self.job(f'catalog-parent-{request}', lambda: search_models(family), done)
            return
        parent = self.catalog_parent
        self.catalog_parent = None
        self.catalog_restoring = True
        self.query.set(parent['query'])
        self.show_results(parent['rows'])
        children = self.results.get_children()
        for item in children:
            if self.results.item(item, 'values')[0] == parent['selected']:
                self.results.selection_set(item)
                self.results.focus(item)
                break
        self.results.yview_moveto(parent['scroll'])
        self.target.set(parent['target'])
        self.tags.configure(values=parent['tags'])
        self.tags.set(parent['tag'])
        self.after_idle(lambda: setattr(self, 'catalog_restoring', False))

    def refresh_catalog_buttons(self):
        visible = set()
        for item in self.results.get_children():
            box = self.results.bbox(item, 'install')
            if not box:
                continue
            visible.add(item)
            if item not in self.catalog_buttons:
                name = self.results.item(item, 'values')[0]
                label = '태그 보기' if self.engine == 'ollama' and ':' not in name else '설치'
                self.catalog_buttons[item] = ttk.Button(
                    self.results, text=label,
                    command=lambda row=item: self.install_catalog_row(row))
            x, y, width, height = box
            self.catalog_buttons[item].place(x=x + 2, y=y, width=width - 4, height=height)
        for item in list(self.catalog_buttons):
            if item not in visible:
                self.catalog_buttons.pop(item).destroy()
        self.after(150, self.refresh_catalog_buttons)

    def install_catalog_row(self, item):
        self.results.selection_set(item)
        self.results.focus(item)
        self.install_catalog_model()

    def pick_result(self, _=None):
        if self.catalog_restoring:
            return
        selection = self.results.selection()
        if not selection:
            return
        name, _, description = self.results.item(selection[0], 'values')[:3]
        self.target.set(name if self.engine == 'lemonade' or ':' in name else name + ':latest')
        tag = name.split(':', 1)[1] if ':' in name else 'latest'
        self.tags.configure(values=[tag])
        self.tags.set(tag)
        if self.engine == 'lemonade' or ':' in name:
            return
        self.load_catalog_tags(name)

    def load_catalog_tags(self, name):
        selection = self.results.selection()
        parent = dict(
            rows=[(values[0], values[2]) for item in self.results.get_children()
                  for values in [self.results.item(item, 'values')]],
            query=self.query.get(), selected=(self.results.item(selection[0], 'values')[0]
                                             if selection else name),
            scroll=self.results.yview()[0], target=self.target.get(),
            tags=self.tags.cget('values'), tag=self.tags.get())
        self.tag_request += 1
        request = self.tag_request
        self.progress_text.set(name + ' 전체 태그와 크기 조회 중…')
        def done(rows):
            if request == self.tag_request and self.engine == 'ollama':
                self.catalog_parent = parent
                self.show_results(rows)
                self.tags.configure(values=[model.split(':', 1)[1] for model, _ in rows])
        self.job(f'tags-{request}', lambda: fetch_tag_models(name), done)

    def pick_tag(self, _=None):
        self.target.set(self.target.get().split(':')[0] + ':' + self.tags.get())

    def selected_catalog_result(self):
        selection = self.results.selection()
        if not selection:
            messagebox.showinfo('모델 선택', '검색 결과에서 모델을 먼저 선택하세요.')
            return None
        return self.results.item(selection[0], 'values')

    def install_catalog_model(self):
        result = self.selected_catalog_result()
        if not result:
            return
        name = result[0]
        if self.engine == 'ollama' and ':' not in name:
            self.load_catalog_tags(name)
            return
        self.target.set(name)
        tag = name.split(':', 1)[1] if ':' in name else 'latest'
        self.tags.set(tag)
        self.tags.configure(values=[tag])
        self.progress_text.set(name + ' 설치를 시작합니다.')
        self.pull()

    def open_model_site(self, name=None):
        if self.engine == 'lemonade':
            webbrowser.open('https://fastflowlm.com/models/')
            return
        if name is None:
            result = self.selected_catalog_result()
            if not result:
                return
            name = result[0]
        webbrowser.open('https://ollama.com/library/' + quote(name, safe='/:'))

    def show_model_details(self, _=None):
        result = self.selected_catalog_result()
        if not result:
            return
        name, fit, description = result[:3]
        window = tk.Toplevel(self)
        window.title(name + ' · 전체 설명')
        window.geometry('780x540')
        window.minsize(520, 360)
        frame = ttk.Frame(window, padding=16)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text=name, font=('맑은 고딕', 16, 'bold')).pack(anchor='w')
        ttk.Label(frame, text='검색 결과의 전체 설명입니다. 상세 문서는 공식 사이트에서 확인하세요.').pack(anchor='w', pady=8)
        body = ScrolledText(frame, wrap='word', font=('맑은 고딕', 11), padx=12, pady=12)
        body.pack(fill='both', expand=True)
        body.insert('1.0', f'PC 적합도: {fit}\n\n' + (description or '설명이 없습니다.'))
        body.configure(state='disabled')
        current = self.target.get()
        target = tk.StringVar(window, value=(name if ':' in name or self.engine == 'lemonade' else
                   current if current.split(':')[0] == name else name + ':latest'))
        row = ttk.Frame(frame)
        row.pack(fill='x', pady=(12, 0))
        ttk.Label(row, text='모델:태그').pack(side='left', padx=(0, 6))
        ttk.Entry(row, textvariable=target).pack(side='left', fill='x', expand=True)
        ttk.Button(row, text='콘솔에서 pull', command=lambda: self.pull_in_console(target.get())).pack(side='left', padx=6)
        ttk.Button(row, text='공식 사이트', command=lambda: self.open_model_site(name)).pack(side='left')

    def pull_in_console(self, name=None):
        if self.engine == 'lemonade':
            if name is not None:
                self.target.set(name)
            self.pull()
            return
        # Never send a new pull command to the stdin of an existing process.
        if self.install_terminal_active or {'console', 'pull', 'chat', 'server', 'installer'} & self.busy:
            messagebox.showinfo('작업 진행 중', '진행 중인 작업을 종료한 뒤 콘솔 pull을 실행하세요.')
            return
        try:
            name = model_name(self.target.get() if name is None else name)
        except ValueError as exc:
            messagebox.showerror('모델 이름', str(exc))
            return
        self.notebook.select(self.console_tab)
        self.command.set('ollama pull ' + shlex.quote(name))
        self.console_execute()
        self.command_entry.focus_set()

    def cancel_pull(self):
        if 'pull' in self.busy:
            self.cancel.set()
            self.progress_text.set('취소 요청됨 — 다음 서버 응답에서 연결을 닫습니다. 최대 120초 걸릴 수 있습니다.')

    def pull(self):
        if 'console' in self.busy:
            messagebox.showinfo('명령 실행 중', '콘솔 명령을 먼저 중지하세요.')
            return
        if 'pull' in self.busy:
            return
        if 'chat' in self.busy:
            messagebox.showinfo('대화 진행 중', '응답이 끝난 뒤 모델을 설치하세요.')
            return
        try:
            name = model_name(self.target.get())
        except ValueError as exc:
            messagebox.showerror('모델 이름', str(exc))
            return
        if not self.online:
            messagebox.showinfo('서버 필요', '먼저 서버를 시작하세요.')
            return
        self.cancel.clear()
        self.progress['value'] = 0
        self.progress_text.set(name + ' 설치 요청 중…')
        self.log('모델 설치 요청: ' + name)
        self.last_pull_log = None
        def work():
            success = False
            for item in self.client.stream('/api/pull', {'model': name, 'stream': True}, self.cancel):
                total, completed = item.get('total', 0), item.get('completed', 0)
                pct = completed / total * 100 if total else 0
                text = item.get('status', '')
                if total:
                    text += f' · 현재 파일 {pct:.1f}% ({completed / 1048576:.1f}/{total / 1048576:.1f} MB)'
                self.emit(self.update_progress, pct, text)
                success = item.get('status') == 'success'
            if not success:
                raise RuntimeError('완료 응답 없이 연결이 끝났습니다. 모델 목록을 확인하고 다시 시도하세요.')
            names = [item['name'] for item in self.client.get('/api/tags')['models']]
            expected = name if ':' in name else name + ':latest'
            if expected not in names:
                raise RuntimeError('다운로드 후 설치된 모델 목록에서 모델을 확인하지 못했습니다.')
            return expected
        self.job('pull', work, self.pulled)

    def update_progress(self, value, text):
        self.progress['value'] = value
        self.recommended_progress['value'] = value
        self.progress_text.set(text)
        marker = (text.split(' · ')[0], int(value) // 10)
        if marker != self.last_pull_log:
            self.console_write('[모델 설치] ' + text + '\n')
            self.last_pull_log = marker

    def pulled(self, name):
        self.update_progress(100, name + ' 설치 완료 — 사용할 모델로 선택했습니다.')
        self.selected.set(name)
        self.select_model()
        self.refresh()
        self.log(name + ' 설치 완료')

    def select_model(self, _=None, preserve_chat=False):
        DATA.mkdir(exist_ok=True)
        try:
            (DATA / 'settings.json').write_text(json.dumps({'engine': self.engine, 'theme': self.ui_theme, 'model': self.selected.get(), 'performance': self.performance, 'model_profiles': self.model_profiles, 'tray_enabled': self.tray_enabled.get()}, ensure_ascii=False), 'utf-8')
        except OSError as exc:
            self.log('설정 저장 실패: ' + str(exc))
        if self.selected.get():
            self.access_log('모델 선택', self.selected.get())
        self.set_performance_fields(effective_performance({'performance': self.performance, 'model_profiles': self.model_profiles}, self.selected.get()))
        if not preserve_chat:
            self.clear_chat()

    def clear_chat(self):
        if isinstance(self.__dict__.get('desktop_chat'), DesktopChat):
            self.desktop_chat.new()
            self.desktop_chat.model_label.set(self.selected.get())
            return
        if 'chat' in self.busy:
            return
        self.history = []
        self.transcript.configure(state='normal')
        self.transcript.delete('1.0', 'end')
        self.transcript.configure(state='disabled')

    def begin_model_loading(self, owner, model):
        if self.model_loading_timer is not None:
            self.after_cancel(self.model_loading_timer)
            self.model_loading_timer = None
        self.model_loading = (owner, model, time.monotonic())
        self.model_loading_bar.stop()
        self.model_loading_bar.configure(mode='determinate', maximum=100, value=0)
        self.tick_model_loading()

    def tick_model_loading(self):
        self.model_loading_timer = None
        if self.model_loading is None or self.closed:
            return
        _, model, started = self.model_loading
        elapsed = max(0, time.monotonic() - started)
        # The preload API only acknowledges completion, without byte/layer
        # progress. Keep the estimate below completion until that reply arrives.
        progress = min(95, int(95 * elapsed / (elapsed + 15)))
        self.model_loading_bar.configure(value=progress)
        self.model_loading_text.set(f'{model} · 모델 로딩 / 응답 준비 중… 예상 {progress}% · {int(elapsed)}초')
        self.model_loading_timer = self.after(200, self.tick_model_loading)

    def finish_model_loading(self, owner, success):
        if self.model_loading is None or self.model_loading[0] != owner:
            return
        _, model, started = self.model_loading
        self.model_loading = None
        if self.model_loading_timer is not None:
            self.after_cancel(self.model_loading_timer)
            self.model_loading_timer = None
        self.model_loading_bar.stop()
        self.model_loading_bar.configure(mode='determinate', value=100 if success else 0)
        state = '모델 준비 완료 · 100%' if success else '모델 로딩 / 응답 준비 실패'
        self.model_loading_text.set(f'{model} · {state} · {time.monotonic() - started:.1f}초')

    def send(self):
        if isinstance(self.__dict__.get('desktop_chat'), DesktopChat):
            return self.desktop_chat.send()
        if 'server' in self.busy:
            messagebox.showinfo('모델 준비 중', '서버와 기본 모델 준비가 끝난 뒤 대화를 시작하세요.')
            return 'break'
        if 'console' in self.busy:
            messagebox.showinfo('명령 실행 중', '콘솔 명령을 먼저 중지하세요.')
            return 'break'
        if 'chat' in self.busy:
            return 'break'
        if 'pull' in self.busy:
            messagebox.showinfo('설치 진행 중', '모델 설치가 끝난 뒤 대화를 시작하세요.')
            return 'break'
        text = self.prompt.get('1.0', 'end').strip()
        model = self.selected.get()
        if not text:
            return 'break'
        if not self.online or not model:
            messagebox.showinfo('모델 선택', '서버를 시작하고 설치된 모델을 선택하세요.')
            return 'break'
        messages = self.history + [{'role': 'user', 'content': text}]
        request = {'model': model, 'messages': messages, 'stream': True}
        request.update(chat_performance(effective_performance({'performance': self.performance, 'model_profiles': self.model_profiles}, model), model))
        safe_draft_models = getattr(self, 'safe_draft_models', None)
        if isinstance(safe_draft_models, set) and model in safe_draft_models:
            request['options']['draft_num_predict'] = 0
        started = time.monotonic()
        self.access_log('AI 요청', f'model={model} · messages={len(messages)}\n질문: {text}')
        self.prompt.delete('1.0', 'end')
        self.append(self.transcript, '\n나: ' + text + '\n\n' + model + ': ')
        self.send_button.configure(state='disabled')
        self.models.configure(state='disabled')
        self.begin_model_loading('chat', model)
        client = self.client
        def work():
            parts = []
            pending = []
            last_paint = time.monotonic()
            complete = False
            ready = False
            try:
                for item in client.stream('/api/chat', request):
                    message = item.get('message', {})
                    if not ready and (message.get('content') or message.get('thinking') or item.get('done')):
                        ready = True
                        self.emit(self.finish_model_loading, 'chat', True)
                    chunk = item.get('message', {}).get('content', '')
                    if chunk:
                        parts.append(chunk)
                        pending.append(chunk)
                    if pending and (len(parts) == 1 or time.monotonic() - last_paint >= .05 or item.get('done')):
                        self.emit(self.append, self.transcript, ''.join(pending))
                        pending.clear()
                        last_paint = time.monotonic()
                    complete = item.get('done', False)
                if not complete:
                    raise RuntimeError('완료 응답 없이 연결이 종료되었습니다.')
                if not parts:
                    raise RuntimeError('답변 내용이 없습니다. 추론만 생성했거나 출력 한도에 도달했습니다. 출력 한도 또는 추론 설정을 확인하세요.')
                return messages + [{'role': 'assistant', 'content': ''.join(parts)}]
            finally:
                if pending:
                    self.emit(self.append, self.transcript, ''.join(pending))
                if not ready:
                    self.emit(self.finish_model_loading, 'chat', False)
                self.emit(self.models.configure, {'state': 'readonly'})
        def done(history):
            self.history = history if self.selected.get() == model else []
            self.append(self.transcript, '\n')
            self.send_button.configure(state='normal')
            answer = history[-1].get('content', '') if history else ''
            elapsed = time.monotonic() - started
            self.access_log('AI 응답', f'model={model} · {elapsed:.2f}초 · {len(answer)}자\n답변: {answer}')
        self.job('chat', work, done)
        return 'break'

    def write_settings(self, settings):
        path = DATA / 'settings.json'
        DATA.mkdir(parents=True, exist_ok=True)
        settings['tray_enabled'] = self.tray_enabled.get()
        path.write_text(json.dumps(settings, ensure_ascii=False), 'utf-8')

    def toggle_startup(self):
        try:
            set_startup(self.startup_enabled.get())
        except OSError as exc:
            self.startup_enabled.set(startup_enabled())
            messagebox.showerror('자동 실행 설정 실패', str(exc), parent=self)

    def initialize_tray(self):
        if self.toggle_tray() and '--startup' in sys.argv:
            self.withdraw()

    def toggle_tray(self):
        try:
            if self.tray_enabled.get() and self.tray_icon is None:
                icon = TrayIcon(RESOURCE_ROOT / 'Icon' / 'Ollama.ico',
                                lambda: self.emit(self.show_window),
                                lambda: self.emit(self.close))
                try:
                    icon.start()
                except OSError:
                    icon.stop()
                    raise
                self.tray_icon = icon
            elif not self.tray_enabled.get() and self.tray_icon is not None:
                self.show_window()
                self.tray_icon.stop()
                self.tray_icon = None
            path = DATA / 'settings.json'
            saved = json.loads(path.read_text('utf-8')) if path.exists() else {}
            self.write_settings(saved)
            return True
        except (OSError, ValueError) as exc:
            self.tray_enabled.set(self.tray_icon is not None)
            self.show_window()
            messagebox.showerror('트레이 설정 실패', str(exc), parent=self)
            return False

    def toggle_maximize(self):
        self.leave_fullscreen()
        if sys.platform == 'win32':
            self.state('normal' if self.state() == 'zoomed' else 'zoomed')
        else:
            self.attributes('-zoomed', not self.attributes('-zoomed'))

    def toggle_fullscreen(self, event=None):
        self.fullscreen = not self.fullscreen
        self.attributes('-fullscreen', self.fullscreen)
        self.fullscreen_button.configure(text='전체화면 해제 (F11)' if self.fullscreen else '전체화면 (F11)')
        return 'break'

    def leave_fullscreen(self, event=None):
        if self.fullscreen:
            self.toggle_fullscreen()
            return 'break'

    def show_window(self):
        self.leave_fullscreen()
        self.deiconify()
        self.state('normal')
        self.lift()
        self.focus_force()

    def hide_or_close(self):
        if self.tray_icon is not None and self.tray_enabled.get():
            self.withdraw()
        else:
            self.close()

    def close(self):
        active = self.busy - {'refresh'}
        if active and not messagebox.askyesno('작업 진행 중', '진행 중인 작업의 연결이 끊어집니다. 앱을 닫을까요?\nOllama 서버와 실행 중인 설치 마법사는 유지됩니다.'):
            return
        self.cancel.set()
        self.installer_cancel.set()
        try:
            self.console_runner.stop()
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            messagebox.showerror('작업 중지 실패', str(exc), parent=self)
            return
        self.closed = True
        if self.tray_icon is not None:
            self.tray_icon.stop()
        self.monitor_stop.set()
        self.destroy()


if __name__ == '__main__':
    App().mainloop()
