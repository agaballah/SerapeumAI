"""Selected fact and source comparison, always against archived originals."""
import customtkinter as ctk
import os

from src.application.services.fact_source_review import fact_source_review
from src.application.services.fact_review_presentation import format_evidence_citation


class FactLineagePopup(ctk.CTkToplevel):
    def __init__(self, parent, db, fact_id):
        super().__init__(parent)
        self.title("Fact sources and related evidence")
        self.geometry("800x650")
        self.db = db
        self.fact_id = fact_id
        self.draw_lineage()

    def draw_lineage(self):
        try:
            review = fact_source_review(self.db, self.fact_id)
        except Exception:
            review = {"sources": [], "matches": [], "reason": "SOURCE_REVIEW_UNAVAILABLE"}
        canvas = ctk.CTkScrollableFrame(self)
        canvas.pack(fill="both", expand=True, padx=15, pady=10)
        fact = review.get("fact")
        if not fact:
            self._label(canvas, "Fact or exact project source unavailable.", "#eab25d")
            return
        self._label(canvas, f"{fact['fact_type']} | {fact['status']}")
        self._label(canvas, str(fact.get("value_json") or ""))
        self._label(canvas, "Recorded source inputs — review the original before use.")
        for source in review["sources"]:
            location = format_evidence_citation(source["location"])
            state = "Current registered source" if source["is_current"] else "Historical source (not current)"
            text = f"{os.path.basename(source['source_path'])} | {state}\n{location}"
            snippet = source["location"].get("snippet")
            if snippet:
                text += f"\n{snippet}"
            self._source_card(canvas, source, text, source["verified_archive"])
        if not review["sources"]:
            self._label(canvas, "No exact source input is recorded. Do not approve.", "#eab25d")
        self._label(canvas, "Related current sources — review only")
        self._label(canvas, "Same wording is not proof of identical scope. Different values may require reconciliation; no fact or approval is changed.")
        if review.get("status") != "REVIEW_ONLY":
            self._label(canvas, "Matching unavailable for this fact: " + review["reason"], "#eab25d")
            return
        count = review["unique_matching_hashes"]
        if fact["fact_type"]=="project.observation.mpp_native_schedule":
            self._label(canvas,"Exact native schedule receipt and matching candidate observations verified. Calendar links and stored values are not a calculated critical path.")
        elif fact["fact_type"]=="project.observation.cobie_space_reconciliation":
            self._label(canvas,"Exact COBie cells and selected model space/parent identity. Different source labels are not automatically adjudicated.")
        elif fact["fact_type"]=="project.observation.printed_programme_label":
            self._label(canvas,"Exact printed row and native XML name candidates. Matching names do not establish task identity, dates or critical path.")
        elif fact["fact_type"] in ("project.observation.raster_dimension","project.observation.raster_visual_region"):
            self._label(canvas,"Exact archived image region verified. Visible text is an engineer-selected transcription, not certified geometry or OCR authority.")
        elif fact["fact_type"] in ("project.assertion.bid_current","project.assertion.bid_prior"):
            self._label(canvas,"Current proposal, instruction and drawing observations. " + ("Conflicting pay units or quantities — clarification required." if review.get("current_conflict") else "Recorded quantities agree; not contractual approval."))
        else:
            self._label(canvas, f"Exact wording in {count} distinct source contents (copied files are not independent evidence).")
        if review["truncated"]:
            self._label(canvas, "Review limit reached. Results are not exhaustive.", "#eab25d")
        for hold in review.get("coverage_holds",[]):
            self._label(canvas, f"HOLD: related source unavailable or unverified — {os.path.basename(hold['source_path'])}", "#eab25d")
        for match in review["matches"]:
            relation = ("Exact wording" if match["relation"] == "EXACT_TEXT" else
                        "Possible differing value — check scope and units")
            if match["relation"] in ("SELECTED_RASTER_PIXELS","SELECTED_PDF_PIXELS"):
                relation="Engineer-selected original text — review only"
            if match["relation"] in ("COBIE_SPACE_ROW","IFC_SPACE_OBSERVATION"):
                relation="COBie literal workbook fields" if match["relation"]=="COBIE_SPACE_ROW" else "Native IFC space and parent source review"
            if match["relation"] in ("PRINTED_LABEL_OBSERVATION","NATIVE_XML_NAME_CANDIDATES"):
                relation="Exact printed row" if match["relation"]=="PRINTED_LABEL_OBSERVATION" else "Native name candidates — review only"
            if match["relation"] == "CURRENT_BID_SOURCE_OBSERVATION":
                relation = match["source_role"] + " | " + match["value"]["quantity"] + " " + match["value"]["unit"]
            text = (f"{relation}\n{os.path.basename(match['source_path'])} | "
                    f"{match['location_label']}\n{match['literal']}")
            self._source_card(canvas, match, text, True)

    def _label(self, parent, text, color=None):
        kwargs = {"text_color": color} if color else {}
        ctk.CTkLabel(parent, text=text, wraplength=680, justify="left", anchor="w", **kwargs).pack(fill="x", padx=8, pady=5)

    def _source_card(self, parent, source, text, verified):
        frame = ctk.CTkFrame(parent)
        frame.pack(fill="x", padx=8, pady=5)
        self._label(frame, text)
        if not verified:
            self._label(frame, "HOLD: archived original missing or unverified.", "#eab25d")
            return
        loc=source.get("location") if isinstance(source.get("location"),dict) else source
        region=loc.get("native_quote_region")
        quote=loc.get("snippet") or loc.get("literal")
        raster=loc.get("raster_region_receipt")
        if isinstance(raster,dict):
            ctk.CTkButton(frame,text="Show original image label",command=lambda s=source,r=raster:self._show_raster_excerpt(s,r)).pack(anchor="w",padx=8,pady=2)
        if isinstance(region,dict) and region.get("status")=="EXACT_NATIVE_QUOTE" and quote:
            ctk.CTkButton(frame,text="Show exact source excerpt",
                command=lambda s=source,q=quote,r=region:self._show_excerpt(s,q,r)
            ).pack(anchor="w",padx=8,pady=(2,2))
        ctk.CTkButton(frame, text="Open exact archived source",
            command=lambda s=source: self._open_inspector(s["source_path"], s["page_no"], s["file_version_id"])
            ).pack(anchor="w", padx=8, pady=(2,8))

    def _show_raster_excerpt(self,source,receipt):
        from src.application.services.raster_dimension_review import get_region
        from tkinter import messagebox
        try:
            image,actual=get_region(self.db,source["file_version_id"],source["page_no"],receipt["bbox_px"])
            if actual!=receipt:raise ValueError("Original image crop receipt differs.")
            window=ctk.CTkToplevel(self);window.title("Exact original image label")
            scale=min(4,850/image.width,500/image.height)
            image=image.resize(tuple(max(1,round(v*scale)) for v in image.size))
            preview=ctk.CTkImage(light_image=image,dark_image=image,size=image.size)
            label=ctk.CTkLabel(window,text="",image=preview);label.image=preview;label.pack(padx=10,pady=10)
            self._label(window,f"Frame {actual['page_no']} | Original pixels {actual['bbox_px']} | Crop SHA-256 {actual['crop_rgb_sha256']}")
        except (ValueError,OSError,RuntimeError,KeyError) as exc:messagebox.showwarning("Source crop held",str(exc),parent=self)

    def _show_excerpt(self,source,quote,region):
        from src.application.services.pdfium_raw_text_review import render_native_quote_crop
        from tkinter import messagebox
        try:
            image,receipt=render_native_quote_crop(self.db,source["file_version_id"],source["page_no"],quote,region)
        except Exception as exc:
            messagebox.showwarning("Source excerpt held",str(exc),parent=self);return
        window=ctk.CTkToplevel(self);window.title("Exact archived source excerpt")
        image.thumbnail((900,650))
        preview=ctk.CTkImage(light_image=image,dark_image=image,size=image.size)
        label=ctk.CTkLabel(window,text="",image=preview);label.image=preview;label.pack(padx=10,pady=10)
        self._label(window,f"Archived page {source['page_no']} | source SHA-256: {receipt['source_sha256']}")
        ctk.CTkButton(window,text="Open full archived page",command=lambda:self._open_inspector(source["source_path"],source["page_no"],source["file_version_id"])).pack(pady=8)

    def _open_inspector(self, file_path, page_no, file_version_id):
        from src.ui.panels.file_detail_panel import FileDetailPanel
        from src.application.services.file_inspector_presentation import resolve_inspector_version, verified_inspector_archive
        from tkinter import messagebox
        try:
            row = resolve_inspector_version(self.db, file_path=file_path, file_version_id=file_version_id)
            verified_inspector_archive(self.db, row)
        except (ValueError, OSError) as exc:
            messagebox.showwarning("Source unavailable", str(exc), parent=self)
            return None
        panel = FileDetailPanel(self, self.db, file_path=file_path, page_no=page_no, file_version_id=file_version_id)
        from src.application.services.raster_dimension_review import EXTENSIONS
        panel.tabview.set("Original Source" if row["file_ext"].lower() in EXTENSIONS|{".pdf"} else "Raw Deterministic Extraction")
        return panel
