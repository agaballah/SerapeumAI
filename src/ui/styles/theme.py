# -*- coding: utf-8 -*-

class Theme:
    # ---------------------------------------------------------
    # Core Palette — Serapeum drafting-room graphite, deep petrol and brass
    # ---------------------------------------------------------
    BG_DARKEST = "#11191D"    # Main app background (Now slightly lighter for better HC compatibility)
    BG_DARKER  = "#1A252B"    # Sidebars / Cards
    BG_DARK    = "#28383F"    # Hovers / Accents
    
    PRIMARY    = "#355D63"    # Deep petrol primary
    ACCENT     = "#476E75"    # Hover petrol
    SUCCESS    = "#22C55E"    # Green 500 (Cleaner)
    WARNING    = "#EAB308"    # Yellow 500
    DANGER     = "#EF4444"    # Red 500
    
    TEXT_MAIN      = "#F3F5F2"
    TEXT_MUTED     = "#B8C7C8"
    TEXT_HIGHLIGHT = "#D9B577"

    # Warm architectural signature, reserved for selected navigation and mark.
    BRAND = "#D9B577"
    BRAND_MUTED = "#B9A074"
    CORNER = 5

    # UI Element specific
    DANGER_RED     = "#991B1B"
    DANGER_DARK    = "#7F1D1D"
    SURFACE        = "#22333A"
    BORDER_DIM     = "#485B61"
    TEXT_OFFWHITE  = "#DCE5E2"
    
    # ---------------------------------------------------------
    # Fonts (Standard safe fonts to avoid fallback glitches)
    # ---------------------------------------------------------
    FONT_H1 = ("Segoe UI", 25, "bold")
    FONT_H2 = ("Segoe UI", 19, "bold")
    FONT_H3 = ("Segoe UI", 16, "bold")
    FONT_BODY = ("Segoe UI", 12)
    FONT_MONO = ("Consolas", 11)
    FONT_SMALL = ("Segoe UI", 11)
    
    @staticmethod
    def apply_to_all():
        """Ensure global CTK settings are consistent."""
        import customtkinter as ctk
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        # Keep the installed CTk base and its light values; only replace dark
        # defaults used by unstyled controls with the existing brand palette.
        # No external theme asset, font, or icon is required.
        palette={
            "CTkButton":{"fg_color":Theme.PRIMARY,"hover_color":Theme.ACCENT,"text_color":Theme.TEXT_MAIN,"border_color":Theme.BORDER_DIM},
            "CTkEntry":{"fg_color":Theme.BG_DARKEST,"border_color":Theme.BORDER_DIM,"text_color":Theme.TEXT_MAIN,"placeholder_text_color":Theme.TEXT_MUTED},
            "CTkComboBox":{"fg_color":Theme.BG_DARKEST,"border_color":Theme.BORDER_DIM,"button_color":Theme.BG_DARK,"button_hover_color":Theme.ACCENT,"text_color":Theme.TEXT_MAIN},
            "CTkFrame":{"fg_color":Theme.BG_DARKER,"top_fg_color":Theme.SURFACE,"border_color":Theme.BORDER_DIM},
            "CTkLabel":{"text_color":Theme.TEXT_MAIN},
            "CTkCheckBox":{"fg_color":Theme.PRIMARY,"hover_color":Theme.ACCENT,"border_color":Theme.BORDER_DIM,"text_color":Theme.TEXT_MAIN},
            "CTkSwitch":{"progress_color":Theme.PRIMARY,"text_color":Theme.TEXT_MAIN},
            "CTkProgressBar":{"progress_color":Theme.BRAND,"fg_color":Theme.BG_DARK},
            "CTkScrollbar":{"button_color":Theme.BORDER_DIM,"button_hover_color":Theme.ACCENT},
        }
        for widget,properties in palette.items():
            theme=ctk.ThemeManager.theme.get(widget,{})
            for key,value in properties.items():
                original=theme.get(key)
                if isinstance(original,list) and len(original)==2:theme[key]=[original[0],value]
            if widget in ("CTkButton","CTkEntry","CTkComboBox","CTkFrame","CTkCheckBox") and "corner_radius" in theme:
                theme["corner_radius"]=Theme.CORNER
        # Repeating to override any dynamic system detection glitches
        ctk.set_appearance_mode("dark")
