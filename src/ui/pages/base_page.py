import customtkinter as ctk
import tkinter as tk
from src.ui.styles.theme import Theme


class BasePage(ctk.CTkFrame):
    def __init__(self, parent, controller):
        super().__init__(parent, fg_color=Theme.BG_DARKEST, corner_radius=0)
        self.controller = controller
        self._page_closing = False
        self._page_after_ids: set[str] = set()

    def _wrap_safe_callback(self, callback):
        def _runner():
            if self._page_closing:
                return
            controller = self.controller
            if controller is not None and getattr(controller, '_is_closing', False):
                return
            try:
                if not self.winfo_exists():
                    return
            except Exception:
                return
            try:
                callback()
            except Exception:
                # Never allow a late callback to surface as Tk/bgerror spam.
                return
        return _runner

    def safe_ui_after(self, delay_ms: int, callback):
        if self._page_closing:
            return None
        if self.controller is not None and getattr(self.controller, '_is_closing', False):
            return None
        try:
            if not self.winfo_exists():
                return None
            # Drop identifiers after dispatch; frequent intake callbacks
            # must not accumulate thousands of dead Tk timer references.
            after_id = None
            wrapped=self._wrap_safe_callback(callback)
            def dispatch():
                if after_id:self._page_after_ids.discard(after_id)
                wrapped()
            after_id = self.after(delay_ms, dispatch)
            if after_id:
                self._page_after_ids.add(after_id)
            return after_id
        except Exception:
            return None

    def safe_ui_after_cancel(self, after_id):
        if not after_id:
            return
        try:
            self.after_cancel(after_id)
        except Exception:
            pass
        self._page_after_ids.discard(after_id)

    def close_project_windows(self):
        """Close page-owned review/inspector/dialog windows before changing DB.

        A toplevel can be parented to a nested widget (e.g. a fact table).
        Destroying the window also destroys its nested source previews and
        fires its existing cancellation/cleanup bindings.
        """
        def close_children(parent):
            for child in list(parent.winfo_children()):
                if isinstance(child, tk.Toplevel):
                    child.destroy()
                else:
                    close_children(child)
        close_children(self)

    def on_show(self):
        """Called when this page is displayed."""
        pass

    def on_app_close(self):
        self._page_closing = True
        for after_id in list(self._page_after_ids):
            self.safe_ui_after_cancel(after_id)
