"""
Deterministic Screening Report Builder & Compact A4 PDF Renderer.

Rules enforced:
- No match_score handling anywhere in the report pipeline.
- Sarvam recommendation and requirement statuses are authoritative and immutable.
- Gemini is used strictly for wording/formatting cleanup of already-validated,
  PII-redacted fields when GEMINI_API_KEY and GEMINI_MODEL are configured.
- Candidate name, phone, email, and internal/external identifiers are never sent
  to Gemini or written to unredacted logs.
"""

from __future__ import annotations

import html
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings

logger = logging.getLogger("report_builder")

NOT_AVAILABLE = "Not Available"

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-()]{7,}\d)")

_ALLOWED_REQ_STATUSES = {
    "met": "Met",
    "confirmed": "Met",
    "yes": "Met",
    "pass": "Met",
    "passed": "Met",
    "matched": "Met",
    "partial": "Partial",
    "partially_met": "Partial",
    "partially met": "Partial",
    "partially_confirmed": "Partial",
    "not_met": "Not Met",
    "not met": "Not Met",
    "not_confirmed": "Not Met",
    "no": "Not Met",
    "fail": "Not Met",
    "failed": "Not Met",
    "unmet": "Not Met",
    "not_assessed": "Not Assessed",
    "not assessed": "Not Assessed",
    "unknown": "Not Assessed",
    "na": "Not Assessed",
    "n/a": "Not Assessed",
}


def redact_pii_text(text: Optional[str]) -> str:
    """Redacts emails and phone numbers from error messages and log lines."""
    if not text:
        return ""
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", str(text))
    cleaned = _PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    return cleaned


def _parse_utc_dt(value: Any) -> datetime:
    """Parses an ISO timestamp or datetime into UTC datetime for deterministic sorting."""
    min_dt = datetime.min.replace(tzinfo=timezone.utc)
    if not value:
        return min_dt
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return min_dt
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
            return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return min_dt
    return min_dt


def attempt_sort_key(interaction: Dict[str, Any]) -> Tuple[datetime, int, datetime, datetime, str]:
    """
    Deterministic tie-breaking key for completed call attempts:
    (completed_at_utc, interaction_number, initiated_at_utc, created_at_utc, row_id).
    """
    try:
        interaction_num = int(interaction.get("interaction_number") or 0)
    except (TypeError, ValueError):
        interaction_num = 0
    return (
        _parse_utc_dt(interaction.get("completed_at")),
        interaction_num,
        _parse_utc_dt(interaction.get("initiated_at")),
        _parse_utc_dt(interaction.get("created_at")),
        str(interaction.get("id") or ""),
    )


def select_latest_completed_interaction(
    interactions: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Selects the latest completed interaction deterministically; ignores incomplete attempts."""
    completed = [
        item for item in (interactions or [])
        if str(item.get("status") or "").strip().lower() == "completed"
    ]
    if not completed:
        return None
    return max(completed, key=attempt_sort_key)


def is_newer_completed_attempt(
    candidate: Dict[str, Any],
    current_source: Optional[Dict[str, Any]],
) -> bool:
    """
    Returns True only if candidate is a completed attempt and is strictly newer
    than current_source (or current_source is None).
    """
    if str(candidate.get("status") or "").strip().lower() != "completed":
        return False
    if not current_source:
        return True
    return attempt_sort_key(candidate) > attempt_sort_key(current_source)


def _clean_text(value: Any, fallback: str = NOT_AVAILABLE) -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text else fallback


def _normalize_req_status(value: Any) -> str:
    if not value:
        return "Not Assessed"
    key = str(value).strip().lower()
    return _ALLOWED_REQ_STATUSES.get(key, "Not Assessed")


_PII_OUTPUT_KEYS = frozenset({
    "user_name",
    "candidate_name",
    "full_name",
    "name",
    "user_phone_number",
    "phone_number",
    "phone",
    "agent_phone_number",
    "email",
    "user_email",
    "user_identifier",
    "user_id",
    "application_id",
    "candidate_id",
})

_KNOWN_OUTPUT_KEYS = frozenset({
    "job_title",
    "role_screened",
    "roles_applied",
    "job_description",
    "call_summary",
    "screening_summary",
    "summary",
    "executive_summary",
    "recommendation",
    "final_recommendation",
    "requirements_json",
    "requirements",
    "requirement_assessments",
    "criteria",
    "strengths",
    "key_strengths",
    "concerns",
    "candidate_concerns",
    "risks",
    "open_questions",
    "candidate_open_questions",
    "experience",
    "total_experience",
    "relevant_experience",
    "education_qualification",
    "qualification",
    "location",
    "availability",
    "notice_period",
    "notice_period_days",
    "notice_period_negotiable",
    "earliest_joining_date",
    "expected_last_working_day",
    "compensation_shift_fit",
    "salary_expectation",
    "current_employer",
    "current_designation",
    "employment_status",
    "deferred_evidence",
    "requirements_total",
    "match_score",
    "screening_score",
})


def _parse_raw_payload(interaction: Dict[str, Any]) -> Dict[str, Any]:
    raw_payload = interaction.get("raw_payload")
    if isinstance(raw_payload, str):
        try:
            raw_payload = json.loads(raw_payload)
        except json.JSONDecodeError:
            raw_payload = {}
    return raw_payload if isinstance(raw_payload, dict) else {}


def _extract_output_variables(interaction: Dict[str, Any]) -> Dict[str, Any]:
    """
    Merges Sarvam variable blocks in deterministic priority order:
    initial_agent_variables/initial_variables -> output_agent_variables -> final_agent_variables/final_variables.
    Prefers final_agent_variables and falls back to output_agent_variables.
    """
    raw_payload = _parse_raw_payload(interaction)
    merged: Dict[str, Any] = {}
    for key in (
        "initial_variables",
        "initial_agent_variables",
        "variables",
        "assessment",
        "extracted_variables",
        "output_variables",
        "output_agent_variables",
        "final_variables",
        "final_agent_variables",
    ):
        block = raw_payload.get(key)
        if isinstance(block, str):
            try:
                block = json.loads(block)
            except json.JSONDecodeError:
                block = None
        if isinstance(block, dict):
            for k, v in block.items():
                if v is not None and str(v).strip() != "":
                    merged[k] = v
                elif k not in merged:
                    merged[k] = v
    if not merged:
        return raw_payload
    return merged


def extract_bilingual_transcript(
    interaction: Dict[str, Any],
    fallback_transcript: Optional[str] = None,
) -> Tuple[List[Dict[str, str]], str]:
    """
    Extracts bilingual transcript turns (preserving both en_text and indic_text)
    from interaction_transcript / transcript / transcript_turns, falling back
    to voice_recordings.transcription if unavailable in raw_payload.
    """
    raw_payload = _parse_raw_payload(interaction)
    raw_turns = (
        raw_payload.get("interaction_transcript")
        or raw_payload.get("transcript")
        or raw_payload.get("transcript_turns")
    )
    if isinstance(raw_turns, str) and raw_turns.strip():
        return [], raw_turns.strip()

    turns: List[Dict[str, str]] = []
    lines: List[str] = []
    if isinstance(raw_turns, list):
        for turn in raw_turns:
            if isinstance(turn, dict):
                role_raw = str(turn.get("role") or turn.get("speaker") or "speaker").strip().lower()
                role_label = "Agent" if role_raw == "agent" else ("Candidate" if role_raw in ("user", "candidate") else role_raw.capitalize())
                en_text = str(turn.get("en_text") or turn.get("text") or turn.get("content") or "").strip()
                indic_text = str(turn.get("indic_text") or "").strip()
                if not en_text and not indic_text:
                    continue
                turns.append({
                    "role": role_label,
                    "en_text": en_text,
                    "indic_text": indic_text,
                })
                if en_text and indic_text and en_text != indic_text:
                    lines.append(f"{role_label}: {en_text} ({indic_text})")
                else:
                    lines.append(f"{role_label}: {en_text or indic_text}")
            elif isinstance(turn, str) and turn.strip():
                lines.append(turn.strip())

    if lines:
        return turns, "\n".join(lines)
    fb = (fallback_transcript or "").strip()
    return [], fb


def _extract_requirements(output_vars: Dict[str, Any]) -> List[Dict[str, str]]:
    """Extracts requirement-wise Q&A deterministically, including JSON-encoded requirements_json."""
    raw_reqs = output_vars.get("requirements_json")
    if isinstance(raw_reqs, str) and raw_reqs.strip():
        try:
            raw_reqs = json.loads(raw_reqs)
        except json.JSONDecodeError:
            raw_reqs = None

    if not isinstance(raw_reqs, list):
        raw_reqs = (
            output_vars.get("requirements")
            or output_vars.get("requirement_assessments")
            or output_vars.get("criteria")
            or []
        )

    items: List[Dict[str, str]] = []
    if isinstance(raw_reqs, list):
        for entry in raw_reqs:
            if not isinstance(entry, dict):
                continue
            req_name = _clean_text(
                entry.get("requirement") or entry.get("criterion") or entry.get("question") or entry.get("name")
            )
            status = _normalize_req_status(entry.get("status") or entry.get("result") or entry.get("met"))
            question = _clean_text(entry.get("question"), fallback="")
            answer = _clean_text(entry.get("answer") or entry.get("response"), fallback="")
            evidence = _clean_text(
                entry.get("evidence") or entry.get("notes") or answer
            )
            item: Dict[str, str] = {
                "requirement": req_name,
                "status": status,
                "evidence": evidence,
            }
            if question:
                item["question"] = question
            if answer:
                item["answer"] = answer
            if entry.get("priority"):
                item["priority"] = str(entry["priority"]).strip()
            items.append(item)

    if not items:
        flat_keys = [
            ("experience_fit", "Relevant Experience"),
            ("shift_flexibility", "Shift Flexibility"),
            ("location_fit", "Location / Commute Fit"),
            ("language_fluency", "Communication & Language"),
            ("availability_fit", "Availability / Notice Period"),
            ("salary_fit", "Compensation Alignment"),
        ]
        for key, label in flat_keys:
            if key in output_vars and output_vars[key] is not None:
                val = output_vars[key]
                if isinstance(val, dict):
                    items.append({
                        "requirement": label,
                        "status": _normalize_req_status(val.get("status") or val.get("met")),
                        "evidence": _clean_text(val.get("evidence") or val.get("notes") or val.get("value")),
                    })
                else:
                    items.append({
                        "requirement": label,
                        "status": _normalize_req_status(val),
                        "evidence": _clean_text(output_vars.get(f"{key}_notes") or val),
                    })
    return items


def _extract_open_questions(output_vars: Dict[str, Any]) -> List[Dict[str, str]]:
    raw = output_vars.get("candidate_open_questions")
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return [{"question": raw.strip(), "answer": NOT_AVAILABLE}]
    results: List[Dict[str, str]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                q = _clean_text(item.get("question"))
                a = _clean_text(item.get("answer"))
                results.append({"question": q, "answer": a})
            elif isinstance(item, str) and item.strip():
                results.append({"question": item.strip(), "answer": NOT_AVAILABLE})
    return results


def _extract_string_list(value: Any) -> List[str]:
    if isinstance(value, list):
        cleaned = [str(v).strip() for v in value if v is not None and str(v).strip()]
        return cleaned
    if isinstance(value, str) and value.strip():
        parts = [line.lstrip("-•* ").strip() for line in value.splitlines() if line.strip()]
        return parts
    return []


def _format_duration(seconds: Any) -> str:
    try:
        secs = int(seconds)
    except (TypeError, ValueError):
        return NOT_AVAILABLE
    if secs < 0:
        return NOT_AVAILABLE
    mins, rem = divmod(secs, 60)
    return f"{mins:02d}m {rem:02d}s"


def build_gemini_prompt_payload(validated_report: Dict[str, Any]) -> Dict[str, Any]:
    """
    Constructs a strictly PII-free payload for Gemini wording/formatting cleanup.
    Excludes candidate name, phone, email, all IDs, and raw transcripts.
    """
    return {
        "role_title": validated_report.get("role_title") or NOT_AVAILABLE,
        "executive_summary": validated_report.get("executive_summary") or NOT_AVAILABLE,
        "requirements": [
            {
                "requirement": r.get("requirement") or NOT_AVAILABLE,
                "status": r.get("status") or "Not Assessed",
                "evidence": r.get("evidence") or NOT_AVAILABLE,
            }
            for r in (validated_report.get("requirements") or [])
        ],
        "strengths": list(validated_report.get("strengths") or []),
        "concerns": list(validated_report.get("concerns") or []),
    }


def _is_transient_gemini_error(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    msg = str(exc).upper()
    return any(code in msg for code in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "TIMED OUT", "TIMEOUT"))


def _polish_with_gemini(
    validated_report: Dict[str, Any],
    max_retries: int = 2,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Optional wording/formatting cleanup via google-genai with bounded retries.
    Never infers strengths/concerns/suitability or alters recommendation/statuses/evidence.
    Logs model, latency, retry count, and fallback usage without candidate PII.
    """
    api_key = (getattr(settings, "GEMINI_API_KEY", "") or "").strip()
    model_name = (getattr(settings, "GEMINI_MODEL", "") or "").strip()
    if not api_key or not model_name:
        logger.info("gemini_report_polish model=none latency_ms=0 retries=0 fallback_used=True")
        return None, "Gemini model or API key not configured; used deterministic formatting"

    prompt_payload = build_gemini_prompt_payload(validated_report)
    system_instruction = (
        "You are a technical copy-editor for compact 1-page hiring screening reports. "
        "ONLY improve grammar, clarity, and conciseness of executive_summary. "
        "Do NOT add new strengths, concerns, recommendations, scores, or conclusions. "
        "Do NOT change any requirement status or evidence. Keep 'Not Available' unchanged. "
        "Return strict JSON with key: executive_summary (string)."
    )

    started_at = time.monotonic()
    retries_used = 0
    last_error: Optional[str] = None

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        for attempt in range(max_retries + 1):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=json.dumps(prompt_payload, ensure_ascii=False),
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        temperature=0.1,
                        response_mime_type="application/json",
                    ),
                )
                raw_text = (getattr(response, "text", None) or "").strip()
                if not raw_text:
                    last_error = "Gemini returned empty response"
                    break
                parsed = json.loads(raw_text)
                if not isinstance(parsed, dict):
                    last_error = "Gemini returned non-object JSON"
                    break
                latency_ms = int((time.monotonic() - started_at) * 1000)
                logger.info(
                    f"gemini_report_polish model={model_name} latency_ms={latency_ms} "
                    f"retries={retries_used} fallback_used=False"
                )
                return parsed, None
            except Exception as exc:
                safe_err = redact_pii_text(str(exc))
                last_error = f"Gemini formatting unavailable: {safe_err[:180]}"
                if attempt < max_retries and _is_transient_gemini_error(exc):
                    retries_used += 1
                    time.sleep(min(2.0 ** attempt, 4.0))
                    continue
                break
    except Exception as exc:
        safe_err = redact_pii_text(str(exc))
        last_error = f"Gemini formatting unavailable: {safe_err[:180]}"

    latency_ms = int((time.monotonic() - started_at) * 1000)
    logger.warning(
        f"gemini_report_polish model={model_name} latency_ms={latency_ms} "
        f"retries={retries_used} fallback_used=True"
    )
    return None, last_error


def build_screening_report(
    candidate: Dict[str, Any],
    application: Dict[str, Any],
    interaction: Dict[str, Any],
    existing_recommendation: Optional[str] = None,
    transcript_text: Optional[str] = None,
    use_gemini: bool = True,
) -> Tuple[Dict[str, Any], str, Optional[str]]:
    """
    Builds the authoritative, compact screening report JSON from validated data.
    Returns (report_data, report_status, report_error).
    Never reads, computes, or includes match_score.
    """
    output_vars = _extract_output_variables(interaction)

    recommendation = _clean_text(
        output_vars.get("recommendation")
        or output_vars.get("final_recommendation")
        or existing_recommendation,
        fallback=NOT_AVAILABLE,
    )

    requirements = _extract_requirements(output_vars)
    strengths = _extract_string_list(
        output_vars.get("strengths") or output_vars.get("key_strengths")
    )
    concerns = _extract_string_list(
        output_vars.get("candidate_concerns")
        or output_vars.get("concerns")
        or output_vars.get("risks")
        or output_vars.get("open_questions")
    )
    open_questions = _extract_open_questions(output_vars)
    executive_summary = _clean_text(
        output_vars.get("screening_summary")
        or output_vars.get("call_summary")
        or output_vars.get("summary")
        or output_vars.get("executive_summary"),
        fallback=NOT_AVAILABLE,
    )

    transcript_turns, resolved_transcript = extract_bilingual_transcript(
        interaction,
        fallback_transcript=transcript_text,
    )

    rel_exp = _clean_text(output_vars.get("relevant_experience"), fallback="")
    tot_exp = _clean_text(output_vars.get("total_experience"), fallback="")
    if rel_exp and tot_exp and rel_exp != tot_exp:
        exp_display = f"{rel_exp} yrs relevant / {tot_exp} yrs total"
    else:
        exp_display = _clean_text(
            rel_exp or tot_exp or output_vars.get("experience") or candidate.get("experience")
        )

    additional_variables = {
        k: v
        for k, v in output_vars.items()
        if k not in _PII_OUTPUT_KEYS and k not in _KNOWN_OUTPUT_KEYS and v is not None
    }

    generated_at_iso = datetime.now(timezone.utc).isoformat()
    screened_at = _clean_text(interaction.get("completed_at") or interaction.get("created_at"))

    report_data: Dict[str, Any] = {
        "schema_version": "1.0",
        "candidate": {
            "name": _clean_text(candidate.get("full_name") or candidate.get("name")),
            "phone": _clean_text(candidate.get("phone")),
            "email": _clean_text(candidate.get("email")),
            "experience": exp_display,
            "qualification": _clean_text(
                output_vars.get("education_qualification")
                or output_vars.get("qualification")
                or candidate.get("last_qualification")
            ),
            "location": _clean_text(
                output_vars.get("location") or candidate.get("location")
            ),
        },
        "role_title": _clean_text(
            output_vars.get("role_screened")
            or output_vars.get("roles_applied")
            or output_vars.get("job_title")
            or application.get("job_role")
            or application.get("role_title")
            or candidate.get("job_role")
        ),
        "site_name": _clean_text(application.get("site_name") or application.get("client_name")),
        "recommendation": recommendation,
        "screened_at": screened_at,
        "call_duration": _format_duration(interaction.get("call_duration_seconds")),
        "executive_summary": executive_summary,
        "requirements": requirements,
        "strengths": strengths if strengths else [NOT_AVAILABLE],
        "concerns": concerns if concerns else [NOT_AVAILABLE],
        "candidate_open_questions": open_questions,
        "additional_variables": additional_variables,
        "bilingual_transcript": transcript_turns,
        "logistics": {
            "location": _clean_text(output_vars.get("location") or candidate.get("location")),
            "availability": _clean_text(
                output_vars.get("notice_period_days")
                or output_vars.get("earliest_joining_date")
                or output_vars.get("availability")
                or output_vars.get("notice_period")
            ),
            "compensation_shift_fit": _clean_text(
                output_vars.get("compensation_shift_fit")
                or output_vars.get("salary_expectation")
            ),
        },
        "metadata": {
            "report_generated_at": generated_at_iso,
            "attempt_ref": _clean_text(interaction.get("sarvam_interaction_id") or interaction.get("id")),
            "has_transcript": bool(resolved_transcript),
        },
    }

    gemini_error: Optional[str] = None
    if use_gemini:
        polished, gemini_error = _polish_with_gemini(report_data)
        if polished:
            # Gemini may only polish executive_summary wording; Sarvam's recommendation,
            # requirement statuses, evidence, strengths, and concerns remain immutable.
            if isinstance(polished.get("executive_summary"), str) and polished["executive_summary"].strip():
                report_data["executive_summary"] = polished["executive_summary"].strip()

    has_core_content = (
        recommendation != NOT_AVAILABLE
        or executive_summary != NOT_AVAILABLE
        or len(requirements) > 0
    )
    if not has_core_content:
        report_status = "partial"
    elif gemini_error or not bool(resolved_transcript):
        report_status = "partial"
    else:
        report_status = "ready"

    safe_error = redact_pii_text(gemini_error) if gemini_error else None
    return report_data, report_status, safe_error


def _status_badge_class(status: str) -> str:
    norm = status.strip().lower()
    if norm == "met":
        return "badge-met"
    if norm == "partial":
        return "badge-partial"
    if norm == "not met":
        return "badge-not-met"
    return "badge-na"


def render_report_html(report_data: Dict[str, Any]) -> str:
    """
    Renders the compact 1-1.5 A4 page HTML document shared by the PDF generator.
    Contains zero match_score fields and zero Sarvam branding.
    """
    cand = report_data.get("candidate") or {}
    logistics = report_data.get("logistics") or {}
    meta = report_data.get("metadata") or {}
    reqs = report_data.get("requirements") or []
    strengths = report_data.get("strengths") or [NOT_AVAILABLE]
    concerns = report_data.get("concerns") or [NOT_AVAILABLE]

    req_rows = ""
    if reqs:
        for row in reqs:
            r_name = html.escape(str(row.get("requirement") or NOT_AVAILABLE))
            r_status = html.escape(str(row.get("status") or "Not Assessed"))
            r_ev = html.escape(str(row.get("evidence") or NOT_AVAILABLE))
            cls = _status_badge_class(r_status)
            req_rows += (
                f"<tr>"
                f"<td class='col-req'>{r_name}</td>"
                f"<td class='col-status'><span class='badge {cls}'>{r_status}</span></td>"
                f"<td class='col-ev'>{r_ev}</td>"
                f"</tr>"
            )
    else:
        req_rows = (
            "<tr><td colspan='3' class='empty-row'>"
            "Requirement-wise breakdown: Not Available"
            "</td></tr>"
        )

    strength_items = "".join(f"<li>{html.escape(str(s))}</li>" for s in strengths)
    concern_items = "".join(f"<li>{html.escape(str(c))}</li>" for c in concerns)

    rec_text = html.escape(str(report_data.get("recommendation") or NOT_AVAILABLE))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<style>
  @page {{
    size: A4;
    margin: 11mm 13mm;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: 'Noto Sans Devanagari', 'Kohinoor Devanagari', 'Devanagari Sangam MN', 'Helvetica Neue', Arial, sans-serif;
    font-size: 9.2pt;
    line-height: 1.38;
    color: #1e293b;
    margin: 0;
    padding: 0;
  }}
  .header {{
    border-bottom: 1.5px solid #0f172a;
    padding-bottom: 8px;
    margin-bottom: 10px;
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
  }}
  .kicker {{
    font-size: 7.5pt;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: #64748b;
    margin-bottom: 2px;
  }}
  .cand-name {{
    font-size: 14pt;
    font-weight: 700;
    color: #0f172a;
    margin: 0 0 2px 0;
  }}
  .subline {{
    font-size: 8.8pt;
    color: #334155;
    margin: 0 0 4px 0;
  }}
  .contact-line {{
    font-size: 8.2pt;
    color: #475569;
  }}
  .rec-box {{
    text-align: right;
    flex-shrink: 0;
  }}
  .rec-label {{
    font-size: 7pt;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: #64748b;
    margin-bottom: 3px;
  }}
  .rec-pill {{
    display: inline-block;
    padding: 4px 10px;
    border-radius: 4px;
    font-size: 8.8pt;
    font-weight: 700;
    background: #f1f5f9;
    border: 1px solid #cbd5e1;
    color: #0f172a;
  }}
  h2 {{
    font-size: 9.2pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: #0f172a;
    margin: 10px 0 4px 0;
    border-bottom: 1px solid #e2e8f0;
    padding-bottom: 2px;
  }}
  .summary {{
    font-size: 9pt;
    color: #334155;
    margin: 0 0 8px 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin-bottom: 8px;
    font-size: 8.6pt;
  }}
  th {{
    text-align: left;
    background: #f8fafc;
    color: #334155;
    font-weight: 700;
    padding: 5px 6px;
    border: 1px solid #cbd5e1;
  }}
  td {{
    padding: 5px 6px;
    border: 1px solid #e2e8f0;
    vertical-align: top;
    overflow-wrap: anywhere;
  }}
  .col-req {{ width: 26%; font-weight: 600; color: #0f172a; }}
  .col-status {{ width: 14%; text-align: center; }}
  .col-ev {{ width: 60%; color: #334155; }}
  .empty-row {{ text-align: center; color: #64748b; padding: 8px; }}
  .badge {{
    display: inline-block;
    padding: 1px 6px;
    border-radius: 3px;
    font-size: 7.8pt;
    font-weight: 700;
  }}
  .badge-met {{ background: #dcfce7; color: #166534; }}
  .badge-partial {{ background: #fef3c7; color: #92400e; }}
  .badge-not-met {{ background: #fee2e2; color: #991b1b; }}
  .badge-na {{ background: #f1f5f9; color: #475569; }}
  .two-col {{
    display: flex;
    gap: 12px;
    margin-top: 4px;
  }}
  .col-half {{
    flex: 1;
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 4px;
    padding: 6px 8px;
  }}
  .col-half h3 {{
    font-size: 8.5pt;
    margin: 0 0 4px 0;
    color: #0f172a;
    text-transform: uppercase;
  }}
  .col-half ul {{
    margin: 0;
    padding-left: 14px;
    font-size: 8.4pt;
    color: #334155;
  }}
  .col-half li {{ margin-bottom: 2px; overflow-wrap: anywhere; }}
  .footer {{
    margin-top: 10px;
    padding-top: 6px;
    border-top: 1px solid #cbd5e1;
    font-size: 7.8pt;
    color: #475569;
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    justify-content: space-between;
  }}
</style>
</head>
<body>
  <div class="header">
    <div>
      <div class="kicker">Candidate Screening Report</div>
      <div class="cand-name">{html.escape(str(cand.get("name") or NOT_AVAILABLE))}</div>
      <div class="subline">
        {html.escape(str(report_data.get("role_title") or NOT_AVAILABLE))}
        &middot; {html.escape(str(report_data.get("site_name") or NOT_AVAILABLE))}
      </div>
      <div class="contact-line">
        Phone: {html.escape(str(cand.get("phone") or NOT_AVAILABLE))} |
        Email: {html.escape(str(cand.get("email") or NOT_AVAILABLE))} |
        Exp: {html.escape(str(cand.get("experience") or NOT_AVAILABLE))} |
        Screened: {html.escape(str(report_data.get("screened_at") or NOT_AVAILABLE))} ({html.escape(str(report_data.get("call_duration") or NOT_AVAILABLE))})
      </div>
    </div>
    <div class="rec-box">
      <div class="rec-label">Recommendation</div>
      <div class="rec-pill">{rec_text}</div>
    </div>
  </div>

  <h2>Executive Summary</h2>
  <p class="summary">{html.escape(str(report_data.get("executive_summary") or NOT_AVAILABLE))}</p>

  <h2>Requirement-Wise Screening Q&amp;A</h2>
  <table>
    <thead>
      <tr>
        <th>Requirement</th>
        <th>Status</th>
        <th>Candidate Response &amp; Evidence</th>
      </tr>
    </thead>
    <tbody>
      {req_rows}
    </tbody>
  </table>

  <div class="two-col">
    <div class="col-half">
      <h3>Verified Strengths</h3>
      <ul>{strength_items}</ul>
    </div>
    <div class="col-half">
      <h3>Concerns &amp; Follow-Up Questions</h3>
      <ul>{concern_items}</ul>
    </div>
  </div>

  <div class="footer">
    <span>Location: {html.escape(str(logistics.get("location") or NOT_AVAILABLE))}</span>
    <span>Availability: {html.escape(str(logistics.get("availability") or NOT_AVAILABLE))}</span>
    <span>Compensation / Shift Fit: {html.escape(str(logistics.get("compensation_shift_fit") or NOT_AVAILABLE))}</span>
    <span>Generated: {html.escape(str(meta.get("report_generated_at") or NOT_AVAILABLE))}</span>
    <span>Attempt Ref: {html.escape(str(meta.get("attempt_ref") or NOT_AVAILABLE))}</span>
  </div>
</body>
</html>"""


def render_report_pdf(report_data: Dict[str, Any]) -> bytes:
    """Renders the compact A4 PDF bytes using WeasyPrint."""
    import weasyprint

    html_doc = render_report_html(report_data)
    return weasyprint.HTML(string=html_doc).write_pdf()
