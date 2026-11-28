"""Clinical PDFs with fpdf2 + HarfBuzz shaping (ADR-0010, amended): correct Kannada/Devanagari rendering
without system libraries. Noto fonts (SIL OFL 1.1) are bundled in ./fonts.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import structlog
from fpdf import FPDF
from fpdf.enums import XPos, YPos

FONTS = Path(__file__).with_name("fonts")
# Font file stem after "Noto" for each script of the supported languages. Devanagari also covers Marathi,
# Nepali, Sanskrit, Konkani, Maithili, Dogri, Bodo and Sindhi (as Sarvam writes it); Bengali covers
# Assamese; Naskh Arabic covers Urdu and Kashmiri; Meetei Mayek is Manipuri; Ol Chiki is Santali.
SCRIPT_FONTS = (
    "SansDevanagari", "SansBengali", "SansGujarati", "SansGurmukhi", "SansKannada", "SansMalayalam",
    "SansOriya", "SansTamil", "SansTelugu", "NaskhArabic", "SansMeeteiMayek", "SansOlChiki",
)  # fmt: skip
BLUE = (29, 78, 216)
MUTED = (71, 85, 105)
RED = (185, 28, 28)

PROVENANCE_LABEL = {
    "patient_reported": "Patient-reported",
    "doctor_observed": "Doctor-observed",
    "doctor_confirmed": "Doctor-confirmed",
}


log = structlog.get_logger(__name__)


@dataclass
class NoteSectionView:
    title: str
    items: list[tuple[str, str]]  # (text, provenance)


@dataclass
class NoteView:
    organization_name: str
    patient_name: str
    patient_line: str  # "MRN P000123 · 45 y · Female"
    consultation_date: datetime
    doctor_name: str
    doctor_registration: str | None
    sections: list[NoteSectionView]
    status: str
    version: int
    content_sha256: str
    approved_by: str | None
    approved_at: datetime | None
    ai_generated: bool
    letterhead: Any = None  # organizations.branding.Letterhead (white-label plans)


class _ClinicalPDF(FPDF):
    def __init__(self, footer_text: str, watermark: str | None) -> None:
        super().__init__(format="A4")
        self.footer_text = footer_text
        self.watermark = watermark
        for style, suffix in (("", "Regular"), ("B", "Bold")):
            self.add_font("NotoSans", style, str(FONTS / f"NotoSans-{suffix}.ttf"))
            for script in SCRIPT_FONTS:
                self.add_font(f"Noto{script}", style, str(FONTS / f"Noto{script}-{suffix}.ttf"))
        self.set_fallback_fonts([f"Noto{script}" for script in SCRIPT_FONTS])
        self.set_text_shaping(use_shaping_engine=True)
        self.set_auto_page_break(auto=True, margin=22)
        self.set_margins(18, 16, 18)

    def header(self) -> None:
        if self.watermark:
            with self.local_context(text_color=(240, 200, 200)):
                self.set_font("NotoSans", "B", 46)
                with self.rotation(35, x=self.w / 2, y=self.h / 2):
                    self.text(x=self.w / 2 - 95, y=self.h / 2, text=self.watermark)

    def footer(self) -> None:
        self.set_y(-18)
        self.set_font("NotoSans", "", 7.5)
        self.set_text_color(*MUTED)
        self.multi_cell(0, 3.6, self.footer_text, align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.cell(0, 3.6, f"Page {self.page_no()}/{{nb}}", align="R")


def _letterhead(pdf: FPDF, default_name: str, lh: Any) -> None:
    """Organization name (and logo, colour) at the top of every clinical PDF."""
    name = lh.display_name if lh is not None else default_name
    color = lh.color if lh is not None and lh.color else BLUE
    if lh is not None and lh.logo:
        try:
            pdf.image(io.BytesIO(lh.logo), x=pdf.w - pdf.r_margin - 32, y=max(pdf.t_margin - 6, 6), h=13)
        except Exception as exc:  # an unreadable logo must never block a clinical PDF
            log.warning("letterhead_logo_unreadable", error_type=type(exc).__name__)
    pdf.set_text_color(*color)
    pdf.cell(0, 8, name, new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def render_clinical_note(note: NoteView) -> bytes:
    approved = note.status == "approved"
    if approved and note.approved_at:
        statement = (
            f"{'AI-assisted documentation' if note.ai_generated else 'Documentation'} "
            "reviewed and approved by "
            f"{note.approved_by} on {note.approved_at:%d %b %Y %H:%M} UTC."
        )
    else:
        statement = "DRAFT: not reviewed or approved by a clinician. Not valid as a clinical record."
    footer = f"{statement}  Version {note.version} · SHA-256 {note.content_sha256[:16]}…"
    pdf = _ClinicalPDF(footer, watermark=None if approved else "DRAFT, NOT APPROVED")
    pdf.alias_nb_pages()
    pdf.add_page()

    pdf.set_font("NotoSans", "B", 14)
    _letterhead(pdf, note.organization_name, note.letterhead)
    pdf.set_font("NotoSans", "B", 11)
    pdf.set_text_color(15, 23, 42)
    pdf.cell(0, 6, "Clinical consultation note", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(2)

    pdf.set_draw_color(226, 232, 240)
    pdf.set_font("NotoSans", "B", 10)
    pdf.cell(0, 6, note.patient_name, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("NotoSans", "", 9)
    pdf.set_text_color(*MUTED)
    pdf.cell(0, 5, note.patient_line, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    reg = f" (Reg. {note.doctor_registration})" if note.doctor_registration else ""
    pdf.cell(
        0,
        5,
        f"Consultation {note.consultation_date:%d %b %Y} · Dr {note.doctor_name.removeprefix('Dr ')}{reg}",
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )
    pdf.line(pdf.l_margin, pdf.get_y() + 2, pdf.w - pdf.r_margin, pdf.get_y() + 2)
    pdf.ln(5)

    for section in note.sections:
        pdf.set_font("NotoSans", "B", 10)
        pdf.set_text_color(*BLUE)
        pdf.cell(0, 6, section.title, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_text_color(15, 23, 42)
        if not section.items:
            pdf.set_font("NotoSans", "", 9)
            pdf.set_text_color(*MUTED)
            pdf.cell(0, 5, "Not documented", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.set_text_color(15, 23, 42)
        for text, provenance in section.items:
            pdf.set_font("NotoSans", "", 9.5)
            label = PROVENANCE_LABEL.get(provenance, provenance)
            pdf.multi_cell(0, 5, f"•  {text}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.set_font("NotoSans", "", 7)
            pdf.set_text_color(*MUTED)
            pdf.cell(0, 3.8, f"     {label}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.set_text_color(15, 23, 42)
        pdf.ln(2)

    return bytes(pdf.output())


# --- prescriptions ---------------------------------------------------------------------------------


@dataclass
class RxLineView:
    medicine: str  # generic name prominent, brand in brackets
    strength_form: str
    directions: str  # "1 tablet · BD (twice daily) · after food · 3 days"
    quantity: str


@dataclass
class RxView:
    organization_name: str
    patient_name: str
    patient_line: str
    prescribed_on: datetime
    doctor_name: str
    doctor_registration: str | None
    lines: list[RxLineView]
    diagnosis: str | None
    general_instructions: str | None
    follow_up: str | None
    status: str
    version: int
    content_sha256: str
    approved_at: datetime | None
    signature_image: bytes | None
    ai_assisted: bool
    allergies: str = "No allergies recorded"
    letterhead: Any = None  # organizations.branding.Letterhead (white-label plans)


def render_prescription(rx: RxView) -> bytes:
    approved = rx.status == "approved"
    if approved and rx.approved_at:
        how = "AI-assisted draft verified and signed" if rx.ai_assisted else "Signed"
        statement = (
            f"{how} by Dr {rx.doctor_name.removeprefix('Dr ')} on {rx.approved_at:%d %b %Y %H:%M} UTC."
        )
    else:
        statement = "DRAFT: not verified or signed by the doctor. Not a valid prescription."
    footer = f"{statement}  Version {rx.version} · SHA-256 {rx.content_sha256[:16]}…"
    pdf = _ClinicalPDF(footer, watermark=None if approved else "DRAFT, NOT APPROVED")
    pdf.alias_nb_pages()
    pdf.add_page()
    ink = (15, 23, 42)

    pdf.set_font("NotoSans", "B", 14)
    _letterhead(pdf, rx.organization_name, rx.letterhead)
    pdf.set_font("NotoSans", "", 9)
    pdf.set_text_color(*MUTED)
    reg = f" · Reg. {rx.doctor_registration}" if rx.doctor_registration else ""
    pdf.cell(0, 5, f"Dr {rx.doctor_name.removeprefix('Dr ')}{reg}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_draw_color(226, 232, 240)
    pdf.line(pdf.l_margin, pdf.get_y() + 2, pdf.w - pdf.r_margin, pdf.get_y() + 2)
    pdf.ln(5)

    pdf.set_text_color(*ink)
    pdf.set_font("NotoSans", "B", 10)
    pdf.cell(0, 6, rx.patient_name, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("NotoSans", "", 9)
    pdf.set_text_color(*MUTED)
    pdf.cell(0, 5, f"{rx.patient_line} · {rx.prescribed_on:%d %b %Y}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("NotoSans", "B", 9)
    pdf.set_text_color(*(RED if rx.allergies != "No allergies recorded" else MUTED))
    pdf.multi_cell(0, 5, f"Allergies: {rx.allergies}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(*ink)
    if rx.diagnosis:
        pdf.ln(1)
        pdf.set_font("NotoSans", "B", 9)
        pdf.cell(22, 5, "Diagnosis:")
        pdf.set_font("NotoSans", "", 9)
        pdf.multi_cell(0, 5, rx.diagnosis, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(3)

    pdf.set_font("NotoSans", "B", 18)
    pdf.set_text_color(*BLUE)
    pdf.cell(0, 9, "Rx", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(*ink)
    with pdf.table(
        col_widths=(52, 34, 70, 18),
        text_align=("LEFT", "LEFT", "LEFT", "RIGHT"),
        line_height=5.2,
        borders_layout="HORIZONTAL_LINES",
        first_row_as_headings=True,
    ) as table:
        pdf.set_font("NotoSans", "B", 9)
        table.row(("Medicine", "Strength / form", "Directions", "Qty"))
        pdf.set_font("NotoSans", "", 9)
        for i, line in enumerate(rx.lines, start=1):
            table.row((f"{i}. {line.medicine}", line.strength_form, line.directions, line.quantity))
    pdf.ln(3)

    for label, text in (("Instructions", rx.general_instructions), ("Follow-up", rx.follow_up)):
        if text:
            pdf.set_font("NotoSans", "B", 9)
            pdf.cell(0, 5, label, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.set_font("NotoSans", "", 9)
            pdf.multi_cell(0, 5, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.ln(1)

    pdf.ln(6)
    x_sig = pdf.w - pdf.r_margin - 60
    if approved and rx.signature_image:
        pdf.image(io.BytesIO(rx.signature_image), x=x_sig, w=50, h=18, keep_aspect_ratio=True)
    else:
        pdf.ln(18)
    pdf.set_x(x_sig)
    pdf.set_font("NotoSans", "", 8.5)
    pdf.set_text_color(*MUTED)
    pdf.multi_cell(60, 4.5, f"Dr {rx.doctor_name.removeprefix('Dr ')}\n{reg.removeprefix(' · ')}", align="C")
    return bytes(pdf.output())


# --- discharge summaries ---------------------------------------------------------------------------


@dataclass
class DischargeView:
    organization_name: str
    sections: list[tuple[str, list[str]]]  # (title, item texts) in specification order
    status: str
    version: int
    content_sha256: str
    approved_at: datetime | None
    signature_image: bytes | None
    ai_assisted: bool
    letterhead: Any = None  # organizations.branding.Letterhead (white-label plans)


def render_discharge(ds: DischargeView) -> bytes:
    approved = ds.status == "approved"
    if approved and ds.approved_at:
        how = "AI-assisted draft reviewed and approved" if ds.ai_assisted else "Approved"
        statement = f"{how} on {ds.approved_at:%d %b %Y %H:%M} UTC by the signing doctor below."
    else:
        statement = "DRAFT: not reviewed or approved by a doctor. Not valid as a discharge summary."
    footer = f"{statement}  Version {ds.version} · SHA-256 {ds.content_sha256[:16]}…"
    pdf = _ClinicalPDF(footer, watermark=None if approved else "DRAFT, NOT APPROVED")
    pdf.alias_nb_pages()
    pdf.add_page()
    ink = (15, 23, 42)
    pdf.set_font("NotoSans", "B", 14)
    _letterhead(pdf, ds.organization_name, ds.letterhead)
    pdf.set_font("NotoSans", "B", 12)
    pdf.set_text_color(*ink)
    pdf.cell(0, 7, "Discharge summary", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_draw_color(226, 232, 240)
    pdf.line(pdf.l_margin, pdf.get_y() + 1, pdf.w - pdf.r_margin, pdf.get_y() + 1)
    pdf.ln(4)
    for number, (title, items) in enumerate(ds.sections, start=1):
        pdf.set_font("NotoSans", "B", 10)
        pdf.set_text_color(*BLUE)
        pdf.cell(0, 6, f"{number}. {title}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font("NotoSans", "", 9.5)
        if not items:
            pdf.set_text_color(*MUTED)
            pdf.cell(0, 5, "Not documented", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_text_color(*ink)
        for text in items:
            pdf.multi_cell(0, 5, f"•  {text}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(1.5)
    if approved and ds.signature_image:
        pdf.ln(2)
        pdf.image(io.BytesIO(ds.signature_image), x=pdf.l_margin, w=50, h=18, keep_aspect_ratio=True)
    return bytes(pdf.output())
