import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.application.services.mounted_chat_runtime import run_mounted_chat_query,is_engineering_chat_query,capture_mounted_controller

def capture_governing_reference(controller, project_id, uses_governing):
    """Capture one project-scoped governing choice before async dispatch.

    Invalid saved choices are returned unchanged so explicit U01/U03 handling can
    produce a role-specific HOLD; they are never silently converted to None.
    """
    if not project_id or not uses_governing or getattr(controller, "db", None) is None:
        return None
    from src.reference_service.reference_manager import ReferenceManager
    candidate=ReferenceManager(controller.db).get_governing_reference(project_id)
    if not candidate: return None
    try:
        from src.application.services.procedure_catalog import resolve_governing_clause
        if candidate.get("binding_version")!=1:raise ValueError("Historical selection requires confirmed current applicability")
        resolve_governing_clause(controller.db,controller.global_db,project_id,"U03",candidate)
        return candidate
    except (ValueError,KeyError,OSError):
        return {**candidate,"_invalid":True}
from src.ui.pages.base_page import BasePage
from src.ui.styles.theme import Theme
from src.ui.widgets.fact_lineage_popup import FactLineagePopup

LANE_TITLES = ("Trusted Facts", "Extracted Evidence", "Linked Support", "AI-Generated Synthesis")

class ChatPage(BasePage):
    def __init__(self, parent, controller):
        super().__init__(parent, controller)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.attached_files: List[str] = []
        self._inspector_selection=None
        self.feedback_events: List[Dict[str, Any]] = []
        self._last_user_query = ""
        self._chat_session_token = 0
        self._engineering_cancel=None
        self._context_window=None
        self._saved_reviews_window=None
        self._wrapped_message_labels=[]
        self.bind("<Configure>", self._resize_message_text, add="+")

        self.scroll_chat = ctk.CTkScrollableFrame(
            self,
            fg_color=Theme.BG_DARKEST,
            bg_color=Theme.BG_DARKEST,
        )
        self.scroll_chat.grid(row=0, column=0, sticky="nsew", padx=14, pady=(8, 0))
        self.chat_container = self.scroll_chat

        self.frame_input = ctk.CTkFrame(self, fg_color=Theme.SURFACE, border_width=1, border_color=Theme.BORDER_DIM, corner_radius=12)
        self.frame_input.grid(row=1, column=0, sticky="ew", padx=14, pady=(5, 10))
        self.frame_input.grid_columnconfigure(1, weight=1)

        self.btn_attach = ctk.CTkButton(
            self.frame_input,
            text="Attach",
            width=90,
            fg_color=Theme.BG_DARK,
            hover_color=Theme.BG_DARKER,
            command=self.attach_files,
        )
        self.btn_attach.grid(row=0, column=0, padx=(10, 8), pady=10, sticky="w")

        self.entry_msg = ctk.CTkEntry(
            self.frame_input,
            placeholder_text="Ask about the project...",
            fg_color=Theme.BG_DARKER,
            text_color=Theme.TEXT_MAIN,
            border_color=Theme.BORDER_DIM,
        )
        self.entry_msg.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=10)
        self.entry_msg.bind("<Return>", self.send_message)

        self.btn_send = ctk.CTkButton(
            self.frame_input,
            text="Send",
            fg_color=Theme.PRIMARY,
            hover_color=Theme.ACCENT,
            command=self.send_message,
        )
        self.btn_send.grid(row=0, column=2, padx=(0, 10), pady=10)

        self.lbl_attachments = ctk.CTkLabel(
            self.frame_input,
            text="",
            anchor="w",
            text_color=Theme.TEXT_MUTED,
            font=("Segoe UI", 11),
        )
        self.lbl_attachments.grid(row=1, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 8))
        ctk.CTkButton(self.frame_input,text="Clear selection",width=112,command=self._clear_attachments).grid(row=1,column=2,sticky="e",padx=12,pady=(0,8))

        self.lbl_processing = ctk.CTkLabel(
            self.frame_input,
            text="",
            anchor="w",
            text_color=Theme.TEXT_MUTED,
            font=("Segoe UI", 11, "italic"),
        )
        self.lbl_processing.grid(row=2, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 4))
        self.btn_cancel_request=ctk.CTkButton(self.frame_input,text="Cancel request",width=115,command=self._cancel_engineering_request)
        self.btn_cancel_request.grid(row=2,column=2,sticky="e",padx=12,pady=(0,4))
        self.btn_cancel_request.grid_remove()
        ctk.CTkButton(self.frame_input,text="Saved calculation reviews",command=self.show_saved_engineering_reviews).grid(row=3,column=0,columnspan=3,sticky="w",padx=12,pady=4)

        ctk.CTkButton(self.frame_input,text="Engineering context",command=self.show_engineering_context).grid(row=3,column=2,sticky="e",padx=12,pady=4)
        self.lbl_engineering_context=ctk.CTkLabel(self.frame_input,text="",anchor="w",text_color=Theme.TEXT_MUTED)
        self.lbl_engineering_context.grid(row=4,column=0,columnspan=3,sticky="ew",padx=12,pady=4)
        self.lbl_intake_gate = ctk.CTkLabel(self.frame_input,text="",anchor="w",text_color=Theme.TEXT_MUTED)
        self.lbl_intake_gate.grid(row=5,column=0,columnspan=3,sticky="ew",padx=12,pady=(0,4))
        self._refresh_engineering_context()
        self._show_welcome_message()

    def _message_wrap(self):
        return max(180,min(820,self.winfo_width()-100))

    def _resize_message_text(self,event=None):
        width=self._message_wrap()
        live=[]
        for label in self._wrapped_message_labels:
            try:
                if label.winfo_exists():
                    label.configure(wraplength=width)
                    live.append(label)
            except tk.TclError:
                continue
        self._wrapped_message_labels=live

    def on_show(self):
        self._refresh_engineering_context()
        self._resize_message_text()
        self.refresh_project_chat_readiness()

    def refresh_project_chat_readiness(self):
        gate = getattr(self.controller, "project_chat_block_reason", None)
        reason = gate() if callable(gate) else None
        ar = getattr(self.controller, "_shell_arabic", False)
        mode_func=getattr(self.controller,"project_chat_mode",None)
        mode=mode_func() if callable(mode_func) else ("WAITING" if reason else "READY")
        labels={"WAITING":("Project chat waiting","الشات في الانتظار"),
                "READY":("Project chat ready","شات المشروع جاهز"),
                "REVIEW_ONLY":("Source review only — incomplete intake","مراجعة المصادر فقط — قراءة غير مكتملة"),
                "UPDATING":("Project updating — current sources only","تحديث المشروع — المصادر الحالية فقط")}
        label=labels[mode][int(bool(ar))]
        readiness=getattr(self.controller,"_intake_readiness",None)
        if mode=="READY" and readiness and readiness.has_review_holds:
            label=("الشات جاهز — بعض المصادر أو الحقائق تحتاج مراجعة" if ar else "Project chat ready — some sources or facts need review")

        self.lbl_intake_gate.configure(text=label if getattr(self.controller,"active_project_id",None) else "")
        self.btn_send.configure(state="disabled" if reason else "normal")
        self.entry_msg.configure(placeholder_text=reason or ("Select an exact source for review..." if mode=="REVIEW_ONLY" else "Ask about the project..."))

    def _refresh_engineering_context(self):
        from src.application.services.engineering_context import get_engineering_context,validate_current_context
        project_id=getattr(self.controller,"active_project_id",None)
        db=getattr(self.controller,"db",None)
        text="Engineering context: open a project"
        if project_id and db:
            try:
                context=get_engineering_context(db,project_id)
                if validate_current_context(context):
                    text=f"{context['role']} | {context['discipline']} | {context['stage']} / {context['substage']} | rev {context['revision']}"
                else:
                    text="Engineering context: not configured (calculations held)"
            except Exception:
                text="Engineering context: unavailable (calculations held)"
        self.lbl_engineering_context.configure(text=text)

    def show_engineering_context(self):
        from src.application.services.engineering_context import get_engineering_context,set_engineering_context,ROLES,DISCIPLINES,STAGES,POLICY_RULES,POLICY_VERSION
        project_id=getattr(self.controller,"active_project_id",None)
        db=getattr(self.controller,"db",None)
        if not project_id or not db:
            messagebox.showinfo("Engineering context","Open a project first.",parent=self)
            return
        try:
            context=get_engineering_context(db,project_id) or {}
        except Exception as exc:
            messagebox.showerror("Engineering context",str(exc),parent=self)
            return
        existing = self._context_window
        if existing is not None and existing.winfo_exists():
            existing.lift()
            existing.focus_set()
            return
        window=ctk.CTkToplevel(self)
        self._context_window = window
        window.transient(self.winfo_toplevel())
        window.title("Project engineering context")
        width=min(740,window.winfo_screenwidth()-40)
        height=min(560,window.winfo_screenheight()-140)
        x=max(0,(window.winfo_screenwidth()-width)//2)
        y=max(0,(window.winfo_screenheight()-height-60)//2)
        window.geometry(f"{width}x{height}+{x}+{y}")
        # Keep the save action visible even when the policy content scrolls.
        header=ctk.CTkFrame(window)
        header.pack(fill="x",padx=12,pady=(12,0))
        save_button=ctk.CTkButton(header,text="Save project context")
        save_button.pack(side="right",padx=8,pady=6)
        frame=ctk.CTkScrollableFrame(window)
        frame.pack(fill="both",expand=True,padx=12,pady=12)
        ctk.CTkLabel(frame,text="Choose your role, discipline and current project stage. Complete the substage and reason, then save.").pack(anchor="w",pady=6)
        ctk.CTkLabel(frame,text=f"Context revision {context['revision']}" if context else "No saved context").pack(anchor="w",pady=(0,6))
        fields={}
        for key,label,values in (("role","Role",ROLES),("discipline","Discipline",DISCIPLINES),("stage","Stage",STAGES)):
            ctk.CTkLabel(frame,text=label).pack(anchor="w",pady=(8,0))
            row=ctk.CTkFrame(frame,fg_color="transparent")
            row.pack(fill="x",pady=2)
            choice=tk.StringVar(master=window,value=context.get(key,""))
            fields[key]=choice
            # Keep all expanded AECO choices visible at normal laptop widths.
            columns=2 if key in ("discipline","stage") else 2
            for column in range(columns):
                row.grid_columnconfigure(column,weight=1)
            for index,value in enumerate(values):
                label="OPERATIONS & MAINTENANCE" if value=="OPERATIONS_MAINTENANCE" else value
                ctk.CTkRadioButton(row,text=label,variable=choice,value=value,width=max(65,8*len(label)+30)).grid(row=index//columns,column=index%columns,sticky="w",padx=(0,8),pady=2)
        ctk.CTkLabel(frame,text="Substage (project-specific)").pack(anchor="w",pady=(8,0))
        substage=ctk.CTkEntry(frame,width=580,placeholder_text="Enter project substage")
        if context.get("substage"):
            substage.insert(0,context["substage"])
        substage.pack(anchor="w",pady=3)
        ctk.CTkLabel(frame,text="Reason / basis for this context").pack(anchor="w",pady=(8,0))
        reason=ctk.CTkEntry(frame,width=580,placeholder_text="Enter context reason")
        if context.get("reason"):
            reason.insert(0,context["reason"])
        reason.pack(anchor="w",pady=3)
        validation = ctk.CTkLabel(header, text="", text_color=Theme.DANGER_RED, wraplength=390, justify="left")
        validation.pack(side="left", padx=8)
        ctk.CTkLabel(frame,text=POLICY_VERSION+"\n"+"\n".join("• "+rule for rule in POLICY_RULES)+"\nInternal workflow rules, not an external professional code or signature.",wraplength=620,justify="left").pack(anchor="w",pady=12)
        def save():
            if getattr(self.controller,"active_project_id",None)!=project_id or getattr(self.controller,"db",None) is not db:
                validation.configure(text="Project changed. Close and reopen this form.")
                return
            try:
                saved = set_engineering_context(db,project_id,role=fields["role"].get(),discipline=fields["discipline"].get(),stage=fields["stage"].get(),substage=substage.get(),reason=reason.get())
                if get_engineering_context(db,project_id) != saved:
                    raise RuntimeError("Saved context could not be verified")
            except Exception as exc:
                validation.configure(text=str(exc))
                return
            self._refresh_engineering_context()
            dashboard=getattr(self.controller,"pages",{}).get("dashboard")
            if dashboard:dashboard.refresh_workspace_actions()
            window.destroy()
        save_button.configure(command=save)

    def _set_processing(self, active: bool, message: str = "Analyzing project evidence..."):
        if active:
            self.lbl_processing.configure(text=message, text_color=Theme.TEXT_MUTED)
        else:
            self.lbl_processing.configure(text="")

    def _cancel_engineering_request(self):
        if self._engineering_cancel:
            self._engineering_cancel.set()
            self.lbl_processing.configure(text="Cancellation requested. Waiting for the current safe step.")
            self.btn_cancel_request.configure(state="disabled")

    def _clear_engineering_control(self):
        self._engineering_cancel=None
        self.btn_cancel_request.grid_remove()

    def _show_welcome_message(self):
        project_id = getattr(self.controller, "active_project_id", None)
        if project_id:
            message = f"Welcome to Serapeum Expert Chat for {project_id}. Ask about scope, schedule, specifications, or drawings."
        else:
            message = "Welcome to Serapeum Expert Chat. Open a project and ask about scope, schedule, specifications, or drawings."
        self.add_message("System", message)

    def invalidate_project_session(self):
        # Invalidate even when two folders share a basename. Old work/responses
        # must not survive a switch, and cancellation precedes DB cleanup.
        if self._engineering_cancel:self._engineering_cancel.set()
        self._clear_engineering_control()
        self._inspector_selection=None
        self._chat_session_token += 1

    def reset_view(self):
        if self._context_window is not None and self._context_window.winfo_exists():
            self._context_window.destroy()
        self._context_window = None
        self.invalidate_project_session()
        self._last_user_query = ""
        self.feedback_events = []
        self._clear_attachments()
        self._set_processing(False)
        try:
            self.entry_msg.delete(0, "end")
        except Exception:
            pass
        for child in list(self.chat_container.winfo_children()):
            try:
                child.destroy()
            except Exception:
                pass
        self._refresh_engineering_context()
        self._show_welcome_message()

    def attach_files(self):
        if self._inspector_selection is not None:
            self.add_message("System","Clear the selected Inspector review before selecting other project files.")
            return
        files = filedialog.askopenfilenames(
            title="Select existing project files",
            initialdir=str(getattr(self.controller,"project_root",None) or Path.home()),
            filetypes=[
                ("All Files", "*.*"),
                ("PDF", "*.pdf"),
                ("Word", "*.doc *.docx"),
                ("Excel", "*.xls *.xlsx"),
                ("Images", "*.png *.jpg *.jpeg"),
            ],
        )
        if not files:
            return
        for path in files:
            if path not in self.attached_files:
                self.attached_files.append(path)
        self._refresh_attachment_label()

    def offer_inspector_selection(self,database,inputs,suggested_request):
        """Carry a real displayed Inspector selection to the next normal request."""
        controller=self.controller
        if self._engineering_cancel or database is not getattr(controller,"db",None):raise ValueError("Active project changed or an engineering request is running.")
        if self.attached_files:raise ValueError("Clear the current chat file selection before selecting Inspector evidence.")
        if self._inspector_selection is not None:raise ValueError("Clear the existing Inspector selection before choosing another.")
        from src.application.services.inspector_selection_handoff import capture
        self._inspector_selection=capture(database,controller.active_project_id,controller.project_root,inputs)
        self._refresh_attachment_label()
        if not self.entry_msg.get().strip():self.entry_msg.insert(0,suggested_request)
        return True

    def _refresh_attachment_label(self):
        e=getattr(self,"_inspector_selection",None)
        if e is not None:
            self.lbl_attachments.configure(text=f"Selected drawing: {e['source']['name']} · physical page {e['page']} · {e['scenario_id']} review only")
            return
        if not self.attached_files:
            self.lbl_attachments.configure(text="")
            return
        names = [Path(p).name for p in self.attached_files[:3]]
        extra = max(0, len(self.attached_files) - 3)
        suffix = f" +{extra} more" if extra else ""
        self.lbl_attachments.configure(text="Attached: " + ", ".join(names) + suffix)

    def _clear_attachments(self):
        self.attached_files = []
        self._inspector_selection=None
        self._refresh_attachment_label()

    def _is_current_chat_request(self, request_token: int, request_project_id: Optional[str]) -> bool:
        """Return True only for responses belonging to the current mounted chat session."""
        if request_token != self._chat_session_token:
            return False
        if request_project_id != getattr(self.controller, "active_project_id", None):
            return False
        return True

    def _deliver_chat_error(self, request_token: int, request_project_id: Optional[str], error: Exception) -> None:
        """Drop late worker errors from a closed or changed project session."""
        if not self._is_current_chat_request(request_token, request_project_id):
            return
        self._set_processing(False)
        self.add_message("System", f"Error: {str(error)}")

    def send_message(self, event=None):
        if self._engineering_cancel:
            return
        msg = (self.entry_msg.get() or "").strip()
        inspector_selection=getattr(self,"_inspector_selection",None)
        if not msg and not self.attached_files and inspector_selection is None:
            return
        gate = getattr(self.controller, "project_chat_block_reason", None)
        reason = gate() if callable(gate) else None
        if reason:
            self.add_message("System", reason)
            return
        if not msg and (self.attached_files or inspector_selection is not None):
            self.add_message("System", "Add a prompt to use the attached files in chat.")
            return

        selected_paths = tuple(self.attached_files)
        attachment_names = [Path(p).name for p in selected_paths]
        if inspector_selection is not None:attachment_names.append(f"{inspector_selection['source']['name']} page {inspector_selection['page']} selected evidence")
        self._last_user_query = msg
        self.add_message("User", msg, attachments=attachment_names)
        self.entry_msg.delete(0, "end")
        self._clear_attachments()
        self._set_processing(True)

        if self.controller.orchestrator:
            request_token = self._chat_session_token
            request_project_id = getattr(self.controller, "active_project_id", None)
            mounted=capture_mounted_controller(self.controller)
            cancel=threading.Event() if request_project_id and (selected_paths or inspector_selection is not None or is_engineering_chat_query(msg)) else None
            if cancel:
                self._engineering_cancel=cancel
                self.btn_cancel_request.configure(state="normal")
                self.btn_cancel_request.grid()
            def progress(run_id,stage):
                def show():
                    if self._is_current_chat_request(request_token,request_project_id) and cancel is self._engineering_cancel and not cancel.is_set():
                        text=stage.replace("_"," ").capitalize()
                        self.lbl_processing.configure(text="Engineering request: "+text)
                if cancel:self.safe_ui_after(0,show)
            from src.application.services.engineering_quantity_workflow import calculation_intent
            from src.application.services.engineering_document_workflow import requirement_intent
            from src.application.services.ifc_quantity_review import is_ifc_report_request
            from src.application.services.task_interpretation import potential_alias
            from src.application.services.earthwork_review_skill import intent as earthwork_intent
            governing_reference=capture_governing_reference(
                self.controller,request_project_id,(inspector_selection or {}).get("scenario_id")=="RECTANGLE" or calculation_intent(msg) or requirement_intent(msg) or is_ifc_report_request(msg) or potential_alias(msg) or earthwork_intent(msg))
            def _ask():
                try:
                    res = run_mounted_chat_query(mounted, msg, cancel=cancel, progress=progress if cancel else None,
                                                 governing_reference=governing_reference,selected_paths=selected_paths or None,inspector_selection=inspector_selection)
                    ans = res.get("answer", "No response from brain.")
                    presentation = res.get("answer_presentation")
                    candidate_fact_suggestions = res.get("candidate_fact_suggestions", [])
                    source_lanes = res.get("source_lanes", {})
                    engineering_work_run=res.get("engineering_work_run")
                    def _deliver():
                        if not self._is_current_chat_request(request_token, request_project_id):
                            return
                        if cancel is not None and cancel is self._engineering_cancel:
                            self._clear_engineering_control()
                        if self._engineering_cancel is None:
                            self._set_processing(False)
                        self.add_message(
                            "Serapeum",
                            ans,
                            answer_presentation=presentation,
                            candidate_fact_suggestions=candidate_fact_suggestions,
                            source_lanes=source_lanes,
                            query_text=msg,
                            engineering_work_run=engineering_work_run,
                            artifact_receipt=res.get("artifact_receipt"),
                            trial_request_id=res.get("trial_request_id"),
                        )
                    self.safe_ui_after(0, _deliver)
                except Exception as e:
                    def _err(e=e):
                        if self._is_current_chat_request(request_token,request_project_id) and cancel is not None and cancel is self._engineering_cancel:
                            self._clear_engineering_control()
                        self._deliver_chat_error(request_token, request_project_id, e)
                    self.safe_ui_after(0, _err)
            threading.Thread(target=_ask, daemon=True).start()
        else:
            self._set_processing(False)
            self.add_message("System", "Expert Brain not initialized for this project.")

    def add_message(
        self,
        sender: str,
        text: str,
        attachments: Optional[List[str]] = None,
        answer_presentation: Optional[Dict[str, Any]] = None,
        candidate_fact_suggestions: Optional[List[Dict[str, Any]]] = None,
        source_lanes: Optional[Dict[str, Any]] = None,
        query_text: Optional[str] = None,
        engineering_work_run: Optional[Dict[str,Any]] = None,
        trial_request_id: Optional[str] = None,
        artifact_receipt: Optional[Dict[str,Any]] = None,
    ):
        if self._page_closing or (self.controller is not None and getattr(self.controller, "_is_closing", False)):
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        frame = ctk.CTkFrame(self.chat_container, fg_color=Theme.BG_DARKEST)
        frame.pack(fill="x", pady=10)

        bubble_bg = "#2b2b2b" if sender == "Serapeum" else "#333333"
        if sender == "System":
            bubble_bg = "#121212"

        bubble = ctk.CTkFrame(
            frame,
            fg_color=bubble_bg,
            bg_color=Theme.BG_DARKEST,
            corner_radius=10,
            border_width=1,
            border_color="#3a3a3a",
        )
        bubble.pack(anchor="w", fill="x", padx=10)

        header = ctk.CTkFrame(bubble, fg_color="transparent")
        header.pack(fill="x", padx=15, pady=(10, 0))
        ctk.CTkLabel(
            header,
            text=sender,
            text_color=Theme.TEXT_MUTED if sender == "System" else Theme.TEXT_MAIN,
            font=("Segoe UI", 12, "bold"),
        ).pack(side="left")

        if sender == "Serapeum" and engineering_work_run:
            from src.application.services.chat_answer_presentation import build_engineering_presentation
            answer_presentation=build_engineering_presentation(engineering_work_run,text)
        if sender == "Serapeum" and answer_presentation:
            self._render_answer_presentation(bubble, text, answer_presentation)
        else:
            lbl_text = tk.Label(
                bubble,
                text=text,
                justify="left",
                wraplength=self._message_wrap(),
                fg=Theme.TEXT_MAIN,
                bg=bubble_bg,
                font=Theme.FONT_BODY,
            )
            lbl_text.pack(padx=15, pady=10, anchor="w")
            self._wrapped_message_labels.append(lbl_text)
            self._bind_copy_context(lbl_text, text)

        if attachments:
            attach_frame = ctk.CTkFrame(bubble, fg_color="transparent")
            attach_frame.pack(fill="x", padx=15, pady=(0, 8))
            ctk.CTkLabel(
                attach_frame,
                text="Attachments: " + ", ".join(attachments),
                text_color=Theme.TEXT_MUTED,
                font=("Segoe UI", 11),
            ).pack(anchor="w")

        if sender=="Serapeum" and artifact_receipt:
            relative=artifact_receipt.get("relative_path","")
            names=", ".join(artifact_receipt.get("sha256",{}))
            ctk.CTkLabel(bubble,text=f"Saved to {relative}\nFiles: {names}",wraplength=self._message_wrap(),
                         justify="left",text_color=Theme.TEXT_MAIN).pack(anchor="w",padx=15,pady=6)
            project=getattr(self.controller,"active_project_id",None)
            ctk.CTkButton(bubble,text="Open saved files",
                command=lambda r=relative,p=project:self._open_saved_output_folder(r,p)).pack(anchor="w",padx=15,pady=(0,8))

        if sender == "Serapeum" and engineering_work_run and engineering_work_run.get("state")=="PROPOSED":
            review_row=ctk.CTkFrame(bubble,fg_color="transparent")
            review_row.pack(fill="x",padx=12,pady=8)
            from src.application.services.engineering_review_state import explicit_draft_approval_hold
            held=explicit_draft_approval_hold(engineering_work_run)
            for label,decision in ((("Approve stage review" if (engineering_work_run.get("request_envelope") or {}).get("journey") in ("U01","U02","U04","U05","U06","U07","SCOPE") else "Approve stage quantity"),"APPROVE"),("Reject","REJECT"),("Request revision","REVISE")):
                if decision=="APPROVE" and held:continue
                ctk.CTkButton(review_row,text=label,width=120,command=lambda d=decision,r=engineering_work_run:self._review_engineering_run(r,d)).pack(side="left",padx=4)
            if held:ctk.CTkLabel(bubble,text=held,wraplength=self._message_wrap(),justify="left",text_color=Theme.WARNING).pack(anchor="w",padx=12,pady=3)
        elif sender == "Serapeum" and engineering_work_run:
            from src.application.services.engineering_dossier import can_draft_clarification
            if can_draft_clarification(engineering_work_run):
                ctk.CTkButton(bubble,text="Save clarification draft to Working",
                    command=lambda r=engineering_work_run:self._export_engineering_dossier(r,project_output="Working",clarification=True)
                    ).pack(anchor="w",padx=15,pady=8)
        if sender == "Serapeum":
            copy_text = (answer_presentation or {}).get("copy_text") or text
            footer = ctk.CTkFrame(frame, fg_color=Theme.BG_DARKEST)
            footer.pack(anchor="w", pady=(2, 0))

            btn_copy = ctk.CTkButton(
                footer,
                text="Copy",
                width=90,
                height=24,
                fg_color=Theme.BG_DARK,
                hover_color="#3a3a3a",
                command=lambda t=copy_text: self.copy_to_clipboard(t),
            )
            btn_copy.pack(side="left", padx=(0, 6))

            feedback_status = ctk.CTkLabel(
                footer,
                text="",
                text_color=Theme.TEXT_MUTED,
                font=("Segoe UI", 10),
            )

            # Feedback refers to a captured project and request, not raw contents.
            payload = {"project_id":getattr(self.controller,"active_project_id",None),
                       "trial_request_id":trial_request_id}

            btn_up = ctk.CTkButton(
                footer,
                text="Helpful",
                width=90,
                height=24,
                fg_color=Theme.BG_DARK,
                hover_color="#3a3a3a",
                command=lambda: self.capture_feedback("helpful", payload, feedback_status, btn_up, btn_down),
            )
            btn_up.pack(side="left", padx=(0, 6))

            btn_down = ctk.CTkButton(
                footer,
                text="Needs work",
                width=90,
                height=24,
                fg_color=Theme.BG_DARK,
                hover_color="#3a3a3a",
                command=lambda: self.capture_feedback("needs_work", payload, feedback_status, btn_up, btn_down),
            )
            btn_down.pack(side="left")
            feedback_status.pack(side="left", padx=(8, 0))

        self._scroll_to_bottom()

    def _open_saved_output_folder(self,relative,project_id):
        if project_id!=getattr(self.controller,"active_project_id",None):
            messagebox.showerror("Wrong project","Open the original project first.",parent=self)
            return
        try:
            import os
            from pathlib import Path
            from src.application.services.project_intake import is_link
            root=Path(self.controller.db.root_dir).resolve().parent
            rel=Path(relative)
            parts=rel.parts
            if rel.is_absolute() or len(parts)!=2 or parts[0].casefold() not in ("working","deliverables") or any(p in (".","..") for p in parts):
                raise ValueError("Output folder is outside the project output scope.")
            folder=root/rel
            if not folder.is_dir() or is_link(folder) or is_link(folder.parent) or folder.resolve().parent.parent!=root:
                raise ValueError("Saved output folder is missing or unsafe.")
            if hasattr(os,"startfile"):
                os.startfile(str(folder))
            else:
                messagebox.showinfo("Saved files",str(folder),parent=self)
        except (ValueError,OSError) as exc:
            messagebox.showerror("Cannot open saved files",str(exc),parent=self)

    def _review_engineering_run(self,run,decision):
        project_id=getattr(self.controller,"active_project_id",None)
        if project_id!=run.get("project_id"):
            messagebox.showerror("Wrong project","Open the original project before reviewing this result.",parent=self)
            return
        db=self.controller.db
        token=self._chat_session_token
        note=simpledialog.askstring("Engineer review",f"{decision}: record the reason for this stage-only review. This is not design or construction certification.",parent=self)
        if not note or not note.strip():
            return
        if self.controller.db is not db or not self._is_current_chat_request(token,project_id):
            return
        try:
            journey=(run.get("request_envelope") or {}).get("journey")
            if journey=="U02":
                from src.application.services.engineering_document_workflow import review_revision_workflow
                result=review_revision_workflow(self.controller.db,project_id,run["run_id"],decision,note,global_db=self.controller.global_db)
            elif journey=="U05":
                from src.application.services.engineering_schedule_workflow import review_schedule_workflow
                result=review_schedule_workflow(self.controller.db,project_id,run["run_id"],decision,note,global_db=self.controller.global_db)
            elif journey=="U04":
                from src.application.services.engineering_boq_workflow import review_boq_workflow
                result=review_boq_workflow(self.controller.db,project_id,run["run_id"],decision,note,global_db=self.controller.global_db)
            elif journey in ("U06","U07"):
                from src.application.services.engineering_site_draft_workflow import review_site_draft
                result=review_site_draft(self.controller.db,self.controller.global_db,project_id,run["run_id"],decision,note)
            elif journey=="SCOPE":
                from src.application.services.engineering_scope_workflow import review_scope_workflow
                result=review_scope_workflow(self.controller.db,self.controller.global_db,project_id,run["run_id"],decision,note)
            elif journey=="U01":
                from src.application.services.engineering_document_workflow import review_requirement_workflow
                result=review_requirement_workflow(self.controller.db,self.controller.global_db,project_id,run["run_id"],decision,note)
            else:
                from src.application.services.engineering_quantity_workflow import review_quantity_workflow
                result=review_quantity_workflow(self.controller.db,self.controller.global_db,project_id,run["run_id"],decision,note)
            self.add_message("System",f"Review recorded: {result['decision']} for engineering result {run['run_id']}. No fact was certified.")
        except Exception as exc:
            messagebox.showerror("Review not recorded",str(exc),parent=self)

    def _export_engineering_dossier(self,run,*,project_output=None,parent=None,clarification=False):
        project_id=getattr(self.controller,"active_project_id",None)
        if project_id!=run.get("project_id"):
            messagebox.showerror("Wrong project","Open the original project before exporting.",parent=parent or self)
            return
        try:
            from pathlib import Path
            from src.application.services.engineering_dossier import export_engineering_dossier
            receipt=export_engineering_dossier(self.controller.db,self.controller.global_db,project_id,run["run_id"],project_output=project_output,clarification=clarification)
            root=Path(self.controller.db.root_dir)
            folder=(root.parent if project_output else root)/receipt["relative_path"]
            if clarification:
                messagebox.showinfo("Clarification draft saved",f"Unissued draft, exact sources and evidence saved to:\n{folder/'clarification.docx'}\nText and source register: {folder}",parent=parent or self)
            else:
                messagebox.showinfo("Dossier exported",f"Review record (not construction approval) saved as Word, Excel, JSON and CSV to:\n{folder}",parent=parent or self)
        except Exception as exc:
            messagebox.showerror("Dossier not exported",str(exc),parent=parent or self)

    def _run_saved_programme_revision(self,history,run,*,continue_quantity=False):
        project_id=getattr(self.controller,"active_project_id",None)
        if not project_id or project_id!=run.get("project_id"):
            messagebox.showerror("Wrong project","Open the original project before revising.",parent=history)
            return
        db=self.controller.db
        global_db=self.controller.global_db
        token=self._chat_session_token
        history.destroy()
        self._set_processing(True)
        def _run():
            try:
                if continue_quantity:
                    from src.application.services.engineering_quantity_workflow import continue_cancelled_quantity
                    result=continue_cancelled_quantity(db,global_db,project_id,run["run_id"])
                else:
                    from src.application.services.engineering_schedule_workflow import revise_saved_schedule
                    result=revise_saved_schedule(db,global_db,project_id,run["run_id"])
                def _deliver():
                    if self._is_current_chat_request(token,project_id):
                        self._set_processing(False)
                        self.add_message("Serapeum",result["answer"],engineering_work_run=result["engineering_work_run"])
                self.safe_ui_after(0,_deliver)
            except Exception as exc:
                def _error(e=exc):
                    if self._is_current_chat_request(token,project_id):
                        self._set_processing(False)
                        self._deliver_chat_error(token,project_id,e)
                self.safe_ui_after(0,_error)
        threading.Thread(target=_run,daemon=True).start()

    def _open_saved_review_source(self,source,*,page_no=None):
        """Open the recorded archived version, never a newer live source."""
        from src.application.services.file_inspector_presentation import (
            resolve_inspector_version, verified_inspector_archive)
        from src.ui.panels.file_detail_panel import FileDetailPanel
        db=self.controller.db
        try:
            if not db or not source.get("source_path") or not source.get("file_version_id") or not source.get("source_sha256"):
                raise ValueError("Exact review source identity is missing.")
            row=resolve_inspector_version(db,file_path=source["source_path"],file_version_id=source["file_version_id"])
            if row["sha256"]!=source["source_sha256"]:
                raise ValueError("Recorded review source hash differs.")
            verified_inspector_archive(db,row)
        except (ValueError,OSError) as exc:
            messagebox.showwarning("Source unavailable",str(exc),parent=self)
            return None
        panel=FileDetailPanel(self,db,file_path=source["source_path"],file_version_id=source["file_version_id"],
                              page_no=page_no,project_id=self.controller.active_project_id)
        from src.application.services.raster_dimension_review import EXTENSIONS
        panel.tabview.set("Original Source" if row["file_ext"].lower() in EXTENSIONS|{".pdf"} else "Raw Deterministic Extraction")
        return panel

    def show_saved_engineering_reviews(self):
        import json
        project_id=getattr(self.controller,"active_project_id",None)
        if not project_id or not self.controller.db:
            return
        existing=getattr(self,"_saved_reviews_window",None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            existing.focus_set()
            return
        window=ctk.CTkToplevel(self)
        self._saved_reviews_window=window
        window.title("Saved engineering review records")
        window.transient(self.winfo_toplevel())
        scale=max(1.0,float(getattr(window,"_get_window_scaling",lambda:1.0)()))
        width=min(850,max(420,int((window.winfo_screenwidth()-30)/scale)))
        height=min(600,max(360,int((window.winfo_screenheight()-90)/scale)))
        window.geometry(f"{width}x{height}")
        listings=ctk.CTkScrollableFrame(window)
        listings.pack(fill="both",expand=True,padx=10,pady=10)
        rows=self.controller.db.execute("""
          SELECT w.payload_json,r.decision,r.note FROM engineering_work_runs w
          LEFT JOIN engineering_work_reviews r ON r.rowid=(SELECT MAX(rr.rowid) FROM engineering_work_reviews rr
              WHERE rr.run_id=w.run_id AND rr.project_id=w.project_id)
          WHERE w.project_id=? ORDER BY w.created_at DESC LIMIT 100""",(project_id,)).fetchall()
        if not rows:
            ctk.CTkLabel(listings, text="No saved reviews yet. Start an engineering task first.").pack(padx=12,pady=12)
        # Exact source checks may hash large archives, so use one project-
        # scoped background reader. Tk widgets are touched only by the UI.
        import queue
        from src.application.services.engineering_review_state import saved_review_currentness
        requests,results=queue.Queue(),queue.Queue()
        stop=threading.Event()
        cards={}
        db=self.controller.db
        global_db=self.controller.global_db
        def active():
            return not stop.is_set() and self.controller.db is db and getattr(self.controller,"active_project_id",None)==project_id
        def worker():
            try:
                while active():
                    try: run_id=requests.get(timeout=.2)
                    except queue.Empty:continue
                    try:
                        status=saved_review_currentness(db,global_db,project_id,run_id)
                    except Exception:
                        status={"state":"REVIEW_REQUIRED","reason":"Unable to verify current evidence. Try checking again."}
                    results.put((run_id,status))
            finally:
                db.close_connection()
                if global_db:global_db.close_connection()
        def request_check(run_id):
            if not active():return
            label,buttons,refresh=cards[run_id]
            label.configure(text="Checking current source evidence…")
            refresh.configure(state="disabled")
            for btn,_ in buttons:btn.configure(state="disabled")
            requests.put(run_id)
        def drain():
            if not window.winfo_exists():return
            if not active():
                for label,buttons,refresh in cards.values():
                    label.configure(text="Project changed — open original project to review.")
                    refresh.configure(state="disabled")
                    for btn,_ in buttons:btn.configure(state="disabled")
                stop.set();return
            while True:
                try:run_id,status=results.get_nowait()
                except queue.Empty:break
                label,buttons,refresh=cards[run_id]
                text={"CURRENT":"Current at last check","CURRENT_CLARIFICATION":"Current discrepancy — draft only",
                      "REVIEW_REQUIRED":"Re-review required","HISTORICAL":"Historical decision",
                      "UNRESOLVED":"Unresolved work"}.get(status["state"],"Re-review required")
                latest=status.get("historical_decision")
                label.configure(text=text+" | "+status["reason"]+(f" | Recorded decision: {latest}" if latest else ""))
                for btn,permission in buttons:
                    btn.configure(state="normal" if status.get(permission) else "disabled")
                refresh.configure(state="normal")
            window.after(100,drain)
        window.bind("<Destroy>",lambda e:stop.set() if e.widget==window else None,add="+")
        for raw,decision,note in rows:
            run=json.loads(raw)
            box=ctk.CTkFrame(listings)
            box.pack(fill="x",padx=5,pady=5)
            result=(run.get("result") or {}).get("computed_result") or (run.get("result") or {}).get("summary") or "No result"
            detail="\n".join(f"{i['field']}: {i['quote']} | {i['source_path']} | {i['file_version_id']}" for i in run.get("inputs",[]))
            refs="\n".join(f"{r['standard_title']} {r['edition']} | {r['path']} | {r.get('method_quote','')}" for r in run.get("references",[]))
            lineage=(run.get("request_envelope") or {}).get("revision_of")
            if lineage:
                detail+="\nRevises engineer review "+lineage["run_id"]+" | "+lineage["reason"]
            checkpoint=(run.get("request_envelope") or {}).get("continuation_of")
            if checkpoint:
                detail+="\nContinued checkpoint "+checkpoint["run_id"]+" | reused "+str(len(checkpoint["reused_request_ids"]))+" verified conversion(s)"
            product=(run.get("result") or {}).get("workbook")
            if product:
                detail+="\nSeparate review workbook: "+product["relative_path"]+" | SHA256 "+product["sha256"]
            # Render persisted issue details, not only an old summary count.
            issues=(run.get("result") or {}).get("issues",[])
            for issue in issues:
                if "prior" in issue and "current" in issue:
                    detail+="\nChange "+str(issue["issue_id"])+" | "+issue["change"]+" | "+issue["decision"]
                    for side in ("prior","current"):
                        for source_line in issue[side]:
                            detail+="\n"+side+": "+source_line["location"]+" | "+source_line["text"]
                elif "kind" in issue and "location" in issue:
                    detail+="\n"+issue["kind"]+" | "+issue["location"]+" | "+issue["classification"]
                    detail+="\nBefore: "+str(issue.get("before"))+" | After: "+str(issue.get("after"))
                elif "project_value" in issue:
                    detail+=f"\nPotential conflict: project {issue['project_value']} {issue['unit']}; reference {issue['reference_value']} {issue['unit']}. Unresolved."
            batch=run.get("batch_review") or {}
            if batch:
                detail+="\n"+batch["summary"]+"\nSeparate review workbook: "+batch["workbook"]["relative_path"]
                for r in batch["rows"]:
                    detail+=f'\nRow {r["boq_row"]} | {r["item"]} | {r["status"]}: '+(f'{r["measured_m2"]} vs {r["issued_m2"]} m²' if r["status"]=="PROPOSED" else r["reason"])
            comparison=run.get("project_source_review") or {}
            matches=[m for assertion in comparison.get("assertions",[]) for m in assertion.get("matches",[])]
            matches.sort(key=lambda m:m["relation"]!="POSSIBLE_DIFFERING_VALUE")
            for m in matches[:30]:
                detail+=f"\n{m['relation']}: {m['literal']} | {m['source_path']} | {m['location_label']} | {m['file_version_id']} | {m['record_id']}"
            if len(matches)>30:
                detail+=f"\n{len(matches)-30} further occurrences in the full exported evidence."
            ctk.CTkLabel(box,text=f"{run.get('phase','')} {run.get('formula_id') or (run.get('request_envelope') or {}).get('deliverable','')} | {result} | {decision or run['state']}\n{note or run.get('reason','Interrupted; no automatic replay')}",wraplength=max(280,width-85),justify="left").pack(anchor="w",padx=8,pady=8)
            status_label=ctk.CTkLabel(box,text="Currentness not yet checked",wraplength=max(280,width-85),justify="left")
            status_label.pack(anchor="w",padx=8,pady=5)
            controls=[]
            refresh=ctk.CTkButton(box,text="Recheck current evidence",command=lambda rid=run["run_id"]:request_check(rid))
            refresh.pack(anchor="w",padx=8,pady=5)
            context=run.get("engineering_context") or (run.get("request_envelope") or {}).get("context") or {}
            method=(run.get("request_envelope") or {}).get("method")
            if method:
                detail="Method: "+str(method)+"\n"+detail
            context_detail=" | ".join(str(context.get(key,"")) for key in ("role","discipline","stage","substage","policy_version","revision")) if context else "Historical record: no engineering context"
            ctk.CTkLabel(box,text=context_detail+"\n"+detail+"\n"+refs,wraplength=max(280,width-85),justify="left").pack(anchor="w",padx=8,pady=5)
            def guarded(command):
                return lambda: command() if active() else None
            # One entry per recorded version; use a page only when every
            # input for that version identifies the same explicit PDF page.
            sources={}
            for source in run.get("inputs",[]):
                if source.get("source_path") and source.get("file_version_id") and source.get("source_sha256"):
                    key=(source["source_path"],source["file_version_id"],source["source_sha256"])
                    locator=source.get("source_locator") or {}
                    page=locator.get("page_no") if isinstance(locator,dict) else None
                    if type(page) is not int or page<1:page=None
                    if key not in sources:sources[key]=(source,set())
                    sources[key][1].add(page)
            for key,(source,pages) in sources.items():
                page=next(iter(pages)) if len(pages)==1 else None
                suffix=f" — page {page}" if page is not None else ""
                ctk.CTkButton(box,text="Open archived source: "+Path(key[0]).name+suffix,
                    command=guarded(lambda s=source,p=page:self._open_saved_review_source(s,page_no=p))).pack(anchor="w",padx=8,pady=4)
            def add_control(text,permission,command):
                button=ctk.CTkButton(box,text=text,state="disabled",command=guarded(command))
                button.pack(anchor="w",padx=8,pady=5)
                controls.append((button,permission))
            if run["state"]=="PROPOSED" and decision in (None,"APPROVE") and (run.get("request_envelope") or {}).get("journey") in ("U01","U02","U03","U04","U05","U06","U07","SCOPE"):
                add_control("Export dossier","can_export",lambda r=run:self._export_engineering_dossier(r,parent=window))
                add_control("Save draft to Working","can_save_working",lambda r=run:self._export_engineering_dossier(r,project_output="Working",parent=window))
                add_control("Save to Deliverables","can_save_deliverables",lambda r=run:self._export_engineering_dossier(r,project_output="Deliverables",parent=window))
            from src.application.services.engineering_review_state import can_draft_clarification
            if not decision and can_draft_clarification(run):
                add_control("Save clarification draft to Working","can_clarify",
                            lambda r=run:self._export_engineering_dossier(r,project_output="Working",parent=window,clarification=True))
            from src.application.services.engineering_quantity_workflow import can_continue_quantity
            if can_continue_quantity(run):
                ctk.CTkButton(box,text="Continue saved quantity",command=guarded(lambda r=run:self._run_saved_programme_revision(window,r,continue_quantity=True))).pack(anchor="w",padx=8,pady=5)
            if decision=="REVISE" and (run.get("request_envelope") or {}).get("journey")=="U05":
                ctk.CTkButton(box,text="Run revised programme comparison",command=guarded(lambda r=run:self._run_saved_programme_revision(window,r))).pack(anchor="w",padx=8,pady=5)
            if not decision and run["state"]=="PROPOSED":
                def review_and_check(action,r):
                    if not active():return
                    self._review_engineering_run(r,action)
                    request_check(r["run_id"])
                label="Approve stage review" if (run.get("request_envelope") or {}).get("journey") in ("U01","U02","U04","U05","U06","U07","SCOPE") else "Approve stage quantity"
                add_control(label,"can_approve",lambda r=run:review_and_check("APPROVE",r))
                for label,action in (("Reject","REJECT"),("Request revision","REVISE")):
                    ctk.CTkButton(box,text=label,command=lambda a=action,r=run:review_and_check(a,r)).pack(side="left",padx=4,pady=6)
            cards[run["run_id"]]=(status_label,controls,refresh)
            request_check(run["run_id"])
        if cards:
            threading.Thread(target=worker,daemon=True).start()
            window.after(100,drain)

    def _render_answer_presentation(self, bubble, fallback_text: str, presentation: Dict[str, Any]):
        summary = presentation.get("summary_block") or {}
        main_answer = presentation.get("main_answer_text") or summary.get("text") or fallback_text
        source_basis_banner = presentation.get("source_basis_banner") or summary.get("source_basis_banner") or ""

        answer_frame = ctk.CTkFrame(bubble, fg_color="transparent")
        answer_frame.pack(fill="x", padx=15, pady=(10, 8))
        answer_label = tk.Label(
            answer_frame,
            text=main_answer,
            justify="left",
            wraplength=self._message_wrap(),
            fg=Theme.TEXT_MAIN,
            bg=bubble.cget("fg_color"),
            font=Theme.FONT_BODY,
        )
        answer_label.pack(anchor="w")
        self._wrapped_message_labels.append(answer_label)
        self._bind_copy_context(answer_label, main_answer)
        if source_basis_banner:
            ctk.CTkLabel(
                answer_frame,
                text=source_basis_banner,
                justify="left",
                anchor="w",
                wraplength=820,
                text_color=Theme.TEXT_MUTED,
                font=("Segoe UI", 10, "italic"),
            ).pack(fill="x", pady=(5, 0))

        sections = presentation.get("sections") or []
        details_frame = ctk.CTkFrame(bubble, fg_color=Theme.BG_DARKEST, corner_radius=8)
        details_visible = {"shown": False}

        def _toggle_details():
            if details_visible["shown"]:
                details_frame.pack_forget()
                btn_toggle.configure(text=presentation.get("details_button_label", "Show Evidence"))
                details_visible["shown"] = False
            else:
                details_frame.pack(fill="x", padx=15, pady=(0, 8))
                btn_toggle.configure(text="Hide Evidence")
                details_visible["shown"] = True

        controls = ctk.CTkFrame(bubble, fg_color="transparent")
        controls.pack(fill="x", padx=15, pady=(0, 8))
        btn_toggle = ctk.CTkButton(
            controls,
            text=presentation.get("details_button_label", "Show Evidence"),
            width=140,
            height=26,
            fg_color=Theme.BG_DARK,
            hover_color=Theme.BG_DARKER,
            command=_toggle_details,
        )
        btn_toggle.pack(side="left")
        btn_copy_details = ctk.CTkButton(
            controls,
            text="Copy Evidence",
            width=120,
            height=26,
            fg_color=Theme.BG_DARK,
            hover_color=Theme.BG_DARKER,
            command=lambda: self.copy_to_clipboard(presentation.get("details_copy_text") or presentation.get("copy_text") or main_answer),
        )
        btn_copy_details.pack(side="left", padx=(8, 0))

        for section in sections:
            items = section.get("items") or []
            empty_message = section.get("empty_message")
            if not items and not empty_message:
                continue
            section_kind = section.get("kind", "default")
            section_frame = ctk.CTkFrame(
                details_frame,
                fg_color=Theme.BG_DARKEST if section_kind != "ai" else Theme.BG_DARKER,
                corner_radius=8,
                border_width=1,
                border_color="#353535",
            )
            section_frame.pack(fill="x", padx=10, pady=(8, 0))
            ctk.CTkLabel(
                section_frame,
                text=section.get("title", "Section"),
                text_color=Theme.TEXT_MAIN,
                font=("Segoe UI", 12, "bold"),
            ).pack(anchor="w", padx=10, pady=(8, 4))
            if section.get("note"):
                ctk.CTkLabel(
                    section_frame,
                    text=section["note"],
                    justify="left",
                    anchor="w",
                    wraplength=800,
                    text_color=Theme.TEXT_MUTED,
                    font=("Segoe UI", 10),
                ).pack(fill="x", padx=10, pady=(0, 6))
            if items:
                for item in items:
                    self._render_section_item(section_frame, item)
            elif empty_message:
                ctk.CTkLabel(
                    section_frame,
                    text=empty_message,
                    justify="left",
                    anchor="w",
                    wraplength=800,
                    text_color=Theme.TEXT_MUTED,
                    font=Theme.FONT_BODY,
                ).pack(fill="x", padx=10, pady=(0, 8))

    def _render_section_item(self, parent, item: Dict[str, Any]):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=10, pady=(0, 8))
        if item.get("is_group_heading"):
            heading = ctk.CTkLabel(
                row,
                text=item.get("text", ""),
                justify="left",
                anchor="w",
                wraplength=800,
                text_color=Theme.TEXT_MAIN,
                font=("Segoe UI", 11, "bold"),
            )
            heading.pack(fill="x", pady=(0, 0))
            return
        chip_widget = self._make_chip(
            row,
            item.get("chip", "Source"),
            kind=item.get("source_class", "default"),
            fact_id=item.get("fact_id"),
        )
        chip_widget.pack(anchor="w")
        text_label = ctk.CTkLabel(
            row,
            text=item.get("text", ""),
            justify="left",
            anchor="w",
            wraplength=800,
            text_color=Theme.TEXT_MAIN,
            font=Theme.FONT_BODY,
        )
        text_label.pack(fill="x", pady=(4, 0))
        if item.get("details"):
            ctk.CTkLabel(
                row,
                text=item.get("details"),
                justify="left",
                anchor="w",
                wraplength=800,
                text_color=Theme.TEXT_MUTED,
                font=("Segoe UI", 10),
            ).pack(fill="x", pady=(2, 0))
        source=item.get("source")
        if isinstance(source,dict) and all(source.get(k) for k in ("source_path","file_version_id","source_sha256")):
            db=self.controller.db;token=self._chat_session_token
            project_id=self.controller.active_project_id
            def open_source():
                if self.controller.db is db and self._is_current_chat_request(token,project_id):
                    self._open_saved_review_source(source,page_no=item.get("page_no"))
            ctk.CTkButton(row,text="Open archived source",command=open_source).pack(anchor="w",pady=4)
        self._bind_copy_context(text_label, item.get("copy_text") or item.get("text", ""))

    def _make_chip(self, parent, text: str, kind: str = "default", fact_id: Optional[str] = None):
        color_map = {
            "trusted_facts": Theme.SUCCESS,
            "extracted_evidence": Theme.PRIMARY,
            "linked_support": Theme.WARNING,
            "ai_analysis": Theme.BG_DARK,
            "ai_synthesis": Theme.BG_DARK,
            "summary": Theme.BG_DARK,
        }
        fg = color_map.get(kind, Theme.BG_DARK)
        if fact_id:
            return ctk.CTkButton(
                parent,
                text=text,
                height=24,
                width=110,
                corner_radius=12,
                fg_color=fg,
                hover_color=Theme.ACCENT,
                font=("Segoe UI", 10, "bold"),
                command=lambda f=fact_id: self.open_citation(f),
            )
        return ctk.CTkLabel(
            parent,
            text=text,
            fg_color=fg,
            corner_radius=12,
            text_color=Theme.TEXT_MAIN,
            font=("Segoe UI", 10, "bold"),
            padx=10,
            pady=4,
        )

    def capture_feedback(self, verdict: str, payload: Dict[str, Any], status_label, btn_up, btn_down):
        from src.infra.telemetry.trial_events import try_record_event
        project=payload.get("project_id")
        request=payload.get("trial_request_id")
        if not request or not project or project!=getattr(self.controller,"active_project_id",None):
            status_label.configure(text="Feedback unavailable for this request.")
            return
        if not try_record_event(self.controller.db,project,"feedback",verdict,request_id=request):
            status_label.configure(text="Feedback not saved; please retry.")
            return
        status_label.configure(text="Feedback saved locally.")
        btn_up.configure(state="disabled")
        btn_down.configure(state="disabled")

    def copy_to_clipboard(self, text: str):
        if self._page_closing or (self.controller is not None and getattr(self.controller, "_is_closing", False)):
            return
        self.clipboard_clear()
        self.clipboard_append(text or "")
        try:
            self.update_idletasks()
        except Exception:
            pass

    def _bind_copy_context(self, widget, text: str):
        menu = tk.Menu(widget, tearoff=0)
        menu.add_command(label="Copy", command=lambda t=text: self.copy_to_clipboard(t))
        widget.bind("<Button-3>", lambda event: menu.tk_popup(event.x_root, event.y_root))

    def _scroll_to_bottom(self):
        if self._page_closing or (self.controller is not None and getattr(self.controller, "_is_closing", False)):
            return
        try:
            self.update_idletasks()
        except Exception:
            return
        try:
            self.scroll_chat._parent_canvas.yview_moveto(1.0)
        except Exception:
            pass

    def on_app_close(self):
        if self._engineering_cancel:
            self._engineering_cancel.set()
        super().on_app_close()

    def open_citation(self, fact_id):
        if self.controller.db:
            FactLineagePopup(self, self.controller.db, fact_id)
        else:
            print(f"Open Fact {fact_id}")
