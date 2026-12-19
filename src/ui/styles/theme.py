# -*- coding: utf-8 -*-

class Theme:
    # ---------------------------------------------------------
    # Core Palette (Noir / Professional Dark)
    # ---------------------------------------------------------
    BG_DARKEST = "#101923"    # Main app background (Now slightly lighter for better HC compatibility)
    BG_DARKER  = "#172532"    # Sidebars / Cards
    BG_DARK    = "#233645"    # Hovers / Accents
    
    PRIMARY    = "#215E9B"    # Blue 600
    ACCENT     = "#2975B8"    # Blue 500
    SUCCESS    = "#22C55E"    # Green 500 (Cleaner)
    WARNING    = "#EAB308"    # Yellow 500
    DANGER     = "#EF4444"    # Red 500
    
    TEXT_MAIN      = "#FFFFFF"
    TEXT_MUTED     = "#B7C8D6"
    TEXT_HIGHLIGHT = "#3B82F6"

    # UI Element specific
    DANGER_RED     = "#991B1B"
    DANGER_DARK    = "#7F1D1D"
    SURFACE        = "#203443"
    BORDER_DIM     = "#375064"
    TEXT_OFFWHITE  = "#DCE4EE"
    
    # ---------------------------------------------------------
    # Fonts (Standard safe fonts to avoid fallback glitches)
    # ---------------------------------------------------------
    FONT_H1 = ("Segoe UI", 28, "bold")
    FONT_H2 = ("Segoe UI", 20, "bold")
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
        # Repeating to override any dynamic system detection glitches
        ctk.set_appearance_mode("dark")
