import hashlib
import html
import io
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import pymupdf
from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    Image,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

DEFAULT_OFFER_TEMPLATE_CONTENT = """Dear {{candidate_name}},

We are pleased to offer you the position of **{{designation}}** for our client **{{client_name}}** at **{{site_name}}** under **{{organization_name}}**.

## Key Employment Terms
- **Position / Designation:** {{designation}}
- **Client & Deployment Site:** {{client_name}} — {{site_name}}
- **Expected Joining Date:** {{joining_date}}
- **Offer Valid Until:** {{valid_until}}

## Compensation Summary
Your gross monthly compensation will be **INR {{gross_salary_monthly}}** (Annual CTC: **INR {{ctc_annual}}**). The detailed compensation breakup is outlined below:

{{salary_breakup_table}}

## Conditions & Acceptance
This offer is contingent upon completion of document verification and onboarding compliance prior to your joining date. Please review the terms carefully and confirm your acceptance before **{{valid_until}}**.

We look forward to welcoming you to the team."""

DEFAULT_PDF_LAYOUT: Dict[str, Any] = {
    "page_size": "A4",
    "font_family": "Helvetica",
    "font_size": 9.5,
    "margin_top_mm": 18,
    "margin_bottom_mm": 18,
    "margin_left_mm": 20,
    "margin_right_mm": 20,
    "primary_color": "#0f172a",
    "accent_color": "#f1f5f9",
    "text_color": "#1e293b",
    "muted_color": "#64748b",
    "header_alignment": "left",
    "header_title": "{{organization_name}}",
    "header_subtitle": "Offer Reference: {{offer_reference}} | Date: {{offer_date}} | Client: {{client_name}}",
    "show_header_divider": True,
    "show_subject_line": True,
    "subject_template": "Subject: Offer of Employment — {{designation}}",
    "show_candidate_block": True,
    "show_salary_table": True,
    "salary_table_title": "Compensation Summary",
    "salary_col_label": "Salary Component",
    "monthly_col_label": "Monthly (INR)",
    "annual_col_label": "Annual (INR)",
    "total_row_label": "Total Gross / Annual CTC",
    "show_signature_block": True,
    "org_signatory_heading": "For {{organization_name}}",
    "signatory_name": "Authorized Signatory",
    "signatory_title": "HR Operations",
    "candidate_acceptance_heading": "Candidate Acceptance",
    "footer_text": "Confidential Employment Offer • {{client_name}}",
    "logo_width_mm": 32,
}

AVAILABLE_PLACEHOLDERS: List[Dict[str, str]] = [
    {"key": "candidate_name", "label": "Candidate Name", "example": "Rahul Verma"},
    {"key": "candidate_email", "label": "Candidate Email", "example": "rahul@example.com"},
    {"key": "candidate_phone", "label": "Candidate Phone", "example": "+91 9876543210"},
    {"key": "candidate_address", "label": "Candidate Address", "example": "Flat 402, Sector 18, Noida, UP 201301"},
    {"key": "designation", "label": "Job Designation", "example": "Site Supervisor"},
    {"key": "client_name", "label": "Client Name", "example": "RIL"},
    {"key": "site_name", "label": "Deployment Site / Circle", "example": "Delhi NCR"},
    {"key": "organization_name", "label": "Issuing Organization", "example": "AT BiZ Workforce Solutions Ltd."},
    {"key": "gross_salary_monthly", "label": "Monthly Gross Salary", "example": "28,500.00"},
    {"key": "ctc_annual", "label": "Annual CTC", "example": "3,42,000.00"},
    {"key": "joining_date", "label": "Joining Date", "example": "15 Dec 2026"},
    {"key": "valid_until", "label": "Offer Valid Until", "example": "08 Dec 2026"},
    {"key": "offer_date", "label": "Offer Issue Date", "example": "01 Dec 2026"},
    {"key": "offer_reference", "label": "Offer Reference ID", "example": "OFF-2026-A1B2"},
    {"key": "salary_breakup_table", "label": "Salary Breakup Table", "example": "[Formatted Compensation Table]"},
]

_PLACEHOLDER_PATTERN = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
_BOLD_PATTERN = re.compile(r"\*\*(.+?)\*\*")
_FONT_VARIANTS = {
    "Helvetica": ("Helvetica", "Helvetica-Bold"),
    "Times-Roman": ("Times-Roman", "Times-Bold"),
    "Courier": ("Courier", "Courier-Bold"),
}


def merge_pdf_layout(
    pdf_layout: Optional[Dict[str, Any]] = None,
    variables_schema: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Merges client-specific Supabase pdf_layout and legacy variables_schema over defaults."""
    merged = dict(DEFAULT_PDF_LAYOUT)
    schema = variables_schema or {}
    if isinstance(schema.get("pdf_layout"), dict):
        merged.update({k: v for k, v in schema["pdf_layout"].items() if v is not None})
    for legacy_key in ("signatory_name", "signatory_title"):
        if schema.get(legacy_key):
            merged[legacy_key] = schema[legacy_key]
    if isinstance(pdf_layout, dict):
        merged.update({k: v for k, v in pdf_layout.items() if v is not None})
    return merged


def _safe_hex_color(value: Any, fallback: str) -> colors.Color:
    raw = str(value or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", raw):
        return colors.HexColor(raw)
    return colors.HexColor(fallback)


def _safe_float(value: Any, fallback: float, min_val: float, max_val: float) -> float:
    try:
        num = float(value)
        return max(min_val, min(max_val, num))
    except (TypeError, ValueError):
        return fallback


def _format_currency(value: Any) -> str:
    try:
        num = float(value or 0)
        return f"{num:,.2f}"
    except (TypeError, ValueError):
        return str(value or "0.00")


def _format_display_date(value: Any) -> str:
    if not value:
        return "TBD"
    raw = str(value).strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.strftime("%d %b %Y")
    except ValueError:
        return raw[:10]


def build_offer_context(offer_data: Dict[str, Any]) -> Dict[str, str]:
    """Builds the dynamic placeholder dictionary from offer, candidate, client, and site fields."""
    offer_id = str(offer_data.get("id") or "")
    short_ref = f"OFF-{offer_id[:8].upper()}" if offer_id else "OFF-DRAFT"
    breakup = offer_data.get("salary_breakup") or {}
    fallback_addr = breakup.get("_candidate_address") if isinstance(breakup, dict) else ""
    context = {
        "candidate_name": str(offer_data.get("candidate_name") or "Candidate"),
        "candidate_email": str(offer_data.get("candidate_email") or ""),
        "candidate_phone": str(offer_data.get("candidate_phone") or ""),
        "candidate_address": str(offer_data.get("candidate_address") or fallback_addr or ""),
        "designation": str(offer_data.get("designation") or "Team Member"),
        "client_name": str(offer_data.get("client_name") or "Client"),
        "site_name": str(offer_data.get("site_name") or "Site"),
        "organization_name": str(offer_data.get("organization_name") or "AT BiZ Workforce Solutions Ltd."),
        "gross_salary_monthly": _format_currency(offer_data.get("gross_salary_monthly")),
        "ctc_annual": _format_currency(offer_data.get("ctc_annual")),
        "joining_date": _format_display_date(offer_data.get("joining_date")),
        "valid_until": _format_display_date(offer_data.get("valid_until")),
        "offer_date": _format_display_date(offer_data.get("created_at") or datetime.now(timezone.utc).isoformat()),
        "offer_reference": short_ref,
    }
    if isinstance(breakup, dict):
        for k, v in breakup.items():
            if str(k).startswith("_"):
                continue
            safe_key = re.sub(r"[^a-zA-Z0-9_]", "_", str(k).lower())
            if safe_key not in context:
                context[safe_key] = _format_currency(v) if isinstance(v, (int, float)) else str(v)
    return context


def render_template_text(template_content: str, context: Dict[str, str]) -> str:
    """Replaces {{placeholder}} tokens cleanly while preserving {{salary_breakup_table}} marker."""
    def _replace(match: re.Match) -> str:
        key = match.group(1)
        if key == "salary_breakup_table":
            return "{{salary_breakup_table}}"
        return context.get(key, "")

    return _PLACEHOLDER_PATTERN.sub(_replace, template_content or DEFAULT_OFFER_TEMPLATE_CONTENT)


def _markup_to_reportlab_html(line: str, bold_font: str) -> str:
    escaped = html.escape(line, quote=False)
    return _BOLD_PATTERN.sub(rf'<font name="{bold_font}">\1</font>', escaped)


def _build_salary_table(
    offer_data: Dict[str, Any],
    layout: Dict[str, Any],
    content_width: float,
    cell_style: ParagraphStyle,
    header_style: ParagraphStyle,
    bold_font: str,
) -> Table:
    breakup = offer_data.get("salary_breakup") or {}
    col_label = html.escape(str(layout.get("salary_col_label") or "Salary Component"))
    monthly_label = html.escape(str(layout.get("monthly_col_label") or "Monthly (INR)"))
    annual_label = html.escape(str(layout.get("annual_col_label") or "Annual (INR)"))
    total_label = html.escape(str(layout.get("total_row_label") or "Total Gross / Annual CTC"))

    rows: List[List[Any]] = [[
        Paragraph(col_label, header_style),
        Paragraph(monthly_label, header_style),
        Paragraph(annual_label, header_style),
    ]]

    if isinstance(breakup, dict) and breakup:
        for comp_name, val in breakup.items():
            if str(comp_name).startswith("_"):
                continue
            label = str(comp_name).replace("_", " ").title()
            try:
                monthly = float(val)
                annual = monthly * 12.0
                rows.append([
                    Paragraph(html.escape(label), cell_style),
                    Paragraph(f"{monthly:,.2f}", cell_style),
                    Paragraph(f"{annual:,.2f}", cell_style),
                ])
            except (TypeError, ValueError):
                rows.append([
                    Paragraph(html.escape(label), cell_style),
                    Paragraph(html.escape(str(val)), cell_style),
                    Paragraph("-", cell_style),
                ])
    else:
        monthly = float(offer_data.get("gross_salary_monthly") or 0)
        annual = float(offer_data.get("ctc_annual") or monthly * 12.0)
        rows.append([
            Paragraph("Consolidated Gross Compensation", cell_style),
            Paragraph(f"{monthly:,.2f}", cell_style),
            Paragraph(f"{annual:,.2f}", cell_style),
        ])

    gross_monthly = _format_currency(offer_data.get("gross_salary_monthly"))
    ctc_annual = _format_currency(offer_data.get("ctc_annual"))
    rows.append([
        Paragraph(f'<font name="{bold_font}">{total_label}</font>', cell_style),
        Paragraph(f'<font name="{bold_font}">{gross_monthly}</font>', cell_style),
        Paragraph(f'<font name="{bold_font}">{ctc_annual}</font>', cell_style),
    ])

    primary = _safe_hex_color(layout.get("primary_color"), "#0f172a")
    accent = _safe_hex_color(layout.get("accent_color"), "#f1f5f9")
    comp_w = content_width * 0.50
    num_w = content_width * 0.25

    table = Table(rows, colWidths=[comp_w, num_w, num_w])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), primary),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("BACKGROUND", (0, -1), (-1, -1), accent),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    return table


def _number_to_words_indian(amount: float) -> str:
    """Converts a numeric amount into readable Indian-system words (Rupees)."""
    num = int(round(max(0.0, float(amount or 0))))
    if num == 0:
        return "Zero"
    ones = [
        "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
        "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
        "Seventeen", "Eighteen", "Nineteen",
    ]
    tens = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]

    def _two_digits(n: int) -> str:
        if n < 20:
            return ones[n]
        return f"{tens[n // 10]} {ones[n % 10]}".strip()

    def _three_digits(n: int) -> str:
        if n < 100:
            return _two_digits(n)
        rem = n % 100
        return f"{ones[n // 100]} Hundred" + (f" {_two_digits(rem)}" if rem else "")

    parts: List[str] = []
    crore = num // 10_000_000
    num %= 10_000_000
    lakh = num // 100_000
    num %= 100_000
    thousand = num // 1_000
    rest = num % 1_000

    if crore:
        parts.append(f"{_three_digits(crore)} Crore")
    if lakh:
        parts.append(f"{_two_digits(lakh)} Lakh")
    if thousand:
        parts.append(f"{_two_digits(thousand)} Thousand")
    if rest:
        parts.append(_three_digits(rest))
    return " ".join(parts).strip()


def _build_template_token_map(offer_data: Dict[str, Any], context: Dict[str, str]) -> Dict[str, str]:
    """Maps bracketed [Placeholder] and {{placeholder}} tokens in uploaded PDFs to offer values."""
    full_name = context["candidate_name"]
    first_name = (full_name.split()[0] if full_name.strip() else "Candidate")
    gross_monthly = float(offer_data.get("gross_salary_monthly") or 0)
    amount_words = _number_to_words_indian(gross_monthly)
    address_single_line = ", ".join(
        line.strip() for line in (context.get("candidate_address") or "").splitlines() if line.strip()
    )

    token_map: Dict[str, str] = {
        "[Amount] ([Amount in words]) per [month / annum]": (
            f"{context['gross_salary_monthly']} ({amount_words} Only) per month"
        ),
        "[Candidate Full Name]": full_name,
        "[Candidate Name]": full_name,
        "[Candidate First Name]": first_name,
        "[Address if required]": address_single_line or context["site_name"],
        "[Candidate Address]": address_single_line or context["site_name"],
        "[Address]": address_single_line or context["site_name"],
        "[Designation]": context["designation"],
        "[Job Title]": context["designation"],
        "[Position]": context["designation"],
        "[Department / Client Name]": context["client_name"],
        "[Client Name]": context["client_name"],
        "[Department]": context["client_name"],
        "[Reporting Manager / Role]": str(offer_data.get("reporting_to") or "Site Manager / HR Operations"),
        "[Reporting Manager]": str(offer_data.get("reporting_to") or "Site Manager / HR Operations"),
        "[Full-time / Fixed-term / Other]": str(offer_data.get("employment_type") or "Full-time"),
        "[Employment Type]": str(offer_data.get("employment_type") or "Full-time"),
        "[Work Location]": address_single_line or context["site_name"],
        "[Location]": address_single_line or context["site_name"],
        "[Site Name]": context["site_name"],
        "[Amount]": context["gross_salary_monthly"],
        "[Amount in words]": f"{amount_words} Only",
        "[month / annum]": "month",
        "[ATB/HR/____]": context["offer_reference"],
        "[Offer Reference]": context["offer_reference"],
        "[Company Name]": context["organization_name"],
        "[Organization Name]": context["organization_name"],
    }
    for k, v in context.items():
        if k != "salary_breakup_table":
            token_map[f"{{{{{k}}}}}"] = v
    return token_map


def _fill_pdf_template_placeholders(
    template_pdf_bytes: bytes,
    offer_data: Dict[str, Any],
    context: Dict[str, str],
) -> Optional[bytes]:
    """
    If the uploaded PDF contains bracketed [...] or {{...}} placeholders,
    replaces them in-place using PyMuPDF redaction + text insertion, preserving
    the uploaded document's exact layout, tables, and branding.
    Returns None if no known placeholders are found (indicating a blank letterhead).
    """
    doc = pymupdf.open(stream=template_pdf_bytes, filetype="pdf")
    token_map = _build_template_token_map(offer_data, context)

    # Check if any known placeholder exists in the PDF
    full_text = "\n".join(page.get_text("text") or "" for page in doc)
    has_date_token = "[DD Month YYYY]" in full_text
    has_any_token = has_date_token or any(tok in full_text for tok in token_map)
    if not has_any_token:
        doc.close()
        return None

    def _inspect_span_style(page: pymupdf.Page, target_rect: pymupdf.Rect) -> Tuple[float, Tuple[float, float, float], str, float]:
        """Finds matching font size, RGB color, fontname, and baseline y near target_rect."""
        text_dict = page.get_text("dict")
        best_size = 10.0
        best_color = (0.1, 0.1, 0.1)
        best_font = "helv"
        best_baseline = target_rect.y1 - 2.0
        for block in text_dict.get("blocks", []):
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    s_rect = pymupdf.Rect(span["bbox"])
                    if s_rect.intersects(target_rect):
                        best_size = float(span.get("size") or 10.0)
                        c_int = int(span.get("color") or 0)
                        best_color = (
                            ((c_int >> 16) & 255) / 255.0,
                            ((c_int >> 8) & 255) / 255.0,
                            (c_int & 255) / 255.0,
                        )
                        is_bold = bool(int(span.get("flags") or 0) & 16) or "bold" in str(span.get("font") or "").lower()
                        best_font = "hebo" if is_bold else "helv"
                        origin = span.get("origin")
                        if origin and len(origin) >= 2:
                            best_baseline = float(origin[1])
                        return best_size, best_color, best_font, best_baseline
        return best_size, best_color, best_font, best_baseline

    for page in doc:
        pending_inserts: List[Tuple[pymupdf.Rect, str, float, Tuple[float, float, float], str, float]] = []

        # Handle [DD Month YYYY] context-aware (top Date: -> offer_date, Joining -> joining_date)
        for rect in page.search_for("[DD Month YYYY]"):
            line_probe = pymupdf.Rect(0, rect.y0 - 4, page.rect.width, rect.y1 + 4)
            line_text = page.get_text("text", clip=line_probe).lower()
            val = context["joining_date"] if "joining" in line_text else context["offer_date"]
            fsize, fcolor, ffont, baseline = _inspect_span_style(page, rect)
            page.add_redact_annot(rect, fill=(1, 1, 1))
            pending_inserts.append((rect, val, fsize, fcolor, ffont, baseline))

        # Handle all other placeholders (longest tokens first so compound phrases match before sub-tokens)
        claimed_rects: List[pymupdf.Rect] = [r for r, *_ in pending_inserts]
        for token, val in sorted(token_map.items(), key=lambda kv: len(kv[0]), reverse=True):
            for rect in page.search_for(token):
                if any(rect.intersects(cr) for cr in claimed_rects):
                    continue
                fsize, fcolor, ffont, baseline = _inspect_span_style(page, rect)
                page.add_redact_annot(rect, fill=(1, 1, 1))
                pending_inserts.append((rect, val, fsize, fcolor, ffont, baseline))
                claimed_rects.append(rect)

        if pending_inserts:
            page.apply_redactions()
            for rect, val, fsize, fcolor, ffont, baseline in pending_inserts:
                if not val:
                    continue
                page.insert_text(
                    (rect.x0, baseline),
                    val,
                    fontname=ffont,
                    fontsize=fsize,
                    color=fcolor,
                )

    out_bytes = doc.tobytes(deflate=True)
    doc.close()
    return out_bytes


def _merge_with_letterhead(foreground_pdf_bytes: bytes, letterhead_pdf_bytes: bytes) -> bytes:
    """Overlays generated offer content pages onto a pre-designed letterhead PDF."""
    fg_reader = PdfReader(io.BytesIO(foreground_pdf_bytes))
    lh_probe = PdfReader(io.BytesIO(letterhead_pdf_bytes))
    lh_count = len(lh_probe.pages)
    if lh_count == 0:
        return foreground_pdf_bytes

    writer = PdfWriter()
    for idx, fg_page in enumerate(fg_reader.pages):
        lh_reader = PdfReader(io.BytesIO(letterhead_pdf_bytes))
        lh_page = lh_reader.pages[idx if idx < lh_count else lh_count - 1]
        writer_page = writer.add_page(lh_page)
        writer_page.merge_page(fg_page)

    out_buf = io.BytesIO()
    writer.write(out_buf)
    return out_buf.getvalue()


def generate_offer_pdf_bytes(
    offer_data: Dict[str, Any],
    template_content: Optional[str] = None,
    variables_schema: Optional[Dict[str, Any]] = None,
    pdf_layout: Optional[Dict[str, Any]] = None,
    logo_bytes: Optional[bytes] = None,
    letterhead_bytes: Optional[bytes] = None,
) -> Tuple[bytes, str]:
    """
    Generates an Offer Letter PDF formatted according to the client's Supabase template
    configuration (content + pdf_layout + optional client logo + optional letterhead PDF).
    Returns (pdf_bytes, md5_hex).
    """
    layout = merge_pdf_layout(pdf_layout, variables_schema)
    pagesize = LETTER if str(layout.get("page_size") or "A4").upper() == "LETTER" else A4
    margin_top = _safe_float(layout.get("margin_top_mm"), 18.0, 8.0, 80.0) * mm
    margin_bottom = _safe_float(layout.get("margin_bottom_mm"), 18.0, 8.0, 80.0) * mm
    margin_left = _safe_float(layout.get("margin_left_mm"), 20.0, 8.0, 40.0) * mm
    margin_right = _safe_float(layout.get("margin_right_mm"), 20.0, 8.0, 40.0) * mm

    font_family_key = str(layout.get("font_family") or "Helvetica")
    base_font, bold_font = _FONT_VARIANTS.get(font_family_key, ("Helvetica", "Helvetica-Bold"))
    base_font_size = _safe_float(layout.get("font_size"), 9.5, 8.0, 13.0)

    primary_color = _safe_hex_color(layout.get("primary_color"), "#0f172a")
    text_color = _safe_hex_color(layout.get("text_color"), "#1e293b")
    muted_color = _safe_hex_color(layout.get("muted_color"), "#64748b")
    header_align = 1 if str(layout.get("header_alignment") or "left").lower() == "center" else 0

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=pagesize,
        leftMargin=margin_left,
        rightMargin=margin_right,
        topMargin=margin_top,
        bottomMargin=margin_bottom,
        title=f"Offer Letter - {offer_data.get('candidate_name', 'Candidate')}",
        author=str(offer_data.get("organization_name") or "Kreww"),
    )
    content_width = pagesize[0] - margin_left - margin_right

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "OfferTitle", parent=styles["Heading1"], fontName=bold_font, fontSize=16, leading=20,
        textColor=primary_color, alignment=header_align, spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        "OfferSub", parent=styles["Normal"], fontName=base_font, fontSize=9, leading=12,
        textColor=muted_color, alignment=header_align, spaceAfter=6,
    )
    heading_style = ParagraphStyle(
        "OfferSection", parent=styles["Heading2"], fontName=bold_font, fontSize=base_font_size + 1.5,
        leading=base_font_size + 5.5, textColor=primary_color, spaceBefore=10, spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "OfferBody", parent=styles["Normal"], fontName=base_font, fontSize=base_font_size,
        leading=base_font_size + 4.5, textColor=text_color, spaceAfter=6,
    )
    bullet_style = ParagraphStyle(
        "OfferBullet", parent=body_style, leftIndent=12, firstLineIndent=-8, spaceAfter=3,
    )
    table_header_style = ParagraphStyle(
        "TableHdr", parent=styles["Normal"], fontName=bold_font, fontSize=max(8.0, base_font_size - 1.0),
        leading=11, textColor=colors.white,
    )
    table_cell_style = ParagraphStyle(
        "TableCell", parent=styles["Normal"], fontName=base_font, fontSize=max(8.0, base_font_size - 1.0),
        leading=11, textColor=text_color,
    )
    muted_style = ParagraphStyle(
        "OfferMuted", parent=styles["Normal"], fontName=base_font, fontSize=8, leading=11,
        textColor=muted_color, alignment=header_align,
    )

    context = build_offer_context(offer_data)

    # If the uploaded PDF is a full pre-designed template with [...] or {{...}} placeholders,
    # replace those placeholders in-place instead of overlaying a second offer letter on top.
    if letterhead_bytes:
        try:
            filled_pdf = _fill_pdf_template_placeholders(letterhead_bytes, offer_data, context)
            if filled_pdf is not None:
                return filled_pdf, hashlib.md5(filled_pdf).hexdigest()
        except Exception as fill_err:
            print(f"Warning: in-place PDF placeholder fill failed, falling back to overlay: {fill_err}")

    story: List[Any] = []

    # Optional Client Logo from Supabase Storage
    if logo_bytes:
        try:
            logo_w = _safe_float(layout.get("logo_width_mm"), 32.0, 12.0, 80.0) * mm
            img_buf = io.BytesIO(logo_bytes)
            img = Image(img_buf)
            if img.imageWidth and img.imageHeight:
                aspect = img.imageHeight / float(img.imageWidth)
                img.drawWidth = logo_w
                img.drawHeight = logo_w * aspect
            img.hAlign = "CENTER" if header_align == 1 else "LEFT"
            story.append(img)
            story.append(Spacer(1, 6))
        except Exception as img_err:
            print(f"Warning: skipping invalid offer template logo: {img_err}")

    # Header Banner (driven by Supabase pdf_layout)
    header_title = render_template_text(str(layout.get("header_title") or "{{organization_name}}"), context)
    header_subtitle = render_template_text(str(layout.get("header_subtitle") or ""), context)
    if header_title.strip():
        story.append(Paragraph(_markup_to_reportlab_html(header_title, bold_font), title_style))
    if header_subtitle.strip():
        story.append(Paragraph(_markup_to_reportlab_html(header_subtitle, bold_font), subtitle_style))

    if layout.get("show_header_divider", True):
        story.append(HRFlowable(width="100%", thickness=1.5, color=primary_color, spaceAfter=10))
    else:
        story.append(Spacer(1, 6))

    # Subject Line
    if layout.get("show_subject_line", True):
        subj_tpl = str(layout.get("subject_template") or "Subject: Offer of Employment — {{designation}}")
        subj_text = render_template_text(subj_tpl, context)
        story.append(Paragraph(
            f'<font name="{bold_font}">{html.escape(subj_text)}</font>',
            ParagraphStyle("Subject", parent=body_style, fontSize=base_font_size + 1.0, spaceAfter=8),
        ))

    # Candidate Address Block
    if layout.get("show_candidate_block", True):
        candidate_lines = [f'<font name="{bold_font}">To: {html.escape(context["candidate_name"])}</font>']
        if context["candidate_address"]:
            for addr_line in context["candidate_address"].splitlines():
                if addr_line.strip():
                    candidate_lines.append(html.escape(addr_line.strip()))
        if context["candidate_email"]:
            candidate_lines.append(f"Email: {html.escape(context['candidate_email'])}")
        if context["candidate_phone"]:
            candidate_lines.append(f"Phone: {html.escape(context['candidate_phone'])}")
        candidate_lines.append(
            f"Deployment Site: {html.escape(context['client_name'])} — {html.escape(context['site_name'])}"
        )
        story.append(Paragraph("<br/>".join(candidate_lines), body_style))
        story.append(Spacer(1, 6))

    # Template Body Rendering
    rendered_text = render_template_text(template_content or DEFAULT_OFFER_TEMPLATE_CONTENT, context)
    show_salary_table = bool(layout.get("show_salary_table", True))
    table_rendered = False

    for raw_line in rendered_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            story.append(Spacer(1, 4))
            continue

        if stripped == "{{salary_breakup_table}}":
            if show_salary_table:
                story.append(Spacer(1, 4))
                story.append(_build_salary_table(
                    offer_data, layout, content_width, table_cell_style, table_header_style, bold_font
                ))
                story.append(Spacer(1, 8))
            table_rendered = True
            continue

        if stripped.startswith("## "):
            story.append(Paragraph(_markup_to_reportlab_html(stripped[3:].strip(), bold_font), heading_style))
        elif stripped.startswith("# "):
            story.append(Paragraph(_markup_to_reportlab_html(stripped[2:].strip(), bold_font), heading_style))
        elif stripped.startswith("- ") or stripped.startswith("* "):
            story.append(Paragraph(f"• {_markup_to_reportlab_html(stripped[2:].strip(), bold_font)}", bullet_style))
        else:
            story.append(Paragraph(_markup_to_reportlab_html(stripped, bold_font), body_style))

    if show_salary_table and not table_rendered:
        story.append(Spacer(1, 6))
        story.append(Paragraph(
            html.escape(str(layout.get("salary_table_title") or "Compensation Summary")),
            heading_style,
        ))
        story.append(_build_salary_table(
            offer_data, layout, content_width, table_cell_style, table_header_style, bold_font
        ))
        story.append(Spacer(1, 8))

    # Signature & Acceptance Block
    if layout.get("show_signature_block", True):
        org_sig_heading = render_template_text(
            str(layout.get("org_signatory_heading") or "For {{organization_name}}"), context
        )
        signatory_name = str(layout.get("signatory_name") or "Authorized Signatory")
        signatory_title = str(layout.get("signatory_title") or "HR Operations")
        cand_acc_heading = str(layout.get("candidate_acceptance_heading") or "Candidate Acceptance")

        story.append(Spacer(1, 14))
        story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#cbd5e1"), spaceAfter=10))
        sig_table = Table(
            [
                [
                    Paragraph(
                        f'<font name="{bold_font}">{html.escape(org_sig_heading)}</font><br/><br/>'
                        f"__________________________<br/>"
                        f'<font name="{bold_font}">{html.escape(signatory_name)}</font><br/>'
                        f"{html.escape(signatory_title)}",
                        body_style,
                    ),
                    Paragraph(
                        f'<font name="{bold_font}">{html.escape(cand_acc_heading)}</font><br/><br/>'
                        f"__________________________<br/>"
                        f'<font name="{bold_font}">{html.escape(context["candidate_name"])}</font><br/>'
                        f"Date: ________________",
                        body_style,
                    ),
                ]
            ],
            colWidths=[content_width * 0.50, content_width * 0.50],
        )
        sig_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story.append(sig_table)

    # Footer Text
    footer_tpl = str(layout.get("footer_text") or "")
    if footer_tpl.strip():
        story.append(Spacer(1, 10))
        footer_text = render_template_text(footer_tpl, context)
        story.append(Paragraph(html.escape(footer_text), muted_style))

    doc.build(story)
    pdf_bytes = buf.getvalue()
    if letterhead_bytes:
        try:
            pdf_bytes = _merge_with_letterhead(pdf_bytes, letterhead_bytes)
        except Exception as lh_err:
            print(f"Warning: skipping invalid offer letterhead PDF: {lh_err}")
    md5_hex = hashlib.md5(pdf_bytes).hexdigest()
    return pdf_bytes, md5_hex
