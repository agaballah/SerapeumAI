import logging
import tkinter as tk
import customtkinter as ctk
from tkinter import ttk
from src.ui.pages.base_page import BasePage
from src.ui.styles.theme import Theme

logger = logging.getLogger(__name__)


def read_table_preview(db,table,limit=100):
    """Read a bounded, named-value preview, never a raw SQLite row repr."""
    if type(limit) is not int or not 1<=limit<=100:
        raise ValueError("Preview limit out of range")
    allowed={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'") if not r[0].startswith("sqlite_")}
    if table not in allowed:raise ValueError("Unknown database table")
    quote=lambda name: '"'+name.replace('"','""')+'"'
    table_sql=quote(table)
    cols=[r[1] for r in db.execute(f"PRAGMA table_info({table_sql})")]
    if not cols:return (),[]
    projections=[]
    for name in cols:
        q=quote(name)
        # Limit data BEFORE crossing the database/UI boundary. Keep source
        # values intact; a preview marker is not a replacement or a fact.
        projections.append(f"CASE WHEN typeof({q})='blob' THEN '[binary: '||length({q})||' bytes]' WHEN typeof({q})='text' AND length({q})>4096 THEN substr({q},1,4096)||' [preview truncated]' ELSE {q} END AS {q}")
    records=[tuple(row) for row in db.execute(f"SELECT {','.join(projections)} FROM {table_sql} LIMIT ?",(limit,))]
    return tuple(cols),records


class ProjectExplorerPage(BasePage):
    """
    Project Explorer / Database Inspector (Phase 5.1)
    Provides a read-only tabular view of the active SQLite project database.
    """
    def __init__(self, parent, controller):
        super().__init__(parent, controller)
        
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        
        # Header
        self.lbl_title = tk.Label(self, text="Project Database Inspector (read-only preview)",
                                font=Theme.FONT_H1, fg=Theme.TEXT_MAIN, bg=Theme.BG_DARKEST)
        self.lbl_title.grid(row=0, column=0, pady=(40, 20), padx=40, sticky="w")
        
        # Main Viewer
        self.frame_viewer = ctk.CTkFrame(self, fg_color=Theme.BG_DARKER, corner_radius=15, 
                                       border_width=1, border_color=Theme.BG_DARK)
        self.frame_viewer.grid(row=1, column=0, sticky="nsew", padx=40, pady=(0, 40))
        self.frame_viewer.grid_columnconfigure(0, weight=1)
        self.frame_viewer.grid_rowconfigure(1, weight=1)

        # Table Selection
        self.combo_tables = ctk.CTkComboBox(self.frame_viewer, values=["file_versions", "facts", "fact_inputs"], 
                                         command=self._on_table_change,
                                         fg_color=Theme.BG_DARKEST, bg_color=Theme.BG_DARKER, 
                                         button_color=Theme.BG_DARK)
        self.combo_tables.grid(row=0, column=0, padx=25, pady=20, sticky="w")
        self.preview_hint=ctk.CTkLabel(self.frame_viewer,text="First 100 rows; long fields are shortened here. Original records remain intact.",anchor="w")
        self.preview_hint.grid(row=2,column=0,columnspan=2,padx=25,pady=(0,10),sticky="w")
        
        # Treeview (The actual SQL viewport)
        style = ttk.Style()
        style.theme_use("default")
        style.configure("Treeview", background=Theme.BG_DARKEST, foreground=Theme.TEXT_MAIN, 
                        fieldbackground=Theme.BG_DARKEST, borderwidth=0, font=Theme.FONT_BODY)
        style.map("Treeview", background=[("selected", Theme.PRIMARY)])
        
        self.tree = ttk.Treeview(self.frame_viewer, columns=(), show="headings")
        self.tree.grid(row=1, column=0, sticky="nsew", padx=25, pady=(0, 25))
        
        # Scrollbars
        self.yscroll = ttk.Scrollbar(self.frame_viewer, orient="vertical", command=self.tree.yview)
        self.yscroll.grid(row=1, column=1, sticky="ns", pady=(0, 25))
        self.tree.configure(yscrollcommand=self.yscroll.set)

    def on_show(self):
        if not self.controller or not self.controller.db:
            self.reset_view()
            return

        self._refresh_table_list()
        self._on_table_change()

    def reset_view(self, message: str = "Open a project to inspect the database."):
        self.combo_tables.configure(values=["No project loaded"])
        self.combo_tables.set("No project loaded")

        self.tree.delete(*self.tree.get_children())
        self.tree["columns"] = ("details",)
        self.tree.heading("#0", text="State")
        self.tree.heading("details", text="Details")
        self.tree.column("#0", width=220, anchor="w")
        self.tree.column("details", width=500, anchor="w")
        self.tree.insert("", "end", text="No project loaded", values=(message,))

    def _refresh_table_list(self):
        if not self.controller or not self.controller.db:
            self.reset_view()
            return

        try:
            rows = self.controller.db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            tables = [r[0] for r in rows if not r[0].startswith("sqlite_")]
            if not tables:
                self.reset_view("No database tables are available for the current project.")
                return

            self.combo_tables.configure(values=tables)
            if self.combo_tables.get() not in tables:
                self.combo_tables.set(tables[0])
        except Exception as exc:
            logger.error("Inspector table refresh failed: %s", exc)
            self.reset_view("The database inspector could not read the current project database.")

    def _on_table_change(self, *args):
        table = self.combo_tables.get()
        if not self.controller or not self.controller.db:
            self.reset_view()
            return
        if not table or table == "No project loaded":
            return

        try:
            cols,data=read_table_preview(self.controller.db,table)
            if not cols:
                self.reset_view(f"Table '{table}' is not available in the current project database.")
                return

            self.tree.delete(*self.tree.get_children())
            self.tree["columns"] = cols
            self.tree.heading("#0", text="Row")
            self.tree.column("#0", width=0, stretch=False)
            for col in cols:
                self.tree.heading(col, text=col)
                self.tree.column(col, width=150, anchor="w")

            for row in data:
                self.tree.insert("", "end", values=tuple("" if v is None else v for v in row))

            if not data:
                self.tree.insert("", "end", values=["No rows found" if i == 0 else "" for i in range(len(cols))])

        except Exception as exc:
            logger.error("Inspector Error: %s", exc)
            self.reset_view(f"The database inspector could not open table '{table}'.")
