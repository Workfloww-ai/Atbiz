import hashlib
import html
import io
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf
from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
ATBIZ_LOGO_PATH = ASSETS_DIR / "atbiz_logo.png"
ATBIZ_SIGNATURE_PATH = ASSETS_DIR / "atbiz_signature.png"

ANNEXURE_A_ITEMS: List[Dict[str, Any]] = [
    {"sr_no": 1, "key": "basic", "label": "Basic", "section": "A"},
    {"sr_no": 2, "key": "hra", "label": "HRA", "section": "A"},
    {"sr_no": 3, "key": "bonus_a", "label": "Bonus", "section": "A"},
    {"sr_no": 4, "key": "additional_allowance", "label": "Additional Allowance", "section": "A"},
    {"sr_no": 5, "key": "emp_pf", "label": "Employee Contribution to Provident Fund", "section": "B"},
    {"sr_no": 6, "key": "emp_esic", "label": "Employee Contribution to ESIC", "section": "B"},
    {"sr_no": 7, "key": "professional_tax", "label": "Professional Tax", "section": "B"},
    {"sr_no": 8, "key": "emp_lwf", "label": "Employee Contribution to Labour Welfare Fund", "section": "B"},
    {"sr_no": 9, "key": "empr_pf", "label": "Employer Contribution to Provident Fund", "section": "D"},
    {"sr_no": 10, "key": "empr_esic", "label": "Employer Contribution to ESIC", "section": "D"},
    {"sr_no": 11, "key": "empr_lwf", "label": "Employer Contribution Labour Welfare Fund", "section": "D"},
    {"sr_no": 12, "key": "empr_medical_insurance", "label": "Employer Contribution to Medical Insurance", "section": "D"},
    {"sr_no": 13, "key": "empr_term_insurance", "label": "Employer Contribution to Term Insurance", "section": "D"},
    {"sr_no": 14, "key": "bonus_d", "label": "Bonus", "section": "D"},
]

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


def _to_num(value: Any) -> float:
    try:
        if value is None or value == "":
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def compute_annexure_a_totals(salary_breakup: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Normalizes Annexure A rows (each with monthly & annual) and computes:
    A = Total Salary (rows 1-4)
    B = Employee Statutory Contributions (rows 5-8)
    C = Net Salary / In Hand Salary (A - B)
    D = Employer Statutory Contributions (rows 9-14)
    E = Total Compensation (A + D)
    """
    breakup = salary_breakup if isinstance(salary_breakup, dict) else {}
    annexure_raw = breakup.get("_annexure_a") if isinstance(breakup.get("_annexure_a"), dict) else {}
    rows_raw = annexure_raw.get("rows") if isinstance(annexure_raw.get("rows"), dict) else {}

    rows_out: Dict[str, Dict[str, float]] = {}
    sums = {
        "A": {"monthly": 0.0, "annual": 0.0},
        "B": {"monthly": 0.0, "annual": 0.0},
        "D": {"monthly": 0.0, "annual": 0.0},
    }

    for item in ANNEXURE_A_ITEMS:
        key = item["key"]
        section = item["section"]
        entry = rows_raw.get(key)
        if isinstance(entry, dict):
            m_val = _to_num(entry.get("monthly"))
            a_val = _to_num(entry.get("annual"))
        else:
            # Backward-compatibility fallback if flat keys exist
            m_val = _to_num(breakup.get(key) or breakup.get(item["label"]))
            a_val = m_val * 12.0 if m_val else 0.0
        rows_out[key] = {"monthly": round(m_val, 2), "annual": round(a_val, 2)}
        sums[section]["monthly"] += m_val
        sums[section]["annual"] += a_val

    total_a_m = round(sums["A"]["monthly"], 2)
    total_a_a = round(sums["A"]["annual"], 2)
    total_b_m = round(sums["B"]["monthly"], 2)
    total_b_a = round(sums["B"]["annual"], 2)
    net_c_m = round(total_a_m - total_b_m, 2)
    net_c_a = round(total_a_a - total_b_a, 2)
    total_d_m = round(sums["D"]["monthly"], 2)
    total_d_a = round(sums["D"]["annual"], 2)
    total_e_m = round(total_a_m + total_d_m, 2)
    total_e_a = round(total_a_a + total_d_a, 2)

    return {
        "rows": rows_out,
        "A": {"monthly": total_a_m, "annual": total_a_a},
        "B": {"monthly": total_b_m, "annual": total_b_a},
        "C": {"monthly": net_c_m, "annual": net_c_a},
        "D": {"monthly": total_d_m, "annual": total_d_a},
        "E": {"monthly": total_e_m, "annual": total_e_a},
    }


def build_offer_context(offer_data: Dict[str, Any]) -> Dict[str, str]:
    """Builds the dynamic placeholder dictionary from offer, candidate, client, and site fields."""
    offer_id = str(offer_data.get("id") or "")
    short_ref = f"OFF-{offer_id[:8].upper()}" if offer_id else "OFF-DRAFT"
    breakup = offer_data.get("salary_breakup") or {}
    fallback_addr = breakup.get("_candidate_address") if isinstance(breakup, dict) else ""
    fallback_salutation = breakup.get("_salutation") if isinstance(breakup, dict) else ""
    fallback_location = breakup.get("_candidate_location") if isinstance(breakup, dict) else ""
    fallback_offer_date = breakup.get("_offer_date") if isinstance(breakup, dict) else ""

    candidate_name = str(offer_data.get("candidate_name") or "Candidate").strip()
    candidate_first_name = candidate_name.split()[0] if candidate_name else "Candidate"
    salutation = str(offer_data.get("salutation") or fallback_salutation or "Mr./Ms.").strip() or "Mr./Ms."

    context = {
        "salutation": salutation,
        "candidate_name": candidate_name,
        "candidate_first_name": candidate_first_name,
        "candidate_email": str(offer_data.get("candidate_email") or ""),
        "candidate_phone": str(offer_data.get("candidate_phone") or ""),
        "candidate_address": str(offer_data.get("candidate_address") or fallback_addr or ""),
        "candidate_location": str(offer_data.get("candidate_location") or fallback_location or ""),
        "designation": str(offer_data.get("designation") or "Team Member"),
        "client_name": str(offer_data.get("client_name") or "Client"),
        "site_name": str(offer_data.get("site_name") or "Site"),
        "organization_name": str(offer_data.get("organization_name") or "AT BiZ Infra Pvt. Ltd."),
        "gross_salary_monthly": _format_currency(offer_data.get("gross_salary_monthly")),
        "ctc_annual": _format_currency(offer_data.get("ctc_annual")),
        "joining_date": _format_display_date(offer_data.get("joining_date")),
        "valid_until": _format_display_date(offer_data.get("valid_until")),
        "offer_date": _format_display_date(
            offer_data.get("offer_date")
            or fallback_offer_date
            or offer_data.get("created_at")
            or datetime.now(timezone.utc).isoformat()
        ),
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


def _load_asset_bytes(path: Path) -> Optional[bytes]:
    try:
        if path.exists():
            return path.read_bytes()
    except Exception:
        pass
    return None


def _fmt_inr_cell(val: float) -> str:
    """Formats numeric salary values cleanly; shows 0.00 or formatted amount."""
    if abs(val) < 0.005:
        return "0.00"
    return f"{val:,.2f}"


def _generate_atbiz_offer_pdf(
    offer_data: Dict[str, Any],
    context: Dict[str, str],
    logo_bytes: Optional[bytes] = None,
) -> bytes:
    """
    Renders the official AT BiZ Infra Pvt. Ltd. Offer Letter (6-page terms + Annexure A Salary Package).
    """
    buf = io.BytesIO()
    margin_lr = 18 * mm
    margin_tb = 14 * mm
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=margin_lr,
        rightMargin=margin_lr,
        topMargin=margin_tb,
        bottomMargin=margin_tb,
        title=f"Offer Letter - {context['candidate_name']}",
        author="AT BiZ Infra Pvt. Ltd.",
    )
    content_w = A4[0] - 2 * margin_lr

    # Fonts & Styles
    body_style = ParagraphStyle(
        "AtbizBody",
        fontName="Times-Roman",
        fontSize=10,
        leading=13.5,
        textColor=colors.black,
        alignment=TA_JUSTIFY,
        spaceAfter=5,
    )
    body_left_style = ParagraphStyle(
        "AtbizBodyLeft",
        parent=body_style,
        alignment=TA_LEFT,
    )
    bullet_style = ParagraphStyle(
        "AtbizBullet",
        parent=body_style,
        leftIndent=22,
        firstLineIndent=-12,
        spaceAfter=4,
    )
    num_item_style = ParagraphStyle(
        "AtbizNumItem",
        parent=body_style,
        leftIndent=20,
        firstLineIndent=-16,
        spaceAfter=4,
    )
    label_style = ParagraphStyle(
        "AtbizClauseLabel",
        fontName="Times-Bold",
        fontSize=10,
        leading=13.5,
        textColor=colors.black,
        alignment=TA_LEFT,
    )
    title_style = ParagraphStyle(
        "AtbizDocTitle",
        fontName="Times-Bold",
        fontSize=11,
        leading=15,
        textColor=colors.black,
        alignment=TA_CENTER,
        spaceBefore=10,
        spaceAfter=12,
    )
    hdr_company_style = ParagraphStyle(
        "AtbizHdrCompany",
        fontName="Helvetica-Bold",
        fontSize=15,
        leading=18,
        textColor=colors.black,
        alignment=TA_LEFT,
        spaceAfter=2,
    )
    hdr_addr_style = ParagraphStyle(
        "AtbizHdrAddr",
        fontName="Helvetica-Bold",
        fontSize=8.5,
        leading=11.5,
        textColor=colors.HexColor("#1e293b"),
        alignment=TA_LEFT,
    )

    story: List[Any] = []

    # --- Page 1 Header: Logo (left) + AT BiZ Infra Pvt. Ltd. details (right) ---
    effective_logo = logo_bytes or _load_asset_bytes(ATBIZ_LOGO_PATH)
    logo_flowable: Any = Spacer(1, 1)
    if effective_logo:
        try:
            img = Image(io.BytesIO(effective_logo))
            if img.imageWidth and img.imageHeight:
                w = 42 * mm
                img.drawWidth = w
                img.drawHeight = w * (img.imageHeight / float(img.imageWidth))
            img.hAlign = "LEFT"
            logo_flowable = img
        except Exception:
            logo_flowable = Spacer(1, 1)

    company_block = [
        Paragraph('<font color="#c00000">AT</font> BiZ Infra Pvt. Ltd.', hdr_company_style),
        Paragraph(
            "Office Address: 3rd Floor, Rolex Square,<br/>"
            "Beside Airtel Building, City Centre,<br/>"
            "Gwalior (M.P.)- 474011<br/>"
            "mail to : info@atbiz.in, web : www.atbiz.in<br/>"
            "Ph No. : +91-751-404444",
            hdr_addr_style,
        ),
    ]
    hdr_table = Table(
        [[logo_flowable, company_block]],
        colWidths=[content_w * 0.56, content_w * 0.44],
    )
    hdr_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(hdr_table)
    story.append(Spacer(1, 8))

    # Date line aligned under right header column
    date_table = Table(
        [[
            Spacer(1, 1),
            Paragraph(f'<b>Date-</b> {html.escape(context["offer_date"])}', body_left_style),
        ]],
        colWidths=[content_w * 0.56, content_w * 0.44],
    )
    date_table.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(date_table)
    story.append(Spacer(1, 6))

    # Candidate Address Block
    sal = html.escape(context["salutation"])
    cand_name = html.escape(context["candidate_name"])
    cand_addr = html.escape(context["candidate_address"] or "N/A").replace("\n", "<br/>")
    cand_phone = html.escape(context["candidate_phone"] or "N/A")
    cand_email = html.escape(context["candidate_email"] or "N/A")
    cand_loc = html.escape(context["candidate_location"] or context["site_name"] or "N/A")

    to_lines = [
        "To,",
        "",
        f"{sal} {cand_name}",
        f"Address- {cand_addr}",
        f"Mobile no. {cand_phone}",
        f"Email id – {cand_email}",
        f"Location- {cand_loc}",
    ]
    story.append(Paragraph("<br/>".join(to_lines), body_left_style))
    story.append(Spacer(1, 6))

    # Centered Underlined Title
    story.append(Paragraph("<u>Offer Letter by AT BiZ Infra Pvt. Ltd.</u>", title_style))

    # Salutation & Opening
    cand_first = html.escape(context["candidate_first_name"])
    story.append(Paragraph(f"Dear {sal} {cand_first},", body_left_style))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "We are pleased to offer your employment with the Company. This Offer letter sets out your "
        "individual terms and conditions of employment. Your Offer shall also be governed by the "
        "Company’s Corporate Human Resource Policies and Procedures Manual and other policies of the "
        "Company as amended from time to time. You should ensure that you read this letter carefully.",
        body_style,
    ))
    story.append(Paragraph(
        "This Offer of employment is subject to your satisfactory completion of the Company’s pre-hire "
        "procedures, which includes, in part:",
        body_style,
    ))
    pre_hire_bullets = [
        "Background and employment references check satisfactory to the Company.",
        "Proof of your professional/higher education qualifications.",
        "Your ability to meet all legal and regulatory requirements for continued work and residence in India.",
        "The Company’s satisfaction, following a review and evaluation of any injunction in court orders or "
        "restrictive covenants or non-solicitation Employment letters that you may have with your current or "
        "previous employer(s), that such restrictions will not prevent, restrict, or otherwise interfere with "
        "your employment and the performance of your duties under this Employment letter.",
    ]
    for b in pre_hire_bullets:
        story.append(Paragraph(f"• &nbsp; {b}", bullet_style))

    story.append(Spacer(1, 8))

    # --- Helper for two-column clause rows (splittable across pages) ---
    col_left_w = 40 * mm
    col_right_w = content_w - col_left_w

    def add_clause(title: str, paragraphs: List[Paragraph], space_after: float = 7) -> None:
        for idx, p in enumerate(paragraphs):
            left_cell: Any = Paragraph(html.escape(title), label_style) if idx == 0 else Spacer(1, 1)
            row_tbl = Table([[left_cell, p]], colWidths=[col_left_w, col_right_w])
            row_tbl.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2 if idx < len(paragraphs) - 1 else space_after),
            ]))
            story.append(row_tbl)

    joining_esc = html.escape(context["joining_date"])
    desig_esc = html.escape(context["designation"])
    site_esc = html.escape(context["site_name"])

    add_clause("Commencement:", [
        Paragraph(
            f"This Offer letter is applicable for your joining effective from <b>{joining_esc}</b>.",
            body_style,
        )
    ])
    add_clause("Job Title:", [
        Paragraph(
            f"You shall be employed by the Company <b>{desig_esc}</b> in such other position as the "
            "Company may determine from time to time. In this role, you shall report to the Concerned Manager.",
            body_style,
        )
    ])
    add_clause("Place of Work:", [
        Paragraph(
            f"Your place of work shall initially be in <b>{site_esc}</b>, however; it is expressly understood "
            "that your services are transferable to any of our affiliated companies either outside or within "
            "India at the sole discretion of the company or such other place(s) whether existing now or in "
            "future as may be determined from time to time by the company. You can also be deputed or "
            "seconded to any of our affiliated companies.",
            body_style,
        )
    ])
    add_clause("Hours of Work:", [
        Paragraph(
            "You shall be governed by the timings and hours of work applicable to the Company and nature "
            "of work you are employed to perform for the Company at any given time. You should be flexible "
            "in your hours of work to meet demands of the Company and its customers during peak periods.",
            body_style,
        )
    ])
    add_clause("Remuneration:", [
        Paragraph("During your employment with the Company, the Company shall pay you:", body_style),
        Paragraph(
            "1. &nbsp; A total compensation will be as per Annexure – A less <b>statutory taxes</b>, which "
            "shall be deducted at source. All such payments will be made by direct bank credit transfer by "
            "equal monthly instalments in arrears. Salary reviews are conducted annually, and any associated "
            "increases are made strictly in accordance with general business guidance issued by the Company "
            "from time to time. Your salary is strictly confidential and you are expected to maintain its "
            "confidentiality. Any breach of this confidence shall be viewed with the utmost seriousness and "
            "the Company reserves the right to take disciplinary action as appropriate; and",
            num_item_style,
        ),
        Paragraph(
            "2. &nbsp; All payments made to you shall be subject to the withholding of taxes under the "
            "applicable laws. It is further agreed that you shall be liable for any income taxes and other "
            "personal taxes arising out of any payments received by you under this Employment letter.",
            num_item_style,
        ),
        Paragraph(
            "3. &nbsp; Salary Increment will be done as per company policy and the performance basis.",
            num_item_style,
        ),
    ])
    add_clause("Other Benefits:", [
        Paragraph(
            "You shall also be eligible for certain benefits as per the applicable laws and policies of the "
            "Company as amended from time to time. You will be given company’s official number with specific "
            "usage limit for making official calls.",
            body_style,
        )
    ])
    add_clause("Notice Period:", [
        Paragraph(
            "Following successful completion of your probationary period (6 months from the date of Joining), "
            "it will be discretion of company either to continue your job or not. Or if you wish to switch "
            "somewhere else then your employment may be terminated by you by giving the Company at least "
            "<b>1 month</b> notice in advance in writing or in the discretion and at the option of the "
            "Company, 1 month’s salary in lieu of such notice. In the event of your employment being terminated "
            "by the Company, the Company shall at its discretion require you to either work out the notice "
            "period or else it may simply pay you 1 month’s salary in lieu of such period with termination notice.",
            body_style,
        )
    ])
    add_clause("Holiday:", [
        Paragraph(
            "You shall be entitled to Annual leave every year in addition to the public holidays as per "
            "Leave Policy of the Company.",
            body_style,
        )
    ])
    add_clause("Non –Solicitation:", [
        Paragraph(
            "You shall not during the term of your employment with the Company or for a period of twelve (12) "
            "months following the date of termination of your employment by or with the Company, directly or "
            "indirectly solicit, entice, persuade or induce any employee of the Company to terminate or refrain "
            "from extending or renewing (on the same or different terms) such person’s employment or business "
            "relationship with the Company or any of its affiliates. Also, you shall not authorize or assist "
            "any other person in doing the same.",
            body_style,
        )
    ])
    add_clause("Company Property:", [
        Paragraph(
            "During your term of employment, you shall not remove from the Company’s premises any documents, "
            "records, files, notebooks, correspondence, computer printouts, computer programs, computer "
            "software, price lists, microfilm, or other similar documents containing confidential information, "
            "including copies thereof, whether prepared by you or others, except as your duties shall require, "
            "and in such cases, you shall promptly return such items to the Company without duplicating or "
            "making copies thereof. Upon termination of your employment with the Company, all such items "
            "including summaries or copies thereof, then in your possession, items that were given to you "
            "during your employment with the Company but which belong to the Company such as mobile phones, "
            "drawer keys, identity cards, etc shall be returned to the Company immediately. You agree to return "
            "such items, which shall be a requirement in order for you to receive, at the time of such "
            "termination, or any other time thereafter, any compensation due to you pursuant to any paragraphs "
            "herein or otherwise.",
            body_style,
        ),
        Paragraph(
            "You cannot use company’s letterhead, trademark or any other important documents until it has "
            "been approved by company’s Director",
            body_style,
        ),
    ])
    add_clause("Code of Conduct:", [
        Paragraph(
            "1. You are not authorized to represent the Company at any public forums, press meetings or "
            "conferences or publish articles in magazines or newspapers unless otherwise authorized by the "
            "Director of the Company (the “Management”) or such other person as the Management may authorize "
            "from time to time. Any views expressed in your personal capacity shall be treated as your own and "
            "not that of the Company. The Company shall not be responsible or liable for any claims that may "
            "arise out of such views expressed by you in the above-mentioned circumstances or anywhere else "
            "without the authority or due permission from the Company.",
            body_style,
        ),
        Paragraph(
            "2. You shall be bound by the rules and regulations as declared by the Company hereafter, from "
            "time to time, in relation to conduct, discipline, medical fitness, leave, holidays and all matters "
            "relating to terms and conditions of service, network security and usage.",
            body_style,
        ),
        Paragraph(
            "3. You shall abide by all the statutory and regulatory laws at all times and violation of any of "
            "these may result in your immediate termination of employment with the Company without any notice "
            "or compensation.",
            body_style,
        ),
        Paragraph(
            "4. You shall be bound by and shall adhere to the Company’s Code of Conduct and all such Acts "
            "(Indian) applicable to the employees of the Company.",
            body_style,
        ),
    ])
    add_clause("Background Checks:", [
        Paragraph(
            "Your employment is subject to the Company obtaining or receiving employment references "
            "satisfactory to it and such academic or other references, as it deems appropriate, including such "
            "references as required to satisfy the requirements in India or in any other jurisdiction in which "
            "the Company or any of its Affiliates operates to which you may be so transferred. In addition, "
            "your employment with the Company is subject to receipt of a medical report satisfactory to the "
            "Company, prior to your commencement, obtained from a doctor appointed by the Company and proof "
            "that you are lawfully able to work in India.",
            body_style,
        ),
        Paragraph(
            "The provision of this Section 14, shall not be subject to the passage of time and the fact that "
            "either party has commenced performance of this contract (including the payment of salary) shall "
            "not be taken as a waiver of the above mentioned conditions and the Company reserves the right to "
            "terminate your employment (to the extent it is deemed to have commenced) forthwith if the above "
            "conditions remain unsatisfied despite good faith attempts by the Company to complete them.",
            body_style,
        ),
    ])
    add_clause("Confidentiality:", [
        Paragraph(
            "You acknowledge that it is the policy of the Company to maintain as confidential (i) all "
            "information relating to the products, services, operations, plans, strategies, formulas, models, "
            "prototypes, finances and business concepts of the Company, (ii) all information relating to the "
            "customers, clients, vendors accounts, customer or client leads. this Employment letter, and "
            "(iii) Study Materials, Correspondence, etc, (iv) attorney work product and attorney-client "
            "communications, and documents and data prepared in anticipation of or in the course of "
            "complaints, charges, investigations, examinations or litigation in which <b>AT BiZ Infra Pvt. Ltd</b> "
            "or any other company is involved. All such information, to the extent it is maintained by any "
            "<b>AT BiZ Infra Pvt. Ltd</b> as confidential and is not otherwise in the public domain, is "
            'hereinafter referred to as <b>"Confidential Information"</b>.',
            body_style,
        ),
        Paragraph(
            "You recognise and acknowledge that the services to be performed by you hereunder are special and "
            "unique, and that by reason of your employment hereunder you shall acquire and be privy to "
            "Confidential Information. You further acknowledge that Confidential Information is of great value "
            "to the Company and Company’s Group and is developed and acquired by great expenditures of time, "
            "effort and cost. The parties confirm that it is reasonably necessary for the protection of the "
            "goodwill of the Company and Company’s Group that you agree, and accordingly you do agree, that you "
            "shall not, directly or indirectly, at any time during your employment or after the termination of "
            "your employment for any reason, disclose to any persons, firms or corporations, other than "
            "entities within the Company.",
            body_style,
        ),
    ])
    add_clause("Summary Termination:", [
        Paragraph(
            "This Employment letter may be terminated by the Company immediately without prior notice if you at any time:",
            body_style,
        ),
        Paragraph("(i) &nbsp;&nbsp; commit any material or repeated or continual breach of your obligations under this Employment letter;", num_item_style),
        Paragraph("(ii) &nbsp; Commit any act which in the absolute discretion of the company is harmful to its business interest, reputation or goodwill.", num_item_style),
        Paragraph("(iii) &nbsp; Wilfully disobey a lawful and reasonable order of the Company;", num_item_style),
        Paragraph("(iv) &nbsp; misconduct yourself, such conduct being inconsistent with the due and faithful discharge of your duties;", num_item_style),
        Paragraph("(v) &nbsp;&nbsp; Are guilty of fraud, dishonesty, theft or gross malfeasance, including, without limitation, conduct of a disruptive, felonious or criminal nature, conduct involving moral turpitude, embezzlement, or misappropriation of assets, misuse of company’s property;", num_item_style),
        Paragraph("(vi) &nbsp; Are habitually neglectful in your duties, despite being warned.", num_item_style),
        Paragraph("(vii) &nbsp; your performance with respect to your work is poor or below expectation and you do not improve your performance despite repeated reminders and opportunities given to you by the Company; or", num_item_style),
        Paragraph("(viii) If your services are not required by the Company, in its absolute discretion.", num_item_style),
        Paragraph(
            "This list is not exhaustive. The Company shall also be entitled to terminate your employment "
            "immediately without prior notice for any cause recognised by applicable law.",
            body_style,
        ),
        Paragraph(
            "In the event of termination pursuant to the above provision the Company shall not be obliged to "
            "make any further payment to you beyond the amount of any remuneration and payment in lieu of "
            "untaken holiday actually accrued up to and including the date of such termination.",
            body_style,
        ),
        Paragraph(
            "Further, the termination of employment under this Employment letter shall be without prejudice to "
            "any right that the Company may have in respect of any breach by you of any of the provisions of "
            "this Employment letter, which may have occurred prior to such termination.",
            body_style,
        ),
    ])
    add_clause("Certain Remedies:", [
        Paragraph(
            "You agree that the confidentiality provisions and the restrictive covenants set out in this "
            "Employment letter are fair, reasonable and necessary and are reasonably required for the "
            "protection of the Company. You acknowledge that the Company enters into these provisions and "
            "covenants for itself and as agent on behalf of the Company and so may act for itself or on behalf "
            "of the Company in relation to the seeking of any remedy against you. You also acknowledge that any "
            "breach by you of any provision of the said clauses shall cause irreparable harm to <b>AT BiZ Infra Pvt. Ltd</b>",
            body_style,
        ),
        Paragraph(
            "Therefore, in addition to monetary damages and/or reasonable attorney’s fees, the Company shall "
            "have the right to seek injunctive and/or other equitable relief in any court of competent "
            "jurisdiction to enforce the said clauses and enjoin the breach or threatened breach (without "
            "posting any bond or other security). These injunctive remedies are cumulative and are in addition "
            "to any other rights and remedies that the Company may have.",
            body_style,
        ),
    ])
    add_clause("General:", [
        Paragraph("1. You will be required to adhere to the disciplinary requirements of the Company.", body_style),
        Paragraph("2. It is an express condition that the Company’s personnel are whole-time employees and accordingly, you shall devote your full time and attention to the Company’s business and affairs.", body_style),
        Paragraph("3. You shall not, without express prior written permission of the Company, directly or indirectly, undertake any other business, work, employment, or public office, or render advisory or other services on payment or otherwise in connection with any other business enterprise or any other entity. In the event of a breach of this condition on your part, you shall be subject to immediate termination without notice or compensation.", body_style),
        Paragraph("4. If any of the particulars furnished by you in your application or interview is found to be false or incorrect, you shall be subject to immediate termination without notice or compensation.", body_style),
    ])
    add_clause("Dispute Resolution", [
        Paragraph(
            "You and the Company shall attempt in good faith to resolve any disputes, differences or claims "
            "arising out of or relating to this Employment letter promptly by negotiating amongst each other.",
            body_style,
        ),
        Paragraph(
            "Any dispute or claim, which is not amicably settled between you and the Company within thirty (30) "
            "days of written notice of such dispute or claim having been furnished by the complaining Party to "
            "the other Party, shall be resolved by a sole arbitrator appointed by the Company. The arbitration "
            "shall be subject to and in accordance with the Indian Arbitration and Conciliation Act, 1996 as "
            "amended from time to time. The venue of arbitration shall be Gwalior, India. The arbitration "
            "proceedings shall be conducted in the English Language and a record of the proceedings shall be "
            "maintained in English.",
            body_style,
        ),
    ])

    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "Please sign, date and return the enclosed copy of this letter by way of acceptance of the terms of "
        "your employment. The Code of Conduct will be forwarded to you in due course. On receipt you should "
        "ensure you read it carefully as well as signing and returning the last page of the Code of Conduct.",
        body_style,
    ))
    story.append(Spacer(1, 4))
    story.append(Paragraph("Please submit the following for our records:", body_left_style))
    checklist = [
        "1. &nbsp; Copies of all your educational and degree or diploma certificates;",
        "2. &nbsp; 2 recent passport size and 2 stamp size photographs;",
        "3. &nbsp; Copy of PAN No. and Unique ID.",
        "4. &nbsp; Proof of date of birth (Passport or any other valid document) and;",
        "5. &nbsp; Copy of your last drawn pay slip and/or other associated documentation to provide "
        "comprehensive tax year to date cumulative earnings and deductions usually evidence on the Form 16.",
        "6. &nbsp; Six months’ salary bank account statement.",
    ]
    for item in checklist:
        story.append(Paragraph(item, num_item_style))

    # Signature & Candidate Acceptance Block
    sig_bytes = _load_asset_bytes(ATBIZ_SIGNATURE_PATH)
    def _make_sig_image() -> Optional[Image]:
        if not sig_bytes:
            return None
        try:
            s_img = Image(io.BytesIO(sig_bytes))
            if s_img.imageWidth and s_img.imageHeight:
                sw = 38 * mm
                s_img.drawWidth = sw
                s_img.drawHeight = sw * (s_img.imageHeight / float(s_img.imageWidth))
            s_img.hAlign = "LEFT"
            return s_img
        except Exception:
            return None

    sig_block: List[Any] = [
        Spacer(1, 8),
        Paragraph("Sincerely,", body_left_style),
        Paragraph("<b>Manager- HR</b>", body_left_style),
        Spacer(1, 4),
    ]
    sig_img_1 = _make_sig_image()
    if sig_img_1:
        sig_block.append(sig_img_1)
        sig_block.append(Spacer(1, 4))
    sig_block.extend([
        Paragraph("<b>AT BiZ Infra Pvt. Ltd</b>", body_left_style),
        Spacer(1, 14),
        Paragraph(
            "<b>I confirm that I have read, understood and accept the terms and conditions of my employment as set out in this letter</b>",
            body_left_style,
        ),
        Paragraph("Signed …………………………..", body_left_style),
        Paragraph("Date ……………………..", body_left_style),
    ])
    story.append(KeepTogether(sig_block))

    # --- Page 7: Annexure A : Salary Package ---
    story.append(PageBreak())
    annex_title_style = ParagraphStyle(
        "AnnexTitle",
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=14,
        textColor=colors.black,
        alignment=TA_CENTER,
        spaceAfter=10,
    )
    tbl_hdr_banner_style = ParagraphStyle(
        "AnnexBanner",
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=14,
        textColor=colors.black,
        alignment=TA_CENTER,
    )
    tbl_col_hdr_style = ParagraphStyle(
        "AnnexColHdr",
        fontName="Helvetica-Bold",
        fontSize=9,
        leading=11.5,
        textColor=colors.black,
        alignment=TA_CENTER,
    )
    tbl_col_hdr_right_style = ParagraphStyle(
        "AnnexColHdrRight",
        parent=tbl_col_hdr_style,
        alignment=TA_RIGHT,
    )
    tbl_cell_style = ParagraphStyle(
        "AnnexCell",
        fontName="Helvetica",
        fontSize=9,
        leading=11.5,
        textColor=colors.black,
        alignment=TA_LEFT,
    )
    tbl_cell_center_style = ParagraphStyle(
        "AnnexCellCenter",
        parent=tbl_cell_style,
        alignment=TA_CENTER,
    )
    tbl_cell_right_style = ParagraphStyle(
        "AnnexCellRight",
        parent=tbl_cell_style,
        alignment=TA_RIGHT,
    )
    tbl_bold_right_style = ParagraphStyle(
        "AnnexBoldRight",
        fontName="Helvetica-Bold",
        fontSize=9,
        leading=11.5,
        textColor=colors.black,
        alignment=TA_RIGHT,
    )

    story.append(Paragraph("<u>Annexure A</u>", annex_title_style))

    totals = compute_annexure_a_totals(offer_data.get("salary_breakup"))
    rows_map = totals["rows"]

    annex_rows: List[List[Any]] = [
        [Paragraph("Annexure – A : Salary Package", tbl_hdr_banner_style), "", "", ""],
        [
            Paragraph("Sr.No.", tbl_col_hdr_style),
            Paragraph("Particulars", tbl_col_hdr_style),
            Paragraph("Amount (Rs.) -<br/>Monthly", tbl_col_hdr_right_style),
            Paragraph("Amount (Rs.) -<br/>Annually", tbl_col_hdr_right_style),
        ],
    ]
    gray_row_indices: List[int] = [0]

    def _add_item_rows(section: str) -> None:
        for item in ANNEXURE_A_ITEMS:
            if item["section"] != section:
                continue
            vals = rows_map[item["key"]]
            annex_rows.append([
                Paragraph(str(item["sr_no"]), tbl_cell_center_style),
                Paragraph(html.escape(item["label"]), tbl_cell_style),
                Paragraph(_fmt_inr_cell(vals["monthly"]), tbl_cell_right_style),
                Paragraph(_fmt_inr_cell(vals["annual"]), tbl_cell_right_style),
            ])

    def _add_summary_row(label: str, key: str) -> None:
        gray_row_indices.append(len(annex_rows))
        annex_rows.append([
            Paragraph("", tbl_cell_center_style),
            Paragraph(html.escape(label), tbl_bold_right_style),
            Paragraph(_fmt_inr_cell(totals[key]["monthly"]), tbl_bold_right_style),
            Paragraph(_fmt_inr_cell(totals[key]["annual"]), tbl_bold_right_style),
        ])

    _add_item_rows("A")
    _add_summary_row("Total Salary (A)", "A")
    _add_item_rows("B")
    _add_summary_row("Employee Statutory Contributions (B)", "B")
    _add_summary_row("Net Salary/ In Hand Salary (C = A-B)", "C")
    _add_item_rows("D")
    _add_summary_row("Employer Statutory Contributions (D)", "D")
    _add_summary_row("Total Compensation (E = A+D)", "E")

    col_widths = [content_w * 0.09, content_w * 0.49, content_w * 0.21, content_w * 0.21]
    annex_table = Table(annex_rows, colWidths=col_widths)
    tbl_cmds: List[Any] = [
        ("SPAN", (0, 0), (-1, 0)),
        ("GRID", (0, 0), (-1, -1), 0.7, colors.black),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]
    for r_idx in gray_row_indices:
        tbl_cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), colors.HexColor("#d9d9d9")))
    annex_table.setStyle(TableStyle(tbl_cmds))
    story.append(annex_table)

    sig_img_2 = _make_sig_image()
    if sig_img_2:
        story.append(Spacer(1, 24))
        story.append(sig_img_2)

    doc.build(story)
    return buf.getvalue()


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
        author=str(offer_data.get("organization_name") or "Sparq"),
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
    skip_letterhead_overlay = False
    if letterhead_bytes:
        try:
            filled_pdf = _fill_pdf_template_placeholders(letterhead_bytes, offer_data, context)
            if filled_pdf is not None:
                return filled_pdf, hashlib.md5(filled_pdf).hexdigest()
            # If the uploaded PDF already contains offer-letter body text (e.g. a non-fillable dummy/draft PDF),
            # overlaying a second offer letter on top would overlap. Use the clean AT BiZ template instead.
            lh_doc = pymupdf.open(stream=letterhead_bytes, filetype="pdf")
            lh_text = "\n".join(p.get_text("text") or "" for p in lh_doc).lower()
            lh_doc.close()
            if "offer letter" in lh_text or "key employment terms" in lh_text or "dear " in lh_text:
                skip_letterhead_overlay = True
        except Exception as fill_err:
            print(f"Warning: in-place PDF placeholder fill failed, falling back to overlay: {fill_err}")

    # Default built-in AT BiZ Infra Pvt. Ltd. Offer Letter + Annexure A
    use_atbiz_default = (
        (not letterhead_bytes or skip_letterhead_overlay)
        and (
            not template_content
            or template_content.strip() == DEFAULT_OFFER_TEMPLATE_CONTENT.strip()
        )
    )
    if use_atbiz_default:
        atbiz_bytes = _generate_atbiz_offer_pdf(offer_data, context, logo_bytes=logo_bytes)
        return atbiz_bytes, hashlib.md5(atbiz_bytes).hexdigest()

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
