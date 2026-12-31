import os
import sys
import subprocess
import threading
import queue
import logging
import customtkinter as ctk
import tkinter as tk
from typing import Optional
from pathlib import Path
from tkinter import messagebox

# Config
from src.infra.config.configuration_manager import get_config
from src.infra.telemetry.logging_setup import attach_project_logging

# Services
from src.infra.persistence.database_manager import DatabaseManager
from src.infra.persistence.global_db_initializer import global_db_path
from src.application.services.document_service import DocumentService
from src.application.services.project_service import ProjectService
from src.application.services.project_intake import ProjectIntake, is_link, project_output_folders
from src.application.services.project_readiness import read_intake_readiness
from src.application.services.project_backup import create_backup, restore_backup, backup_origin
from src.infra.adapters.llm_service import LLMService
from src.application.orchestrators.pipeline import Pipeline
from src.application.jobs.manager import JobManager
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.extract_job import ExtractJob
from src.application.jobs.file_linker_job import FileLinkerJob
from src.application.jobs.build_facts_job import BuildFactsJob
from src.application.jobs.analyze_doc_job import AnalyzeDocJob

# Orchestrators & RAG
from src.application.services.rag_service import RAGService
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.infra.services.runtime_setup_service import LocalRuntimeSetupService, STATUS_READY
from src.infra.services.runtime_platform_read_model import RuntimePlatformReadModelService
from src.ui.presenters.runtime_platform_presenter import present_runtime_platform_sidebar
from src.ui.dialogs.runtime_manager_dialog import RuntimeManagerDialog

# Pages
from src.ui.pages.dashboard_page import DashboardPage
from src.ui.pages.facts_page import FactsPage
from src.ui.pages.documents_page import DocumentsPage
from src.ui.pages.schedule_page import SchedulePage
from src.ui.pages.chat_page import ChatPage
from src.ui.pages.truth_map_page import TruthMapPage
from src.ui.pages.project_explorer import ProjectExplorerPage

from src.utils.hardening import safe_ui_command

from src.ui.styles.theme import Theme
from src.ui.workspace_navigation import ROUTES, KEY_ROUTES, inspector_bounds, shell_copy, managed_assistant_caption

logger = logging.getLogger(__name__)


class MainApp(ctk.CTk):
    def __init__(self, root_dir: str = None, app_root: str | None = None):
        super().__init__()
        self.title("SerapeumAI | Engineering Workspace")
        # The default 1400x900 logical window used to extend beyond small
        # laptop/CI screens, hiding the send button and review controls.
        scale=max(1.0,float(getattr(self,"_get_window_scaling",lambda:1.0)()))
        screen_w,screen_h=self.winfo_screenwidth(),self.winfo_screenheight()
        self._compact_ui=screen_w<1400*scale+20 or screen_h<900*scale+70
        self._action_pady=2 if self._compact_ui else 5
        if self._compact_ui:
            if os.name=="nt":
                try:
                    self.state("zoomed")
                except Exception:
                    self.geometry(f"{max(640,int((screen_w-25)/scale))}x{max(460,int((screen_h-90)/scale))}+0+0")
            else:
                self.geometry(f"{max(640,int((screen_w-25)/scale))}x{max(460,int((screen_h-90)/scale))}+0+0")
        else:
            self.geometry("1400x900")
        self.protocol("WM_DELETE_WINDOW", self._on_app_close)
        self._is_closing = False
        self._after_ids: set[str] = set()

        # Absolute Nuclear Hardening
        # Theme.apply_to_all() already handles global bg configuration in run.py

        # State
        self.config = get_config()
        self.app_root: Optional[str] = app_root or os.environ.get("SERAPEUM_APP_ROOT") or None
        self.global_db: Optional[DatabaseManager] = None
        self.db: Optional[DatabaseManager] = None
        self.project_root: Optional[str] = None
        self.active_project_id: Optional[str] = None
        self.job_manager: Optional[JobManager] = None
        self.llm_service: Optional[LLMService] = None
        self.orchestrator: Optional[AgentOrchestrator] = None
        self.rag_service: Optional[RAGService] = None
        self._last_runtime_alert_key: Optional[str] = None
        self._runtime_setup_prompted: bool = False
        self._runtime_status_code: Optional[str] = None
        self._runtime_status_message: str = "Runtime state unavailable."
        self._runtime_setup_in_progress: bool = False
        self.runtime_setup_service = LocalRuntimeSetupService(self.config)
        self.runtime_platform_read_model_service = RuntimePlatformReadModelService(config=self.config)
        self.runtime_dialog = None
        self._intake = None
        self._intake_thread = None
        self._intake_result = queue.Queue()
        self._intake_scan_ticket = None
        self._auto_after = None
        self._last_intake_result = None
        self._intake_files_dialog = None
        self._intake_files_editor = None
        self._backup_busy = False

        # Initialize Global DB
        try:
            g_path = global_db_path(self.app_root)
            g_root = os.path.dirname(g_path)
            g_name = os.path.basename(g_path)
            m_dir = os.path.join(os.path.dirname(__file__), "..", "infra", "persistence", "global_migrations")
            self.global_db = DatabaseManager(root_dir=g_root, db_name=g_name, migrations_dir=m_dir)
            logger.info(f"MainApp: Global DB initialized at {g_path}")
        except Exception as e:
            logger.error(f"MainApp: Global DB init failed: {e}")

        # Layout
        self.sidebar_width = 270 if self._compact_ui else 320
        self.grid_columnconfigure(0, weight=0, minsize=self.sidebar_width)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._nav_buttons = {}
        self._shell_arabic = False
        self._selected_page = "dashboard"
        self._build_sidebar()
        self._build_content_area()
        for number, page_key in KEY_ROUTES.items():
            self.bind(f"<Alt-Key-{number}>", lambda _event, key=page_key: self._keyboard_page(key), add="+")

        # Load Project if provided
        if root_dir and os.path.exists(root_dir):
            self.after(100, lambda: self._load_project_env(root_dir))

        self._safe_after(400, lambda: self._refresh_runtime_status(prompt_if_needed=False))
        self._safe_after(900, self._refresh_runtime_platform_sidebar)
        self._safe_after(1500, self._poll_runtime_alerts)
        self._safe_after(10000, self._poll_trial_resources)

    def _wrap_safe_callback(self, callback):
        def _runner():
            if self._is_closing:
                return
            try:
                if not self.winfo_exists():
                    return
            except Exception:
                return
            try:
                callback()
            except Exception:
                return
        return _runner

    def _safe_after(self, delay_ms: int, callback):
        if self._is_closing:
            return None
        try:
            # Drop identifiers after dispatch; frequent intake callbacks
            # must not accumulate thousands of dead Tk timer references.
            after_id = None
            wrapped=self._wrap_safe_callback(callback)
            def dispatch():
                if after_id:self._after_ids.discard(after_id)
                wrapped()
            after_id = self.after(delay_ms, dispatch)
            if after_id:
                self._after_ids.add(after_id)
            return after_id
        except tk.TclError:
            return None

    def _safe_after_cancel(self, after_id):
        if not after_id:
            return
        try:
            self.after_cancel(after_id)
        except Exception:
            pass
        self._after_ids.discard(after_id)

    def _cancel_all_after_callbacks(self):
        for after_id in list(self._after_ids):
            self._safe_after_cancel(after_id)


    def _install_shutdown_bgerror_guard(self):
        try:
            self.tk.eval(r"""
                proc bgerror {msg} {
                    if {[string first "application has been destroyed" $msg] >= 0} { return }
                    if {[string first "invalid command name" $msg] >= 0} { return }
                    if {[string first "bgerror failed to handle background error" $msg] >= 0} { return }
                    return
                }
            """)
        except Exception:
            logger.debug("Failed to install shutdown bgerror guard.", exc_info=True)

    def report_callback_exception(self, exc, val, tb):
        msg = f"{exc.__name__}: {val}" if exc else str(val)
        if self._is_closing and any(token in msg for token in (
            "application has been destroyed",
            "invalid command name",
            "bgerror failed to handle background error",
        )):
            logger.debug("Suppressed late Tk callback during controlled shutdown: %s", msg)
            return
        try:
            super().report_callback_exception(exc, val, tb)
        except Exception:
            logger.error("Unhandled Tk callback exception: %s", msg, exc_info=True)

    def _teardown_pages(self):
        for page in getattr(self, "pages", {}).values():
            teardown = getattr(page, "on_app_close", None) or getattr(page, "teardown", None)
            if callable(teardown):
                try:
                    teardown()
                except Exception:
                    logger.debug("Page teardown failed during app close.", exc_info=True)

    def _build_sidebar(self):
        if self._compact_ui:
            self.frame_sidebar=ctk.CTkScrollableFrame(self,width=self.sidebar_width-24,corner_radius=0,fg_color=Theme.BG_DARKER,border_width=0)
            self.frame_sidebar.grid(row=0,column=0,sticky="nsew")
        else:
            self.frame_sidebar=ctk.CTkFrame(self,width=self.sidebar_width,corner_radius=0,fg_color=Theme.BG_DARKER,border_width=0)
            self.frame_sidebar.grid(row=0,column=0,sticky="ns")
            self.frame_sidebar.grid_propagate(False)
            self.frame_sidebar.grid_rowconfigure(10,weight=1)
        self.frame_sidebar.grid_columnconfigure(0,weight=1)

        # Logo using standard tk.Label to bypass CTK white-box bug
        self.frame_identity = tk.Frame(self.frame_sidebar, bg=Theme.BG_DARKER)
        self.frame_identity.grid(row=0,column=0,sticky='ew')
        # A restrained portal mark, drawn as two native architectural
        # outlines. It scales with the existing native widget; no generated logo
        # bitmap, external typeface, or new runtime dependency.
        brand=tk.Frame(self.frame_identity,bg=Theme.BG_DARKER)
        brand.pack(fill="x",padx=14,pady=(5,2) if self._compact_ui else (15,6))
        mark=tk.Canvas(brand,width=36,height=36,bg=Theme.BG_DARKER,bd=0,highlightthickness=0)
        mark.pack(side="left",padx=(0,8))
        mark.create_line(4,31,4,5,32,5,32,31,fill=Theme.BRAND,width=2)
        mark.create_line(11,31,11,12,25,12,25,31,fill=Theme.BRAND,width=2)
        mark.create_line(4,31,32,31,fill=Theme.BRAND,width=2)
        copy=tk.Frame(brand,bg=Theme.BG_DARKER)
        copy.pack(side="left",fill="x",expand=True)
        self.lbl_logo = tk.Label(copy, text="SERAPEUM", font=("Segoe UI",17,"bold") if self._compact_ui else ("Segoe UI",21,"bold"),
                                 fg=Theme.TEXT_MAIN, bg=Theme.BG_DARKER,anchor="w",
                                 padx=0, pady=0, borderwidth=0, highlightthickness=0)
        self.lbl_logo.pack(fill="x")
        self.lbl_brand_caption=tk.Label(copy,text="ENGINEERING WORKSPACE",font=("Segoe UI",8,"bold"),
                                        fg=Theme.BRAND,bg=Theme.BG_DARKER,anchor="w",borderwidth=0,highlightthickness=0)
        self.lbl_brand_caption.pack(fill="x")
        tk.Frame(self.frame_identity,bg=Theme.BORDER_DIM,height=1).pack(fill="x",padx=14,pady=(2,5))

        attributes = ("btn_dashboard", "btn_docs", "btn_chat", "btn_facts", "btn_schedule", "btn_truth_map")
        for row, (route, attribute) in enumerate(zip(ROUTES, attributes), 1):
            setattr(self, attribute, self._nav_btn(route.label, route.key, row))
        self.btn_project_context = ctk.CTkButton(self.frame_sidebar,text="Project Context",command=self._open_engineering_context,
                          fg_color=Theme.BG_DARKER,bg_color=Theme.BG_DARKER,border_width=1,border_color=Theme.BG_DARK,
                          text_color=Theme.TEXT_MAIN,hover_color=Theme.BG_DARK,font=Theme.FONT_BODY,anchor="w")
        self.btn_project_context.configure(height=24 if self._compact_ui else 28)
        self.btn_project_context.grid(row=7,column=0,padx=10 if self._compact_ui else 15,pady=1 if self._compact_ui else 3,sticky="ew")

        # Primary Action
        # Packet A — State contract freeze:
        # The mounted shell currently does not propagate a selected snapshot into
        # answer-governing mounted surfaces. Keep the control visible as project
        # timeline context only, and do not imply real "as-of" answer binding yet.
        self.lbl_snapshot = tk.Label(self.frame_sidebar, text="Imported file dates", anchor="w",
                                     fg=Theme.TEXT_MUTED, bg=Theme.BG_DARKER, font=Theme.FONT_BODY,
                                     borderwidth=0, highlightthickness=0)
        self.lbl_snapshot.grid(row=15, column=0, padx=20, pady=(20, 0), sticky="w")

        self.combo_snapshot = ctk.CTkComboBox(self.frame_sidebar, values=["Current project view"], command=self._on_snapshot_change,
                                            state="disabled",
                                            fg_color=Theme.BG_DARKEST,
                                            bg_color=Theme.BG_DARKER,
                                            border_color=Theme.BG_DARK,
                                            button_color=Theme.BG_DARK, button_hover_color=Theme.ACCENT)
        self.combo_snapshot.grid(row=16, column=0, padx=20, pady=(5, 4), sticky="ew")

        self.lbl_snapshot_hint = tk.Label(
            self.frame_sidebar,
            text="Informational only - does not change chat, facts, or answer authority yet.",
            anchor="w",
            justify="left",
            wraplength=self.sidebar_width - 40,
            fg=Theme.TEXT_MUTED,
            bg=Theme.BG_DARKER,
            font=Theme.FONT_BODY,
            borderwidth=0,
            highlightthickness=0,
        )
        self.lbl_snapshot_hint.grid(row=17, column=0, padx=20, pady=(0, 10), sticky="w")

        # Helper frame for buttons
        self.frame_actions = ctk.CTkFrame(self.frame_sidebar, fg_color=Theme.BG_DARKER, bg_color=Theme.BG_DARKER)
        self.frame_actions.grid(row=8, column=0, sticky="ew", padx=0)

        self.btn_open = ctk.CTkButton(self.frame_actions, text="Open Project Folder",
                                    fg_color=Theme.BG_DARK,
                                    hover_color=Theme.ACCENT,
                                    bg_color=Theme.BG_DARKER,
                                    command=self._open_project_dialog)

        self.lbl_project_hint = tk.Label(
            self.frame_actions,
            text=(
                "Choose a folder that contains the project documents. "
                "Files copied into the selected folder are automatically processed while it is open. "
                "SerapeumAI works as a project workspace, not a one-file viewer."
            ),
            anchor="w",
            justify="left",
            wraplength=self.sidebar_width - 40,
            fg=Theme.TEXT_MUTED,
            bg=Theme.BG_DARKER,
            font=Theme.FONT_BODY,
            borderwidth=0,
            highlightthickness=0,
        )

        self.btn_runtime_setup = ctk.CTkButton(self.frame_actions, text="Re-check Runtime",
                                             fg_color=Theme.BG_DARK,
                                             hover_color=Theme.ACCENT,
                                             bg_color=Theme.BG_DARKER,
                                             command=self._open_runtime_manager)

        self.btn_sync = ctk.CTkButton(self.frame_actions, text="Sync Project",
                                    fg_color=Theme.PRIMARY, hover_color=Theme.ACCENT,
                                    bg_color=Theme.BG_DARKER,
                                    command=self._run_full_scan)

        self.switch_auto = ctk.CTkSwitch(self.frame_actions, text="Auto-Ingest",
                                        command=self._toggle_auto_intake,
                                        fg_color=Theme.BG_DARKER,
                                        bg_color=Theme.BG_DARKER,
                                        progress_color=Theme.PRIMARY)

        self.btn_backup = ctk.CTkButton(self.frame_actions, text="Backup Project", command=self._backup_project)
        self.btn_restore = ctk.CTkButton(self.frame_actions, text="Restore Backup", command=self._restore_project)
        self.btn_restore.pack(pady=self._action_pady, padx=12 if self._compact_ui else 20, fill="x")

        self.btn_close = ctk.CTkButton(self.frame_actions, text="Close Project",
                                     fg_color=Theme.DANGER_RED, hover_color=Theme.DANGER_DARK,
                                     bg_color=Theme.BG_DARKER,
                                     command=self._close_project)

        if self._compact_ui:
            for btn in (self.btn_open,self.btn_runtime_setup,self.btn_sync,self.btn_backup,self.btn_restore,self.btn_close):
                btn.configure(height=24)
        self.btn_open.pack(pady=self._action_pady, padx=12 if self._compact_ui else 20, fill="x")
        self.lbl_project_hint.pack(pady=(0, 8), padx=20, fill="x")
        self.btn_runtime_setup.pack(pady=self._action_pady, padx=12 if self._compact_ui else 20, fill="x")
        self._update_runtime_controls()

        # Bottom Status
        self.lbl_status = tk.Label(self.frame_identity, text="No project loaded",
                                   fg=Theme.TEXT_MUTED, bg=Theme.BG_DARKER,
                                   borderwidth=0, highlightthickness=0)
        self.lbl_status.configure(wraplength=self.sidebar_width - 40, justify="left")
        self.lbl_intake = tk.Label(self.frame_sidebar, text="", fg=Theme.TEXT_MUTED,
                                  bg=Theme.BG_DARKER, wraplength=self.sidebar_width - 40, justify="left",
                                  borderwidth=0, highlightthickness=0)
        self.lbl_intake.grid(row=9, column=0, padx=20, sticky="ew")
        self.lbl_intake.bind("<Button-1>", self._show_intake_files)
        self.intake_progress = ctk.CTkProgressBar(self.frame_sidebar, height=6, mode="determinate")
        self.intake_progress.grid(row=10, column=0, padx=20, pady=(0, 3), sticky="ew")
        self.intake_progress.grid_remove()
        self._intake_progress_after = None
        self._intake_readiness = None
        self._initial_chat_ready = False
        self.lbl_status.pack(padx=12,pady=(0,2))
        self.lbl_work_status = tk.Label(self.frame_identity,text="Work Status",fg=Theme.TEXT_MUTED,
                                        bg=Theme.BG_DARKER,cursor="hand2")
        self.lbl_work_status.pack(pady=(0,2) if self._compact_ui else (0,5))
        self.lbl_work_status.bind("<Button-1>", self._show_intake_holds)

        self.lbl_pdf_tools = tk.Label(self.frame_identity, text="", fg=Theme.WARNING,
                                    bg=Theme.BG_DARKER, wraplength=self.sidebar_width - 40,
                                    justify="left", borderwidth=0, highlightthickness=0)

        self.lbl_runtime = tk.Label(self.frame_sidebar, text="Runtime: checking...",
                                    fg=Theme.TEXT_MUTED, bg=Theme.BG_DARKER,
                                    justify="left", wraplength=self.sidebar_width - 40,
                                    borderwidth=0, highlightthickness=0)
        self.lbl_runtime.grid(row=11, column=0, padx=20, pady=(0, 10), sticky="w")

    def set_optional_pdf_tools_status(self, missing):
        """Persistent, nonmodal degradation notice; does not block workspace."""
        guidance = {"Tesseract OCR": "Scanned PDF/image text: OCR unavailable.",
                    "Poppler (pdfinfo)": "PDF page rendering: Poppler unavailable."}
        if missing:
            self.lbl_pdf_tools.configure(text="\n".join(guidance.get(tool, tool) for tool in missing)
                                         + "\nSee INSTALL.md for setup.")
            self.lbl_pdf_tools.pack(padx=12, pady=(0, 2), fill="x")
        else:
            self.lbl_pdf_tools.pack_forget()

    def _nav_btn(self, text, page_name, row):
        # We explicitly set fg_color AND bg_color to match the sidebar frame hex
        btn = ctk.CTkButton(self.frame_sidebar, text=text, command=lambda: self.show_page(page_name),
                           fg_color=Theme.BG_DARKER,
                           bg_color=Theme.BG_DARKER,
                           border_width=1, border_color=Theme.BG_DARK,
                           text_color=Theme.TEXT_MAIN, hover_color=Theme.BG_DARK, font=Theme.FONT_BODY,
                           anchor="w",corner_radius=Theme.CORNER)
        btn.configure(height=24 if self._compact_ui else 28)
        btn.grid(row=row,column=0,padx=10 if self._compact_ui else 15,pady=1 if self._compact_ui else 3,sticky="ew")
        self._nav_buttons[page_name] = btn
        return btn

    def _build_content_area(self):
        self.frame_content = ctk.CTkFrame(self, corner_radius=0, fg_color=Theme.BG_DARKEST)
        self.frame_content.grid(row=0, column=1, sticky="nsew")
        self.frame_content.grid_columnconfigure(0, weight=1)
        self.frame_content.grid_rowconfigure(1, weight=1)

        self.workspace_bar = ctk.CTkFrame(self.frame_content, fg_color=Theme.BG_DARKER,
                                           corner_radius=Theme.CORNER, border_width=1, border_color=Theme.BORDER_DIM)
        self.workspace_bar.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 2))
        self.workspace_bar.grid_columnconfigure(0, weight=1)
        self.workspace_title = ctk.CTkLabel(self.workspace_bar, text="", anchor="w", font=Theme.FONT_H3)
        self.workspace_title.grid(row=0, column=0, sticky="ew", padx=(12, 6), pady=(4, 0))
        self.workspace_guide = ctk.CTkLabel(self.workspace_bar, text="", anchor="w", justify="left",
                                            font=Theme.FONT_SMALL, text_color=Theme.TEXT_MUTED, wraplength=420)
        self.workspace_guide.grid(row=1, column=0, sticky="ew", padx=(12, 6), pady=(0, 4))
        self.workspace_caption = ctk.CTkLabel(self.workspace_bar, text="", anchor="e",
                                              text_color=Theme.TEXT_OFFWHITE, font=Theme.FONT_SMALL,
                                              wraplength=172, justify="right")
        self.workspace_caption.grid(row=0, column=1, rowspan=2, sticky="e", padx=(6, 8))
        self.workspace_language = ctk.CTkButton(self.workspace_bar, text="العربية", width=64, height=25,
                                                 fg_color=Theme.SURFACE, hover_color=Theme.BG_DARK,
                                                 command=self._toggle_shell_language)
        self.workspace_language.grid(row=0, column=2, rowspan=2, padx=(0, 6))
        self.workspace_bar.bind("<Configure>", self._resize_workspace_guide, add="+")

        self.btn_inspector = ctk.CTkButton(
            self.workspace_bar, text="Inspector", width=78, height=28, font=Theme.FONT_SMALL,
            fg_color=Theme.SURFACE, hover_color=Theme.BG_DARK, text_color=Theme.TEXT_MAIN,
            command=self._toggle_inspector,
        )
        self.bind("<Alt-i>", self._keyboard_inspector, add="+")
        self.btn_inspector.grid(row=0, column=3, rowspan=2, padx=(0, 9))
        self.inspector = None
        self._inspector_open = False
        self.bind("<Escape>", self._dismiss_inspector, add="+")

        self.pages = {}
        self.pages["dashboard"] = DashboardPage(self.frame_content, self)
        self.pages["facts"] = FactsPage(self.frame_content, self)
        self.pages["documents"] = DocumentsPage(self.frame_content, self)
        self.pages["schedule"] = SchedulePage(self.frame_content, self)
        self.pages["chat"] = ChatPage(self.frame_content, self)
        self.pages["truth_map"] = TruthMapPage(self.frame_content, self)
        self.pages["explorer"] = ProjectExplorerPage(self.frame_content, self)

        for p in self.pages.values():
            p.grid(row=1, column=0, sticky="nsew")
            p.configure(fg_color=Theme.BG_DARKEST) # Explicit enforcement

        # Hide engine internals in normal navigation. Existing shortcuts still work.
        for widget in (self.btn_facts, self.btn_truth_map, self.lbl_runtime,
                       self.lbl_snapshot, self.combo_snapshot, self.lbl_snapshot_hint):
            widget.grid_remove()
        self.btn_runtime_setup.pack_forget()
        self.show_page("dashboard")

    def _create_inspector(self):
        # Create only after the parent is mapped. Keep window ownership like
        # File Inspector; do not reuse a withdrawn window made during startup.
        self.inspector = ctk.CTkToplevel(self, fg_color=Theme.BG_DARKEST)
        self.inspector.transient(self)
        self.inspector.title("Technical Inspector")
        self.inspector.protocol("WM_DELETE_WINDOW", self._dismiss_inspector)
        self.inspector.bind("<Escape>", self._dismiss_inspector)
        inspector_body = ctk.CTkScrollableFrame(
            self.inspector, fg_color=Theme.SURFACE, border_width=1, border_color=Theme.BORDER_DIM,
        )
        inspector_body.pack(fill="both", expand=True)
        self.inspector_status = ctk.CTkLabel(
            inspector_body, text="", anchor="w", justify="left",
            font=Theme.FONT_SMALL, wraplength=238, text_color=Theme.TEXT_OFFWHITE,
        )
        self.inspector_status.pack(fill="x", padx=10, pady=(4, 6))
        for label, action in (
            ("Local database", lambda:self.show_page("explorer")),
            ("Facts and sources", lambda:self.show_page("facts")),
            ("Engine diagnostics", lambda:self.show_page("dashboard")),
            ("Export trial diagnostics", self._export_trial_diagnostics),
        ):
            ctk.CTkButton(inspector_body, text=label, fg_color=Theme.BG_DARKER, height=27,
                          anchor="w", command=action).pack(fill="x", padx=10, pady=3)

        top = self.workspace_bar.winfo_rooty() - self.winfo_rooty() + self.workspace_bar.winfo_height()
        x, y, width, height = inspector_bounds(
            self.winfo_width(), self.winfo_height(), top,
            # Root CTk is a window, not a CTk widget. Use the mapped
            # display's public Tk DPI conversion instead of private widget state.
            self.winfo_fpixels("1i") / 96.0,
        )
        x = max(0, min(self.winfo_rootx()+x, self.winfo_screenwidth()-width-14))
        y = max(0, min(self.winfo_rooty()+y, self.winfo_screenheight()-height-55))
        # inspector_bounds returns native pixels, not logical CTk units.
        tk.Wm.wm_geometry(self.inspector, f"{width}x{height}+{x}+{y}")

    def _poll_trial_resources(self):
        if getattr(self,"_is_closing",False):
            return
        db,project=getattr(self,"db",None),getattr(self,"active_project_id",None)
        if db and project:
            from src.infra.telemetry.trial_events import sample_resources
            threading.Thread(target=sample_resources,args=(db,project),daemon=True).start()
        from src.infra.services.managed_runtime import session
        active=session()
        if active is not None:
            status=STATUS_READY if active.is_live() else "MANAGED_RUNTIME_STANDBY" if active.can_start_or_live() else "RUNTIME_UNREACHABLE"
            if status!=self._runtime_status_code:
                self._apply_runtime_status({"status":status,"message":active.reason})
        self._safe_after(15000,self._poll_trial_resources)

    def _export_trial_diagnostics(self, *, parent=None):
        owner=parent if parent is not None else self
        from tkinter import filedialog
        from src.application.services.trial_diagnostics import export_report
        if not self.db or not self.active_project_id:
            messagebox.showinfo("Trial diagnostics","Open a project first to export its diagnostics.",parent=owner)
            return
        selected_db,selected_project,selected_root=self.db,self.active_project_id,self.project_root
        destination=filedialog.asksaveasfilename(parent=owner,title="Save local, privacy-safe trial diagnostics",
                    initialfile="SerapeumAI-Trial-Diagnostics.zip",defaultextension=".zip",
                    filetypes=[("ZIP report","*.zip")])
        if not destination:
            return
        if self.db is not selected_db or self.active_project_id!=selected_project or self.project_root!=selected_root:
            messagebox.showwarning("Trial diagnostics","Project changed. Reopen diagnostics for the active project.",parent=self)
            return
        if self.project_root and Path(destination).resolve().is_relative_to(Path(self.project_root).resolve()):
            messagebox.showerror("Trial diagnostics","Choose a new filename outside the project folder.",parent=owner)
            return
        try:
            export_report(self.db,self.active_project_id,self._intake_readiness,destination,
                          assistant_status=self._runtime_status_code,initially_ready=self._initial_chat_ready)
        except Exception:
            logger.exception("Trial diagnostics export failed")
            messagebox.showerror("Trial diagnostics","Could not save the report. Choose a new writable filename.",parent=owner)
            return
        messagebox.showinfo("Trial diagnostics","Saved locally. Project contents, file paths and chat text are excluded. Review the ZIP before sharing.",parent=owner)

    def _dismiss_inspector(self, _event=None):
        if not self._inspector_open:
            return None
        self._close_inspector()
        if self._selected_page in ("facts", "truth_map", "explorer"):
            self.show_page("dashboard")
        self.focus_set()
        logger.info("Technical Inspector closed")
        return "break"

    def _close_inspector(self):
        self._inspector_open = False
        panel, self.inspector = self.inspector, None
        if panel is not None:
            panel.destroy()
        self._refresh_inspector()

    def _keyboard_inspector(self, _event):
        self._toggle_inspector()
        return "break"

    def _toggle_inspector(self):
        if self._inspector_open:
            self._dismiss_inspector()
            return
        logger.info("Technical Inspector requested")
        try:
            self._create_inspector()
            self._inspector_open = True
            self._refresh_inspector()
        except Exception:
            logger.exception("Technical Inspector failed to open")
            self._close_inspector()
            raise

    def _refresh_inspector(self):
        if self.inspector is not None:
            state = (self._runtime_status_code or "not checked").replace("_", " ").lower()
            db = "Local project database" if self.db else "No project database mounted"
            from src.infra.services.managed_runtime import session
            active=session()
            detail=("\n"+active.reason) if active is not None and not active.is_live() else ""
            self.inspector_status.configure(text=f"Read-only inspection\n{db}\nLocal assistant: {state}{detail}\nOptional: browse records, review sources or check processing.")
        self.btn_inspector.configure(fg_color=Theme.PRIMARY if self._inspector_open else Theme.SURFACE)
        desk = self.pages.get("dashboard")
        if desk:
            desk.set_diagnostics_visible(self._inspector_open)

    def _inspect_facts(self):
        self.show_page("explorer")
        if self.db:
            page = self.pages["explorer"]
            page.combo_tables.set("facts")
            page._on_table_change("facts")

    def _open_work_review(self):
        if self.db:
            self.show_page("chat")
            self.pages["chat"].show_saved_engineering_reviews()

    def _open_output_folder(self, name):
        try:
            if not self.project_root or not self.db:
                return
            path = str(project_output_folders(self.project_root)[name])
            if sys.platform == "win32":
                os.startfile(path)
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
        except (OSError, ValueError) as exc:
            messagebox.showerror("Project output folder unavailable", str(exc), parent=self)

    def _on_snapshot_change(self, value):
        # Packet A contract: mounted selector is intentionally informational and non-authoritative
        # until selected state is fully propagated into mounted answer/facts paths.
        logger.info("[MainApp] Ignoring imported-date selector change (informational only): %s", value)

    def _resize_workspace_guide(self, event):
        self.workspace_guide.configure(wraplength=max(120, event.width - 350))

    def _keyboard_page(self, key):
        if not getattr(self, "_is_closing", False):
            self.show_page(key)
        return "break"

    def _toggle_shell_language(self):
        self._shell_arabic = not self._shell_arabic
        self._refresh_workspace_bar()
        page = self.pages.get("dashboard")
        if page:
            page.refresh_workspace_actions()

    def _refresh_workspace_bar(self):
        if not hasattr(self, "workspace_title"):
            return
        title, guide, project = shell_copy(self._selected_page, self._shell_arabic, self.active_project_id)
        anchor = "e" if self._shell_arabic else "w"
        self.workspace_title.configure(text=title, anchor=anchor)
        if hasattr(self,"lbl_brand_caption"):
            self.lbl_brand_caption.configure(text="مساحة العمل الهندسية" if self._shell_arabic else "ENGINEERING WORKSPACE")
        self.workspace_guide.configure(text=guide, anchor=anchor, justify="right" if self._shell_arabic else "left")
        from src.infra.services.managed_runtime import session
        active=session()
        if active is not None:
            project+="\n"+managed_assistant_caption(active.is_live(),active.reason,self._shell_arabic)
        self.workspace_caption.configure(text=project)
        self.workspace_language.configure(text="English" if self._shell_arabic else "العربية")

    def show_page(self, page_name):
        page = self.pages.get(page_name)
        if page:
            self._selected_page = page_name
            self._refresh_workspace_bar()
            for key, button in getattr(self, "_nav_buttons", {}).items():
                button.configure(fg_color=Theme.SURFACE if key == page_name else Theme.BG_DARKER,
                                 border_color=Theme.BRAND if key == page_name else Theme.BORDER_DIM)
            page.tkraise()
            page.on_show()

    def _open_engineering_context(self):
        page=self.pages.get('chat')
        if page:
            self.show_page('chat')
            page.show_engineering_context()

    def _open_project_dialog(self):
         from tkinter import filedialog
         path = filedialog.askdirectory(
             title="Select SerapeumAI Project Folder - choose the folder containing project documents"
         )
         if path and os.path.exists(path):
             self._load_project_env(path)
             return True

         logger.info("No project folder selected.")
         return False

    def _update_runtime_controls(self):
        project_loaded = bool(self.project_root and self.active_project_id and self.job_manager)
        runtime_ready = self._runtime_status_code == STATUS_READY
        sync_allowed = project_loaded and not self._runtime_setup_in_progress
        if self.job_manager:
            from src.infra.services.managed_runtime import session
            self.job_manager.set_model_ready(runtime_ready and not self._runtime_setup_in_progress and session() is None)
        setup_allowed = not self._runtime_setup_in_progress

        try:
            self.btn_runtime_setup.configure(state="normal" if setup_allowed else "disabled")
        except Exception:
            logger.debug("Runtime Setup button state update failed.", exc_info=True)

        try:
            self.btn_sync.configure(state="normal" if sync_allowed else "disabled")
        except Exception:
            logger.debug("Sync button state update failed.", exc_info=True)

        try:
            self.switch_auto.configure(state="normal" if sync_allowed else "disabled")
        except Exception:
            logger.debug("Auto-ingest switch state update failed.", exc_info=True)

    def _apply_runtime_status(self, state):
        status = str((state or {}).get("status") or "").strip() or "UNKNOWN"
        message = str((state or {}).get("message") or "Runtime state unavailable.").strip()
        self._runtime_status_code = status
        self._runtime_status_message = message

        friendly = {
            STATUS_READY: "Runtime: ready",
            "LMSTUDIO_NOT_INSTALLED": "Runtime: LM Studio not installed",
            "CLI_NOT_AVAILABLE": "Runtime: CLI not available",
            "SERVER_NOT_RUNNING": "Runtime: server not running",
            "CHAT_MODEL_MISSING": "Runtime: model selection required",
            "EMBEDDING_RUNTIME_NOT_READY": "Runtime: embedding runtime not ready",
            "MODEL_NOT_LOADED": "Runtime: selected model not loaded",
        }
        display_text = friendly.get(status, f"Runtime: {status}")
        from src.infra.services.managed_runtime import session
        if session() is not None:
            display_text="Local assistant: ready" if status==STATUS_READY else "Local assistant: standby — starts when needed" if status=="MANAGED_RUNTIME_STANDBY" else "Local assistant unavailable — review mode"
        if status == STATUS_READY:
            self.lbl_runtime.configure(text=display_text, fg=Theme.SUCCESS)
        elif status in ("LMSTUDIO_NOT_INSTALLED", "CLI_NOT_AVAILABLE"):
            self.lbl_runtime.configure(text=display_text, fg=Theme.DANGER_RED)
        elif status in ("SERVER_NOT_RUNNING", "CHAT_MODEL_MISSING", "EMBEDDING_RUNTIME_NOT_READY", "MODEL_NOT_LOADED", "PROVISIONING", "MANAGED_RUNTIME_STANDBY"):
            self.lbl_runtime.configure(text=display_text, fg=Theme.WARNING)
        else:
            self.lbl_runtime.configure(text=display_text, fg=Theme.DANGER_RED)

        self._update_runtime_controls()
        self._refresh_inspector()
        self._refresh_workspace_bar()
        logger.info("[MainApp] Runtime state %s - %s", status, message)

    def _apply_runtime_progress(self, payload):
        status = str((payload or {}).get("status") or "PROVISIONING").strip() or "PROVISIONING"
        message = str((payload or {}).get("message") or "Runtime action in progress.").strip()
        self._runtime_status_code = status
        self._runtime_status_message = message
        self.lbl_runtime.configure(text="Runtime: checking session state", fg=Theme.WARNING)
        try:
            self.lbl_status.configure(text=message, fg=Theme.WARNING)
        except Exception:
            logger.debug("Main status update during runtime progress failed.", exc_info=True)
        self._update_runtime_controls()
        logger.info("[MainApp] Runtime progress %s - %s", status, message)

    def _refresh_runtime_status(self, prompt_if_needed: bool = False):
        def _worker():
            state = self.runtime_setup_service.detect_state()
            def _finish():
                self._apply_runtime_status(state)
                if prompt_if_needed and state.get("status") != STATUS_READY and not self._runtime_setup_prompted:
                    self._runtime_setup_prompted = True
                    self._prompt_runtime_setup(state)
            self._safe_after(0, _finish)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_runtime_platform_sidebar(self, read_model):
        if self._runtime_status_code == STATUS_READY:
            return

        presented = present_runtime_platform_sidebar(read_model)
        tone = presented.get("tone", "muted")
        fg = Theme.TEXT_MUTED
        if tone == "warning":
            fg = Theme.WARNING
        elif tone == "error":
            fg = Theme.DANGER_RED
        elif tone == "success":
            fg = Theme.SUCCESS

        text = presented.get("primary") or "Runtime: status unavailable"
        secondary = presented.get("secondary") or ""
        if secondary:
            text = f"{text}\n{secondary}"
        self.lbl_runtime.configure(text=text, fg=fg)

    def _refresh_runtime_platform_sidebar(self):
        from src.infra.services.managed_runtime import session
        if session() is not None:
            return
        def _worker():
            try:
                read_model = self.runtime_platform_read_model_service.build_read_model()
            except Exception as exc:
                read_model = {
                    "runtime_status": {
                        "summary_status": "provider_discovery_unavailable",
                        "provider_count": 0,
                        "reachable_provider_count": 0,
                    },
                    "model_recommendation": {
                        "profile_class": "unknown",
                        "model_posture": "",
                    },
                    "error": f"{type(exc).__name__}: {exc}",
                }
            self._safe_after(0, lambda: self._apply_runtime_platform_sidebar(read_model))

        threading.Thread(target=_worker, daemon=True).start()

    def _prompt_runtime_setup(self, state):
        from src.infra.services.managed_runtime import session
        if session() is None:
            self._open_runtime_manager()

    def _run_runtime_setup_flow(self, skip_consent: bool = False):
        self._open_runtime_manager()

    def _open_runtime_manager(self):
        from src.infra.services.managed_runtime import session
        if session() is not None:
            from tkinter import messagebox
            state=self.runtime_setup_service.detect_state()
            messagebox.showinfo("Local application runtime",state["message"]+"\n"+state["guidance"],parent=self)
            return
        try:
            if self.runtime_dialog and self.runtime_dialog.winfo_exists():
                self.runtime_dialog.focus()
                self.runtime_dialog.refresh_inventory(show_popup=False)
                return
        except Exception:
            self.runtime_dialog = None
        self.runtime_dialog = RuntimeManagerDialog(self, self, self.runtime_setup_service)

    def _poll_runtime_alerts(self):
        try:
            if self.db and self.active_project_id:
                row = self.db.execute(
                    """
                    SELECT updated_at, error_text
                    FROM job_queue
                    WHERE type_name='ANALYZE_DOC' AND status='FAILED' AND error_text IS NOT NULL AND trim(error_text) != ''
                    ORDER BY updated_at DESC
                    LIMIT 1
                    """
                ).fetchone()
                if row:
                    ts = row[0]
                    err = str(row[1] or "").strip()
                    if "LM Studio" in err or "Local runtime" in err or "runtime" in err.lower():
                        alert_key = f"{ts}|{err}"
                        if alert_key != self._last_runtime_alert_key:
                            self._last_runtime_alert_key = alert_key
                            short_msg = err.splitlines()[0][:180] if err else "Analysis runtime failed."
                            self.lbl_runtime.configure(text="Runtime: action required", fg=Theme.DANGER_RED)
                            # Background analysis may fail for several files.
                            # Never interrupt the engineer with repeating modal
                            # dialogs; the existing Work Status opens job details.
                            self.lbl_work_status.configure(text="Work Status — review needed",fg=Theme.WARNING)
                            logger.warning("Local analysis held: %s",short_msg)
        except Exception:
            logger.debug("Runtime alert polling failed.", exc_info=True)
        finally:
            try:
                self._safe_after(1500, self._poll_runtime_alerts)
            except Exception:
                pass

    def _backup_project(self):
        from tkinter import filedialog
        if self._backup_busy or not self.db or not self.job_manager:
            return
        target=filedialog.askdirectory(title="Choose backup folder outside project",parent=self)
        if not target:
            return
        if not messagebox.askyesno("Backup project", f"Create a new local project backup in:\n{target}?",parent=self):
            return
        manager=self.job_manager
        db=self.db
        root=self.project_root
        was_auto=bool(self.switch_auto.get())
        self.switch_auto.deselect()
        self._toggle_auto_intake()
        # A modal window prevents concurrent project actions during backup.
        self._backup_busy=True
        self._run_project_io("Backing up project",lambda: self._write_backup(root,db,manager,target),
                             lambda result: self._finish_backup(result,was_auto),
                             on_failure=lambda: self._resume_auto_after_backup(was_auto))

    def _write_backup(self, root, db, manager, target):
        if self._intake_thread:
            self._intake_thread.join(timeout=10)
            if self._intake_thread.is_alive():
                raise RuntimeError("Intake is active. Retry after intake completes.")
        if manager.is_interactive_active() or db.execute(
                "SELECT 1 FROM job_queue WHERE status IN ('PENDING','RUNNING') LIMIT 1").fetchone():
            raise RuntimeError("Project jobs are active. Retry after they finish.")
        manager.stop(reason="Backup checkpoint",cancel_incomplete=False)
        if manager._thread and manager._thread.is_alive():
            raise RuntimeError("Project worker did not stop safely")
        try:
            return create_backup(root,db.db_path,target)
        finally:
            manager.start()
            db.close_connection()

    def _resume_auto_after_backup(self, was_auto):
        if was_auto and self._intake:
            self.switch_auto.select()
            self._toggle_auto_intake()

    def _finish_backup(self, result, was_auto):
        self._resume_auto_after_backup(was_auto)
        messagebox.showinfo("Backup complete",str(result),parent=self)

    def _restore_project(self):
        from tkinter import filedialog
        if self.project_root or self._backup_busy:
            return
        source=filedialog.askdirectory(title="Select SerapeumAI backup folder",parent=self)
        if not source:
            return
        try:
            destination=backup_origin(source)
        except Exception as exc:
            messagebox.showerror("Restore blocked",str(exc),parent=self)
            return
        if not messagebox.askyesno("Restore project",f"Restore the selected backup to its recorded original location:\n{destination}\nThe backup will be checked before restoration. Existing folders will not be overwritten. Continue?",parent=self):
            return
        self._backup_busy=True
        self._run_project_io("Validating and restoring backup",lambda:restore_backup(source,destination),
                             self._finish_restore)

    def _finish_restore(self, result):
        self._load_project_env(str(result))
        messagebox.showinfo("Restore complete",str(result),parent=self)

    def _run_project_io(self, title, action, completed, on_failure=None):
        dialog=ctk.CTkToplevel(self)
        dialog.title(title)
        dialog.transient(self)
        dialog.geometry("440x140")
        dialog.protocol("WM_DELETE_WINDOW", lambda: None)
        ctk.CTkLabel(dialog,text=title).pack(pady=15)
        bar=ctk.CTkProgressBar(dialog,mode="indeterminate")
        bar.pack(padx=25,pady=15,fill="x")
        bar.start()
        dialog.grab_set()
        results=queue.Queue()
        def work():
            try:
                results.put((True,action()))
            except Exception as exc:
                results.put((False,str(exc)))
        threading.Thread(target=work,daemon=True).start()
        def poll():
            try:
                ok,result=results.get_nowait()
            except queue.Empty:
                self._safe_after(250,poll)
                return
            bar.stop()
            dialog.grab_release()
            dialog.destroy()
            self._backup_busy=False
            if ok:
                completed(result)
            else:
                if on_failure:
                    on_failure()
                messagebox.showerror("Project operation blocked",result,parent=self)
        self._safe_after(250,poll)

    def project_chat_mode(self):
        from src.application.services.project_readiness import workspace_chat_mode
        return workspace_chat_mode(self._intake_readiness,self._initial_chat_ready) if self.project_root else "WAITING"

    def project_chat_block_reason(self):
        if not self.project_root:
            return ("افتح مجلد المشروع أولاً." if self._shell_arabic
                    else "Open a project folder first.")
        if self.project_chat_mode()!="WAITING":
            return None
        readiness = self._intake_readiness
        if not readiness or not readiness.enumerated:
            return ("جارٍ حصر ملفات المشروع. تفاصيل الملفات في شريط القراءة."
                    if self._shell_arabic else "Project files are being listed. See intake progress for details.")
        if readiness.dispositioned < len(readiness.sources):
            return ("قراءة ملفات المشروع لسه ما خلصتش."
                    if self._shell_arabic else "Initial project file intake is still running.")
        return ("مفيش مصدر قابل للاستخدام. راجع حالة الملفات في شريط القراءة."
                if self._shell_arabic else "No usable project source. Check the intake file states.")

    def _refresh_intake_progress(self):
        """Read readiness off the Tk thread, never block on DB/source contention."""
        from queue import SimpleQueue,Empty
        from threading import Thread
        self._intake_progress_after = None
        if not self._intake or not self.db or not self._last_intake_result:return
        intake,db,pid,result=self._intake,self.db,self.active_project_id,self._last_intake_result
        ticket=object();self._intake_progress_ticket=ticket
        messages=SimpleQueue()
        inventory=dict(result.get("inventory",{}));enumerated=result.get("enumerated",False)
        def run():
            try:messages.put((read_intake_readiness(db,pid,inventory,enumerated=enumerated),None))
            except Exception as exc:messages.put((None,str(exc)))
            finally:
                close=getattr(db,"close_connection",None)
                if callable(close):close()
        def poll():
            if (getattr(self,"_intake_progress_ticket",None) is not ticket or self._intake is not intake or
                self.db is not db or self.active_project_id!=pid or self._last_intake_result is not result):return
            try:readiness,error=messages.get_nowait()
            except Empty:
                self._intake_progress_after=self._safe_after(150,poll);return
            self._intake_progress_after=None
            if error:
                logger.warning("Project intake state unavailable: %s",error)
                self._intake_progress_after=self._safe_after(2000,self._refresh_intake_progress);return
            self._apply_intake_readiness(readiness)
        Thread(target=run,daemon=True,name="serapeum-intake-readiness").start()
        self._intake_progress_after=self._safe_after(150,poll)

    def _apply_intake_readiness(self,readiness):
        self._intake_readiness = readiness
        if readiness.chat_ready or readiness.review_ready:
            self._initial_chat_ready = True
        chat = self.pages.get("chat")
        if chat:
            chat.refresh_project_chat_readiness()
        candidates = [row for row in readiness.sources if row.state in ("extracting","building_facts")]
        total = len(readiness.sources)
        prefix = (f"قراءة الملفات: {readiness.dispositioned}/{total}" if self._shell_arabic
                  else f"Intake: {readiness.dispositioned}/{total} files dispositioned")
        if not readiness.enumerated:
            prefix = "حصر الملفات غير مكتمل" if self._shell_arabic else "File inventory incomplete"
        elif not total:
            prefix = "لا توجد ملفات بالمشروع" if self._shell_arabic else "No project files"
        if candidates:
            prefix += "\n" + Path(candidates[0].path).name
        paused = self._intake.pause_event.is_set()
        detail_hint = "اضغط للتفاصيل" if self._shell_arabic else "click for details"
        # Keep the state readable at narrow Windows widths. The progress
        # bar and per-file details remain accessible while intake is paused.
        label = ("القراءة متوقفة" if self._shell_arabic else "Intake paused") if paused else f"{prefix} ({detail_hint})"
        self.lbl_intake.configure(text=label, anchor="e" if self._shell_arabic else "w",
            fg=Theme.TEXT_MUTED if paused else ("green" if readiness.chat_ready and all(r.state == "extracted" for r in readiness.sources) else "orange"))
        self.intake_progress.grid()
        self.intake_progress.stop()
        if readiness.enumerated:
            self.intake_progress.configure(mode="determinate")
            self.intake_progress.set(readiness.dispositioned / total if total else 0)
        else:
            self.intake_progress.configure(mode="indeterminate")
            self.intake_progress.start()
        self._update_intake_files_dialog()
        documents=self.pages.get("documents")
        if documents and self._selected_page=="documents":documents.refresh_intake_labels(readiness)
        desk = self.pages.get("dashboard")
        if desk:
            desk.refresh_workspace_actions()
        if readiness.dispositioned < total:
            self._intake_progress_after = self._safe_after(1500, self._refresh_intake_progress)

    def _show_intake_files(self, _event=None):
        if not self.db:
            return
        ar = self._shell_arabic
        if self._intake_files_dialog is not None and self._intake_files_dialog.winfo_exists():
            self._intake_files_dialog.lift()
            self._update_intake_files_dialog()
            return
        dlg = ctk.CTkToplevel(self)
        self._intake_files_dialog = dlg
        dlg.title("حالة قراءة ملفات المشروع" if ar else "Project file intake")
        dlg.geometry(f"{min(700, dlg.winfo_screenwidth()-60)}x{min(480, dlg.winfo_screenheight()-120)}")
        dlg.transient(self)
        dlg.controller=self  # File Inspector belongs to this mounted project.
        ctk.CTkLabel(dlg,text="حدد ملفاً لعرض الأصل والاستخراج" if ar else "Select a file to inspect its original and extraction.",anchor="w").pack(fill="x",padx=12,pady=(8,0))
        frame=ctk.CTkFrame(dlg)
        frame.pack(fill="both",expand=True,padx=12,pady=8)
        frame.grid_rowconfigure(0,weight=1);frame.grid_columnconfigure(0,weight=1)
        editor=tk.Listbox(frame,selectmode="browse",exportselection=False,activestyle="none",
                          font=Theme.FONT_SMALL,bg=Theme.BG_DARKER,fg=Theme.TEXT_OFFWHITE,
                          selectbackground=Theme.SURFACE,selectforeground=Theme.TEXT_OFFWHITE,highlightthickness=0)
        editor.grid(row=0,column=0,sticky="nsew")
        vertical=tk.Scrollbar(frame,orient="vertical",command=editor.yview);vertical.grid(row=0,column=1,sticky="ns")
        horizontal=tk.Scrollbar(frame,orient="horizontal",command=editor.xview);horizontal.grid(row=1,column=0,sticky="ew")
        editor.configure(yscrollcommand=vertical.set,xscrollcommand=horizontal.set)
        editor.bind("<Double-Button-1>",self._open_intake_selected_source)
        self._intake_files_editor = editor
        self._intake_file_rows = []
        self._intake_display_lines = ()
        ctk.CTkLabel(dlg,text="اكتمال القراءة ليس دقة المحتوى." if ar else "File status and record counts do not certify extraction accuracy.",wraplength=620,anchor="w").pack(fill="x",padx=12)
        actions=ctk.CTkFrame(dlg,fg_color="transparent");actions.pack(fill="x",padx=12,pady=(4,12))
        ctk.CTkButton(actions,text="عرض الملف المحدد" if ar else "Open selected file",command=self._open_intake_selected_source).pack(side="left",padx=(0,6))
        ctk.CTkButton(actions,text="تصدير تقرير التشخيص" if ar else "Export trial diagnostics",command=lambda:self._export_trial_diagnostics(parent=dlg)).pack(side="left",padx=6)
        ctk.CTkButton(actions,text="إغلاق" if ar else "Close",command=dlg.destroy,width=70).pack(side="right")
        self._update_intake_files_dialog()

    def _open_intake_selected_source(self,_event=None):
        dlg=self._intake_files_dialog
        if dlg is None or not dlg.winfo_exists():return
        selected=self._intake_files_editor.curselection()
        rows=getattr(self,"_intake_file_rows",[])
        if len(selected)!=1 or selected[0]>=len(rows) or rows[selected[0]] is None:
            messagebox.showinfo("File intake","اختر ملفاً من القائمة." if self._shell_arabic else "Select an individual file in the intake list.",parent=dlg)
            return
        path,digest=rows[selected[0]]
        from src.application.services.file_inspector_presentation import resolve_intake_inspector_source
        from src.ui.panels.file_detail_panel import FileDetailPanel
        try:
            row=resolve_intake_inspector_source(self.db,self.active_project_id,self.project_root,
                    (self._last_intake_result or {}).get("inventory",{}),path,digest)
            panel=FileDetailPanel(dlg,self.db,file_path=row["source_path"],file_version_id=row["file_version_id"],project_id=self.active_project_id)
            from src.application.services.raster_dimension_review import EXTENSIONS
            if row["file_ext"].lower() in EXTENSIONS|{".pdf"}:panel.tabview.set("Original Source")
        except (ValueError,OSError,RuntimeError,KeyError,TypeError) as exc:
            messagebox.showwarning("Current source held",str(exc),parent=dlg)

    def _update_intake_files_dialog(self):
        if self._intake_files_dialog is None or not self._intake_files_dialog.winfo_exists():
            return
        ar = self._shell_arabic
        editor = self._intake_files_editor
        readiness = self._intake_readiness
        labels_ar = {"queued":"في الانتظار", "extracting":"جارٍ الاستخراج", "extracted":"تمت قراءة المصدر (راجع النطاق)",
                     "partial":"قراءة جزئية", "review_required":"تحتاج مراجعة", "needs_visual":"تحتاج قراءة بصرية",
                     "unsupported":"غير مدعوم", "failed":"تعذّرت القراءة",
                     "building_facts":"جارٍ بناء الحقائق", "fact_review_required":"بناء الحقائق يحتاج مراجعة"}
        labels_en={"extracted":"Source read - verify scope","partial":"Partial - review required","review_required":"Source review required","needs_visual":"Visual review needed","unsupported":"Unsupported - original retained","failed":"Reading failed","building_facts":"Building scoped fact candidates","fact_review_required":"Fact scope held - review"}
        lines = [];rows=[]
        inventory=(self._last_intake_result or {}).get("inventory",{})
        if readiness:
            for source in readiness.sources:
                status = labels_ar.get(source.state,source.state) if ar else labels_en.get(source.state,source.state.replace("_", " "))
                coverage=[]
                if source.structure_unit=="DXF_LAYOUT_ENTITIES_VISITED":
                    coverage.append((f"عناصر الرسم المقروءة {source.structure_observed}/{source.structure_expected}" if ar
                                     else f"layout entities visited {source.structure_observed}/{source.structure_expected}"))
                elif source.observed_pages is not None:
                    coverage.append((f"الصفحات {source.observed_pages}/{source.total_pages}" if ar
                                     else f"pages recorded {source.observed_pages}/{source.total_pages}"))
                if source.record_count is not None:
                    coverage.append((f"{source.record_count} سجل" if ar else f"{source.record_count} records"))
                if source.provenance_field_fraction is not None:
                    score=source.provenance_field_fraction*100
                    coverage.append((f"حقول المصدر {score:.1f}%" if ar else f"source-field coverage {score:.1f}%"))
                if source.source_capability_status:
                    if source.source_capability_held is not None:
                        coverage.append((f"نطاقات المصدر المعلقة {source.source_capability_held}، غير المقاسة {source.source_capability_unknown}" if ar
                                         else f"source scopes held {source.source_capability_held}, unassessed {source.source_capability_unknown} (not an accuracy score)"))
                    else:
                        coverage.append("Source capability receipt held")
                if source.fact_stage_status:
                    stage=source.fact_stage_status
                    en={"NOT_APPLICABLE_SOURCE_ONLY":"literal source only; no automatic fact method","TERMINAL_NO_SCOPED_CANDIDATES":"no automatic scoped candidates","TERMINAL_SCOPED_CANDIDATES":"scoped fact stage complete; not approval","TERMINAL_SCOPED_CANDIDATES_WITH_HOLDS":"scoped fact stage complete with holds; not approval","TERMINAL_EXPLICIT_HOLD":"fact scope held; review original","MISSING_OR_STALE":"current fact stage missing or stale"}
                    arb={"NOT_APPLICABLE_SOURCE_ONLY":"مصدر خام فقط؛ لا توجد طريقة حقائق تلقائية","TERMINAL_NO_SCOPED_CANDIDATES":"لا توجد حقائق مرشحة في النطاق","TERMINAL_SCOPED_CANDIDATES":"اكتمل نطاق الحقائق المرشحة؛ غير معتمدة","TERMINAL_SCOPED_CANDIDATES_WITH_HOLDS":"اكتمل نطاق الحقائق مع نقاط مراجعة؛ غير معتمدة","TERMINAL_EXPLICIT_HOLD":"نطاق الحقائق معلق؛ راجع المصدر","MISSING_OR_STALE":"مرحلة الحقائق الحالية غير متاحة"}
                    coverage.append((arb if ar else en).get(stage,stage.replace("_"," ").lower()))
                suffix=" ("+"; ".join(coverage)+")" if coverage else ""
                lines.append(f"{status}: {os.path.relpath(source.path, self.project_root)}{suffix}")
                rows.append((source.path,inventory.get(source.path)))
        for text in (self._last_intake_result or {}).get("blocked",()):
            lines.append(str(text));rows.append(None)
        if not lines:
            lines.append("مفيش ملفات متاحة للعرض." if ar else "No file states available.");rows.append(None)
        prior=getattr(self,"_intake_file_rows",[])
        if tuple(lines)==getattr(self,"_intake_display_lines",()) and rows==prior:return
        selection=editor.curselection()
        token=prior[selection[0]] if len(selection)==1 and selection[0]<len(prior) else None
        # A new version must be selected again; don't silently preserve a
        # selection when the observed digest changed during intake.
        scroll=editor.yview()[0]
        editor.delete(0,"end")
        editor.insert("end",*lines)
        self._intake_file_rows=rows
        self._intake_display_lines=tuple(lines)
        if token is not None and token in rows:
            editor.selection_set(rows.index(token))
        editor.yview_moveto(scroll)

    def _show_intake_holds(self, _event=None):
        if not self.db:
            return
        result = self._last_intake_result or {"missing": [], "blocked": [], "failed": []}
        lines = [f"{state.title()}: {path}" for state in ("missing", "blocked", "failed") for path in result[state]]
        if self.db:
            counts = dict(self.db.execute("SELECT status,COUNT(*) FROM job_queue GROUP BY status").fetchall())
            lines.insert(0, " | ".join(f"{state}: {counts.get(state,0)}" for state in ("PENDING","RUNNING","DEFERRED","CANCELLED","FAILED","COMPLETED")))
            for row in self.db.execute("SELECT type_name,status,error_text FROM job_queue WHERE status IN ('CANCELLED','FAILED','DEFERRED') ORDER BY updated_at DESC LIMIT 40").fetchall():
                lines.append(f"Job {row[0]} [{row[1]}]: {row[2] or 'review needed'}")
        messagebox.showinfo("Project intake details", "\n".join(lines[:40]) + (f"\n{len(lines)-40} additional holds; see project log." if len(lines)>40 else "") if lines else "No intake holds reported.", parent=self)

    def _toggle_auto_intake(self):
        if not self._intake:
            return
        if self.switch_auto.get() == 1:
            self._intake.pause_event.clear()
            self._start_intake_scan(manual=False)
        else:
            self._intake.pause_event.set()
            if self._auto_after:
                self._safe_after_cancel(self._auto_after)
                self._auto_after = None
            if self._intake_progress_after:
                self._safe_after_cancel(self._intake_progress_after)
                self._intake_progress_after = None
            if self._last_intake_result:
                self._refresh_intake_progress()
            else:
                caption = "القراءة متوقفة" if self._shell_arabic else "Intake paused"
                self.lbl_intake.configure(text=caption, fg=Theme.TEXT_MUTED)
                self.intake_progress.stop()

    @safe_ui_command("Project Sync Error")
    def _run_full_scan(self):
        self._start_intake_scan(manual=True)

    def _start_intake_scan(self, *, manual=False):
        if self._auto_after:
            self._safe_after_cancel(self._auto_after)
            self._auto_after = None
        if not self._intake:
            return
        if self._runtime_setup_in_progress or self._intake_scan_ticket is not None:
            if self.switch_auto.get() == 1:
                self._auto_after = self._safe_after(3000, self._toggle_auto_intake)
            return
        intake = self._intake
        ticket = self._intake_scan_ticket = object()
        if not self._last_intake_result:
            self.lbl_intake.configure(text=("جارٍ حصر ملفات المشروع..." if self._shell_arabic
                                            else "Scanning selected project..."), fg="orange")
            self.intake_progress.grid()
            self.intake_progress.configure(mode="indeterminate")
            self.intake_progress.start()
        def scan():
            try:
                result = intake.scan(manual=manual)
            except Exception as exc:
                logger.exception("Project intake failed")
                result = {"queued": 0, "missing": [], "blocked": [str(exc)], "failed": []}
            finally:
                try:
                    intake.manager.db_manager.close_connection()
                except Exception:
                    logger.exception("Closing project intake worker connection failed")
            self._intake_result.put((intake, ticket, result))
        self._intake_thread = threading.Thread(target=scan, daemon=True)
        self._intake_thread.start()
        self._safe_after(250, lambda: self._poll_intake_result(intake, ticket))

    def _poll_intake_result(self, current_intake, ticket):
        if self._intake is not current_intake or self._intake_scan_ticket is not ticket:
            return
        while True:
            try:
                intake, arrived, result = self._intake_result.get_nowait()
            except queue.Empty:
                # A worker may publish immediately after the empty read and
                # exit before an is_alive() check. Await the actual receipt.
                self._safe_after(250, lambda: self._poll_intake_result(current_intake, ticket))
                return
            if intake is not current_intake or arrived is not ticket:
                continue
            self._intake_scan_ticket = None
            previous_result = self._last_intake_result or {}
            self._last_intake_result = result
            # Schedule the next scan independently of view rendering, so a
            # transient widget/DB failure cannot stop background intake.
            if self.switch_auto.get() == 1 and not self._auto_after:
                self._auto_after = self._safe_after(5000, self._toggle_auto_intake)
            count = result["queued"]
            missing = len(result["missing"])
            blocked = len(result["blocked"])
            failed = len(result["failed"])
            if self._intake_progress_after:
                self._safe_after_cancel(self._intake_progress_after)
                self._intake_progress_after = None
            self._refresh_intake_progress()
            if (missing or blocked or failed) and any(
                sorted(previous_result.get(k, [])) != sorted(result[k]) for k in ("missing", "blocked", "failed")
            ):
                logger.warning("Intake holds: missing=%s blocked=%s failed=%s",
                               result["missing"], result["blocked"], result["failed"])
            if count:
                self._safe_after(2000, lambda: self.pages["dashboard"].on_show()
                                 if self._intake is intake else None)
            return

    @safe_ui_command("Project Load Error")
    def _load_project_env(self, root_path: str):
        try:
            self._reset_shell_state()

            root_path = os.path.abspath(os.path.normpath(root_path))
            workspace_state = os.path.join(root_path, ".serapeum")
            if os.path.lexists(workspace_state) and is_link(workspace_state):
                raise ValueError("Linked project state folder is not allowed")
            project_output_folders(root_path)
            self.project_root = root_path
            self.active_project_id = os.path.basename(root_path)

            attach_project_logging(root_path, project_id=self.active_project_id)
            self.config.set_project_root(root_path)

            # Init Manager
            db_dir = os.path.join(root_path, ".serapeum")
            os.makedirs(db_dir, exist_ok=True)
            self.db = DatabaseManager(db_dir, project_id=self.active_project_id)
            # Register the mounted project before opening any project-specific control.
            # An existing row and its original identity/name are preserved.
            if not self.db.get_project(self.active_project_id):
                self.db.upsert_project(project_id=self.active_project_id,name=self.active_project_id,root=root_path)
            self.job_manager = JobManager(self.db, self.active_project_id, global_db=self.global_db)

            # Register Handlers (Essential for v02 Spine)
            self.job_manager.register_handler(IngestFileJob)
            self.job_manager.register_handler(ExtractJob)
            self.job_manager.register_handler(FileLinkerJob)
            self.job_manager.register_handler(BuildFactsJob)
            self.job_manager.register_handler(AnalyzeDocJob)

            self.job_manager.start()
            self._intake = ProjectIntake(root_path, self.active_project_id, self.job_manager)

            # v02 Intelligence Wiring
            # Note: Services now take both project db and global db where needed
            self.llm_service = LLMService(db=self.db, global_db=self.global_db)
            self.rag_service = RAGService(db=self.db, global_db=self.global_db)
            self.orchestrator = AgentOrchestrator(
                db=self.db,
                global_db=self.global_db,
                llm=self.llm_service,
                rag=self.rag_service
            )

            self.lbl_status.configure(text=f"Project: {self.active_project_id}", fg=Theme.SUCCESS)
            self._refresh_workspace_bar()

            # Show Controls
            self.btn_open.pack_forget()
            try:
                self.lbl_project_hint.pack_forget()
            except Exception:
                logger.debug("Project folder hint hide failed.", exc_info=True)
            self.btn_sync.pack(pady=self._action_pady, padx=12 if self._compact_ui else 20, fill="x")
            self.btn_restore.pack_forget()
            self.btn_backup.pack(pady=self._action_pady, padx=12 if self._compact_ui else 20, fill="x")
            self.switch_auto.pack(pady=self._action_pady, padx=12 if self._compact_ui else 20, anchor="w")
            self.btn_close.pack(pady=self._action_pady, padx=12 if self._compact_ui else 20, fill="x")

            # Packet A contract: keep imported dates visible as informational
            # project timeline context only. They do not select chat, fact, or answer authority yet.
            try:
                dates = self.db.execute(
                    "SELECT DISTINCT date(imported_at, 'unixepoch') "
                    "FROM file_versions ORDER BY imported_at DESC"
                ).fetchall()
                values = ["Current project view"] + [d[0] for d in dates if d and d[0]]
                self.combo_snapshot.configure(values=values)
                self.combo_snapshot.set(values[0])
            except Exception as e:
                print(f"Snapshot load error: {e}")

            # Propagate DB to Pages
            for page in self.pages.values():
                page.controller = self # Refresh ref
                if hasattr(page, 'db'): page.db = self.db # Deprecated but safe
                if hasattr(page, 'on_show'):
                    self._safe_after(0, page.on_show)

            self._update_runtime_controls()
            self._safe_after(300, lambda: self._refresh_runtime_status(prompt_if_needed=False))
            print(f"Project Loaded: {self.active_project_id}")
            self.switch_auto.select()
            self._toggle_auto_intake()

        except Exception as e:
            logger.error("Error loading project: %s", e, exc_info=True)
            self._reset_shell_state()
            self.lbl_status.configure(text=f"Could not open project: {e}", fg=Theme.DANGER_RED)

    def _reset_shell_state(self, for_shutdown: bool = False):
        chat=self.pages.get("chat")
        if chat:
            invalidate=getattr(chat,"invalidate_project_session",None)
            if callable(invalidate):invalidate()
        # File, fact and saved-review windows belong to the outgoing mount,
        # not to a folder basename or the next project's DB.
        for page in self.pages.values():
            close_windows = getattr(page, "close_project_windows", None)
            if callable(close_windows):
                close_windows()
        if self.inspector is not None:
            self._close_inspector()
        if self._intake_files_dialog is not None and self._intake_files_dialog.winfo_exists():
            self._intake_files_dialog.destroy()
        self._intake_files_dialog = self._intake_files_editor = None
        self._intake_file_rows = []
        if self._auto_after:
            self._safe_after_cancel(self._auto_after)
            self._auto_after = None
        self._intake_scan_ticket = None
        if self._intake:
            self._intake.close()
            self._intake = None
        if self._intake_thread:
            self._intake_thread.join(timeout=2)
            self._intake_thread = None
        self.switch_auto.deselect()
        self._last_intake_result = None
        if self._intake_progress_after:
            self._safe_after_cancel(self._intake_progress_after)
            self._intake_progress_after = None
        self._intake_readiness = None
        self._initial_chat_ready = False
        self.intake_progress.stop()
        self.intake_progress.grid_remove()
        self.lbl_intake.configure(text="")
        if self.job_manager:
            self.job_manager.stop(reason="Project closed by user", cancel_incomplete=True)

        try:
            self.config.clear_project_root()
        except Exception:
            logger.debug("Project configuration was not active during reset.", exc_info=True)

        try:
            if self.db:self.db.close_all_connections()
        except Exception:
            logger.debug("Project database connection cleanup did not complete cleanly.", exc_info=True)

        self.active_project_id = None
        self.project_root = None
        self.db = None
        self.job_manager = None
        self.llm_service = None
        self.orchestrator = None
        self.rag_service = None

        if not for_shutdown:
            self.btn_sync.pack_forget()
            self.btn_backup.pack_forget()
            self.switch_auto.pack_forget()
            if not self.btn_restore.winfo_manager():
                self.btn_restore.pack(pady=self._action_pady, padx=12 if self._compact_ui else 20, fill="x")
            self.btn_close.pack_forget()
            if not self.btn_open.winfo_manager():
                self.btn_open.pack(pady=self._action_pady, padx=12 if self._compact_ui else 20, fill="x")
            try:
                if not self.lbl_project_hint.winfo_manager():
                    self.lbl_project_hint.pack(pady=(0, 8), padx=20, fill="x")
            except Exception:
                logger.debug("Project folder hint restore failed.", exc_info=True)

            self.combo_snapshot.configure(values=["Current project view"])
            self.combo_snapshot.set("Current project view")

            self.lbl_status.configure(text="No project loaded", fg=Theme.TEXT_MUTED)
            self.lbl_work_status.configure(text="Work Status",fg=Theme.TEXT_MUTED)
            self.lbl_runtime.configure(text="Runtime: checking...", fg=Theme.TEXT_MUTED)
        self._runtime_status_code = None
        self._runtime_status_message = "Runtime state unavailable."
        self._runtime_setup_in_progress = False
        self._last_runtime_alert_key = None
        try:
            if self.runtime_dialog and self.runtime_dialog.winfo_exists():
                self.runtime_dialog.destroy()
        except Exception:
            logger.debug("Runtime dialog cleanup failed during shell reset.", exc_info=True)
        self.runtime_dialog = None
        if not for_shutdown:
            self._update_runtime_controls()

            for page in self.pages.values():
                reset_view = getattr(page, "reset_view", None)
                if callable(reset_view):
                    reset_view()

            self.show_page("dashboard")

    def _close_project(self):
        # Closing is not consent to open a different folder. The existing
        # dashboard exposes Open Project when the engineer is ready.
        self._reset_shell_state()

    def _on_app_close(self):
        if self._backup_busy:
            return
        if self._is_closing:
            return
        self._is_closing = True
        self._install_shutdown_bgerror_guard()
        try:
            self.protocol("WM_DELETE_WINDOW", lambda: None)
        except Exception:
            pass
        try:
            self.withdraw()
        except Exception:
            logger.debug("Main window withdraw during app close failed.", exc_info=True)
        self._cancel_all_after_callbacks()
        try:
            self._teardown_pages()
        except Exception:
            logger.debug("Page teardown during app close failed.", exc_info=True)
        try:
            if self.active_project_id or self.project_root:
                self._reset_shell_state(for_shutdown=True)
        except Exception:
            logger.debug("Project close sequence during app close failed.", exc_info=True)
        try:
            if self.runtime_dialog and self.runtime_dialog.winfo_exists():
                try:
                    self.runtime_dialog.safe_close()
                except Exception:
                    self.runtime_dialog.destroy()
        except Exception:
            logger.debug("Runtime dialog teardown failed during app close.", exc_info=True)
        try:
            if self.job_manager:
                self.job_manager.stop(reason="Application window closed by user", cancel_incomplete=True)
        except Exception:
            logger.debug("Job manager shutdown during app close failed.", exc_info=True)
        try:
            if self.runtime_setup_service:
                self.runtime_setup_service.cleanup_provisioned_runtime()
        except Exception:
            logger.debug("Runtime cleanup on app close failed.", exc_info=True)
        try:
            DatabaseManager.close_all_instances()
        except Exception:
            logger.debug("Database cleanup on app close failed.", exc_info=True)
        try:
            self.update_idletasks()
        except Exception:
            pass
        try:
            self.quit()
        except Exception:
            logger.debug("Main loop quit during app close failed.", exc_info=True)
        try:
            self.destroy()
        except Exception:
            logger.debug("Main window destroy failed.", exc_info=True)

    def mainloop(self):
        super().mainloop()

if __name__ == "__main__":
    app = MainApp()
    app.mainloop()
