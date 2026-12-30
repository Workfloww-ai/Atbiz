import logging
import re
import time
from typing import Dict, Any, List, Optional, Tuple
from app.database import get_supabase
from app.config import settings
from app.services.resume_parser import ResumeParser, SUPPORTED_RESUME_EXTENSIONS
from app.services.gdrive_service import GoogleDriveService

logger = logging.getLogger(__name__)

class IngestionService:
    def __init__(self, tenant_id: Optional[str] = None):
        self.tenant_id = tenant_id or settings.DEFAULT_TENANT_ID
        self.supabase = get_supabase()

    def _normalize(self, s: str) -> str:
        return re.sub(r'[^a-zA-Z0-9]', '', s or '').lower()

    @staticmethod
    def _norm_full_name(first_name: Optional[str], last_name: Optional[str]) -> str:
        full = f"{first_name or ''} {last_name or ''}".strip()
        return re.sub(r'\s+', ' ', full).lower()

    @staticmethod
    def _normalize_phone_last10(phone: Optional[str]) -> Optional[str]:
        if not phone or phone.strip() == "+91-0000000000":
            return None
        raw_digits = re.sub(r'\D', '', phone)[-10:]
        if len(raw_digits) == 10 and not raw_digits.startswith("0000"):
            return raw_digits
        return None

    @staticmethod
    def _normalize_email(email: Optional[str]) -> Optional[str]:
        if not email or not email.strip():
            return None
        return email.strip().lower()

    def _find_duplicate_candidate_detailed(
        self,
        first_name: Optional[str],
        last_name: Optional[str],
        phone: Optional[str],
        email: Optional[str],
        name_is_low_confidence: bool = False,
        phone_is_unverified: bool = False,
        email_is_unverified: bool = False,
    ) -> Dict[str, Any]:
        """
        Check candidate duplicacy using (name, mobile, email) combination:
        - Mobile match: +4 (skipped if phone_is_unverified)
        - Email match: +4 (skipped if email_is_unverified)
        - Exact full name match: +2
        - Exact full name fallback (+2) when both mobile and email are missing
          (skipped if name_is_low_confidence).
        Returns dict with candidate, match_reason, matched_fields, matching_score.
        """
        norm_name = self._norm_full_name(first_name, last_name)
        has_real_name = bool(norm_name and norm_name != "candidate" and len(norm_name) >= 3)

        digits_10 = None if phone_is_unverified else self._normalize_phone_last10(phone)
        email_norm = None if email_is_unverified else self._normalize_email(email)

        select_cols = (
            "id, first_name, last_name, phone, email, location, last_qualification, "
            "experience_years, dob, raw_resume_text, drive_file_id, drive_folder_path, extracted_attributes"
        )
        phone_matches: List[Dict[str, Any]] = []
        email_matches: List[Dict[str, Any]] = []

        if digits_10:
            # Query by last 4 digits so formatted numbers (+91 98765 43210, 98765-43210) are still fetched,
            # then verify exact 10-digit match in Python.
            res = self.supabase.table("candidates")\
                .select(select_cols)\
                .eq("tenant_id", self.tenant_id)\
                .ilike("phone", f"%{digits_10[-4:]}%")\
                .execute()
            phone_matches = [
                r for r in (res.data or [])
                if self._normalize_phone_last10(r.get("phone")) == digits_10
            ]

        if email_norm:
            res = self.supabase.table("candidates")\
                .select(select_cols)\
                .eq("tenant_id", self.tenant_id)\
                .ilike("email", f"%{email_norm}%")\
                .execute()
            email_matches = [
                r for r in (res.data or [])
                if self._normalize_email(r.get("email")) == email_norm
            ]

        by_id: Dict[str, Dict[str, Any]] = {}
        for row in phone_matches + email_matches:
            by_id[row["id"]] = row

        if by_id:
            phone_ids = {r["id"] for r in phone_matches}
            email_ids = {r["id"] for r in email_matches}
            best_row = None
            best_score = -1
            best_reason = None
            best_fields: List[str] = []

            for cid, row in by_id.items():
                row_name = self._norm_full_name(row.get("first_name"), row.get("last_name"))
                name_match = has_real_name and (row_name == norm_name)
                p_match = cid in phone_ids
                e_match = cid in email_ids
                score = (4 if p_match else 0) + (4 if e_match else 0) + (2 if name_match else 0)
                if score > best_score:
                    best_score = score
                    best_row = row
                    parts = []
                    if name_match:
                        parts.append("name")
                    if p_match:
                        parts.append("mobile")
                    if e_match:
                        parts.append("email")
                    best_fields = parts
                    best_reason = "+".join(parts)

            return {
                "candidate": best_row,
                "match_reason": best_reason,
                "matched_fields": best_fields,
                "matching_score": best_score,
            }

        # Fallback: when both phone and email are missing, check exact name match so
        # partial/unparsed resumes for the same person don't create duplicate rows.
        # Low-confidence names (e.g. filename fallback) must NOT independently trigger merging.
        if not digits_10 and not email_norm and has_real_name and not name_is_low_confidence:
            name_res = self.supabase.table("candidates")\
                .select(select_cols)\
                .eq("tenant_id", self.tenant_id)\
                .ilike("first_name", (first_name or "").strip())\
                .execute()
            for row in (name_res.data or []):
                if self._norm_full_name(row.get("first_name"), row.get("last_name")) == norm_name:
                    return {
                        "candidate": row,
                        "match_reason": "name",
                        "matched_fields": ["name"],
                        "matching_score": 2,
                    }

        return {
            "candidate": None,
            "match_reason": None,
            "matched_fields": [],
            "matching_score": None,
        }

    def _find_duplicate_candidate(
        self,
        first_name: str,
        last_name: Optional[str],
        phone: Optional[str],
        email: Optional[str],
    ) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Backward-compatible wrapper returning (existing_candidate_row, match_reason)."""
        res = self._find_duplicate_candidate_detailed(first_name, last_name, phone, email)
        return res["candidate"], res["match_reason"]

    def _record_duplicate_audit_event(
        self,
        *,
        candidate_id: str,
        uploaded_file_id: str,
        matched_file_id: Optional[str],
        detection_type: str,
        matched_fields: List[str],
        matching_score: Optional[int],
        uploaded_file_name: Optional[str],
        matched_file_name: Optional[str],
        uploaded_folder_path: Optional[str],
        matched_folder_path: Optional[str],
        action_taken: str,
        fields_backfilled: Optional[List[str]] = None,
        fields_changed: Optional[Dict[str, Any]] = None,
        application_id: Optional[str] = None,
        application_created: bool = False,
    ) -> None:
        """Persist a file-level duplicate detection audit event (safe if table not yet migrated)."""
        try:
            self.supabase.table("duplicate_audit_events").insert({
                "tenant_id": self.tenant_id,
                "candidate_id": candidate_id,
                "uploaded_file_id": uploaded_file_id,
                "matched_file_id": matched_file_id,
                "detection_type": detection_type,
                "matched_fields": matched_fields,
                "matching_score": matching_score,
                "uploaded_file_name": uploaded_file_name,
                "matched_file_name": matched_file_name,
                "uploaded_folder_path": uploaded_folder_path,
                "matched_folder_path": matched_folder_path,
                "action_taken": action_taken,
                "fields_backfilled": fields_backfilled or [],
                "fields_changed": fields_changed or {},
                "application_id": application_id,
                "application_created": application_created,
            }).execute()
        except Exception as audit_err:
            print(f"Warning: could not persist duplicate_audit_events: {audit_err}")

    def _resolve_client_and_site(self, client_name: str, site_name: str) -> tuple[Optional[str], Optional[str]]:
        """Resolve client_id and site_id from folder names with fuzzy normalization."""
        if not hasattr(self, '_clients_cache') or not self._clients_cache:
            self._clients_cache = self.supabase.table("clients").select("id, code, name").eq("tenant_id", self.tenant_id).execute().data or []
        if not hasattr(self, '_sites_cache') or not self._sites_cache:
            self._sites_cache = self.supabase.table("client_sites").select("id, client_id, state, site_name, site_code").eq("tenant_id", self.tenant_id).execute().data or []

        c_norm = self._normalize(client_name)
        matched_client_id = None
        for c in self._clients_cache:
            c_name_norm = self._normalize(c["name"])
            c_code_norm = self._normalize(c["code"])
            if c_norm in c_name_norm or c_name_norm in c_norm or c_norm in c_code_norm:
                matched_client_id = c["id"]
                break

        matched_site_id = None
        if matched_client_id:
            s_norm = self._normalize(site_name)
            for s in self._sites_cache:
                if s["client_id"] == matched_client_id:
                    if (
                        s_norm == self._normalize(s["state"]) or
                        s_norm in self._normalize(s["site_name"]) or
                        s_norm in self._normalize(s["site_code"])
                    ):
                        matched_site_id = s["id"]
                        break

        return matched_client_id, matched_site_id

    def _record_candidate_location(self, candidate_id: str, file_data: Dict[str, Any], existing_attrs: Dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
        """
        Record location / folder where candidate was found.
        Keeps 1 candidate row in candidates table while ensuring application exists
        for (client_id, site_id) and locations_present is updated.
        """
        client_id, site_id = self._resolve_client_and_site(
            client_name=file_data["client_name"],
            site_name=file_data["site_name"]
        )

        locations = existing_attrs.get("locations_present") or []
        folder_path = file_data.get("folder_path")
        file_id = file_data.get("file_id")
        client_name = file_data.get("client_name")
        site_name = file_data.get("site_name")
        role_name = file_data.get("role_name")

        # Check if this exact path is already recorded
        existing_loc = next((l for l in locations if l.get("path") == folder_path), None)
        if not existing_loc:
            locations.append({
                "client_id": client_id,
                "site_id": site_id,
                "client_name": client_name,
                "site_name": site_name,
                "role_name": role_name,
                "path": folder_path,
                "file_id": file_id
            })
            existing_attrs["locations_present"] = locations

        if len(locations) > 1:
            flags = list(set(existing_attrs.get("flags", []) + ["multiple_locations", "already_present"]))
            existing_attrs["flags"] = flags

        # Ensure application exists in applications table for this site & role
        app_id: Optional[str] = None
        app_created = False
        if client_id and site_id:
            norm_role = (role_name or "").strip()
            existing_app = self.supabase.table("applications")\
                .select("id")\
                .eq("tenant_id", self.tenant_id)\
                .eq("candidate_id", candidate_id)\
                .eq("site_id", site_id)\
                .eq("role_name", norm_role)\
                .execute()

            if existing_app.data:
                app_id = existing_app.data[0]["id"]
            else:
                ins_app = self.supabase.table("applications").insert({
                    "tenant_id": self.tenant_id,
                    "candidate_id": candidate_id,
                    "client_id": client_id,
                    "site_id": site_id,
                    "role_name": norm_role,
                    "stage": "applied",
                    "status": "active"
                }).execute()
                app_created = True
                if ins_app.data:
                    app_id = ins_app.data[0]["id"]

        self._last_recorded_app = (app_id, app_created)

        # Update candidate extracted_attributes in Supabase
        self.supabase.table("candidates").update({
            "extracted_attributes": existing_attrs
        }).eq("id", candidate_id).execute()

        return client_id, site_id

    def _reprocess_existing_candidate(
        self,
        existing: Dict[str, Any],
        parsed: ParsedResume,
        file_data: Dict[str, Any],
        file_hash: str,
    ) -> Dict[str, Any]:
        """
        Re-process a candidate with a newly uploaded (e.g. clearer) resume without
        creating a duplicate record or overwriting recruiter-confirmed fields.
        """
        from datetime import datetime, timezone

        candidate_id = existing["id"]
        existing_attrs = dict(existing.get("extracted_attributes") or {})
        confirmed_fields = set(existing_attrs.get("recruiter_confirmed_fields") or [])
        existing_ft = dict(existing_attrs.get("field_tracking") or {})

        phone_ft = (parsed.field_tracking or {}).get("phone") or {}
        email_ft = (parsed.field_tracking or {}).get("email") or {}
        name_ft = (parsed.field_tracking or {}).get("name") or {}
        phone_is_unverified = bool(phone_ft.get("ocr_corrected")) or phone_ft.get("validation_status") == "unverified"
        email_is_unverified = email_ft.get("validation_status") == "unverified"
        name_is_low_confidence = (
            bool(name_ft.get("needs_manual_review"))
            or name_ft.get("source") == "filename_fallback"
            or name_ft.get("confidence") == "low"
        )

        patch_fields: Dict[str, Any] = {}
        fields_updated: List[str] = []

        if "first_name" not in confirmed_fields and parsed.first_name and parsed.first_name != "Candidate":
            if (existing.get("first_name") in (None, "", "Candidate") or not name_is_low_confidence):
                patch_fields["first_name"] = parsed.first_name
                fields_updated.append("first_name")
        if "last_name" not in confirmed_fields and parsed.last_name:
            if (not (existing.get("last_name") or "").strip() or not name_is_low_confidence):
                patch_fields["last_name"] = parsed.last_name
                fields_updated.append("last_name")
        if "phone" not in confirmed_fields and parsed.phone and parsed.phone != "+91-0000000000" and not phone_is_unverified:
            patch_fields["phone"] = parsed.phone
            fields_updated.append("phone")
        if "email" not in confirmed_fields and parsed.email and not email_is_unverified:
            patch_fields["email"] = parsed.email.strip()
            fields_updated.append("email")
        if "location" not in confirmed_fields and parsed.location:
            patch_fields["location"] = parsed.location
            fields_updated.append("location")
        if "last_qualification" not in confirmed_fields and parsed.last_qualification:
            patch_fields["last_qualification"] = parsed.last_qualification
            fields_updated.append("last_qualification")
        if "experience_years" not in confirmed_fields and parsed.experience_years is not None:
            patch_fields["experience_years"] = parsed.experience_years
            fields_updated.append("experience_years")
        if "dob" not in confirmed_fields and parsed.dob and re.match(r'^\d{4}-\d{2}-\d{2}$', parsed.dob):
            patch_fields["dob"] = parsed.dob
            fields_updated.append("dob")

        if parsed.raw_text:
            patch_fields["raw_resume_text"] = parsed.raw_text[:5000]

        new_attrs = dict(parsed.extracted_attributes or {})
        new_ft = dict(new_attrs.get("field_tracking") or {})
        for cf in confirmed_fields:
            if cf in existing_ft:
                new_ft[cf] = existing_ft[cf]
            elif cf in new_ft:
                new_ft[cf]["confirmed_by_recruiter"] = True
                new_ft[cf]["needs_manual_review"] = False

        merged_attrs = dict(existing_attrs)
        merged_attrs.update(new_attrs)
        merged_attrs["field_tracking"] = new_ft
        merged_attrs["recruiter_confirmed_fields"] = sorted(confirmed_fields)
        merged_attrs["file_hash"] = file_hash
        merged_attrs["reprocessed_at"] = datetime.now(timezone.utc).isoformat()

        if parsed.resume_status == "parsed":
            merged_attrs["resume_status"] = "parsed"
            merged_attrs.pop("unreadable_reason", None)
            merged_attrs.pop("recruiter_message", None)
            merged_attrs["flags"] = [
                f for f in (merged_attrs.get("flags") or [])
                if f not in ("resume_unreadable", "scanned_resume_needs_ocr") and not str(f).startswith("unreadable_reason:")
            ]
        else:
            merged_attrs["resume_status"] = parsed.resume_status
            merged_attrs["unreadable_reason"] = parsed.unreadable_reason
            merged_attrs["recruiter_message"] = parsed.recruiter_message

        patch_fields["extracted_attributes"] = merged_attrs
        patch_fields["updated_at"] = datetime.now(timezone.utc).isoformat()

        self.supabase.table("candidates").update(patch_fields).eq("id", candidate_id).execute()
        self._record_llm_usage_if_used(parsed, candidate_id=candidate_id, file_name=file_data.get("file_name"))

        try:
            self.supabase.table("candidate_files").upsert({
                "tenant_id": self.tenant_id,
                "candidate_id": candidate_id,
                "drive_file_id": file_data.get("file_id") or existing.get("drive_file_id"),
                "file_hash": file_hash,
                "file_name": file_data.get("file_name") or "",
                "folder_path": file_data.get("folder_path") or existing.get("drive_folder_path") or "",
                "parser_version": ResumeParser.PARSER_VERSION,
                "resume_status": parsed.resume_status,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }, on_conflict="tenant_id, drive_file_id").execute()
        except Exception:
            pass

        return {
            "status": "reprocessed",
            "flag": "reprocessed_clearer_copy" if parsed.resume_status == "parsed" else "resume_unreadable",
            "candidate_id": candidate_id,
            "fields_updated": fields_updated,
            "preserved_confirmed_fields": sorted(confirmed_fields),
            "resume_status": merged_attrs.get("resume_status"),
            "unreadable_reason": merged_attrs.get("unreadable_reason"),
            "recruiter_message": merged_attrs.get("recruiter_message"),
            "message": "Re-processed resume without creating a duplicate or overwriting recruiter-confirmed fields.",
        }

    @staticmethod
    def _llm_fallback_enabled() -> bool:
        try:
            from app.config import settings
            from app.services.llm_service import LLMService
            return bool(
                getattr(settings, "RESUME_LLM_FALLBACK_ENABLED", False)
                and LLMService.is_configured()
            )
        except Exception:
            return False

    def _record_llm_usage_if_used(
        self,
        parsed: ParsedResume,
        candidate_id: Optional[str] = None,
        file_name: Optional[str] = None,
    ) -> None:
        llm_meta = (parsed.extracted_attributes or {}).get("llm_fallback_meta")
        if not llm_meta:
            return
        try:
            from app.services.llm_service import LLMService
            LLMService.record_usage(
                supabase=self.supabase,
                tenant_id=self.tenant_id,
                llm_meta=llm_meta,
                candidate_id=candidate_id,
                file_name=file_name,
                operation="resume_fallback",
            )
        except Exception:
            pass

    @staticmethod
    def _norm_folder_path(path: Optional[str]) -> str:
        return re.sub(r'/+', '/', (path or '').strip().strip('/'))

    def _prefetch_known_files(self, page_size: int = 1000) -> Optional[Dict[str, Dict[str, Any]]]:
        """
        Paginated bulk prefetch of candidate_files for this tenant.
        Returns None if the prefetch fails so ingestion safely falls back to per-file processing.
        """
        known: Dict[str, Dict[str, Any]] = {}
        offset = 0
        try:
            while True:
                res = (
                    self.supabase.table("candidate_files")
                    .select(
                        "drive_file_id, file_hash, folder_path, parser_version, "
                        "resume_status, site_id, is_unresolved, candidates(extracted_attributes)"
                    )
                    .eq("tenant_id", self.tenant_id)
                    .order("id")
                    .range(offset, offset + page_size - 1)
                    .execute()
                )
                rows = res.data or []
                for row in rows:
                    drive_id = row.get("drive_file_id")
                    if not drive_id:
                        continue
                    cand_rel = row.get("candidates")
                    if isinstance(cand_rel, list):
                        cand_rel = cand_rel[0] if cand_rel else {}
                    cand_attrs = ((cand_rel or {}).get("extracted_attributes") or {})
                    known[drive_id] = {
                        "file_hash": (row.get("file_hash") or "").strip().lower(),
                        "folder_path": self._norm_folder_path(row.get("folder_path")),
                        "parser_version": row.get("parser_version"),
                        "resume_status": row.get("resume_status") or cand_attrs.get("resume_status"),
                        "site_id": row.get("site_id"),
                        "is_unresolved": bool(row.get("is_unresolved")),
                    }
                if len(rows) < page_size:
                    break
                offset += page_size
            return known
        except Exception as exc:
            logger.warning("[IngestionService] Prefetch failed (falling back to full processing): %s", exc)
            return None

    def _evaluate_skip_before_download(
        self,
        file_meta: Dict[str, Any],
        known_files: Optional[Dict[str, Dict[str, Any]]],
        force_reprocess: bool = False,
    ) -> Tuple[bool, str]:
        """Decide whether a Drive file can be skipped before downloading its bytes."""
        if force_reprocess:
            return False, "force_reprocess"
        if known_files is None:
            return False, "prefetch_failed"

        drive_id = file_meta.get("file_id")
        known = known_files.get(drive_id) if drive_id else None
        if not known:
            return False, "new_file"

        checksum = (file_meta.get("sha256_checksum") or "").strip().lower()
        if not checksum:
            return False, "missing_checksum"

        if not known.get("file_hash") or known["file_hash"] != checksum:
            return False, "hash_changed"

        if known.get("parser_version") != ResumeParser.PARSER_VERSION:
            return False, "parser_version_changed"

        curr_path = self._norm_folder_path(file_meta.get("folder_path"))
        if known.get("folder_path") != curr_path or known.get("is_unresolved") or not known.get("site_id"):
            return False, "folder_moved_or_unresolved"

        if known.get("resume_status") != "parsed":
            return False, "previous_status_not_parsed"

        return True, "unchanged_pre_download"

    @staticmethod
    def _percentile(values: List[float], pct: float) -> float:
        if not values:
            return 0.0
        sorted_vals = sorted(values)
        if len(sorted_vals) == 1:
            return round(sorted_vals[0], 2)
        idx = (len(sorted_vals) - 1) * (pct / 100.0)
        lo = int(idx)
        hi = min(lo + 1, len(sorted_vals) - 1)
        frac = idx - lo
        return round(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac, 2)

    @classmethod
    def _summarize_stage_timings(cls, stage_samples: Dict[str, List[float]]) -> Dict[str, Dict[str, Any]]:
        summary: Dict[str, Dict[str, Any]] = {}
        for stage, vals in stage_samples.items():
            if not vals:
                continue
            summary[stage] = {
                "count": len(vals),
                "p50_ms": cls._percentile(vals, 50.0),
                "p95_ms": cls._percentile(vals, 95.0),
                "total_ms": round(sum(vals), 2),
            }
        return summary

    @staticmethod
    def _build_timings(
        file_data: Dict[str, Any],
        parse_timings: Dict[str, float],
        parse_elapsed_ms: float,
        total_ingest_ms: float,
    ) -> Dict[str, float]:
        db_ms = max(0.0, total_ingest_ms - parse_elapsed_ms)
        download_ms = float(file_data.get("download_ms") or 0.0)
        timings_ms = {
            "download_ms": round(download_ms, 2),
            "text_extraction_ms": round(float(parse_timings.get("text_extraction_ms") or 0.0), 2),
            "ocr_ms": round(float(parse_timings.get("ocr_ms") or 0.0), 2),
            "llm_ms": round(float(parse_timings.get("llm_ms") or 0.0), 2),
            "db_ms": round(db_ms, 2),
            "total_ms": round(download_ms + total_ingest_ms, 2),
        }
        logger.info(
            "[IngestionTiming] file=%s download_ms=%.1f text_ms=%.1f ocr_ms=%.1f llm_ms=%.1f db_ms=%.1f total_ms=%.1f",
            file_data.get("file_name"),
            timings_ms["download_ms"],
            timings_ms["text_extraction_ms"],
            timings_ms["ocr_ms"],
            timings_ms["llm_ms"],
            timings_ms["db_ms"],
            timings_ms["total_ms"],
        )
        return timings_ms

    def ingest_single_file(self, file_data: Dict[str, Any], force_reprocess: bool = False) -> Dict[str, Any]:
        """Process and save one resume using atomic RPC or safe fallback with rename tracking."""
        import hashlib
        from datetime import datetime, timezone

        ingest_t0 = time.perf_counter()
        parse_timings: Dict[str, float] = {}
        parse_elapsed_ms = 0.0

        drive_file_id = file_data["file_id"]
        file_bytes = file_data.get("file_bytes")
        if file_bytes is None:
            return {
                "status": "error",
                "message": file_data.get("error") or "No file bytes downloaded",
                "file_name": file_data.get("file_name")
            }

        file_hash = hashlib.sha256(file_bytes).hexdigest()

        # Resolve client and site
        client_id, site_id = self._resolve_client_and_site(
            client_name=file_data["client_name"],
            site_name=file_data["site_name"]
        )

        # -------------------------------------------------------------
        # STEP 0: Explicit candidate re-upload (e.g. clearer copy for unreadable resume)
        # -------------------------------------------------------------
        target_candidate_id = file_data.get("candidate_id")
        if target_candidate_id:
            cand_res = self.supabase.table("candidates")\
                .select("id, first_name, last_name, email, phone, dob, location, last_qualification, experience_years, drive_file_id, drive_folder_path, raw_resume_text, extracted_attributes")\
                .eq("tenant_id", self.tenant_id)\
                .eq("id", target_candidate_id)\
                .limit(1)\
                .execute()
            if cand_res.data:
                parsed_re = ResumeParser.parse(
                    file_bytes=file_bytes,
                    file_name=file_data["file_name"],
                    fallback_site=file_data["site_name"],
                    enable_llm_fallback=self._llm_fallback_enabled(),
                )
                return self._reprocess_existing_candidate(
                    existing=cand_res.data[0],
                    parsed=parsed_re,
                    file_data=file_data,
                    file_hash=file_hash,
                )

        # -------------------------------------------------------------
        # STEP 1: Fast Check for Known Drive File (Rename / Move detection)
        # -------------------------------------------------------------
        # If this exact Drive File ID is already registered, check if its folder path
        # or location in Google Drive changed.
        existing_cf = None
        try:
            cf_res = self.supabase.table("candidate_files")\
                .select("id, candidate_id, folder_path, file_hash, client_id, site_id, role_name, parser_version, resume_status")\
                .eq("tenant_id", self.tenant_id)\
                .eq("drive_file_id", drive_file_id)\
                .execute()
            if cf_res.data:
                existing_cf = cf_res.data[0]
        except Exception:
            pass

        existing_cand = None
        if not existing_cf:
            try:
                c_res = self.supabase.table("candidates")\
                    .select("id, drive_folder_path, extracted_attributes")\
                    .eq("tenant_id", self.tenant_id)\
                    .eq("drive_file_id", drive_file_id)\
                    .execute()
                if c_res.data:
                    existing_cand = c_res.data[0]
            except Exception:
                pass

        if existing_cf or existing_cand:
            candidate_id = existing_cf["candidate_id"] if existing_cf else existing_cand["id"]
            old_path = (existing_cf.get("folder_path") if existing_cf else existing_cand.get("drive_folder_path")) or ""
            current_path = file_data["folder_path"]

            norm_old = (old_path or "").strip().strip("/").replace("//", "/")
            norm_curr = (current_path or "").strip().strip("/").replace("//", "/")

            # Has the folder path changed in Google Drive?
            if norm_old and norm_curr and norm_old != norm_curr:
                old_site_id = existing_cf.get("site_id") if existing_cf else None
                new_role = file_data.get("role_name")

                # 1. Update or upsert candidate_files
                try:
                    self.supabase.table("candidate_files").upsert({
                        "tenant_id": self.tenant_id,
                        "candidate_id": candidate_id,
                        "drive_file_id": drive_file_id,
                        "file_hash": file_hash,
                        "file_name": file_data["file_name"],
                        "folder_path": current_path,
                        "client_id": client_id,
                        "site_id": site_id,
                        "role_name": new_role,
                        "file_size_bytes": file_data.get("file_size_bytes") or len(file_bytes),
                        "is_unresolved": (site_id is None),
                        "updated_at": datetime.utcnow().isoformat()
                    }, on_conflict="tenant_id, drive_file_id").execute()
                except Exception as cf_err:
                    print(f"Error updating candidate_files on move: {cf_err}")

                # 2. Update candidates record & locations_present
                try:
                    cand_res = self.supabase.table("candidates").select("id, extracted_attributes").eq("id", candidate_id).execute()
                    attrs = (cand_res.data[0].get("extracted_attributes") if cand_res.data else {}) or {}
                    attrs["is_renamed"] = True
                    attrs["renamed_at"] = datetime.utcnow().isoformat()
                    attrs["previous_path"] = old_path
                    flags = list(set(attrs.get("flags", []) + ["renamed_in_drive", "already_present"]))
                    attrs["flags"] = flags

                    locs = attrs.get("locations_present") or []
                    updated_loc = False
                    for loc in locs:
                        loc_path_norm = (loc.get("path") or "").strip().strip("/").replace("//", "/")
                        if loc.get("file_id") == drive_file_id or (loc_path_norm and loc_path_norm == norm_old):
                            loc["client_id"] = client_id
                            loc["site_id"] = site_id
                            loc["client_name"] = file_data["client_name"]
                            loc["site_name"] = file_data["site_name"]
                            loc["role_name"] = new_role
                            loc["path"] = current_path
                            loc["file_id"] = drive_file_id
                            updated_loc = True
                            break
                    if not updated_loc:
                        locs.append({
                            "client_id": client_id,
                            "site_id": site_id,
                            "client_name": file_data["client_name"],
                            "site_name": file_data["site_name"],
                            "role_name": new_role,
                            "path": current_path,
                            "file_id": drive_file_id
                        })
                    attrs["locations_present"] = locs

                    self.supabase.table("candidates").update({
                        "drive_folder_path": current_path,
                        "extracted_attributes": attrs,
                        "updated_at": datetime.utcnow().isoformat()
                    }).eq("id", candidate_id).execute()
                except Exception as c_err:
                    print(f"Error updating candidate on move: {c_err}")

                # 3. Migrate application: clean up orphaned old site application only if still in 'applied' stage
                try:
                    new_role_norm = (new_role or "").strip()
                    if old_site_id and site_id and old_site_id != site_id:
                        other_files = self.supabase.table("candidate_files")\
                            .select("id")\
                            .eq("tenant_id", self.tenant_id)\
                            .eq("candidate_id", candidate_id)\
                            .eq("site_id", old_site_id)\
                            .neq("drive_file_id", drive_file_id)\
                            .execute().data or []
                        if not other_files:
                            self.supabase.table("applications")\
                                .delete()\
                                .eq("tenant_id", self.tenant_id)\
                                .eq("candidate_id", candidate_id)\
                                .eq("site_id", old_site_id)\
                                .eq("stage", "applied")\
                                .execute()

                    if client_id and site_id:
                        self.supabase.table("applications").upsert({
                            "tenant_id": self.tenant_id,
                            "candidate_id": candidate_id,
                            "client_id": client_id,
                            "site_id": site_id,
                            "role_name": new_role_norm,
                            "stage": "applied",
                            "status": "active"
                        }, on_conflict="tenant_id, candidate_id, client_id, site_id, role_name").execute()
                except Exception as app_err:
                    print(f"Error migrating application on move: {app_err}")

                self._record_duplicate_audit_event(
                    candidate_id=candidate_id,
                    uploaded_file_id=drive_file_id,
                    matched_file_id=drive_file_id,
                    detection_type="drive_file_id_match",
                    matched_fields=["drive_file_id"],
                    matching_score=None,
                    uploaded_file_name=file_data.get("file_name"),
                    matched_file_name=(old_path or "").split("/")[-1] if old_path else None,
                    uploaded_folder_path=current_path,
                    matched_folder_path=old_path,
                    action_taken="path_updated",
                )

                return {
                    "status": "renamed",
                    "flag": "already_present_renamed",
                    "detection_type": "drive_file_id_match",
                    "action_taken": "path_updated",
                    "message": f"Resume moved in Drive from '{old_path}' to '{current_path}'.",
                    "candidate_id": candidate_id
                }

            # If folder path is identical and file hash is different (e.g. clearer copy uploaded),
            # re-process in place without creating a duplicate or overwriting recruiter-confirmed fields.
            existing_hash = (
                existing_cf.get("file_hash")
                if existing_cf
                else (existing_cand.get("extracted_attributes") or {}).get("file_hash")
            )
            effective_force_reprocess = bool(force_reprocess or file_data.get("force_reprocess"))
            if (existing_hash and existing_hash != file_hash) or effective_force_reprocess:
                cand_full_res = self.supabase.table("candidates")\
                    .select("id, first_name, last_name, email, phone, dob, location, last_qualification, experience_years, drive_file_id, drive_folder_path, raw_resume_text, extracted_attributes")\
                    .eq("tenant_id", self.tenant_id)\
                    .eq("id", candidate_id)\
                    .limit(1)\
                    .execute()
                if cand_full_res.data:
                    re_t0 = time.perf_counter()
                    parsed_re = ResumeParser.parse(
                        file_bytes=file_bytes,
                        file_name=file_data["file_name"],
                        fallback_site=file_data["site_name"],
                        enable_llm_fallback=self._llm_fallback_enabled(),
                    )
                    re_parse_ms = (time.perf_counter() - re_t0) * 1000.0
                    re_res = self._reprocess_existing_candidate(
                        existing=cand_full_res.data[0],
                        parsed=parsed_re,
                        file_data=file_data,
                        file_hash=file_hash,
                    )
                    re_res["timings_ms"] = self._build_timings(
                        file_data,
                        dict(getattr(parsed_re, "timings_ms", None) or {}),
                        re_parse_ms,
                        (time.perf_counter() - ingest_t0) * 1000.0,
                    )
                    return re_res

            # If folder path is identical and file hash is identical, skip immediately
            # UNLESS the existing candidate still has a missing/placeholder phone (+91-0000000000),
            # or the file's parser_version/resume_status cannot be established as current.
            needs_reparse = False
            cand_attrs_check: Dict[str, Any] = {}
            if not existing_hash or existing_hash == file_hash:
                try:
                    cand_check = self.supabase.table("candidates")\
                        .select("id, phone, email, first_name, last_name, location, extracted_attributes")\
                        .eq("id", candidate_id)\
                        .limit(1)\
                        .execute()
                    if cand_check.data:
                        c_row = cand_check.data[0]
                        cand_attrs_check = c_row.get("extracted_attributes") or {}
                        if (c_row.get("phone") or "").strip() in ("", "+91-0000000000"):
                            needs_reparse = True
                except Exception:
                    pass

                if not needs_reparse and existing_cf:
                    cf_pv = existing_cf.get("parser_version")
                    cf_rs = existing_cf.get("resume_status")
                    if cf_pv is None or cf_rs is None:
                        # Only copy from candidates.extracted_attributes if this candidate has a single file
                        # and both parser_version and resume_status exist there; never invent current version.
                        orig_pv = cand_attrs_check.get("parser_version")
                        orig_rs = cand_attrs_check.get("resume_status")
                        single_file_for_cand = False
                        if orig_pv and orig_rs:
                            try:
                                sibling_res = self.supabase.table("candidate_files")\
                                    .select("id")\
                                    .eq("tenant_id", self.tenant_id)\
                                    .eq("candidate_id", candidate_id)\
                                    .limit(2)\
                                    .execute()
                                single_file_for_cand = len(sibling_res.data or []) == 1
                            except Exception:
                                single_file_for_cand = False

                        if single_file_for_cand:
                            cf_pv = cf_pv or orig_pv
                            cf_rs = cf_rs or orig_rs
                            cf_backfill: Dict[str, Any] = {
                                "parser_version": cf_pv,
                                "resume_status": cf_rs,
                                "updated_at": datetime.utcnow().isoformat(),
                            }
                            if not existing_hash:
                                cf_backfill["file_hash"] = file_hash
                            try:
                                self.supabase.table("candidate_files")\
                                    .update(cf_backfill)\
                                    .eq("id", existing_cf["id"])\
                                    .execute()
                            except Exception:
                                pass
                        else:
                            # Origin cannot be reliably established; leave NULL and reparse once.
                            needs_reparse = True

                    if not needs_reparse and (cf_pv != ResumeParser.PARSER_VERSION or cf_rs != "parsed"):
                        needs_reparse = True

                if not needs_reparse:
                    return {
                        "status": "skipped",
                        "flag": "already_present",
                        "message": "Already ingested (unchanged in Drive)",
                        "candidate_id": candidate_id
                    }

            if needs_reparse:
                cand_full_res = self.supabase.table("candidates")\
                    .select("id, first_name, last_name, email, phone, dob, location, last_qualification, experience_years, drive_file_id, drive_folder_path, raw_resume_text, extracted_attributes")\
                    .eq("tenant_id", self.tenant_id)\
                    .eq("id", candidate_id)\
                    .limit(1)\
                    .execute()
                re_t0 = time.perf_counter()
                parsed_re = ResumeParser.parse(
                    file_bytes=file_bytes,
                    file_name=file_data["file_name"],
                    fallback_site=file_data["site_name"],
                    enable_llm_fallback=self._llm_fallback_enabled(),
                )
                re_parse_ms = (time.perf_counter() - re_t0) * 1000.0
                if cand_full_res.data:
                    re_res = self._reprocess_existing_candidate(
                        existing=cand_full_res.data[0],
                        parsed=parsed_re,
                        file_data=file_data,
                        file_hash=file_hash,
                    )
                    re_res["timings_ms"] = self._build_timings(
                        file_data,
                        dict(getattr(parsed_re, "timings_ms", None) or {}),
                        re_parse_ms,
                        (time.perf_counter() - ingest_t0) * 1000.0,
                    )
                    return re_res
                re_updates: Dict[str, Any] = {}
                if parsed_re.phone and parsed_re.phone != "+91-0000000000":
                    re_updates["phone"] = parsed_re.phone
                if parsed_re.email:
                    re_updates["email"] = parsed_re.email
                if parsed_re.first_name and parsed_re.first_name != "Candidate":
                    re_updates["first_name"] = parsed_re.first_name
                    re_updates["last_name"] = parsed_re.last_name
                if parsed_re.location:
                    re_updates["location"] = parsed_re.location
                if parsed_re.raw_text:
                    re_updates["raw_resume_text"] = parsed_re.raw_text[:5000]
                if re_updates:
                    re_updates["updated_at"] = datetime.utcnow().isoformat()
                    self.supabase.table("candidates").update(re_updates).eq("id", candidate_id).execute()
                if existing_cf:
                    try:
                        self.supabase.table("candidate_files").update({
                            "parser_version": ResumeParser.PARSER_VERSION,
                            "resume_status": parsed_re.resume_status,
                            "updated_at": datetime.utcnow().isoformat(),
                        }).eq("id", existing_cf["id"]).execute()
                    except Exception:
                        pass
                return {
                    "status": "success" if re_updates.get("phone") else "skipped",
                    "flag": "reparsed_placeholder" if re_updates.get("phone") else "already_present",
                    "message": "Re-parsed previously unextracted contact details." if re_updates.get("phone") else "Already ingested (unchanged in Drive)",
                    "candidate_id": candidate_id
                }

        # -------------------------------------------------------------
        # STEP 2: Parse Resume Content (Only for new or content-modified files)
        # -------------------------------------------------------------
        parse_t0 = time.perf_counter()
        parsed = ResumeParser.parse(
            file_bytes=file_bytes,
            file_name=file_data["file_name"],
            fallback_site=file_data["site_name"],
            enable_llm_fallback=self._llm_fallback_enabled(),
        )
        parse_elapsed_ms = (time.perf_counter() - parse_t0) * 1000.0
        parse_timings = dict(getattr(parsed, "timings_ms", None) or {})

        # Try atomic Postgres RPC first (Migration 05)
        try:
            cand_attrs = parsed.extracted_attributes or {}
            cand_attrs["file_hash"] = file_hash
            cand_attrs["ingested_at"] = datetime.utcnow().isoformat()
            if not site_id:
                cand_attrs.setdefault("flags", []).append("unresolved_site_folder")
                cand_attrs["unresolved_folder_path"] = file_data["folder_path"]

            phone_ft_rpc = (parsed.field_tracking or {}).get("phone") or {}
            email_ft_rpc = (parsed.field_tracking or {}).get("email") or {}
            phone_unverified_rpc = bool(phone_ft_rpc.get("ocr_corrected")) or phone_ft_rpc.get("validation_status") == "unverified"
            email_unverified_rpc = email_ft_rpc.get("validation_status") == "unverified"

            candidate_payload = {
                "first_name": parsed.first_name,
                "last_name": parsed.last_name,
                "email": None if email_unverified_rpc else parsed.email,
                "phone": None if phone_unverified_rpc else parsed.phone,
                "dob": parsed.dob if (parsed.dob and re.match(r'^\d{4}-\d{2}-\d{2}$', parsed.dob)) else None,
                "location": parsed.location,
                "last_qualification": parsed.last_qualification,
                "experience_years": parsed.experience_years,
                "raw_resume_text": parsed.raw_text[:5000],
                "extracted_attributes": cand_attrs
            }

            file_payload = {
                "drive_file_id": drive_file_id,
                "file_hash": file_hash,
                "file_name": file_data["file_name"],
                "folder_path": file_data["folder_path"],
                "client_id": client_id,
                "site_id": site_id,
                "role_name": file_data["role_name"],
                "file_size_bytes": file_data.get("file_size_bytes") or len(file_bytes),
                "mime_type": cand_attrs.get("mime_type"),
                "parser_version": ResumeParser.PARSER_VERSION,
                "resume_status": parsed.resume_status,
            }

            app_payload = {
                "stage": "applied",
                "status": "active",
                "role_name": (file_data.get("role_name") or "").strip(),
            } if (client_id and site_id) else None
            task_payload = {
                "module_id": "screening",
                "title": f"Screen Candidate: {parsed.first_name} {parsed.last_name or ''} ({file_data['role_name']})",
                "description": f"Extracted from Google Drive folder: {file_data['folder_path']}",
                "priority": "medium"
            } if (client_id and site_id) else None

            rpc_res = self.supabase.rpc("ingest_candidate_atomic", {
                "p_tenant_id": self.tenant_id,
                "p_candidate": candidate_payload,
                "p_file": file_payload,
                "p_application": app_payload,
                "p_task": task_payload
            }).execute()

            data = rpc_res.data or {}
            if data.get("candidate_id"):
                self._record_llm_usage_if_used(
                    parsed,
                    candidate_id=data.get("candidate_id"),
                    file_name=file_data.get("file_name"),
                )
            if data.get("file_already_known") and not data.get("application_created"):
                return {
                    "status": "skipped",
                    "flag": "already_present",
                    "detection_type": data.get("detection_type") or "drive_file_id_match",
                    "matched_fields": data.get("matched_fields") or ["drive_file_id"],
                    "action_taken": data.get("action_taken") or "skipped",
                    "message": "Already ingested (Google Drive File ID match)",
                    "candidate_id": data.get("candidate_id")
                }
            elif data.get("is_existing_candidate"):
                det_type = data.get("detection_type") or "identity_match"
                status_val = "duplicate_content" if det_type == "file_hash_match" else "duplicate_identity"
                flag_val = "duplicate_file_already_present" if det_type == "file_hash_match" else "person_already_present"
                return {
                    "status": status_val,
                    "flag": flag_val,
                    "detection_type": det_type,
                    "matched_fields": data.get("matched_fields") or [],
                    "matching_score": data.get("matching_score"),
                    "fields_backfilled": data.get("fields_backfilled") or [],
                    "fields_changed": data.get("fields_changed") or {},
                    "matched_file_id": data.get("matched_file_id"),
                    "matched_file_name": data.get("matched_file_name"),
                    "matched_folder_path": data.get("matched_folder_path"),
                    "action_taken": data.get("action_taken") or "existing_candidate_updated",
                    "message": f"Matched existing candidate ({det_type}). Recorded application and file.",
                    "candidate_id": data.get("candidate_id"),
                    "application_id": data.get("application_id"),
                    "application_created": data.get("application_created"),
                }
            else:
                timings_ms = self._build_timings(
                    file_data,
                    parse_timings,
                    parse_elapsed_ms,
                    (time.perf_counter() - ingest_t0) * 1000.0,
                )
                return {
                    "status": "success",
                    "candidate_id": data.get("candidate_id"),
                    "application_id": data.get("application_id"),
                    "name": f"{parsed.first_name} {parsed.last_name or ''}".strip(),
                    "client_resolved": client_id is not None,
                    "site_resolved": site_id is not None,
                    "timings_ms": timings_ms,
                }
        except Exception as rpc_err:
            # Fallback to direct table queries if RPC is not yet registered in schema cache
            pass

        # -------------------------------------------------------------
        # FALLBACK: Direct table operations (Pre-Migration 05)
        # -------------------------------------------------------------
        # CHECK 1: File ID match (Rename in Google Drive check)
        existing_by_drive_id = self.supabase.table("candidates")\
            .select("id, first_name, last_name, drive_folder_path, extracted_attributes")\
            .eq("tenant_id", self.tenant_id)\
            .eq("drive_file_id", drive_file_id)\
            .execute()

        if existing_by_drive_id.data:
            existing = existing_by_drive_id.data[0]
            old_path = existing.get("drive_folder_path")
            current_path = file_data["folder_path"]

            norm_old = (old_path or "").strip().strip("/").replace("//", "/")
            norm_curr = (current_path or "").strip().strip("/").replace("//", "/")

            if norm_old and norm_curr and norm_old != norm_curr:
                attrs = existing.get("extracted_attributes") or {}
                attrs["is_renamed"] = True
                attrs["renamed_at"] = datetime.utcnow().isoformat()
                attrs["previous_path"] = old_path
                flags = list(set(attrs.get("flags", []) + ["renamed_in_drive", "already_present"]))
                attrs["flags"] = flags

                self.supabase.table("candidates").update({
                    "drive_folder_path": current_path,
                    "extracted_attributes": attrs
                }).eq("id", existing["id"]).execute()

                self._record_duplicate_audit_event(
                    candidate_id=existing["id"],
                    uploaded_file_id=drive_file_id,
                    matched_file_id=drive_file_id,
                    detection_type="drive_file_id_match",
                    matched_fields=["drive_file_id"],
                    matching_score=None,
                    uploaded_file_name=file_data.get("file_name"),
                    matched_file_name=(old_path or "").split("/")[-1] if old_path else None,
                    uploaded_folder_path=current_path,
                    matched_folder_path=old_path,
                    action_taken="path_updated",
                )

                return {
                    "status": "renamed",
                    "flag": "already_present_renamed",
                    "detection_type": "drive_file_id_match",
                    "action_taken": "path_updated",
                    "message": f"Resume was renamed in Google Drive from '{old_path}' to '{current_path}'.",
                    "candidate_id": existing["id"],
                    "candidate_name": f"{existing['first_name']} {existing.get('last_name') or ''}".strip()
                }

            return {
                "status": "skipped",
                "flag": "already_present",
                "detection_type": "drive_file_id_match",
                "action_taken": "skipped",
                "message": "Already ingested (Google Drive File ID match)",
                "candidate_id": existing["id"]
            }

        # -------------------------------------------------------------
        # CHECK 2: File Content Hash (Exact duplicate PDF file uploaded)
        # -------------------------------------------------------------
        existing_by_hash = self.supabase.table("candidates")\
            .select("id, first_name, last_name, drive_file_id, drive_folder_path, extracted_attributes")\
            .eq("tenant_id", self.tenant_id)\
            .contains("extracted_attributes", {"file_hash": file_hash})\
            .execute()

        if existing_by_hash.data:
            existing = existing_by_hash.data[0]
            attrs = existing.get("extracted_attributes") or {}
            flags = list(set(attrs.get("flags", []) + ["duplicate_resume_uploaded", "already_present"]))
            attrs["flags"] = flags
            dup_files = attrs.get("duplicate_files") or []
            curr_path = file_data["folder_path"]
            if curr_path not in dup_files and curr_path != existing.get("drive_folder_path"):
                dup_files.append(curr_path)
            attrs["duplicate_files"] = dup_files

            # Record location & ensure application exists for this site
            self._last_recorded_app = (None, False)
            c_id_rec, s_id_rec = self._record_candidate_location(existing["id"], file_data, attrs)
            app_id_rec, app_created_rec = self._last_recorded_app

            try:
                self.supabase.table("candidate_files").upsert({
                    "tenant_id": self.tenant_id,
                    "candidate_id": existing["id"],
                    "drive_file_id": drive_file_id,
                    "file_hash": file_hash,
                    "file_name": file_data.get("file_name") or drive_file_id,
                    "folder_path": curr_path,
                    "client_id": c_id_rec,
                    "site_id": s_id_rec,
                    "role_name": (file_data.get("role_name") or "").strip() or None,
                    "is_unresolved": (s_id_rec is None),
                    "parser_version": ResumeParser.PARSER_VERSION,
                    "resume_status": parsed.resume_status,
                    "updated_at": datetime.utcnow().isoformat()
                }, on_conflict="tenant_id, drive_file_id").execute()
            except Exception:
                pass

            matched_path = existing.get("drive_folder_path")
            matched_name = matched_path.split("/")[-1] if matched_path else None
            self._record_duplicate_audit_event(
                candidate_id=existing["id"],
                uploaded_file_id=drive_file_id,
                matched_file_id=existing.get("drive_file_id"),
                detection_type="file_hash_match",
                matched_fields=["file_hash"],
                matching_score=None,
                uploaded_file_name=file_data.get("file_name"),
                matched_file_name=matched_name,
                uploaded_folder_path=curr_path,
                matched_folder_path=matched_path,
                action_taken="duplicate_content_detected",
                application_id=app_id_rec,
                application_created=app_created_rec,
            )

            return {
                "status": "duplicate_content",
                "flag": "duplicate_file_already_present",
                "detection_type": "file_hash_match",
                "matched_fields": ["file_hash"],
                "action_taken": "duplicate_content_detected",
                "application_id": app_id_rec,
                "application_created": app_created_rec,
                "message": f"Exact duplicate resume file already exists for {existing['first_name']} {existing.get('last_name') or ''} (Path: {matched_path}). Recorded location and application.",
                "candidate_id": existing["id"]
            }

        # -------------------------------------------------------------
        # Parse Resume Content
        # -------------------------------------------------------------
        parsed = ResumeParser.parse(
            file_bytes=file_bytes,
            file_name=file_data["file_name"],
            fallback_site=file_data["site_name"],
            enable_llm_fallback=self._llm_fallback_enabled(),
        )

        # -------------------------------------------------------------
        # CHECK 3: Candidate Identity Match (Name + Mobile + Email combination)
        # -------------------------------------------------------------
        phone_ft = (parsed.field_tracking or {}).get("phone") or {}
        email_ft = (parsed.field_tracking or {}).get("email") or {}
        name_ft = (parsed.field_tracking or {}).get("name") or {}
        phone_is_unverified = bool(phone_ft.get("ocr_corrected")) or phone_ft.get("validation_status") == "unverified"
        email_is_unverified = email_ft.get("validation_status") == "unverified"
        name_is_low_confidence = (
            bool(name_ft.get("needs_manual_review"))
            or name_ft.get("source") == "filename_fallback"
            or name_ft.get("confidence") == "low"
        )

        match_detail = self._find_duplicate_candidate_detailed(
            first_name=parsed.first_name,
            last_name=parsed.last_name,
            phone=parsed.phone,
            email=parsed.email,
            name_is_low_confidence=name_is_low_confidence,
            phone_is_unverified=phone_is_unverified,
            email_is_unverified=email_is_unverified,
        )
        existing = match_detail["candidate"]
        match_reason = match_detail["match_reason"]
        if existing:
            attrs = dict(existing.get("extracted_attributes") or {})
            confirmed_fields = set(attrs.get("recruiter_confirmed_fields") or [])
            if attrs.get("resume_status") == "resume_unreadable" and parsed.resume_status == "parsed":
                return self._reprocess_existing_candidate(
                    existing=existing,
                    parsed=parsed,
                    file_data=file_data,
                    file_hash=file_hash,
                )

            flags = list(set(attrs.get("flags", []) + ["duplicate_resume_uploaded", "already_present"]))
            attrs["flags"] = flags
            dup_files = attrs.get("duplicate_files") or []
            curr_path = file_data["folder_path"]
            if curr_path not in dup_files and curr_path != existing.get("drive_folder_path"):
                dup_files.append(curr_path)
            attrs["duplicate_files"] = dup_files

            # Backfill missing fields on existing candidate without overwriting valid/confirmed existing info
            # and without using low-confidence / unverified OCR values.
            patch_fields: Dict[str, Any] = {}
            fields_backfilled: List[str] = []
            fields_changed: Dict[str, Any] = {}

            existing_phone = (existing.get("phone") or "").strip()
            existing_phone_10 = self._normalize_phone_last10(existing_phone)
            parsed_phone_10 = self._normalize_phone_last10(parsed.phone)
            if "phone" not in confirmed_fields and (not existing_phone or existing_phone == "+91-0000000000") and parsed_phone_10 and not phone_is_unverified:
                patch_fields["phone"] = parsed.phone
                fields_backfilled.append("phone")
            elif parsed_phone_10 and existing_phone_10 and parsed_phone_10 != existing_phone_10 and not phone_is_unverified:
                fields_changed["phone"] = {"existing": existing_phone, "uploaded": parsed.phone}

            existing_email_norm = self._normalize_email(existing.get("email"))
            parsed_email_norm = self._normalize_email(parsed.email)
            if "email" not in confirmed_fields and not existing_email_norm and parsed_email_norm and not email_is_unverified:
                patch_fields["email"] = parsed.email.strip()
                fields_backfilled.append("email")
            elif parsed_email_norm and existing_email_norm and parsed_email_norm != existing_email_norm and not email_is_unverified:
                fields_changed["email"] = {"existing": existing.get("email"), "uploaded": parsed.email.strip()}

            if "first_name" not in confirmed_fields and (not existing.get("first_name") or existing.get("first_name") == "Candidate") and parsed.first_name and parsed.first_name != "Candidate" and not name_is_low_confidence:
                patch_fields["first_name"] = parsed.first_name
                fields_backfilled.append("first_name")
            if "last_name" not in confirmed_fields and not (existing.get("last_name") or "").strip() and parsed.last_name and not name_is_low_confidence:
                patch_fields["last_name"] = parsed.last_name
                fields_backfilled.append("last_name")
            if "location" not in confirmed_fields and not (existing.get("location") or "").strip() and parsed.location:
                patch_fields["location"] = parsed.location
                fields_backfilled.append("location")
            if "last_qualification" not in confirmed_fields and not (existing.get("last_qualification") or "").strip() and parsed.last_qualification:
                patch_fields["last_qualification"] = parsed.last_qualification
                fields_backfilled.append("last_qualification")
            if "experience_years" not in confirmed_fields and existing.get("experience_years") is None and parsed.experience_years is not None:
                patch_fields["experience_years"] = parsed.experience_years
                fields_backfilled.append("experience_years")
            if "dob" not in confirmed_fields and not existing.get("dob") and parsed.dob and re.match(r'^\d{4}-\d{2}-\d{2}$', parsed.dob):
                patch_fields["dob"] = parsed.dob
                fields_backfilled.append("dob")
            if not (existing.get("raw_resume_text") or "").strip() and parsed.raw_text:
                patch_fields["raw_resume_text"] = parsed.raw_text[:5000]
                fields_backfilled.append("raw_resume_text")

            if patch_fields:
                patch_fields["updated_at"] = datetime.utcnow().isoformat()
                self.supabase.table("candidates").update(patch_fields).eq("id", existing["id"]).execute()

            # Record location & ensure application exists for this site
            self._last_recorded_app = (None, False)
            c_id_rec, s_id_rec = self._record_candidate_location(existing["id"], file_data, attrs)
            app_id_rec, app_created_rec = self._last_recorded_app

            try:
                self.supabase.table("candidate_files").upsert({
                    "tenant_id": self.tenant_id,
                    "candidate_id": existing["id"],
                    "drive_file_id": drive_file_id,
                    "file_hash": file_hash,
                    "file_name": file_data.get("file_name") or drive_file_id,
                    "folder_path": curr_path,
                    "client_id": c_id_rec,
                    "site_id": s_id_rec,
                    "role_name": (file_data.get("role_name") or "").strip() or None,
                    "is_unresolved": (s_id_rec is None),
                    "parser_version": ResumeParser.PARSER_VERSION,
                    "resume_status": parsed.resume_status,
                    "updated_at": datetime.utcnow().isoformat()
                }, on_conflict="tenant_id, drive_file_id").execute()
            except Exception:
                pass

            action_taken = "existing_candidate_updated" if fields_backfilled else ("application_created" if app_created_rec else "existing_candidate_matched")
            matched_path = existing.get("drive_folder_path")
            matched_name = matched_path.split("/")[-1] if matched_path else None

            self._record_duplicate_audit_event(
                candidate_id=existing["id"],
                uploaded_file_id=drive_file_id,
                matched_file_id=existing.get("drive_file_id"),
                detection_type="identity_match",
                matched_fields=match_detail["matched_fields"],
                matching_score=match_detail["matching_score"],
                uploaded_file_name=file_data.get("file_name"),
                matched_file_name=matched_name,
                uploaded_folder_path=curr_path,
                matched_folder_path=matched_path,
                action_taken=action_taken,
                fields_backfilled=fields_backfilled,
                fields_changed=fields_changed,
                application_id=app_id_rec,
                application_created=app_created_rec,
            )

            return {
                "status": "duplicate_identity",
                "flag": "person_already_present",
                "detection_type": "identity_match",
                "matched_fields": match_detail["matched_fields"],
                "matching_score": match_detail["matching_score"],
                "fields_backfilled": fields_backfilled,
                "fields_changed": fields_changed,
                "matched_file_id": existing.get("drive_file_id"),
                "matched_file_name": matched_name,
                "matched_folder_path": matched_path,
                "action_taken": action_taken,
                "application_id": app_id_rec,
                "application_created": app_created_rec,
                "message": f"Candidate matched existing record ({match_reason}) as {existing['first_name']} {existing.get('last_name') or ''}. Recorded location and application.",
                "candidate_id": existing["id"]
            }

        # -------------------------------------------------------------
        # NEW CANDIDATE: Insert into Database
        # -------------------------------------------------------------
        client_id, site_id = self._resolve_client_and_site(
            client_name=file_data["client_name"],
            site_name=file_data["site_name"]
        )

        attrs = parsed.extracted_attributes or {}
        attrs["file_hash"] = file_hash
        attrs["ingested_at"] = datetime.utcnow().isoformat()

        candidate_payload = {
            "tenant_id": self.tenant_id,
            "first_name": parsed.first_name or "Candidate",
            "last_name": parsed.last_name,
            "email": parsed.email,
            "phone": parsed.phone or "+91-0000000000",
            "dob": parsed.dob if (parsed.dob and re.match(r'^\d{4}-\d{2}-\d{2}$', parsed.dob)) else None,
            "location": parsed.location,
            "last_qualification": parsed.last_qualification,
            "experience_years": parsed.experience_years,
            "drive_file_id": drive_file_id,
            "drive_folder_path": file_data["folder_path"],
            "raw_resume_text": parsed.raw_text[:5000],
            "extracted_attributes": attrs
        }

        cand_res = self.supabase.table("candidates").insert(candidate_payload).execute()
        if not cand_res.data:
            raise RuntimeError("Failed to insert candidate record")

        candidate_id = cand_res.data[0]["id"]
        self._record_llm_usage_if_used(parsed, candidate_id=candidate_id, file_name=file_data.get("file_name"))

        # Insert Application
        application_id = None
        if client_id and site_id:
            app_payload = {
                "tenant_id": self.tenant_id,
                "candidate_id": candidate_id,
                "client_id": client_id,
                "site_id": site_id,
                "role_name": (file_data.get("role_name") or "").strip(),
                "stage": "applied",
                "status": "active"
            }
            app_res = self.supabase.table("applications").insert(app_payload).execute()
            if app_res.data:
                application_id = app_res.data[0]["id"]

            task_payload = {
                "tenant_id": self.tenant_id,
                "client_id": client_id,
                "site_id": site_id,
                "module_id": "screening",
                "title": f"Screen Candidate: {parsed.first_name} {parsed.last_name or ''} ({file_data['role_name']})",
                "description": f"Extracted from Google Drive folder: {file_data['folder_path']}",
                "related_entity_type": "candidate",
                "related_entity_id": candidate_id,
                "priority": "medium",
                "status": "pending"
            }
            self.supabase.table("work_tasks").insert(task_payload).execute()

        candidate_name = f"{parsed.first_name or ''} {parsed.last_name or ''}".strip() or "Candidate"
        role_name = (file_data.get("role_name") or "").strip() or "the applied"
        wa_notification = self._notify_candidate_resume_synced(
            candidate_id=candidate_id,
            application_id=application_id,
            candidate_name=candidate_name,
            role_name=role_name,
            phone=parsed.phone,
        )

        return {
            "status": "success",
            "candidate_id": candidate_id,
            "application_id": application_id,
            "name": candidate_name,
            "client_resolved": client_id is not None,
            "site_resolved": site_id is not None,
            "whatsapp_notification": wa_notification,
        }

    def _notify_candidate_resume_synced(
        self,
        candidate_id: str,
        application_id: Optional[str],
        candidate_name: str,
        role_name: str,
        phone: Optional[str],
    ) -> Dict[str, Any]:
        """
        Send a per-tenant Dovesoft WhatsApp template notification when a new resume
        is synced into the resume desk. Never raises into Drive ingestion.
        """
        from datetime import datetime, timezone
        from app.services.whatsapp_service import WhatsAppService

        digits = re.sub(r"\D", "", str(phone or ""))
        if len(digits) < 10 or digits.endswith("0000000000"):
            return {"status": "skipped_invalid_phone"}

        try:
            wa = WhatsAppService(tenant_id=self.tenant_id)
            cfg = wa.get_tenant_dovesoft_config()
            if not cfg or not cfg.get("auto_notify_on_resume_sync") or not cfg.get("template_name"):
                return {"status": "skipped_unconfigured"}

            log_id: Optional[str] = None
            try:
                log_res = self.supabase.table("whatsapp_notification_logs").insert({
                    "tenant_id": self.tenant_id,
                    "candidate_id": candidate_id,
                    "application_id": application_id,
                    "event_type": "resume_synced_screening",
                    "recipient_phone": digits,
                    "waba_number": cfg.get("waba_number"),
                    "template_name": cfg.get("template_name"),
                    "role_name": role_name,
                    "status": "pending",
                }).execute()
                if log_res.data:
                    log_id = log_res.data[0].get("id")
            except Exception as log_err:
                err_lower = str(log_err).lower()
                if "duplicate" in err_lower or "unique" in err_lower or "23505" in err_lower:
                    return {"status": "skipped_duplicate"}
                # If migration 46 is not yet applied, proceed without blocking notification

            send_res = wa.send_template_message(
                to_phone=digits,
                template_name=cfg["template_name"],
                body_params=[candidate_name, role_name],
                language_code=cfg.get("template_language") or "en",
            )

            if log_id:
                final_status = "sent" if send_res.get("status") == "sent" else "failed"
                patch: Dict[str, Any] = {
                    "status": final_status,
                    "provider_response": send_res.get("response"),
                    "error_message": send_res.get("error"),
                }
                if final_status == "sent":
                    patch["sent_at"] = datetime.now(timezone.utc).isoformat()
                try:
                    self.supabase.table("whatsapp_notification_logs").update(patch).eq("id", log_id).execute()
                except Exception:
                    pass

            return send_res
        except Exception as e:
            logger.warning("Resume sync WhatsApp notification failed for candidate %s: %s", candidate_id, e)
            return {"status": "failed", "error": str(e)}

    def reconcile_unresolved_candidates(self) -> int:
        """
        Re-attempts resolution for previously unmapped folders (site_id IS NULL).
        Creates the application and screening task if client and site can now be resolved.
        """
        reconciled_count = 0
        try:
            res = self.supabase.table("candidate_files")\
                .select("id, candidate_id, folder_path, file_name, role_name")\
                .eq("tenant_id", self.tenant_id)\
                .eq("is_unresolved", True)\
                .execute()
            unresolved = res.data or []
            for item in unresolved:
                folder_path = item.get("folder_path") or ""
                parts = [p.strip() for p in folder_path.strip("/").split("/") if p.strip()]
                if len(parts) >= 2:
                    client_name = parts[0]
                    site_name = parts[1]
                    role_name = parts[2] if len(parts) >= 3 else item.get("role_name", "General")
                    c_id, s_id = self._resolve_client_and_site(client_name, site_name)
                    if c_id and s_id:
                        self.supabase.table("candidate_files").update({
                            "client_id": c_id,
                            "site_id": s_id,
                            "role_name": role_name,
                            "is_unresolved": False
                        }).eq("id", item["id"]).execute()

                        # Ensure application exists per role
                        self.supabase.table("applications").upsert({
                            "tenant_id": self.tenant_id,
                            "candidate_id": item["candidate_id"],
                            "client_id": c_id,
                            "site_id": s_id,
                            "role_name": (role_name or "").strip(),
                            "stage": "applied",
                            "status": "active"
                        }, on_conflict="tenant_id, candidate_id, client_id, site_id, role_name").execute()

                        reconciled_count += 1
        except Exception:
            pass
        return reconciled_count

    def prune_deleted_drive_items(self, metadata: Dict[str, Any]) -> Dict[str, int]:
        """
        Detects folders and files deleted in Google Drive and removes them from the database:
        1. Identifies candidate_files whose drive_file_id is no longer in active_file_ids.
        2. Deletes those files from candidate_files.
        3. For candidates with multiple locations, removes the deleted location and cleans up
           applications for deleted sites.
        4. For candidates with no remaining active files in Drive, deletes the candidate record
           (cascading to applications and cleaning tasks).
        5. Persists the active drive_tree hierarchy to tenant settings so /meta/tree reflects
           only active Drive folders.
        """
        from datetime import datetime, timezone

        active_file_ids = set(metadata.get("active_file_ids") or [])
        active_folder_paths = set(metadata.get("active_folder_paths") or [])
        hierarchy = metadata.get("hierarchy") or {}

        deleted_files_count = 0
        deleted_candidates_count = 0

        try:
            # 1. Fetch all candidate files
            cf_res = self.supabase.table("candidate_files")\
                .select("id, candidate_id, drive_file_id, folder_path, client_id, site_id, role_name")\
                .eq("tenant_id", self.tenant_id)\
                .execute()
            candidate_files = cf_res.data or []

            # 2. Fetch all candidates
            c_res = self.supabase.table("candidates")\
                .select("id, drive_file_id, drive_folder_path, extracted_attributes")\
                .eq("tenant_id", self.tenant_id)\
                .execute()
            candidates_by_id = {c["id"]: c for c in (c_res.data or [])}

            # 3. Track which files were deleted from Drive
            deleted_files_by_candidate: Dict[str, List[Dict[str, Any]]] = {}

            for cf in candidate_files:
                file_id = cf.get("drive_file_id")
                if not file_id:
                    continue
                # If file_id is not among active_file_ids found in Drive
                if file_id not in active_file_ids:
                    deleted_files_by_candidate.setdefault(cf["candidate_id"], []).append(cf)

            # Also check candidates table directly for files without candidate_files entry
            cf_known_file_ids = {cf.get("drive_file_id") for cf in candidate_files if cf.get("drive_file_id")}
            for cand_id, cand in candidates_by_id.items():
                c_file_id = cand.get("drive_file_id")
                if c_file_id and c_file_id not in cf_known_file_ids:
                    if c_file_id not in active_file_ids:
                        deleted_files_by_candidate.setdefault(cand_id, []).append({
                            "id": None,
                            "candidate_id": cand_id,
                            "drive_file_id": c_file_id,
                            "folder_path": cand.get("drive_folder_path"),
                            "client_id": None,
                            "site_id": None
                        })

            # 4. Process deletions
            for cand_id, del_files in deleted_files_by_candidate.items():
                deleted_files_count += len(del_files)

                # Delete the rows from candidate_files
                del_cf_ids = [f["id"] for f in del_files if f.get("id")]
                if del_cf_ids:
                    try:
                        self.supabase.table("candidate_files").delete().in_("id", del_cf_ids).execute()
                    except Exception as e:
                        print(f"Error deleting candidate_files: {e}")

                # Check remaining active files for this candidate in memory (avoids N+1 query)
                rem_files = [
                    f for f in candidate_files
                    if f.get("candidate_id") == cand_id and f.get("drive_file_id") in active_file_ids
                ]

                if not rem_files:
                    # Candidate has NO remaining active files in Google Drive -> DELETE candidate
                    try:
                        self.supabase.table("work_tasks")\
                            .delete()\
                            .eq("tenant_id", self.tenant_id)\
                            .eq("related_entity_type", "candidate")\
                            .eq("related_entity_id", cand_id)\
                            .execute()
                    except Exception:
                        pass

                    try:
                        self.supabase.table("candidates")\
                            .delete()\
                            .eq("tenant_id", self.tenant_id)\
                            .eq("id", cand_id)\
                            .execute()
                        deleted_candidates_count += 1
                    except Exception as e:
                        print(f"Error deleting candidate {cand_id}: {e}")
                else:
                    # Candidate still has remaining files at other locations
                    cand = candidates_by_id.get(cand_id) or {}
                    attrs = (cand.get("extracted_attributes") or {}).copy()
                    locs = attrs.get("locations_present") or []
                    del_file_ids = {f["drive_file_id"] for f in del_files}
                    del_paths = {f["folder_path"] for f in del_files}

                    new_locs = [
                        l for l in locs
                        if l.get("file_id") not in del_file_ids and l.get("path") not in del_paths
                    ]
                    attrs["locations_present"] = new_locs
                    if len(new_locs) <= 1:
                        attrs["flags"] = [
                            flag for flag in attrs.get("flags", [])
                            if flag not in ("multiple_locations", "already_present")
                        ]

                    # Clean up applications for sites where candidate has no remaining files
                    for df in del_files:
                        old_site_id = df.get("site_id")
                        if old_site_id:
                            site_still_active = any(rf.get("site_id") == old_site_id for rf in rem_files)
                            if not site_still_active:
                                try:
                                    self.supabase.table("applications")\
                                        .delete()\
                                        .eq("tenant_id", self.tenant_id)\
                                        .eq("candidate_id", cand_id)\
                                        .eq("site_id", old_site_id)\
                                        .execute()
                                except Exception:
                                    pass

                    # Point primary drive_file_id and drive_folder_path to remaining file
                    primary_file = rem_files[0]
                    try:
                        self.supabase.table("candidates").update({
                            "drive_file_id": primary_file.get("drive_file_id"),
                            "drive_folder_path": primary_file.get("folder_path"),
                            "extracted_attributes": attrs,
                            "updated_at": datetime.now(timezone.utc).isoformat()
                        }).eq("id", cand_id).execute()
                    except Exception as e:
                        print(f"Error updating candidate on partial folder prune: {e}")

            # 5. Persist active drive_tree hierarchy in tenant settings
            t_res = self.supabase.table("tenants").select("settings").eq("id", self.tenant_id).execute()
            t_settings = (t_res.data[0].get("settings") if t_res.data else {}) or {}
            t_settings["drive_tree"] = hierarchy
            t_settings["drive_tree_updated_at"] = datetime.now(timezone.utc).isoformat()
            self.supabase.table("tenants").update({"settings": t_settings}).eq("id", self.tenant_id).execute()

        except Exception as prune_err:
            print(f"Error in prune_deleted_drive_items: {prune_err}")

        return {
            "deleted_from_drive": deleted_files_count,
            "deleted_candidates": deleted_candidates_count
        }

    def record_change_event(
        self,
        event_type: str,
        drive_file_id: str,
        candidate_id: Optional[str] = None,
        file_name: Optional[str] = None,
        folder_path: Optional[str] = None,
        previous_path: Optional[str] = None,
        client_name: Optional[str] = None,
        site_name: Optional[str] = None,
        role_name: Optional[str] = None,
    ) -> None:
        """Best-effort records a Drive change event for live dashboard flagging."""
        try:
            self.supabase.table("drive_change_events").insert({
                "tenant_id": self.tenant_id,
                "event_type": event_type,
                "candidate_id": candidate_id,
                "drive_file_id": drive_file_id,
                "file_name": file_name,
                "folder_path": folder_path,
                "previous_path": previous_path,
                "client_name": client_name,
                "site_name": site_name,
                "role_name": role_name,
            }).execute()
        except Exception as ev_err:
            print(f"Warning: could not record drive_change_event ({event_type}): {ev_err}")

    def _delete_single_drive_file(self, drive_file_id: str) -> Dict[str, int]:
        """Removes a single deleted/trashed Drive file from candidate_files and cleans up orphaned candidates."""
        from datetime import datetime, timezone

        cf_res = self.supabase.table("candidate_files")\
            .select("id, candidate_id, file_name, folder_path, site_id, role_name")\
            .eq("tenant_id", self.tenant_id)\
            .eq("drive_file_id", drive_file_id)\
            .execute()
        cf_rows = cf_res.data or []
        if not cf_rows:
            return {"deleted_from_drive": 0, "deleted_candidates": 0}

        deleted_candidates = 0
        for cf in cf_rows:
            cand_id = cf.get("candidate_id")
            self.supabase.table("candidate_files").delete().eq("id", cf["id"]).execute()

            rem_res = self.supabase.table("candidate_files")\
                .select("id, drive_file_id, folder_path, site_id")\
                .eq("tenant_id", self.tenant_id)\
                .eq("candidate_id", cand_id)\
                .execute()
            rem_files = rem_res.data or []

            if not rem_files:
                self.supabase.table("candidates").delete().eq("id", cand_id).execute()
                deleted_candidates += 1
                self.record_change_event(
                    event_type="deleted",
                    drive_file_id=drive_file_id,
                    candidate_id=None,
                    file_name=cf.get("file_name"),
                    folder_path=cf.get("folder_path"),
                    role_name=cf.get("role_name"),
                )
            else:
                cand_res = self.supabase.table("candidates").select("id, extracted_attributes").eq("id", cand_id).execute()
                attrs = ((cand_res.data[0].get("extracted_attributes") if cand_res.data else {}) or {}).copy()
                locs = attrs.get("locations_present") or []
                attrs["locations_present"] = [
                    l for l in locs
                    if l.get("file_id") != drive_file_id and l.get("path") != cf.get("folder_path")
                ]
                primary_file = rem_files[0]
                self.supabase.table("candidates").update({
                    "drive_file_id": primary_file.get("drive_file_id"),
                    "drive_folder_path": primary_file.get("folder_path"),
                    "extracted_attributes": attrs,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }).eq("id", cand_id).execute()
                self.record_change_event(
                    event_type="deleted",
                    drive_file_id=drive_file_id,
                    candidate_id=cand_id,
                    file_name=cf.get("file_name"),
                    folder_path=cf.get("folder_path"),
                    role_name=cf.get("role_name"),
                )

        return {"deleted_from_drive": len(cf_rows), "deleted_candidates": deleted_candidates}

    def run_gdrive_delta_sync(
        self,
        page_token: str,
        root_folder_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Processes only Google Drive changes since page_token and records dashboard change events."""
        from datetime import datetime

        gdrive = GoogleDriveService()
        delta = gdrive.list_changes(page_token)
        changes = delta.get("changes") or []
        new_token = delta.get("new_start_page_token") or page_token

        stats: Dict[str, Any] = {
            "total_scanned": 0,
            "newly_ingested": 0,
            "skipped_duplicates": 0,
            "renamed_in_drive": 0,
            "unchanged_files": 0,
            "deleted_from_drive": 0,
            "deleted_candidates": 0,
            "synced_at": datetime.utcnow().isoformat() + "Z",
            "errors": [],
        }

        for ch in changes:
            file_id = ch.get("fileId")
            file_meta = ch.get("file") or {}
            if not file_id:
                continue

            if ch.get("removed") or file_meta.get("trashed"):
                del_res = self._delete_single_drive_file(file_id)
                stats["deleted_from_drive"] += del_res["deleted_from_drive"]
                stats["deleted_candidates"] += del_res["deleted_candidates"]
                continue

            fname = (file_meta.get("name") or "").lower()
            mime = file_meta.get("mimeType") or ""
            if mime == "application/vnd.google-apps.folder":
                continue

            is_gdoc = mime == "application/vnd.google-apps.document"
            if not (fname.endswith(SUPPORTED_RESUME_EXTENSIONS) or is_gdoc):
                continue

            hierarchy = gdrive.resolve_file_hierarchy(file_meta, root_folder_id=root_folder_id)
            if not hierarchy:
                # If it was previously tracked and moved outside root/staging, prune it
                del_res = self._delete_single_drive_file(file_id)
                stats["deleted_from_drive"] += del_res["deleted_from_drive"]
                stats["deleted_candidates"] += del_res["deleted_candidates"]
                continue

            stats["total_scanned"] += 1
            f_display_name = file_meta.get("name") or file_id
            if is_gdoc and not f_display_name.lower().endswith((".docx", ".doc", ".pdf")):
                f_display_name = f"{f_display_name}.docx"
            folder_path = f"/{hierarchy['client_name']}/{hierarchy['site_name']}/{hierarchy['role_name']}/{f_display_name}"

            try:
                file_bytes = gdrive.download_file_bytes(file_id, mime_type=mime)
                file_item = {
                    "file_id": file_id,
                    "file_name": f_display_name,
                    "client_name": hierarchy["client_name"],
                    "site_name": hierarchy["site_name"],
                    "role_name": hierarchy["role_name"],
                    "folder_path": folder_path,
                    "file_bytes": file_bytes,
                    "web_link": file_meta.get("webViewLink"),
                    "file_size_bytes": len(file_bytes),
                }
                res = self.ingest_single_file(file_item)
                st = res.get("status")
                if st == "success":
                    stats["newly_ingested"] += 1
                    self.record_change_event(
                        event_type="added",
                        drive_file_id=file_id,
                        candidate_id=res.get("candidate_id"),
                        file_name=f_display_name,
                        folder_path=folder_path,
                        client_name=hierarchy["client_name"],
                        site_name=hierarchy["site_name"],
                        role_name=hierarchy["role_name"],
                    )
                elif st == "renamed":
                    stats["renamed_in_drive"] += 1
                    self.record_change_event(
                        event_type="edited",
                        drive_file_id=file_id,
                        candidate_id=res.get("candidate_id"),
                        file_name=f_display_name,
                        folder_path=folder_path,
                        previous_path=res.get("old_path"),
                        client_name=hierarchy["client_name"],
                        site_name=hierarchy["site_name"],
                        role_name=hierarchy["role_name"],
                    )
                elif st in ("duplicate_content", "duplicate_identity"):
                    stats["skipped_duplicates"] += 1
                elif st == "skipped":
                    stats["unchanged_files"] += 1
            except Exception as e:
                stats["errors"].append({"file": f_display_name, "path": folder_path, "error": str(e)})

        return {"stats": stats, "new_start_page_token": new_token}

    def _save_drive_page_token(self, page_token: str) -> None:
        """Persists the latest Drive page_token for this tenant in gdrive_watch_state."""
        from datetime import datetime, timezone

        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            existing = (
                self.supabase.table("gdrive_watch_state")
                .select("tenant_id")
                .eq("tenant_id", self.tenant_id)
                .execute()
            )
            if existing.data:
                self.supabase.table("gdrive_watch_state").update(
                    {"page_token": page_token, "updated_at": now_iso}
                ).eq("tenant_id", self.tenant_id).execute()
            else:
                self.supabase.table("gdrive_watch_state").insert(
                    {"tenant_id": self.tenant_id, "page_token": page_token, "updated_at": now_iso}
                ).execute()
        except Exception:
            pass

    def run_gdrive_sync_delta_first(
        self,
        root_folder_id: Optional[str] = None,
        force_full: bool = False,
        force_reprocess: bool = False,
    ) -> Dict[str, Any]:
        """
        Runs delta sync using the saved Drive page_token from the last sync so only
        changes after the last sync are processed. Falls back to a full crawl on the
        first run, when force_full=True, or if the saved page_token is rejected.
        """
        page_token: Optional[str] = None
        if not force_full:
            try:
                res = (
                    self.supabase.table("gdrive_watch_state")
                    .select("page_token")
                    .eq("tenant_id", self.tenant_id)
                    .execute()
                )
                page_token = ((res.data or [None])[0] or {}).get("page_token")
            except Exception:
                page_token = None

        if page_token:
            try:
                out = self.run_gdrive_delta_sync(
                    page_token=page_token,
                    root_folder_id=root_folder_id,
                )
                stats = out.get("stats") or {}
                new_token = out.get("new_start_page_token")
                # Only advance page_token when all changed files succeeded so failed items are retried
                if new_token and not stats.get("errors"):
                    self._save_drive_page_token(new_token)
                stats["sync_mode"] = "delta"
                return stats
            except Exception as e:
                print(f"[IngestionService] Delta sync failed (falling back to full sync): {e}")

        # Full sync path: capture startPageToken before crawling so changes during crawl are caught next time
        start_token: Optional[str] = None
        try:
            start_token = GoogleDriveService().get_start_page_token()
        except Exception:
            start_token = None

        stats = self.run_gdrive_sync(
            root_folder_id=root_folder_id,
            force_reprocess=force_reprocess,
        )
        stats["sync_mode"] = "full"

        if start_token:
            self._save_drive_page_token(start_token)

        return stats

    def run_gdrive_sync(
        self,
        root_folder_id: Optional[str] = None,
        force_reprocess: bool = False,
    ) -> Dict[str, Any]:
        """Crawl Google Drive and ingest all resumes with duplicate and deletion tracking."""
        from datetime import datetime, timezone

        # 1. Run auto-reconciliation on any unmapped files from previous runs
        reconciled = self.reconcile_unresolved_candidates()

        known_files = None if force_reprocess else self._prefetch_known_files()
        gdrive = GoogleDriveService()
        stage_samples: Dict[str, List[float]] = {
            "download": [],
            "text_extraction": [],
            "ocr": [],
            "llm": [],
            "db": [],
            "total": [],
        }
        skip_reasons: Dict[str, int] = {}
        stats = {
            "total_scanned": 0,
            "newly_ingested": 0,
            "reprocessed_files": 0,
            "skipped_duplicates": 0,
            "renamed_in_drive": 0,
            "unchanged_files": 0,
            "skipped_pre_download": 0,
            "skip_reasons": skip_reasons,
            "force_reprocess": force_reprocess,
            "deleted_from_drive": 0,
            "deleted_candidates": 0,
            "reconciled_files": reconciled,
            "synced_at": datetime.utcnow().isoformat() + "Z",
            "errors": []
        }

        def _skip_predicate(meta: Dict[str, Any]) -> Tuple[bool, str]:
            return self._evaluate_skip_before_download(
                meta,
                known_files,
                force_reprocess=force_reprocess,
            )

        for file_item in gdrive.crawl_resumes(root_folder_id, skip_check_fn=_skip_predicate):
            stats["total_scanned"] += 1
            reason = file_item.get("skip_reason")
            if reason:
                skip_reasons[reason] = skip_reasons.get(reason, 0) + 1

            if file_item.get("skip_download"):
                stats["unchanged_files"] += 1
                stats["skipped_pre_download"] += 1
                continue

            try:
                res = self.ingest_single_file(file_item, force_reprocess=force_reprocess)
                timings = res.get("timings_ms")
                if timings:
                    stage_samples["download"].append(float(timings.get("download_ms") or 0.0))
                    stage_samples["text_extraction"].append(float(timings.get("text_extraction_ms") or 0.0))
                    stage_samples["ocr"].append(float(timings.get("ocr_ms") or 0.0))
                    stage_samples["llm"].append(float(timings.get("llm_ms") or 0.0))
                    stage_samples["db"].append(float(timings.get("db_ms") or 0.0))
                    stage_samples["total"].append(float(timings.get("total_ms") or 0.0))
                if res["status"] == "success":
                    stats["newly_ingested"] += 1
                elif res["status"] == "reprocessed":
                    stats["reprocessed_files"] += 1
                elif res["status"] == "renamed":
                    stats["renamed_in_drive"] += 1
                elif res["status"] in ("duplicate_content", "duplicate_identity"):
                    stats["skipped_duplicates"] += 1
                elif res["status"] == "skipped":
                    stats["unchanged_files"] = stats.get("unchanged_files", 0) + 1
            except Exception as e:
                stats["errors"].append({
                    "file": file_item["file_name"],
                    "path": file_item["folder_path"],
                    "error": str(e)
                })

        stats["stage_timings_ms"] = self._summarize_stage_timings(stage_samples)
        if stats["stage_timings_ms"]:
            logger.info("[IngestionSyncSummary] stage_timings_ms=%s skip_reasons=%s", stats["stage_timings_ms"], skip_reasons)

        # 2. Prune files/candidates deleted from Google Drive
        if getattr(gdrive, "last_crawl_metadata", {}).get("completed"):
            prune_stats = self.prune_deleted_drive_items(gdrive.last_crawl_metadata)
            stats["deleted_from_drive"] = prune_stats.get("deleted_from_drive", 0)
            stats["deleted_candidates"] = prune_stats.get("deleted_candidates", 0)

        return stats

    def run_local_sync(self, local_path: str, force_reprocess: bool = False) -> Dict[str, Any]:
        """Test crawler using a local directory with the same folder hierarchy."""
        import hashlib
        from datetime import datetime

        wall_t0 = time.perf_counter()
        known_files = None if force_reprocess else self._prefetch_known_files()
        stage_samples: Dict[str, List[float]] = {
            "download": [],
            "text_extraction": [],
            "ocr": [],
            "llm": [],
            "db": [],
            "total": [],
        }
        skip_reasons: Dict[str, int] = {}
        stats: Dict[str, Any] = {
            "total_scanned": 0,
            "newly_ingested": 0,
            "reprocessed_files": 0,
            "skipped_duplicates": 0,
            "unchanged_files": 0,
            "skipped_pre_download": 0,
            "skip_reasons": skip_reasons,
            "force_reprocess": force_reprocess,
            "deleted_from_drive": 0,
            "deleted_candidates": 0,
            "synced_at": datetime.utcnow().isoformat() + "Z",
            "errors": []
        }

        for file_item in GoogleDriveService.crawl_local_directory(local_path):
            stats["total_scanned"] += 1
            file_bytes = file_item.get("file_bytes")
            sha = hashlib.sha256(file_bytes).hexdigest() if file_bytes is not None else None
            meta = {
                "file_id": file_item.get("file_id"),
                "folder_path": file_item.get("folder_path"),
                "sha256_checksum": sha,
            }
            should_skip, reason = self._evaluate_skip_before_download(
                meta,
                known_files,
                force_reprocess=force_reprocess,
            )
            skip_reasons[reason] = skip_reasons.get(reason, 0) + 1
            if should_skip:
                stats["unchanged_files"] += 1
                stats["skipped_pre_download"] += 1
                continue

            try:
                res = self.ingest_single_file(file_item, force_reprocess=force_reprocess)
                timings = res.get("timings_ms")
                if timings:
                    stage_samples["download"].append(float(timings.get("download_ms") or 0.0))
                    stage_samples["text_extraction"].append(float(timings.get("text_extraction_ms") or 0.0))
                    stage_samples["ocr"].append(float(timings.get("ocr_ms") or 0.0))
                    stage_samples["llm"].append(float(timings.get("llm_ms") or 0.0))
                    stage_samples["db"].append(float(timings.get("db_ms") or 0.0))
                    stage_samples["total"].append(float(timings.get("total_ms") or 0.0))
                if res["status"] == "success":
                    stats["newly_ingested"] += 1
                elif res["status"] == "reprocessed":
                    stats["reprocessed_files"] += 1
                elif res["status"] in ("duplicate_content", "duplicate_identity"):
                    stats["skipped_duplicates"] += 1
                elif res["status"] == "skipped":
                    stats["unchanged_files"] += 1
            except Exception as e:
                stats["errors"].append({
                    "file": file_item["file_name"],
                    "path": file_item["folder_path"],
                    "error": str(e)
                })

        stats["total_wall_ms"] = round((time.perf_counter() - wall_t0) * 1000.0, 2)
        stats["stage_timings_ms"] = self._summarize_stage_timings(stage_samples)
        if stats["stage_timings_ms"]:
            logger.info("[LocalIngestionSummary] total_wall_ms=%.1f stage_timings_ms=%s skip_reasons=%s", stats["total_wall_ms"], stats["stage_timings_ms"], skip_reasons)

        # Prune deleted items from local sync test
        if getattr(GoogleDriveService, "last_crawl_metadata", {}).get("completed"):
            prune_stats = self.prune_deleted_drive_items(GoogleDriveService.last_crawl_metadata)
            stats["deleted_from_drive"] = prune_stats.get("deleted_from_drive", 0)
            stats["deleted_candidates"] = prune_stats.get("deleted_candidates", 0)

        return stats

    def provision_drive_folders(self, root_folder_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Creates or verifies the complete folder structure in Google Drive based on the database:
        [Atbiz Root] -> [Client] -> [Site / State] -> [Role]
        """
        gdrive = GoogleDriveService()
        root_id = root_folder_id or settings.GOOGLE_DRIVE_ROOT_FOLDER_ID
        if not root_id:
            raise ValueError("GOOGLE_DRIVE_ROOT_FOLDER_ID is required in .env or request body.")

        clients_res = self.supabase.table("clients")\
            .select("id, code, name")\
            .eq("tenant_id", self.tenant_id)\
            .execute()
        clients = clients_res.data or []

        total_roles_created = 0
        tree = {}

        for client in clients:
            client_folder_name = client["code"] or client["name"]
            client_folder_id = gdrive.get_or_create_folder(client_folder_name, root_id)
            tree[client_folder_name] = {}

            # Sites under client
            sites_res = self.supabase.table("client_sites")\
                .select("id, state, site_name, site_code")\
                .eq("tenant_id", self.tenant_id)\
                .eq("client_id", client["id"])\
                .execute()
            sites = sites_res.data or []

            # Roles/Designations under client
            desig_res = self.supabase.table("designations")\
                .select("id, title")\
                .eq("tenant_id", self.tenant_id)\
                .eq("client_id", client["id"])\
                .execute()
            roles = desig_res.data or []

            for site in sites:
                site_folder_name = site["state"] or site["site_name"]
                site_folder_id = gdrive.get_or_create_folder(site_folder_name, client_folder_id)
                tree[client_folder_name][site_folder_name] = []

                for role in roles:
                    role_folder_name = role["title"]
                    gdrive.get_or_create_folder(role_folder_name, site_folder_id)
                    tree[client_folder_name][site_folder_name].append(role_folder_name)
                    total_roles_created += 1

        return {
            "status": "success",
            "message": "Google Drive folder hierarchy verified/provisioned successfully.",
            "total_role_folders": total_roles_created,
            "hierarchy": tree
        }
