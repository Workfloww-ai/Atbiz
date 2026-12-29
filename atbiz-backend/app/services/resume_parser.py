import re
import io
import os
import time
import difflib
import logging
import shutil
import statistics
import subprocess
import zipfile
from typing import Optional, Dict, Any, Tuple, List
import numpy as np
from pydantic import BaseModel, Field
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError, PdfReadError
from docx import Document
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

logger = logging.getLogger(__name__)

try:
    import pymupdf  # PyMuPDF (fitz)
except ImportError:
    pymupdf = None

try:
    import pdfplumber
except ImportError:
    pdfplumber = None

SUPPORTED_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif")
SUPPORTED_RESUME_EXTENSIONS = (".pdf", ".docx", ".doc") + SUPPORTED_IMAGE_EXTENSIONS

_IMAGE_MIME_MAP = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
}

class ParsedResume(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    dob: Optional[str] = None
    location: Optional[str] = None
    last_qualification: Optional[str] = None
    qualifications: List[str] = Field(default_factory=list)
    skills: List[str] = Field(default_factory=list)
    experience_years: Optional[float] = None
    raw_text: str = ""
    extracted_attributes: Dict[str, Any] = Field(default_factory=dict)
    field_tracking: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    needs_manual_review: bool = False
    is_password_protected: bool = False
    is_corrupt: bool = False
    resume_status: str = "parsed"
    unreadable_reason: Optional[str] = None
    recruiter_message: Optional[str] = None
    confidence: str = "high"
    confidence_score: float = 1.0
    timings_ms: Dict[str, float] = Field(default_factory=dict, exclude=True)

    def to_json_dict(self) -> Dict[str, Any]:
        """Return a consistent, deterministic JSON representation of all extracted fields."""
        full_name = (
            f"{self.first_name or ''} {self.last_name or ''}".strip()
            if self.first_name
            else None
        )
        normalized_phone = None if (not self.phone or self.phone == "+91-0000000000") else self.phone
        return {
            "candidate": {
                "first_name": self.first_name,
                "last_name": self.last_name,
                "full_name": full_name,
                "phone": normalized_phone,
                "all_phones": self.extracted_attributes.get("all_phones", []),
                "email": self.email,
                "all_emails": self.extracted_attributes.get("all_emails", []),
                "dob": self.dob,
                "location": self.location,
                "qualification": self.last_qualification,
                "qualifications": self.qualifications,
                "skills": self.skills,
                "experience_years": self.experience_years,
            },
            "parser_version": self.extracted_attributes.get("parser_version", ResumeParser.PARSER_VERSION),
            "field_tracking": self.field_tracking,
            "needs_manual_review": self.needs_manual_review,
            "resume_status": self.resume_status,
            "unreadable_reason": self.unreadable_reason,
            "recruiter_message": self.recruiter_message,
            "confidence": self.confidence,
            "confidence_score": self.confidence_score,
            "flags": self.extracted_attributes.get("flags", []),
        }

class ResumeParser:
    PARSER_VERSION = "2.1.0"

    DEFAULT_QUALITY_THRESHOLDS: Dict[str, Any] = {
        "min_image_width": 250,
        "min_image_height": 250,
        "min_image_pixels": 80000,
        "min_mean_brightness": 45.0,
        "min_p95_brightness": 90.0,
        "min_blur_laplacian_var": 35.0,
        "max_edge_cut_ratio": 0.28,
        "min_readable_alpha_words": 8,
        "min_readable_alnum_ratio": 0.50,
    }

    @classmethod
    def get_quality_thresholds(cls, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        thresholds = dict(cls.DEFAULT_QUALITY_THRESHOLDS)
        try:
            from app.config import settings
            if hasattr(settings, "get_resume_quality_thresholds"):
                thresholds.update(settings.get_resume_quality_thresholds())
        except Exception:
            pass
        if overrides:
            thresholds.update(overrides)
        return thresholds

    # Provisional scoring thresholds for layout-aware name extraction.
    # Tune on a broader labelled dataset before locking.
    NAME_SCORING_CONFIG: Dict[str, float] = {
        "explicit_label_bonus": 10.0,        # provisional
        "large_font_ratio": 1.25,            # provisional
        "large_font_bonus": 6.0,             # provisional
        "top_page_bonus": 3.0,               # provisional
        "email_token_bonus": 5.0,            # provisional
        "signature_bonus": 4.0,              # provisional
        "stacked_bonus": 1.0,                # provisional
        "repeated_occurrence_bonus": 3.0,    # provisional
        "nearby_contact_bonus": 3.0,         # provisional
        "filename_fallback_bonus": 2.0,      # provisional
        "min_winning_score": 8.0,            # provisional
        "min_margin": 3.0,                   # provisional
        "max_stacked_line_gap_ratio": 2.0,   # provisional
        "max_stacked_x_diff_ratio": 1.2,     # provisional
        "max_stacked_h_diff_ratio": 0.25,    # provisional
        "require_supporting_evidence": True, # provisional: require label, email match, signature, or repeat
    }
    @staticmethod
    def validate_file_type(file_bytes: bytes, file_name: str) -> Tuple[bool, str]:
        """
        Validate file authenticity using magic bytes and archive structure.
        Returns (is_valid, detected_type).
        """
        fname = file_name.lower()
        if fname.endswith(".pdf"):
            if file_bytes.startswith(b"%PDF-"):
                return True, "application/pdf"
            return False, "invalid_pdf_magic_bytes"

        if fname.endswith(".docx"):
            if not file_bytes.startswith(b"PK\x03\x04"):
                return False, "invalid_zip_header"
            try:
                with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                    names = zf.namelist()
                    if "word/document.xml" in names:
                        return True, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                    return False, "zip_not_a_valid_docx"
            except Exception:
                return False, "corrupted_docx_archive"

        if fname.endswith(".doc"):
            if file_bytes.startswith(b"\xd0\xcf\x11\xe0"):
                return True, "application/msword"
            return False, "invalid_doc_header"

        for ext, mime in _IMAGE_MIME_MAP.items():
            if fname.endswith(ext):
                try:
                    with Image.open(io.BytesIO(file_bytes)) as img:
                        img.verify()
                    return True, mime
                except Exception:
                    return False, "invalid_image_bytes"

        return False, "unsupported_extension"

    @staticmethod
    def _find_tesseract_bin() -> Optional[str]:
        """Locate tesseract binary across PATH and standard Homebrew/Linux locations."""
        for candidate in (
            shutil.which("tesseract"),
            "/opt/homebrew/bin/tesseract",
            "/usr/local/bin/tesseract",
            "/usr/bin/tesseract",
        ):
            if candidate and os.path.isfile(candidate):
                return candidate
        return None

    @staticmethod
    def _run_tesseract_pil(tesseract_bin: str, pil_img: Image.Image, psm: str = "3", timeout: int = 15) -> str:
        """Encode a PIL image as PNG and run Tesseract OCR."""
        try:
            buf = io.BytesIO()
            pil_img.save(buf, format="PNG")
            proc = subprocess.run(
                [tesseract_bin, "stdin", "stdout", "--psm", psm, "-l", "eng"],
                input=buf.getvalue(),
                capture_output=True,
                timeout=timeout,
                check=False,
            )
            return (proc.stdout or b"").decode("utf-8", errors="ignore").strip()
        except subprocess.TimeoutExpired:
            logger.warning("Tesseract OCR timed out (psm=%s)", psm)
            return ""
        except Exception as exc:
            logger.warning("Tesseract OCR failed (psm=%s): %s", psm, exc)
            return ""

    @staticmethod
    def _deskew_image(gray_img: Image.Image) -> Image.Image:
        """Correct slight tilt (-6° to +6°) using horizontal projection variance on a downsampled copy."""
        try:
            w, h = gray_img.size
            if w < 100 or h < 100:
                return gray_img
            scale = min(1.0, 600.0 / max(w, h))
            small = gray_img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.BILINEAR)
            arr_u8 = np.asarray(small, dtype=np.uint8)
            if float(np.mean(arr_u8)) < 80.0:
                return gray_img
            arr = 255.0 - arr_u8.astype(np.float32)

            def _proj_var(a: np.ndarray) -> float:
                # Ignore light-gray sidebar/background shading; measure variance of actual dark text strokes
                ink = np.where(a > 80.0, a, 0.0)
                row_sums = ink.sum(axis=1)
                return float(np.var(row_sums))

            base_var = _proj_var(arr)
            best_angle = 0.0
            best_var = base_var
            for angle in (-6.0, -4.0, -2.0, 2.0, 4.0, 6.0):
                rot = small.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=255)
                rot_arr = 255.0 - np.asarray(rot, dtype=np.float32)
                v = _proj_var(rot_arr)
                if v > best_var:
                    best_var = v
                    best_angle = angle
            if best_angle != 0.0:
                for delta in (-1.0, 1.0):
                    cand_angle = best_angle + delta
                    rot = small.rotate(cand_angle, resample=Image.Resampling.BILINEAR, fillcolor=255)
                    rot_arr = 255.0 - np.asarray(rot, dtype=np.float32)
                    v = _proj_var(rot_arr)
                    if v > best_var:
                        best_var = v
                        best_angle = cand_angle
            if best_angle != 0.0 and best_var > base_var * 1.12:
                return gray_img.rotate(best_angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
        except Exception:
            pass
        return gray_img

    @staticmethod
    def _crop_borders(gray_img: Image.Image) -> Image.Image:
        """Trim uniform white or dark outer borders (up to 25% per edge) before upscaling."""
        try:
            w, h = gray_img.size
            if w < 80 or h < 80:
                return gray_img
            arr = np.asarray(gray_img, dtype=np.uint8)
            max_trim_y = max(1, int(h * 0.25))
            max_trim_x = max(1, int(w * 0.25))

            def _is_dark_border_line(line: np.ndarray) -> bool:
                return float(np.mean(line <= 45)) >= 0.90

            top = 0
            while top < max_trim_y and _is_dark_border_line(arr[top, :]):
                top += 1
            bottom = h - 1
            while (h - 1 - bottom) < max_trim_y and bottom > top + 20 and _is_dark_border_line(arr[bottom, :]):
                bottom -= 1
            left = 0
            while left < max_trim_x and _is_dark_border_line(arr[top:bottom + 1, left]):
                left += 1
            right = w - 1
            while (w - 1 - right) < max_trim_x and right > left + 20 and _is_dark_border_line(arr[top:bottom + 1, right]):
                right -= 1

            # Keep a small margin if we trimmed anything
            top = max(0, top - 4) if top > 0 else 0
            left = max(0, left - 4) if left > 0 else 0
            bottom = min(h - 1, bottom + 4) if bottom < h - 1 else h - 1
            right = min(w - 1, right + 4) if right < w - 1 else w - 1

            if (right - left + 1) >= 40 and (bottom - top + 1) >= 40:
                return gray_img.crop((left, top, right + 1, bottom + 1))
        except Exception:
            pass
        return gray_img

    @staticmethod
    def _upscale_for_ocr(gray_img: Image.Image) -> Image.Image:
        """Upscale low-resolution images after rotation, deskew, and border cropping."""
        w, h = gray_img.size
        if 0 < w < 1400:
            scale = 3 if w < 1050 else 2
            new_w = min(3600, w * scale)
            new_h = min(3600, int(h * (new_w / w)))
            return gray_img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        return gray_img

    @classmethod
    def _preprocess_gray_for_ocr(cls, gray_img: Image.Image) -> Tuple[Image.Image, Image.Image]:
        """
        Preprocess grayscale image in order: deskew -> crop borders -> upscale -> quiet padding.
        Returns (cropped_unscaled_gray, final_ocr_gray).
        """
        deskewed = cls._deskew_image(gray_img)
        cropped = cls._crop_borders(deskewed)
        upscaled = cls._upscale_for_ocr(cropped)
        padded = ImageOps.expand(upscaled, border=24, fill=255)
        return cropped, padded

    @staticmethod
    def _assess_image_quality(raw_gray: Image.Image, cropped_gray: Image.Image) -> Dict[str, Any]:
        """Compute resolution, brightness, Laplacian blur variance, and edge-cut ratio."""
        raw_w, raw_h = raw_gray.size
        raw_arr = np.asarray(raw_gray, dtype=np.float32)

        # Edge-cut ratio: dark foreground strokes touching outer 2px edges on a non-uniform-dark page
        edge_strips = [
            raw_arr[:2, :].ravel(),
            raw_arr[-2:, :].ravel(),
            raw_arr[:, :2].ravel(),
            raw_arr[:, -2:].ravel(),
        ]
        edge_ratios = []
        for strip in edge_strips:
            if strip.size == 0:
                continue
            dark_frac = float(np.mean(strip < 110.0))
            # Ignore uniform dark border (>0.90) which is a tabletop/scanner lid, not cut-off text
            if dark_frac < 0.90:
                edge_ratios.append(dark_frac)
        edge_cut_ratio = max(edge_ratios) if edge_ratios else 0.0

        # Brightness on raw_gray (never polluted by deskew fillcolor); blur on cropped content
        mean_brightness = float(np.mean(raw_arr))
        p95_brightness = float(np.percentile(raw_arr, 95))

        cw, ch = cropped_gray.size
        scale = min(1.0, 800.0 / max(cw, ch, 1))
        sample_img = cropped_gray.resize(
            (max(8, int(cw * scale)), max(8, int(ch * scale))),
            Image.Resampling.BILINEAR,
        )
        c_arr = np.asarray(sample_img, dtype=np.float32)

        if c_arr.shape[0] >= 3 and c_arr.shape[1] >= 3:
            lap = (
                -4.0 * c_arr[1:-1, 1:-1]
                + c_arr[:-2, 1:-1]
                + c_arr[2:, 1:-1]
                + c_arr[1:-1, :-2]
                + c_arr[1:-1, 2:]
            )
            blur_lap_var = float(np.var(lap))
        else:
            blur_lap_var = 0.0

        return {
            "raw_width": raw_w,
            "raw_height": raw_h,
            "raw_pixels": raw_w * raw_h,
            "mean_brightness": round(mean_brightness, 2),
            "p95_brightness": round(p95_brightness, 2),
            "content_std": round(float(np.std(c_arr)), 2),
            "blur_laplacian_var": round(blur_lap_var, 2),
            "edge_cut_ratio": round(edge_cut_ratio, 4),
        }

    @classmethod
    def _build_ocr_variants(cls, gray_img: Image.Image) -> Dict[str, Image.Image]:
        """Generate original + extra preprocessing variants (autocontrast, high_contrast_sharp, adaptive_thresh)."""
        variants: Dict[str, Image.Image] = {"original": gray_img}
        variants["autocontrast"] = ImageOps.autocontrast(gray_img)

        try:
            # Local adaptive thresholding: compare pixel against 31x31 local mean
            blur = gray_img.filter(ImageFilter.BoxBlur(radius=15))
            g_arr = np.asarray(gray_img, dtype=np.int16)
            b_arr = np.asarray(blur, dtype=np.int16)
            bin_arr = np.where((g_arr - b_arr) < -8, 0, 255).astype(np.uint8)
            adap = Image.fromarray(bin_arr, mode="L").filter(ImageFilter.MedianFilter(size=3))
            variants["adaptive_thresh"] = adap
        except Exception:
            pass

        try:
            sharp = ImageEnhance.Contrast(gray_img).enhance(1.8).filter(
                ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3)
            )
            variants["high_contrast_sharp"] = sharp
        except Exception:
            pass

        return variants

    @classmethod
    def _score_ocr_text(cls, text: str) -> int:
        """Score OCR output by contact fields, readable words, and low gibberish ratio."""
        if not text:
            return 0
        score = 0
        phones = cls.extract_phones_detailed(text)
        emails = cls.extract_emails_detailed(text)
        if any(p["validation_status"] == "valid" for p in phones):
            score += 60
        elif phones:
            score += 35
        if any(e["validation_status"] == "valid" for e in emails):
            score += 60
        elif emails:
            score += 30
        alpha_words = re.findall(r'\b[a-zA-Z]{3,}\b', text)
        score += min(len(alpha_words), 45)
        # Penalize excessive non-alphanumeric gibberish
        non_ws = re.sub(r'\s+', '', text)
        if non_ws:
            alnum_ratio = sum(1 for c in non_ws if c.isalnum()) / len(non_ws)
            if alnum_ratio < 0.55:
                score -= 25
        return score

    @classmethod
    def ocr_image_bytes_detailed(
        cls,
        image_bytes: bytes,
        quality_thresholds: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Run orientation-aware, multi-variant Tesseract OCR:
        1. Correct rotation and skew, then crop borders and upscale.
        2. Run original as baseline; try contrast/sharpening as extra variants.
        3. Compare variants and flag email/phone disagreements.
        4. Assess readability & quality with configurable thresholds.
        """
        thresholds = cls.get_quality_thresholds(quality_thresholds)
        tesseract_bin = cls._find_tesseract_bin()
        if not tesseract_bin:
            return {
                "text": "",
                "best_variant": None,
                "best_psm": None,
                "best_angle": 0,
                "best_score": 0,
                "candidates": [],
                "supplemental_texts": [],
                "variant_disagreements": {"phone": [], "email": []},
                "is_unreadable": False,
                "unreadable_reason": None,
                "quality_metrics": {},
                "oriented_gray": None,
            }

        try:
            with Image.open(io.BytesIO(image_bytes)) as raw_img:
                img = ImageOps.exif_transpose(raw_img)
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                raw_gray = img.convert("L")
        except Exception as exc:
            logger.warning("Failed to open image for OCR: %s", exc)
            return {
                "text": "",
                "best_variant": None,
                "best_psm": None,
                "best_angle": 0,
                "best_score": 0,
                "candidates": [],
                "supplemental_texts": [],
                "variant_disagreements": {"phone": [], "email": []},
                "is_unreadable": True,
                "unreadable_reason": "no_readable_text",
                "quality_metrics": {},
                "oriented_gray": None,
            }

        cropped_0, gray_0 = cls._preprocess_gray_for_ocr(raw_gray)
        candidates: List[Dict[str, Any]] = []

        def _try_candidate(pil_img: Image.Image, variant_name: str, psm: str, angle: int) -> Dict[str, Any]:
            txt = cls._run_tesseract_pil(tesseract_bin, pil_img, psm=psm)
            sc = cls._score_ocr_text(txt)
            phones_d = cls.extract_phones_detailed(txt)
            emails_d = cls.extract_emails_detailed(txt)
            cand = {
                "variant": variant_name,
                "psm": psm,
                "angle": angle,
                "score": sc,
                "has_phone": bool(phones_d),
                "has_email": bool(emails_d),
                "phones": [p["normalized_value"] for p in phones_d if p.get("normalized_value")],
                "emails": [e["normalized_value"] for e in emails_d if e.get("normalized_value")],
                "text": txt,
            }
            candidates.append(cand)
            return cand

        # 1. Baseline: "original" @ 0 deg, psm 3 (never replaced blindly by contrast/sharpening)
        best = _try_candidate(gray_0, "original", "3", 0)
        winning_raw_gray = raw_gray
        winning_cropped = cropped_0
        winning_ocr_gray = gray_0

        # 2. Check coarse rotations (270, 90, 180) if 0 deg has poor text or missing contact fields
        alpha_count_0 = len(re.findall(r'\b[a-zA-Z]{3,}\b', best["text"]))
        if (not best["has_phone"] and not best["has_email"]) or alpha_count_0 < 12:
            for angle in (270, 90, 180):
                rot_raw = raw_gray.rotate(angle, expand=True)
                rot_cropped, rot_gray = cls._preprocess_gray_for_ocr(rot_raw)
                rot_cand = _try_candidate(rot_gray, "original", "3", angle)
                if rot_cand["score"] > best["score"]:
                    best = rot_cand
                    winning_raw_gray = rot_raw
                    winning_cropped = rot_cropped
                    winning_ocr_gray = rot_gray
                if best["has_phone"] and best["has_email"] and len(re.findall(r'\b[a-zA-Z]{3,}\b', best["text"])) >= 15:
                    break

        winning_angle = best["angle"]
        quality_metrics = cls._assess_image_quality(winning_raw_gray, winning_cropped)
        oriented_variants = cls._build_ocr_variants(winning_ocr_gray)

        # 3. Try sharpening and contrast as EXTRA variants (not replacements) and compare results
        for vname in ("autocontrast", "high_contrast_sharp"):
            vimg = oriented_variants.get(vname)
            if vimg is None:
                continue
            cand = _try_candidate(vimg, vname, "3", winning_angle)
            if cand["score"] > best["score"]:
                best = cand

        # 4. If EITHER phone OR email is still missing, try alternate PSMs on original & adaptive_thresh
        if not best["has_phone"] or not best["has_email"]:
            for psm in ("6", "11"):
                cand = _try_candidate(oriented_variants["original"], "original", psm, winning_angle)
                if cand["score"] > best["score"]:
                    best = cand
                if best["has_phone"] and best["has_email"]:
                    break

        if not best["has_phone"] or not best["has_email"] or best["score"] < 80:
            adap_img = oriented_variants.get("adaptive_thresh")
            if adap_img is not None:
                for psm in ("3", "6"):
                    cand = _try_candidate(adap_img, "adaptive_thresh", psm, winning_angle)
                    if cand["score"] > best["score"]:
                        best = cand
                    if best["has_phone"] and best["has_email"]:
                        break

        # 5. Compare variants on winning orientation for email/phone disagreements
        oriented_cands = [c for c in candidates if c["angle"] == winning_angle]
        distinct_phones: List[str] = []
        distinct_emails: List[str] = []
        for c in oriented_cands:
            for p in c["phones"]:
                if p not in distinct_phones:
                    distinct_phones.append(p)
            for e in c["emails"]:
                if e not in distinct_emails:
                    distinct_emails.append(e)

        variant_disagreements = {
            "phone": distinct_phones if len(distinct_phones) > 1 else [],
            "email": distinct_emails if len(distinct_emails) > 1 else [],
        }

        # Preserve supplemental candidates that uniquely recovered a missing contact field
        supplemental_texts: List[str] = []
        if not best["has_phone"]:
            phone_cands = [c for c in candidates if c["has_phone"]]
            if phone_cands:
                top_p = max(phone_cands, key=lambda c: c["score"])
                supplemental_texts.append(top_p["text"])
        if not best["has_email"]:
            email_cands = [c for c in candidates if c["has_email"]]
            if email_cands:
                top_e = max(email_cands, key=lambda c: c["score"])
                if top_e["text"] not in supplemental_texts:
                    supplemental_texts.append(top_e["text"])

        # 6. Assess readability & unreadable reason (a clear resume with a missing field is NOT unreadable)
        combined_text = "\n".join([best["text"]] + supplemental_texts).strip()
        alpha_words = len(re.findall(r'\b[a-zA-Z]{3,}\b', combined_text))
        non_ws = re.sub(r'\s+', '', combined_text)
        alnum_ratio = (sum(1 for ch in non_ws if ch.isalnum()) / len(non_ws)) if non_ws else 0.0
        has_any_contact = bool(distinct_phones or distinct_emails)

        is_too_small = (
            quality_metrics["raw_width"] < thresholds["min_image_width"]
            or quality_metrics["raw_height"] < thresholds["min_image_height"]
            or quality_metrics["raw_pixels"] < thresholds["min_image_pixels"]
        )
        is_dark = (
            quality_metrics["mean_brightness"] < thresholds["min_mean_brightness"]
            and quality_metrics["p95_brightness"] < thresholds["min_p95_brightness"]
        )
        is_blurred = (
            quality_metrics.get("content_std", 0.0) >= 5.0
            and quality_metrics["blur_laplacian_var"] < thresholds["min_blur_laplacian_var"]
        )
        is_cut_off = quality_metrics["edge_cut_ratio"] > thresholds["max_edge_cut_ratio"]

        # Readable if enough valid words were extracted (or contact + >=4 words with decent alnum ratio)
        text_is_readable = (
            (alpha_words >= thresholds["min_readable_alpha_words"] and alnum_ratio >= thresholds["min_readable_alnum_ratio"])
            or (has_any_contact and alpha_words >= 4 and alnum_ratio >= thresholds["min_readable_alnum_ratio"])
        )

        is_unreadable = not text_is_readable
        unreadable_reason: Optional[str] = None
        if is_unreadable:
            if is_too_small:
                unreadable_reason = "too_small"
            elif is_dark:
                unreadable_reason = "dark"
            elif is_blurred:
                unreadable_reason = "blurred"
            elif is_cut_off:
                unreadable_reason = "cut_off"
            else:
                unreadable_reason = "no_readable_text"

        return {
            "text": best["text"],
            "best_variant": best["variant"],
            "best_psm": best["psm"],
            "best_angle": best["angle"],
            "best_score": best["score"],
            "candidates": [
                {
                    "variant": c["variant"],
                    "psm": c["psm"],
                    "angle": c["angle"],
                    "score": c["score"],
                    "has_phone": c["has_phone"],
                    "has_email": c["has_email"],
                    "text_len": len(c["text"]),
                }
                for c in candidates
            ],
            "supplemental_texts": supplemental_texts,
            "variant_disagreements": variant_disagreements,
            "is_unreadable": is_unreadable,
            "unreadable_reason": unreadable_reason,
            "quality_metrics": quality_metrics,
            "oriented_gray": winning_ocr_gray,
        }

    @classmethod
    def ocr_image_bytes(
        cls,
        image_bytes: bytes,
        quality_thresholds: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Run Tesseract OCR on image bytes with rotation, deskewing, border cropping,
        upscaling, multi-variant preprocessing, and multi-PSM fallback.
        """
        return cls.ocr_image_bytes_detailed(image_bytes, quality_thresholds=quality_thresholds)["text"]

    @classmethod
    def extract_text_from_pdf_detailed(
        cls,
        file_bytes: bytes,
        quality_thresholds: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Extract text from PDF bytes using pypdf, PyMuPDF fallback, and full OCR pipeline for scanned/image PDFs.
        Returns dict with text, is_password_protected, used_ocr, ocr_meta, variant_disagreements,
        is_unreadable, unreadable_reason, supplemental_texts, oriented_pages.
        """
        text = ""
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            if reader.is_encrypted:
                try:
                    reader.decrypt("")
                except Exception:
                    return {
                        "text": "",
                        "is_password_protected": True,
                        "used_ocr": False,
                        "ocr_meta": {},
                        "variant_disagreements": {"phone": [], "email": []},
                        "is_unreadable": False,
                        "unreadable_reason": None,
                        "supplemental_texts": [],
                        "oriented_pages": {},
                    }
            text_parts = []
            for page in reader.pages:
                extracted = page.extract_text()
                if extracted:
                    text_parts.append(extracted)
            text = "\n".join(text_parts).strip()
        except (FileNotDecryptedError, PdfReadError):
            return {
                "text": "",
                "is_password_protected": True,
                "used_ocr": False,
                "ocr_meta": {},
                "variant_disagreements": {"phone": [], "email": []},
                "is_unreadable": False,
                "unreadable_reason": None,
                "supplemental_texts": [],
                "oriented_pages": {},
            }
        except Exception as exc:
            logger.warning("pypdf extraction failed: %s", exc)
            text = ""

        # PyMuPDF text extraction fallback (handles multi-column / font-encoded PDFs better than pypdf)
        if pymupdf is not None and (
            len(text) < 50
            or cls.extract_phone(text) is None
            or cls.extract_email(text) is None
        ):
            try:
                doc = pymupdf.open(stream=file_bytes, filetype="pdf")
                if doc.needs_pass and not doc.authenticate(""):
                    doc.close()
                    return {
                        "text": "",
                        "is_password_protected": True,
                        "used_ocr": False,
                        "ocr_meta": {},
                        "variant_disagreements": {"phone": [], "email": []},
                        "is_unreadable": False,
                        "unreadable_reason": None,
                        "supplemental_texts": [],
                        "oriented_pages": {},
                    }
                mupdf_parts = [p.get_text("text") or "" for p in doc]
                mupdf_text = "\n".join(part for part in mupdf_parts if part.strip()).strip()
                if len(mupdf_text) > len(text) or (
                    (cls.extract_phone(mupdf_text) or cls.extract_email(mupdf_text))
                    and (cls.extract_phone(text) is None or cls.extract_email(text) is None)
                ):
                    text = mupdf_text
                doc.close()
            except Exception as exc:
                logger.warning("PyMuPDF text extraction failed: %s", exc)

        # OCR fallback for scanned PDFs or PDFs where contact header/sidebar is an embedded image
        used_ocr = False
        ocr_meta: Dict[str, Any] = {}
        variant_disagreements: Dict[str, List[str]] = {"phone": [], "email": []}
        supplemental_texts: List[str] = []
        oriented_pages: Dict[int, Image.Image] = {}
        page_unreadable_reasons: List[str] = []
        any_page_readable = len(text.strip()) >= 50

        has_cid_garbage = len(re.findall(r'\(cid:\d+\)', text)) >= 3
        needs_ocr = (
            has_cid_garbage
            or len(text.strip()) < 50
            or cls.extract_phone(text) is None
            or cls.extract_email(text) is None
        )
        ocr_ms = 0.0
        if needs_ocr and pymupdf is not None:
            ocr_t0 = time.perf_counter()
            try:
                doc = pymupdf.open(stream=file_bytes, filetype="pdf")
                ocr_parts = []
                for idx, page in enumerate(doc):
                    if idx >= 5:
                        break
                    pix = page.get_pixmap(dpi=250)
                    page_res = cls.ocr_image_bytes_detailed(
                        pix.tobytes("png"),
                        quality_thresholds=quality_thresholds,
                    )
                    if page_res.get("oriented_gray") is not None:
                        oriented_pages[idx] = page_res["oriented_gray"]
                    if page_res.get("text"):
                        ocr_parts.append(page_res["text"])
                    for st in (page_res.get("supplemental_texts") or []):
                        if st not in supplemental_texts:
                            supplemental_texts.append(st)
                    vd = page_res.get("variant_disagreements") or {}
                    for p in (vd.get("phone") or []):
                        if p not in variant_disagreements["phone"]:
                            variant_disagreements["phone"].append(p)
                    for e in (vd.get("email") or []):
                        if e not in variant_disagreements["email"]:
                            variant_disagreements["email"].append(e)
                    if idx == 0:
                        ocr_meta = {
                            "best_variant": page_res.get("best_variant"),
                            "best_psm": page_res.get("best_psm"),
                            "best_angle": page_res.get("best_angle"),
                            "best_score": page_res.get("best_score"),
                            "quality_metrics": page_res.get("quality_metrics"),
                            "candidates": page_res.get("candidates") or [],
                        }
                    if not page_res.get("is_unreadable"):
                        any_page_readable = True
                    elif page_res.get("unreadable_reason"):
                        page_unreadable_reasons.append(page_res["unreadable_reason"])
                doc.close()
                ocr_text = "\n".join(ocr_parts).strip()
                if ocr_text:
                    used_ocr = True
                    if has_cid_garbage:
                        text = ocr_text
                    else:
                        text = f"{text}\n{ocr_text}".strip() if text.strip() else ocr_text
            except Exception as exc:
                logger.warning("PDF OCR fallback failed: %s", exc)
            ocr_ms = (time.perf_counter() - ocr_t0) * 1000.0
        if has_cid_garbage and not used_ocr:
            text = re.sub(r'\(cid:\d+\)', ' ', text)

        is_unreadable = bool(needs_ocr and not any_page_readable and (page_unreadable_reasons or not text.strip()))
        unreadable_reason = (page_unreadable_reasons[0] if page_unreadable_reasons else "no_readable_text") if is_unreadable else None

        return {
            "text": text,
            "is_password_protected": False,
            "used_ocr": used_ocr,
            "ocr_ms": round(ocr_ms, 2),
            "ocr_meta": ocr_meta,
            "variant_disagreements": variant_disagreements,
            "is_unreadable": is_unreadable,
            "unreadable_reason": unreadable_reason,
            "supplemental_texts": supplemental_texts,
            "oriented_pages": oriented_pages,
        }

    @classmethod
    def extract_text_from_pdf(cls, file_bytes: bytes) -> Tuple[str, bool, bool]:
        """
        Extract text from PDF bytes using pypdf, PyMuPDF fallback, and OCR for scanned/image PDFs.
        Returns (text, is_password_protected, used_ocr).
        """
        res = cls.extract_text_from_pdf_detailed(file_bytes)
        return res["text"], res["is_password_protected"], res["used_ocr"]

    @classmethod
    def extract_text_from_docx(cls, file_bytes: bytes) -> Tuple[str, bool]:
        """Extract plain text from DOCX bytes (paragraphs, tables, headers/footers, and OCR on embedded images)."""
        text = ""
        try:
            doc = Document(io.BytesIO(file_bytes))
            parts = []
            # Include headers and footers where contact details often live
            for section in doc.sections:
                for hdr in (section.header, section.footer):
                    if hdr:
                        for p in hdr.paragraphs:
                            if p.text and p.text.strip() and p.text.strip() not in parts:
                                parts.append(p.text.strip())
            for p in doc.paragraphs:
                if p.text and p.text.strip():
                    parts.append(p.text.strip())
            for table in doc.tables:
                for row in table.rows:
                    for cell in row.cells:
                        txt = cell.text.strip()
                        if txt and txt not in parts:
                            parts.append(txt)
            text = "\n".join(parts).strip()
        except Exception:
            try:
                text = file_bytes.decode('utf-8', errors='ignore').strip()
            except Exception:
                text = ""

        used_ocr = False
        if len(text.strip()) < 50 or cls.extract_phone(text) is None or cls.extract_email(text) is None:
            try:
                with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                    media_imgs = [
                        n for n in zf.namelist()
                        if n.startswith("word/media/") and n.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
                    ]
                    ocr_parts = []
                    for img_name in media_imgs[:5]:
                        img_ocr = cls.ocr_image_bytes(zf.read(img_name))
                        if img_ocr:
                            ocr_parts.append(img_ocr)
                    if ocr_parts:
                        used_ocr = True
                        ocr_text = "\n".join(ocr_parts).strip()
                        text = f"{text}\n{ocr_text}".strip() if text.strip() else ocr_text
            except Exception as exc:
                logger.warning("DOCX embedded image OCR failed: %s", exc)

        return text, used_ocr

    @staticmethod
    def extract_phones_detailed(text: str) -> List[Dict[str, Any]]:
        """
        Extract Indian 10-digit mobile numbers with raw value, normalized value (+91XXXXXXXXXX),
        confidence, validation status, and OCR-correction tracking.
        """
        if not text:
            return []
        results: List[Dict[str, Any]] = []
        seen_norm: set = set()

        def _add(raw_match: str, digits: str, confidence: float, ocr_corrected: bool = False) -> None:
            if len(digits) == 10 and digits[0] in '6789':
                norm = '+91' + digits
                if norm not in seen_norm:
                    seen_norm.add(norm)
                    results.append({
                        "raw_value": raw_match.strip(),
                        "normalized_value": norm,
                        "confidence": confidence,
                        "validation_status": "unverified" if ocr_corrected else "valid",
                        "ocr_corrected": ocr_corrected,
                    })

        # Digit separator allowing spaces, tabs, hyphens, dots, parentheses, and at most one newline
        sep = r'(?:[ \t\-\.\(\)]|\r?\n[ \t]*)'
        num_10 = rf'([6-9](?:{sep}?\d){{9}})'

        # 1. Labelled phone numbers (handles icons/punctuation and optional +91/0 prefix)
        labelled = (
            r'\b(?:ph(?:\s*\.?\s*no\.?)?|phone|mob(?:ile)?(?:\s*\.?\s*no\.?)?|'
            r'cell|contact(?:\s*no\.?)?|call|tel(?:ephone)?|whatsapp)\b'
            r'[^\d\n]{0,20}(?:\r?\n[ \t]*)?(?:(?:\(?\+?91\)?|0)[^\d\n]{0,6})?'
            + num_10 + r'(?![\d\/])'
        )
        for m in re.finditer(labelled, text, re.IGNORECASE):
            _add(m.group(0), re.sub(r'\D', '', m.group(1)), confidence=0.95)

        # 2. Explicit +91 / 91 / 0091 prefixed phone numbers (even beside icons)
        explicit = rf'(?<![\d\/])(?:\(?(?:\+|00)?91\)?[\s.\-]*)' + num_10 + r'(?![\d\/])'
        for m in re.finditer(explicit, text):
            _add(m.group(0), re.sub(r'\D', '', m.group(1)), confidence=0.95)

        # 3. Standalone 10-digit or 0-prefixed 11-digit mobile number (not in dates or longer IDs)
        standalone_0 = rf'(?<![\d\/])0[\s.\-]*' + num_10 + r'(?![\d\/])'
        for m in re.finditer(standalone_0, text):
            _add(m.group(0), re.sub(r'\D', '', m.group(1)), confidence=0.88)

        standalone = rf'(?<![\d\/])' + num_10 + r'(?![\d\/])'
        for m in re.finditer(standalone, text):
            _add(m.group(0), re.sub(r'\D', '', m.group(1)), confidence=0.85)

        # 4. Careful OCR digit-confusion fallback (only after explicit phone label or +91/+9I/+9l)
        ocr_map = str.maketrans({'O': '0', 'o': '0', 'I': '1', 'l': '1', 'S': '5', 's': '5', 'B': '8', 'Z': '2'})
        ocr_patterns = [
            r'\b(?:ph(?:\s*\.?\s*no\.?)?|phone|mob(?:ile)?(?:\s*\.?\s*no\.?)?|cell|contact(?:\s*no\.?)?|tel(?:ephone)?|whatsapp)\b\s*[:\-]?\s*([^\n|]{8,28})',
            r'(?:\+?9[1Il])[\s.\-]*([0-9OoIlSsBZ \t\-\.\(\)]{9,22})',
        ]
        for pat in ocr_patterns:
            for m in re.finditer(pat, text, re.IGNORECASE):
                raw_snip = m.group(1).strip()
                alnum_chars = [c for c in raw_snip if c.isalnum()]
                digit_count = sum(1 for c in alnum_chars if c.isdigit())
                # Require at least 7 real digits so arbitrary words are never converted
                if digit_count < 7:
                    continue
                fixed = raw_snip.translate(ocr_map)
                digits = re.sub(r'\D', '', fixed)
                if len(digits) == 12 and digits.startswith('91'):
                    digits = digits[2:]
                elif len(digits) == 11 and digits.startswith('0'):
                    digits = digits[1:]
                if len(digits) == 10:
                    _add(raw_snip, digits, confidence=0.60, ocr_corrected=True)

        return results

    @classmethod
    def extract_phones(cls, text: str) -> List[str]:
        """
        Extract all valid 10-digit Indian phone numbers in priority order.
        Deduplicates while preserving order.
        """
        return [item["normalized_value"] for item in cls.extract_phones_detailed(text)]

    @classmethod
    def extract_phone(cls, text: str) -> Optional[str]:
        """Return primary extracted Indian mobile number or None."""
        phones = cls.extract_phones(text)
        return phones[0] if phones else None

    _EMAIL_FULL_RE = re.compile(r'^[a-z0-9_.+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,10}$')
    _EMAIL_SEARCH_RE = re.compile(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+')

    @staticmethod
    def _normalize_email_text(text: str) -> str:
        normalized_text = re.sub(
            r'([a-zA-Z0-9_.+-])[ \t]*(?:\r?\n[ \t]*)?@[ \t]*(?:\r?\n[ \t]*)?([a-zA-Z0-9-]+)',
            r'\1@\2',
            text or "",
        )
        normalized_text = re.sub(
            r'([a-zA-Z0-9])[ \t]*\.[ \t]*([a-zA-Z0-9])',
            r'\1.\2',
            normalized_text,
        )
        return normalized_text

    @classmethod
    def _clean_and_validate_email(cls, raw_val: str) -> Optional[str]:
        email = (raw_val or "").strip().lower()
        email = re.sub(r'^[_\-+.:]+|[_\-+.:]+$', '', email)
        email = re.sub(r'^(?:e-?mail|emailid|mail|id|gmail)[_\-+.:]+', '', email)
        if '@' not in email:
            return None
        if not cls._EMAIL_FULL_RE.fullmatch(email):
            return None
        return email

    @classmethod
    def _verify_ocr_email_crop(
        cls,
        page_img: Optional[Image.Image],
        words: List[Dict[str, Any]],
    ) -> Optional[str]:
        """Run a second Tesseract read on an enlarged, sharpened crop around email words."""
        if page_img is None or not words:
            return None
        tesseract_bin = cls._find_tesseract_bin()
        if not tesseract_bin:
            return None
        try:
            min_x0 = min(w["x0"] for w in words)
            min_top = min(w["top"] for w in words)
            max_x1 = max(w["x1"] for w in words)
            max_bot = max(w["top"] + w["h"] for w in words)
            med_h = statistics.median(w["h"] for w in words)
            pad = max(12, int(0.6 * med_h))
            pw, ph = page_img.size
            box = (
                max(0, int(min_x0) - pad),
                max(0, int(min_top) - pad),
                min(pw, int(max_x1) + pad),
                min(ph, int(max_bot) + pad),
            )
            if box[2] <= box[0] or box[3] <= box[1]:
                return None
            crop = page_img.crop(box)
            cw, ch = crop.size
            crop = crop.resize((min(3200, cw * 3), min(1200, ch * 3)), Image.Resampling.LANCZOS)
            crop = ImageOps.autocontrast(crop).filter(
                ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3)
            )
            for psm in ("7", "6"):
                txt = cls._run_tesseract_pil(tesseract_bin, crop, psm=psm, timeout=10)
                if not txt:
                    continue
                norm_txt = cls._normalize_email_text(txt)
                for m in cls._EMAIL_SEARCH_RE.finditer(norm_txt):
                    cleaned = cls._clean_and_validate_email(m.group(0))
                    if cleaned:
                        return cleaned
        except Exception as exc:
            logger.warning("Enlarged email crop verification failed: %s", exc)
        return None

    @classmethod
    def extract_emails_detailed(
        cls,
        text: str,
        lines: Optional[List[Dict[str, Any]]] = None,
        page_images: Optional[Dict[int, Image.Image]] = None,
        is_ocr: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Extract valid email addresses with raw and normalized values, handling
        spaces around @/dots, wrapped emails in the same column, and OCR verification.
        """
        results: List[Dict[str, Any]] = []
        seen: set = set()

        def _add_email(
            raw_val: str,
            email: str,
            from_ocr: bool,
            crop_words: Optional[List[Dict[str, Any]]] = None,
            page_idx: Optional[int] = None,
        ) -> None:
            if email in seen:
                return
            seen.add(email)
            if from_ocr:
                second_read = None
                agreed: Optional[bool] = None
                if page_images and page_idx is not None and crop_words:
                    second_read = cls._verify_ocr_email_crop(page_images.get(page_idx), crop_words)
                    if second_read is not None:
                        agreed = (second_read == email)
                conf = 0.70 if agreed is True else (0.45 if agreed is False else 0.65)
                results.append({
                    "raw_value": raw_val,
                    "normalized_value": email,
                    "confidence": conf,
                    "validation_status": "unverified",
                    "needs_manual_review": True,
                    "ocr_second_read": second_read,
                    "ocr_second_read_agreed": agreed,
                })
            else:
                results.append({
                    "raw_value": raw_val,
                    "normalized_value": email,
                    "confidence": 0.95,
                    "validation_status": "valid",
                    "needs_manual_review": False,
                    "ocr_second_read": None,
                    "ocr_second_read_agreed": None,
                })

        if lines:
            for l in lines:
                line_is_ocr = is_ocr or (l.get("source") == "ocr")
                norm_line = cls._normalize_email_text(l.get("text", ""))
                if "@" not in norm_line:
                    continue

                found_on_line = False
                for match in cls._EMAIL_SEARCH_RE.finditer(norm_line):
                    cleaned = cls._clean_and_validate_email(match.group(0))
                    if cleaned:
                        found_on_line = True
                        email_words = [
                            w for w in (l.get("words") or [])
                            if "@" in w.get("text", "") or "." in w.get("text", "") or cleaned.split("@")[0][:4] in w.get("text", "").lower()
                        ] or (l.get("words") or [])
                        _add_email(
                            match.group(0),
                            cleaned,
                            from_ocr=line_is_ocr,
                            crop_words=email_words,
                            page_idx=l.get("page"),
                        )

                # Only join wrapped email if the line above does NOT already contain a complete email
                if not found_on_line:
                    tokens = norm_line.split()
                    if not tokens:
                        continue
                    tail = tokens[-1]
                    tail = re.sub(r'^(?:e-?mail|emailid|mail|id|gmail)[_\-+.:]+', '', tail, flags=re.IGNORECASE)
                    if "@" not in tail:
                        continue
                    below = [
                        n for n in lines
                        if n.get("page") == l.get("page")
                        and 0 < (n.get("top", 0) - l.get("top", 0)) < 2.5 * max(l.get("h", 1), 1)
                        and n.get("x", 0) >= l.get("x", 0) - max(l.get("h", 1), 1)
                    ]
                    below.sort(key=lambda n: (n.get("top", 0), n.get("x", 0)))
                    if below:
                        next_line = below[0]
                        next_tokens = cls._normalize_email_text(next_line.get("text", "")).split()
                        if next_tokens:
                            candidate = cls._clean_and_validate_email(tail + next_tokens[0])
                            if candidate:
                                crop_words = (l.get("words") or []) + (next_line.get("words") or [])[:1]
                                _add_email(
                                    f"{tail}\n{next_tokens[0]}",
                                    candidate,
                                    from_ocr=line_is_ocr,
                                    crop_words=crop_words,
                                    page_idx=l.get("page"),
                                )

        if text:
            normalized_text = cls._normalize_email_text(text)
            for match in cls._EMAIL_SEARCH_RE.finditer(normalized_text):
                raw_val = match.group(0)
                cleaned = cls._clean_and_validate_email(raw_val)
                if cleaned:
                    _add_email(raw_val, cleaned, from_ocr=is_ocr)

        return results

    @classmethod
    def extract_emails(cls, text: str) -> List[str]:
        """Extract all valid normalized email addresses, deduplicated."""
        return [item["normalized_value"] for item in cls.extract_emails_detailed(text)]

    @classmethod
    def extract_email(cls, text: str) -> Optional[str]:
        """Return primary extracted email address or None."""
        emails = cls.extract_emails(text)
        return emails[0] if emails else None

    @staticmethod
    def extract_dob(text: str) -> Optional[str]:
        """Match Date of Birth patterns and normalize to ISO YYYY-MM-DD."""
        dob_patterns = [
            r'(?:DOB|Date\s+of\s+Birth|Birth\s*Date)[\s:]+([0-3]?\d)[\/\-\.]([0-1]?\d)[\/\-\.](\d{2,4})',
        ]
        for pattern in dob_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                d, m, y = match.group(1), match.group(2), match.group(3)
                if len(y) == 2:
                    y = ('19' if int(y) > 30 else '20') + y
                try:
                    day, month, year = int(d), int(m), int(y)
                    if 1 <= month <= 12 and 1 <= day <= 31 and 1950 <= year <= 2015:
                        return f"{year:04d}-{month:02d}-{day:02d}"
                except Exception:
                    pass

        text_month_pat = r'(?:DOB|Date\s+of\s+Birth|Birth\s*Date)[\s:]+([0-3]?\d)\s+([A-Za-z]{3,9})[\s,]+(\d{4})'
        match = re.search(text_month_pat, text, re.IGNORECASE)
        if match:
            d, m_str, y = match.group(1), match.group(2)[:3].capitalize(), match.group(3)
            months = {'Jan': 1, 'Feb': 2, 'Mar': 3, 'Apr': 4, 'May': 5, 'Jun': 6,
                      'Jul': 7, 'Aug': 8, 'Sep': 9, 'Oct': 10, 'Nov': 11, 'Dec': 12}
            if m_str in months:
                try:
                    day, month, year = int(d), months[m_str], int(y)
                    if 1 <= month <= 12 and 1 <= day <= 31 and 1950 <= year <= 2015:
                        return f"{year:04d}-{month:02d}-{day:02d}"
                except Exception:
                    pass
        return None

    @staticmethod
    def extract_qualifications(text: str) -> List[str]:
        """Detect all academic qualifications in priority order (highest degree first)."""
        if not text:
            return []
        qualifications = [
            ('M.Tech', r'\bM\.?\s*Tech\b'),
            ('M.E.', r'\bM\.?\s*E\.?\b'),
            ('MBA', r'\bM\.?\s*B\.?\s*A\.?\b'),
            ('MCA', r'\bM\.?\s*C\.?\s*A\.?\b'),
            ('M.Sc', r'\bM\.?\s*Sc\.?\b'),
            ('M.Com', r'\bM\.?\s*Com\.?\b'),
            ('Post Graduation', r'\bPost\s+Graduat(?:e|ion)\b'),
            ('B.Tech', r'\bB\.?\s*Tech\b'),
            ('B.E.', r'\bB\.?\s*E\.?\b'),
            ('BCA', r'\bB\.?\s*C\.?\s*A\.?\b'),
            ('BBA', r'\bB\.?\s*B\.?\s*A\.?\b'),
            ('B.Sc', r'\bB\.?\s*Sc\.?\b'),
            ('B.Com', r'\bB\.?\s*Com\.?\b'),
            ('Graduation', r'\bGraduat(?:e|ion)\b'),
            ('Diploma', r'\bDiploma\b'),
            ('ITI', r'\bI\.?\s*T\.?\s*I\.?\b'),
            ('12th', r'\b(?:12th|XII|Senior\s+Secondary|Higher\s+Secondary|Intermediate)\b'),
            ('10th', r'\b(?:10th|X\b|Matric(?:ulation)?|High\s+School)\b'),
        ]
        found: List[str] = []
        for label, pattern in qualifications:
            if re.search(pattern, text, re.IGNORECASE):
                if label not in found:
                    found.append(label)
        return found

    @classmethod
    def extract_qualification(cls, text: str) -> Optional[str]:
        """Detect highest academic qualification from standard terms."""
        quals = cls.extract_qualifications(text)
        return quals[0] if quals else None

    @staticmethod
    def extract_skills(text: str) -> List[str]:
        """Extract recognized technical, operational, and workplace skills using keyword dictionary."""
        if not text:
            return []
        skill_keywords = [
            "MS Office", "MS Excel", "MS Word", "PowerPoint", "Tally", "SAP", "ERP", "CRM",
            "Data Entry", "Computer Knowledge", "Team Management", "Time Management",
            "Communication Skills", "Customer Service", "Customer Support", "Sales",
            "Marketing", "Accounting", "Inventory Management", "Warehouse Management",
            "Housekeeping", "Security", "Fire Safety", "CCTV Monitoring", "Access Control",
            "Electrical Maintenance", "HVAC", "Plumbing", "Reception", "Front Desk",
            "Hospitality", "Logistics", "Cash Handling", "Billing", "Typing",
            "Python", "SQL", "Java", "JavaScript", "HTML", "CSS",
        ]
        found: List[str] = []
        for sk in skill_keywords:
            if re.search(r'\b' + re.escape(sk) + r'\b', text, re.IGNORECASE):
                found.append(sk)
        return found

    @staticmethod
    def extract_experience(text: str) -> Optional[float]:
        """Extract total years of experience deterministically from explicit statements or fresher markers."""
        if not text:
            return None
        # Explicit years pattern: "3.5 years of experience", "2+ yrs experience", "Experience: 4 years"
        patterns = [
            r'(?:total\s+)?(?:work\s+)?experience\s*(?:of|:|-)?\s*(\d{1,2}(?:\.\d{1,2})?)\s*\+?\s*(?:years?|yrs?)',
            r'(\d{1,2}(?:\.\d{1,2})?)\s*\+?\s*(?:years?|yrs?)\s*(?:of\s+)?(?:work\s+)?experience',
        ]
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                try:
                    val = float(m.group(1))
                    if 0.0 <= val <= 50.0:
                        return round(val, 1)
                except ValueError:
                    pass
        # Months pattern: "6 months experience"
        m_mon = re.search(r'(\d{1,2})\s*\+?\s*months?\s*(?:of\s+)?(?:work\s+)?experience', text, re.IGNORECASE)
        if m_mon:
            try:
                months = int(m_mon.group(1))
                if 1 <= months <= 60:
                    return round(months / 12.0, 1)
            except ValueError:
                pass
        if re.search(r'\bfresher\b', text, re.IGNORECASE):
            return 0.0
        return None

    @staticmethod
    def extract_location_detailed(text: str, fallback_site: Optional[str] = None) -> Dict[str, Any]:
        """Match Indian cities/states from text or fall back to folder site name with source tracking."""
        common_locations = [
            'New Delhi', 'Delhi', 'Gurgaon', 'Gurugram', 'Noida', 'Ghaziabad', 'Faridabad',
            'Chandigarh', 'Punjab', 'Haryana', 'Uttar Pradesh', 'Bihar', 'Patna',
            'Jharkhand', 'Ranchi', 'Orissa', 'Odisha', 'Bhubaneswar', 'West Bengal', 'Kolkata',
            'Mumbai', 'Pune', 'Bangalore', 'Bengaluru', 'Hyderabad', 'Chennai', 'Jaipur',
            'Rewari', 'Lucknow', 'Mohali', 'Panchkula'
        ]
        for loc in common_locations:
            if re.search(r'\b' + re.escape(loc) + r'\b', text or "", re.IGNORECASE):
                return {"location": loc, "source": "resume_text", "status": "extracted"}
        if fallback_site:
            return {"location": fallback_site, "source": "folder_fallback", "status": "fallback"}
        return {"location": None, "source": "none", "status": "missing"}

    @classmethod
    def extract_location(cls, text: str, fallback_site: Optional[str] = None) -> Optional[str]:
        """Match common Indian cities/states or use the site folder name."""
        return cls.extract_location_detailed(text, fallback_site)["location"]

    _SKIP_HEADERS = {
        'resume', 'curriculum', 'vitae', 'curriculum vitae', 'cv', 'bio data', 'biodata',
        'profile', 'objective', 'career objective', 'summary', 'professional summary',
        'profile summary', 'career summary', 'about me', 'personal profile',
        'personal details', 'personal information', 'personal info',
        'skills', 'technical skills', 'key skills', 'key skills & competencies',
        'basic computer knowledge', 'education', 'educational qualification',
        'educational qualifications', 'qualification', 'qualifications',
        'academic qualification', 'academic qualifications', 'extra qualification',
        'experience', 'work experience', 'employment history', 'work history',
        'employment', 'projects', 'declaration', 'certifications', 'achievements',
        'references', 'hobbies', 'strength', 'strengths', 'accomplishments',
        'contact', 'contact info', 'contact details', 'contact information', 'details',
        'address', 'mobile', 'mobile no', 'mob no', 'contact no', 'phone',
        'email', 'email id', 'gmail id', 'father name', "father's name", 'fathers name',
        'date of birth', 'dob', 'languages', 'language known', 'languages known',
        'gender', 'nationality', 'marital status', 'religion', 'male', 'female',
        'indian', 'hindi', 'english', 'married', 'unmarried', 'single',
        'team management', 'time management', 'communication skills', 'ms office',
        'ms excel', 'data entry', 'customer service', 'lobby assistant',
        'passing year', 'exam passed',
    }
    _ROLE_WORDS = {
        'security', 'guard', 'supervisor', 'operator', 'manager', 'engineer',
        'technician', 'executive', 'helper', 'driver', 'fitter', 'electrician',
        'assistant', 'lobby', 'associate', 'receptionist', 'coordinator',
        'housekeeping', 'officer', 'clerk', 'staff', 'attendant', 'intern',
        'trainee', 'representative', 'specialist', 'analyst', 'developer',
        'designer', 'consultant', 'accountant', 'cashier', 'sales', 'marketing',
        'admin', 'telecaller', 'counsellor', 'counselor', 'teacher', 'nurse',
        'pharmacist', 'packer', 'picker', 'loader', 'delivery', 'rider',
        'cleaner', 'sweeper', 'peon', 'watchman', 'caretaker', 'steward',
        'waiter', 'chef', 'cook', 'barista', 'fresher', 'experienced',
        'senior', 'junior', 'lead', 'leader', 'head', 'director', 'graduate',
        'aspiring', 'professional'
    }
    _GLUED_ROLE_SUFFIXES = (
        'lobby', 'assistant', 'technician', 'supervisor', 'operator', 'manager',
        'executive', 'associate', 'receptionist', 'coordinator', 'housekeeping',
        'officer', 'security', 'guard', 'helper', 'driver', 'engineer', 'fitter',
        'electrician', 'office', 'sales', 'admin', 'staff', 'attendant',
        'telecaller', 'delivery', 'accountant', 'cashier'
    )
    _COMPANY_WORDS = {
        'pvt', 'ltd', 'limited', 'llp', 'inc', 'corp', 'corporation', 'company',
        'technologies', 'technology', 'solutions', 'services', 'enterprises',
        'industries', 'consultancy', 'consulting', 'manpower', 'hospital', 'clinic',
        'bank', 'motors', 'infra', 'group', 'associates', 'agency', 'systems',
        'software', 'global', 'india', 'international', 'holdings', 'ventures',
        'traders', 'builders', 'developers', 'constructions', 'pharmacy', 'labs',
        'healthcare', 'telecom', 'networks', 'retail', 'mart', 'supermarket',
    }
    _DEGREE_DOT_ACRONYMS = {
        'b.com', 'm.com', 'b.tech', 'm.tech', 'b.sc', 'm.sc', 'b.e', 'm.e',
        'b.c.a', 'm.c.a', 'b.b.a', 'm.b.a', 'b.a', 'm.a', 'ph.d', 'i.t.i',
        'b.ed', 'm.ed', 'll.b', 'll.m', 'ca', 'cs', 'cma',
    }
    _NAME_ABBREVIATIONS = {
        'kr', 'md', 'mohd', 'sk', 'jr', 'sr', 'dr', 'mr', 'mrs', 'ms', 'st', 'pt', 'ch', 'sh', 'prof',
    }
    _ADDRESS_WORDS = {
        'vill', 'village', 'p.o', 'po', 'p.s', 'ps', 'dist', 'district',
        'thana', 'tehsil', 'taluka', 'pin', 'pincode', 'mohalla', 'ward', 'gali',
        'at', 'city',
    }
    _SKIP_WORDS = _ROLE_WORDS | _COMPANY_WORDS | _ADDRESS_WORDS | {
        'name', 'phone', 'mob', 'ph', 'tel', 'mobile', 'email', 'gmail', 'yahoo', 'outlook', 'hotmail',
        'cid', 'cell', 'passing', 'year', 'exam', 'passed', 'mathematics', 'ualification', 'declartions', 'declarations',
        'growth', 'enhancing', 'while', 'my', 'with', 'true', 'correct', 'to', 'for', 'the', 'and', 'of', 'in', 'on',
        'overall', 'apply', 'he', 'if', 'go', 'div', 'division', 'need', 'base', 'development',
        'address', 'male', 'female', 'married', 'unmarried', 'single', 'indian',
        'resume', 'cv', 'objective', 'qualification', 'qualifications', 'experience', 'skills',
        'contact', 'details', 'father', 'mother', 'dob', 'birth', 'nationality',
        'language', 'languages', 'gender', 'hobbies', 'strength', 'declaration',
        'curriculum', 'vitae', 'post', 'dist', 'thana', 'village', 'nagar',
        'pur', 'road', 'street', 'sector', 'block', 'pin', 'pincode', 'excel',
        'disciplined', 'responsible', 'hard', 'working', 'hardworking',
        'whatsapp', 'image', 'document', 'scan', 'camscanner', 'untitled',
        'candidate', 'applicant', 'confidential', 'application', 'signature',
        'page', 'summary', 'profile', 'career', 'about', 'personal', 'info',
        'information', 'references', 'achievements', 'certifications', 'projects',
        # Degrees / education terms
        'bcom', 'mcom', 'btech', 'mtech', 'bba', 'mba', 'bca', 'mca', 'bsc', 'msc',
        'ba', 'ma', 'iti', 'diploma', 'matric', 'matriculation', 'intermediate',
        'secondary', 'graduation', 'postgraduation', 'commerce', 'science', 'arts',
        'university', 'college', 'school', 'board', 'cbse', 'icse', 'nios',
        # Common skills / resume buzzwords / section words
        'team', 'management', 'time', 'communication', 'problem', 'solving',
        'customer', 'service', 'office', 'word', 'powerpoint', 'tally', 'erp', 'sap', 'crm',
        'work', 'teamwork', 'player', 'leadership', 'motivated', 'quick', 'learner',
        'knowledge', 'basic', 'computer', 'internet', 'responsibilities', 'competencies',
        'expertise', 'highlights', 'attitude', 'adaptability', 'punctuality', 'honesty',
        'sincerity', 'dedication', 'flexibility', 'multitasking', 'operations',
        'administration', 'supervision', 'coordination', 'planning', 'organizing',
        'reporting', 'monitoring', 'training', 'maintenance', 'hospitality', 'retail',
        'banking', 'finance', 'accounting', 'logistics', 'inventory', 'supply', 'chain',
        'hindi', 'english', 'punjabi', 'marathi', 'tamil', 'telugu', 'bengali',
        'gujarati', 'kannada', 'malayalam',
        # Locations
        'delhi', 'new', 'mumbai', 'bangalore', 'bengaluru', 'hyderabad',
        'chennai', 'kolkata', 'pune', 'noida', 'gurgaon', 'gurugram',
        'ghaziabad', 'faridabad', 'jaipur', 'lucknow', 'patna', 'ranchi',
        'chandigarh', 'haryana', 'punjab', 'bihar', 'maharashtra',
        'karnataka', 'telangana', 'uttar', 'pradesh', 'madhya', 'west', 'bengal'
    }

    @classmethod
    def _is_valid_person_name_words(cls, words: List[str]) -> bool:
        """Strictly validate that extracted words represent a plausible person name (including initials & hyphens)."""
        if not (1 <= len(words) <= 5):
            return False
        if len(words) == 1 and len(words[0].replace('.', '').replace('-', '').replace("'", '')) <= 2:
            return False
        for w in words:
            w_clean = w.lower().strip()
            if w_clean in cls._DEGREE_DOT_ACRONYMS:
                return False
            # Reject sentence-ending periods on regular words (e.g. "faults.", "file.") while allowing
            # 1-letter initials ("A.") and standard name abbreviations ("Kr.", "Md.", "Mohd.")
            if len(w) > 2 and w.endswith('.') and w.rstrip('.').lower() not in cls._NAME_ABBREVIATIONS:
                return False
            alpha_only = w.replace('.', '').replace('-', '').replace("'", '')
            if not alpha_only or not alpha_only.isalpha():
                return False
            # Reject dot-acronyms like B.COM, M.TECH, B.SC where a non-initial segment >= 2 chars follows a dot,
            # EXCEPT allow "A.Kumar" where first part is a 1-char initial and second is >= 2 chars.
            if '.' in w:
                dot_parts = [p for p in w.split('.') if p]
                if len(dot_parts) >= 2 and len(dot_parts[0]) > 1 and any(len(p) >= 2 for p in dot_parts[1:]):
                    return False
        joined_lower = " ".join(w.replace('.', '').lower() for w in words)
        if joined_lower in cls._SKIP_HEADERS:
            return False
        joined_compact = "".join(w.replace('.', '').lower() for w in words)
        if joined_compact in {d.replace('.', '') for d in cls._DEGREE_DOT_ACRONYMS}:
            return False
        w_lowers = [w.replace('.', '').lower() for w in words]
        if any(wl in cls._SKIP_HEADERS or wl in cls._SKIP_WORDS for wl in w_lowers):
            return False
        # Reject hyphenated address tokens like "Vill-Goli" or "P.O-Senha" without rejecting real hyphenated names
        for w in words:
            if '-' in w:
                parts = [p.strip().lower().rstrip('.') for p in w.split('-') if p.strip()]
                if any(p in cls._ADDRESS_WORDS or p in cls._SKIP_HEADERS for p in parts):
                    return False
        # Reject multi-word candidates where every token is <= 2 chars (e.g. 'he SS', 'if al')
        if len(words) >= 2 and all(len(w.replace('.', '').replace('-', '').replace("'", '')) <= 2 for w in words):
            return False
        # Require at least one word with >= 2 alphabetic characters (reject pure initials like "A. B.")
        if not any(len(w.replace('.', '').replace('-', '').replace("'", '')) >= 2 for w in words):
            return False
        return True

    @classmethod
    def extract_name_from_filename(cls, file_name: str) -> Optional[str]:
        """Extract clean person name from file name (e.g. Naukri_KaranVeer[2y_5m].pdf -> Karan Veer)."""
        fname = re.sub(r'\.(pdf|docx?|doc|jpe?g|png|webp|bmp|tiff?)$', '', file_name, flags=re.IGNORECASE)
        fname = re.sub(r'\[.*?\]|\(.*?\)|（.*?）', ' ', fname)
        fname = re.sub(r'[_\-]+', ' ', fname).strip()
        noise_pattern = (
            r'\b(naukri|resume|cv|updated|full|photo|no\s*years?|screenshot|img|image|scan|scanned|'
            r'whatsapp|camscanner|adobe|document|doc|untitled|download|file|page|copy|final|'
            r'new|wa|at|am|pm)\b'
        )
        fname = re.sub(noise_pattern, ' ', fname, flags=re.IGNORECASE)
        fname = re.sub(r'([a-z])([A-Z])', r'\1 \2', fname)
        noise_words = {
            'resume', 'cv', 'naukri', 'pdf', 'docx', 'doc', 'updated', 'jpg', 'jpeg', 'png',
            'whatsapp', 'whats', 'app', 'image', 'img', 'scan', 'scanned', 'camscanner', 'cam', 'scanner',
            'adobe', 'document', 'untitled', 'download', 'file', 'page', 'copy', 'final',
            'new', 'wa', 'at', 'am', 'pm', 'screenshot', 'photo', 'full'
        }
        words = [w for w in fname.split() if w.isalpha() and len(w) > 1 and w.lower() not in noise_words]
        words = words[:3]
        if words and cls._is_valid_person_name_words(words):
            return " ".join(words)
        return None

    @staticmethod
    def _collapse_letter_spaced_words(words: Optional[List[Dict[str, Any]]], fallback_text: str) -> str:
        """
        Collapse letter-spaced names (e.g. 'G A U R A V  M I S H R A') using word gaps
        when coordinates are available, without swallowing emails on the same line.
        """
        if words:
            non_email = [w for w in words if "@" not in (w.get("text") or "")]
            if not non_email:
                return ""
            out_tokens: List[str] = []
            i = 0
            n = len(non_email)
            while i < n:
                w = non_email[i]
                t = (w.get("text") or "").strip()
                if len(t) == 1 and t.isalpha():
                    j = i + 1
                    while j < n:
                        tj = (non_email[j].get("text") or "").strip()
                        if len(tj) == 1 and tj.isalpha():
                            j += 1
                        else:
                            break
                    run_len = j - i
                    if run_len >= 3:
                        run = non_email[i:j]
                        gaps = [
                            max(0.0, run[k + 1]["x0"] - run[k]["x1"])
                            for k in range(run_len - 1)
                        ]
                        pos_gaps = [g for g in gaps if g > 0.5]
                        min_gap = min(pos_gaps) if pos_gaps else 0.0
                        cur_word = [run[0]["text"].strip()]
                        for k, gap in enumerate(gaps):
                            h_ref = max(run[k].get("h", 10.0), run[k + 1].get("h", 10.0), 1.0)
                            is_word_break = (gap > 0.45 * h_ref) or (min_gap > 0 and gap > 1.8 * min_gap and gap > 0.25 * h_ref)
                            if is_word_break:
                                out_tokens.append("".join(cur_word))
                                cur_word = [run[k + 1]["text"].strip()]
                            else:
                                cur_word.append(run[k + 1]["text"].strip())
                        out_tokens.append("".join(cur_word))
                        i = j
                        continue
                out_tokens.append(t)
                i += 1
            return " ".join(out_tokens)
        # Plain-text fallback: collapse single-space letter runs while preserving double spaces
        return re.sub(r'\b(?:[A-Za-z] ){2,}[A-Za-z]\b', lambda m: m.group(0).replace(" ", ""), fallback_text or "")

    @staticmethod
    def _repair_ocr_name_tokens(text: str, email_local_parts: List[str]) -> Tuple[str, bool]:
        """Repair OCR confusable brackets (e.g. )AYANT -> JAYANT) only when email local part closely matches."""
        if not text or not email_local_parts:
            return text, False
        repaired_any = False
        out: List[str] = []
        for tok in text.split():
            if re.search(r'[A-Za-z][\])}|]|^[\])}|][A-Za-z]', tok):
                stem = re.sub(r'[^a-z]', '', tok.lower())
                near = difflib.get_close_matches(stem, email_local_parts, n=1, cutoff=0.75)
                if near:
                    tok = near[0].upper() if tok.isupper() else near[0].title()
                    repaired_any = True
            out.append(tok)
        return " ".join(out), repaired_any

    @classmethod
    def extract_candidate_name(
        cls,
        text: str,
        file_name: str,
        lines: Optional[List[Dict[str, Any]]] = None,
        email: Optional[str] = None,
        config: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        """
        Unified, layout-aware candidate name extractor.
        Scores all candidates together (explicit label, font size, position, email match,
        signature/declaration, repeated occurrence, filename) and abstains when uncertain.
        """
        cfg = dict(cls.NAME_SCORING_CONFIG)
        if config:
            cfg.update(config)

        relation_label_re = re.compile(
            r"(?i)\b(?:father|mother|husband|wife|spouse|guardian)(?:'?s)?(?:\s*name)?\b"
            r"|\b(?:s/o|d/o|w/o|c/o)\b"
            r"|\b(?:son|daughter|wife)\s+of\b"
        )

        def _clean_segment(seg: str, email_parts: List[str]) -> Tuple[Optional[str], bool]:
            if relation_label_re.search(seg):
                return None, False

            cleaned = re.sub(
                r'(?i)^.*?\b(?:candidate\s*|full\s*|applicant\s*)?name\s*[:\-]\s*',
                '', seg
            ).strip()
            cleaned = re.split(
                r'(?i)\s+(?:address|email|mobile|mob|phone|ph|tel|contact|discipline|location|dob)\b|[:|]',
                cleaned
            )[0].strip()
            cleaned = re.sub(r'^[^a-zA-Z0-9\])}|]+|[^a-zA-Z0-9.]+$', '', cleaned)
            cleaned, ocr_repaired = cls._repair_ocr_name_tokens(cleaned, email_parts)
            cleaned = re.sub(r'^[^a-zA-Z0-9]+|[^a-zA-Z0-9.]+$', '', cleaned)

            clean_lower = cleaned.lower()
            if not clean_lower or clean_lower in cls._SKIP_HEADERS:
                return None, False
            if any(clean_lower.startswith(h) for h in (
                'resume', 'curriculum', 'career objective', 'objective',
                'technical skills', 'academic qualification', 'educational qualification',
                'personal detail', 'personal info', 'contact detail', 'work experience',
                'father', 'mother', 'date of birth', 'address', 'gmail', 'email', 'mob', 'contact no',
                'key skills', 'core competencies', 'professional summary', 'declaration'
            )):
                return None, False

            cleaned = re.sub(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+', '', cleaned)
            cleaned = re.sub(r'(?:(?:\+?91|0)[\s\-]?)?[6-9]\d{9}', '', cleaned)
            cleaned = re.sub(r'https?://\S+', '', cleaned).strip()
            if cleaned.lower() not in cls._DEGREE_DOT_ACRONYMS:
                cleaned = re.sub(r'\b([A-Za-z])\.([A-Za-z]{2,})', r'\1. \2', cleaned)

            words = cleaned.split()
            while len(words) > 1 and words[0].replace('.', '').lower() in {
                'contact', 'resume', 'cv', 'profile', 'biodata', 'bio', 'summary', 'header', 'details'
            }:
                words.pop(0)
            # Strip leading 2-letter repeated-char OCR artifact (e.g. 'EE AVANISH KUMAR' -> 'AVANISH KUMAR')
            if len(words) >= 3 and len(words[0]) == 2 and words[0][0].lower() == words[0][1].lower() and words[0].lower() not in cls._NAME_ABBREVIATIONS:
                words.pop(0)
            if not (1 <= len(words) <= 5):
                return None, False
            if not all(w.replace('.', '').replace('-', '').replace("'", '').isalpha() for w in words):
                return None, False

            stripped_role = False
            while len(words) > 1 and words[-1].replace('.', '').lower() in cls._ROLE_WORDS:
                words.pop()
                stripped_role = True
            if stripped_role and words:
                last_lower = words[-1].lower()
                for suffix in cls._GLUED_ROLE_SUFFIXES:
                    if last_lower.endswith(suffix) and len(last_lower) - len(suffix) >= 3:
                        words[-1] = words[-1][:len(words[-1]) - len(suffix)]
                        break
            if not cls._is_valid_person_name_words(words):
                return None, False
            return " ".join(words), ocr_repaired

        def _format_parts(name_str: str) -> Tuple[str, Optional[str]]:
            parts = name_str.split()
            first_n = parts[0].capitalize() if parts[0].islower() else parts[0]
            last_n = " ".join(p.capitalize() if p.islower() else p for p in parts[1:]) if len(parts) > 1 else None
            return first_n, last_n

        first_email = email or cls.extract_email(text or "")
        email_local = ""
        email_local_parts: List[str] = []
        if first_email and "@" in first_email:
            local_raw = first_email.split("@")[0].lower()
            email_local = re.sub(r'[^a-z]', '', local_raw)
            email_local_parts = re.findall(r'[a-z]{3,}', local_raw)

        # Build candidate entries: (raw_text, h, body_h, page, top, stacked, is_ocr, nearby_contact, is_explicit)
        entries: List[Dict[str, Any]] = []
        if lines:
            heights = [float(l.get("h") or 10.0) for l in lines if (l.get("h") or 0) > 0]
            body_h = statistics.median(heights) if heights else 12.0
            norm_lines = []
            for idx, l in enumerate(lines):
                collapsed = cls._collapse_letter_spaced_words(l.get("words"), l.get("text", ""))
                norm_lines.append((idx, l, collapsed))

            # Exclude Father/Mother/Husband/Spouse/Guardian rows even when label & value are in separate columns
            excluded_line_indices = set()
            for idx, l, collapsed in norm_lines:
                if relation_label_re.search(collapsed):
                    excluded_line_indices.add(idx)
                    l_page = int(l.get("page") or 0)
                    l_top = float(l.get("top") or 0.0)
                    l_x = float(l.get("x") or 0.0)
                    l_h = max(float(l.get("h") or body_h), 1.0)
                    for o_idx, o, _ in norm_lines:
                        if o_idx == idx:
                            continue
                        if int(o.get("page") or 0) != l_page:
                            continue
                        o_top = float(o.get("top") or 0.0)
                        o_x = float(o.get("x") or 0.0)
                        o_h = max(float(o.get("h") or body_h), 1.0)
                        # Same visual row (separate column to the right)
                        if abs(o_top - l_top) <= 0.65 * max(l_h, o_h) and o_x >= l_x:
                            excluded_line_indices.add(o_idx)
                        # Value directly below a standalone label in the same column
                        elif 0 < (o_top - l_top) <= 1.8 * l_h and abs(o_x - l_x) <= 1.5 * l_h:
                            stripped_lbl = relation_label_re.sub("", collapsed).strip(" :.-|")
                            if not stripped_lbl:
                                excluded_line_indices.add(o_idx)

            for idx, l, collapsed in norm_lines:
                if idx in excluded_line_indices:
                    continue
                entries.append({
                    "raw": collapsed,
                    "h": float(l.get("h") or body_h),
                    "body_h": body_h,
                    "page": int(l.get("page") or 0),
                    "top": float(l.get("top") or 0.0),
                    "stacked": False,
                    "is_ocr": l.get("source") == "ocr",
                    "nearby_contact": False,
                })
                for n_idx, n, n_collapsed in norm_lines[idx + 1: idx + 9]:
                    if n_idx in excluded_line_indices:
                        # Never join names across a Father/Mother/Spouse/Guardian row
                        break
                    if (
                        int(n.get("page") or 0) == int(l.get("page") or 0)
                        and 0 < (float(n.get("top") or 0) - float(l.get("top") or 0)) < cfg["max_stacked_line_gap_ratio"] * max(float(l.get("h") or 1.0), 1.0)
                        and abs(float(n.get("x") or 0) - float(l.get("x") or 0)) < cfg["max_stacked_x_diff_ratio"] * max(float(l.get("h") or 1.0), 1.0)
                        and abs(float(n.get("h") or 0) - float(l.get("h") or 0)) < cfg["max_stacked_h_diff_ratio"] * max(float(l.get("h") or 1.0), float(n.get("h") or 1.0), 1.0)
                    ):
                        entries.append({
                            "raw": f"{collapsed} {n_collapsed}".strip(),
                            "h": float(l.get("h") or body_h),
                            "body_h": body_h,
                            "page": int(l.get("page") or 0),
                            "top": float(l.get("top") or 0.0),
                            "stacked": True,
                            "is_ocr": l.get("source") == "ocr" or n.get("source") == "ocr",
                            "nearby_contact": False,
                        })
        else:
            raw_lines = [l.strip() for l in re.split(r'[\r\n]+', text or "") if l.strip()]
            excluded_raw_indices = {
                idx for idx, rl in enumerate(raw_lines) if relation_label_re.search(rl)
            }
            seg_rows: List[Tuple[int, str, bool]] = []
            for idx, rl in enumerate(raw_lines):
                if idx in excluded_raw_indices:
                    continue
                for seg in re.split(r'(?:[\t\|•]+|\s{3,})', rl):
                    s = cls._collapse_letter_spaced_words(None, seg.strip())
                    if s:
                        seg_rows.append((idx, s, False))
                if (
                    idx + 1 < len(raw_lines)
                    and (idx + 1) not in excluded_raw_indices
                    and len(rl.split()) <= 3
                    and len(raw_lines[idx + 1].split()) <= 3
                ):
                    s1 = cls._collapse_letter_spaced_words(None, rl)
                    s2 = cls._collapse_letter_spaced_words(None, raw_lines[idx + 1])
                    seg_rows.append((idx, f"{s1} {s2}", True))
            for idx, s, is_stacked in seg_rows:
                nearby_start = max(0, idx - 3)
                nearby_text = "\n".join(raw_lines[nearby_start: idx + 4])
                has_contact = bool(cls.extract_phone(nearby_text) or cls.extract_email(nearby_text))
                entries.append({
                    "raw": s,
                    "h": 12.0,
                    "body_h": 12.0,
                    "page": 0,
                    "top": float(idx * 15),
                    "stacked": is_stacked,
                    "is_ocr": False,
                    "nearby_contact": has_contact,
                })

        scores: Dict[str, float] = {}
        display_map: Dict[str, str] = {}
        seen_count: Dict[str, int] = {}
        repaired_map: Dict[str, bool] = {}
        ocr_map: Dict[str, bool] = {}
        explicit_map: Dict[str, bool] = {}
        evidence_map: Dict[str, bool] = {}

        for ent in entries:
            raw = ent["raw"]
            cand, was_repaired = _clean_segment(raw, email_local_parts)
            if not cand:
                continue
            key = cand.lower()
            seen_count[key] = seen_count.get(key, 0) + 1

            s = 0.0
            is_explicit = bool(
                re.search(r'(?i)\b(?:candidate\s*|full\s*|applicant\s*)?name\s*[:\-]', raw)
                and not re.search(r'(?i)\b(?:father|mother|husband|spouse|guardian)\b', raw)
            )
            email_hits = 0
            if email_local:
                toks = [t.replace('.', '') for t in key.split() if len(t.replace('.', '')) >= 3]
                email_hits = sum(1 for t in toks if t in email_local)
            is_sig = raw.strip().startswith("(")
            if is_explicit:
                s += cfg["explicit_label_bonus"]
            if ent["h"] > cfg["large_font_ratio"] * ent["body_h"]:
                s += cfg["large_font_bonus"]
            if ent["page"] == 0 and ent["top"] < 15.0 * ent["body_h"]:
                s += cfg["top_page_bonus"]
            if email_hits:
                s += cfg["email_token_bonus"] * email_hits
            if is_sig:
                s += cfg["signature_bonus"]
            if ent["stacked"]:
                s += cfg["stacked_bonus"]
            if ent["nearby_contact"]:
                s += cfg["nearby_contact_bonus"]
            if len(cand.split()) >= 2:
                s += 2.0

            if is_explicit or email_hits > 0 or is_sig:
                evidence_map[key] = True

            if s > scores.get(key, -1.0):
                scores[key] = s
                display_map[key] = cand
                repaired_map[key] = was_repaired
                ocr_map[key] = ent["is_ocr"]
                explicit_map[key] = is_explicit

        # Prune partial-name subsets when the full name scores at least as high
        for k in list(scores):
            k_words = set(k.split())
            if any(
                k != o and k_words < set(o.split()) and scores[o] >= scores[k]
                for o in scores
            ):
                del scores[k]

        # Add repeated-occurrence bonus (also counts as supporting evidence)
        for k in list(scores):
            if seen_count.get(k, 0) > 1:
                scores[k] += cfg["repeated_occurrence_bonus"]
                evidence_map[k] = True

        # Include filename fallback in the unified candidate pool with low weight
        fn_cand = cls.extract_name_from_filename(file_name)
        fn_key = fn_cand.lower() if fn_cand else None
        if fn_key and fn_key not in scores:
            scores[fn_key] = cfg["filename_fallback_bonus"]
            display_map[fn_key] = fn_cand  # type: ignore[assignment]
            repaired_map[fn_key] = False
            ocr_map[fn_key] = False
            explicit_map[fn_key] = False

        ranked = sorted(
            ((score, k) for k, score in scores.items()),
            key=lambda item: item[0],
            reverse=True,
        )
        top_3 = [
            {"name": display_map[k], "score": round(sc, 2)}
            for sc, k in ranked[:3]
        ]

        if not ranked:
            return {
                "first_name": None,
                "last_name": None,
                "source": "none",
                "status": "manual_review",
                "confidence": "low",
                "confidence_score": 0.0,
                "needs_manual_review": True,
                "alternative_names": [],
                "top_candidates": [],
                "ocr_repaired": False,
            }

        best_score, best_key = ranked[0]
        second_score = ranked[1][0] if len(ranked) > 1 else 0.0
        margin = best_score - second_score if len(ranked) > 1 else best_score
        alt_names = [display_map[k] for _, k in ranked[1:3]]

        if best_key == fn_key and best_score <= cfg["filename_fallback_bonus"]:
            fn, ln = _format_parts(display_map[best_key])
            return {
                "first_name": fn,
                "last_name": ln,
                "source": "filename_fallback",
                "status": "fallback",
                "confidence": "low",
                "confidence_score": 0.35,
                "needs_manual_review": True,
                "alternative_names": alt_names,
                "top_candidates": top_3,
                "ocr_repaired": False,
            }

        has_evidence = evidence_map.get(best_key, False)
        if (
            best_score < cfg["min_winning_score"]
            or (len(ranked) > 1 and margin < cfg["min_margin"])
            or (cfg.get("require_supporting_evidence", True) and not has_evidence)
        ):
            return {
                "first_name": None,
                "last_name": None,
                "source": "resume_text",
                "status": "manual_review",
                "confidence": "low",
                "confidence_score": 0.40,
                "needs_manual_review": True,
                "alternative_names": [display_map[best_key]] + alt_names,
                "top_candidates": top_3,
                "ocr_repaired": False,
            }

        best_cand = display_map[best_key]
        fn, ln = _format_parts(best_cand)
        is_ocr_name = ocr_map.get(best_key, False)
        was_repaired = repaired_map.get(best_key, False)
        is_all_lowercase = len(best_cand.split()) >= 2 and all(w.islower() for w in best_cand.split())
        is_narrow = margin < 5.0 or best_score < 12.0

        if was_repaired or is_all_lowercase or (is_ocr_name and is_narrow):
            conf_label = "low"
        elif is_ocr_name or is_narrow:
            conf_label = "medium"
        else:
            conf_label = "high"

        conf_score = min(0.95, round(0.50 + (best_score / 32.0), 2))
        if conf_label == "medium":
            conf_score = min(conf_score, 0.78)
        elif conf_label == "low":
            conf_score = min(conf_score, 0.55)

        return {
            "first_name": fn,
            "last_name": ln,
            "source": "resume_text",
            "status": "extracted",
            "confidence": conf_label,
            "confidence_score": conf_score,
            "needs_manual_review": bool(was_repaired or is_all_lowercase),
            "alternative_names": alt_names,
            "top_candidates": top_3,
            "ocr_repaired": was_repaired,
        }

    @classmethod
    def _ocr_tsv_words(
        cls,
        tesseract_bin: str,
        pil_img: Image.Image,
        page: int = 0,
        psm: str = "3",
        min_conf: float = 10.0,
        timeout: int = 20,
    ) -> List[Dict[str, Any]]:
        """Run Tesseract TSV OCR and return word bounding boxes with confidence."""
        try:
            buf = io.BytesIO()
            pil_img.save(buf, format="PNG")
            proc = subprocess.run(
                [tesseract_bin, "stdin", "stdout", "--psm", psm, "-l", "eng", "tsv"],
                input=buf.getvalue(),
                capture_output=True,
                timeout=timeout,
                check=False,
            )
            tsv_text = (proc.stdout or b"").decode("utf-8", errors="ignore")
        except Exception as exc:
            logger.warning("Tesseract TSV OCR failed (psm=%s): %s", psm, exc)
            return []

        words: List[Dict[str, Any]] = []
        lines = tsv_text.splitlines()
        for row in lines[1:]:
            cols = row.split("\t")
            if len(cols) < 12:
                continue
            text = cols[11].strip()
            if not text:
                continue
            try:
                conf = float(cols[10])
                left = float(cols[6])
                top = float(cols[7])
                width = float(cols[8])
                height = float(cols[9])
            except ValueError:
                continue
            if conf <= min_conf or height <= 0:
                continue
            words.append({
                "page": page,
                "x0": left,
                "x1": left + width,
                "top": top,
                "h": height,
                "text": text,
                "conf": conf,
            })
        return words

    @staticmethod
    def _group_words_into_lines(
        words: List[Dict[str, Any]],
        source: str = "layout",
    ) -> List[Dict[str, Any]]:
        """Group positioned words into rows and split at column gaps."""
        if not words:
            return []
        rows: List[List[Dict[str, Any]]] = []
        for w in sorted(words, key=lambda item: (item["page"], item["top"], item["x0"])):
            r = rows[-1] if rows else None
            if (
                r
                and r[0]["page"] == w["page"]
                and abs(r[0]["top"] - w["top"]) < 0.5 * max(w["h"], r[0]["h"])
            ):
                r.append(w)
            else:
                rows.append([w])

        segments: List[List[Dict[str, Any]]] = []
        for r in rows:
            r.sort(key=lambda item: item["x0"])
            seg = [r[0]]
            for w in r[1:]:
                first_tok = seg[0]["text"].lower().rstrip(":")
                is_short_label = first_tok in ("name", "email") and len(seg) < 3
                gap = w["x0"] - seg[-1]["x1"]
                if gap > 1.5 * max(w["h"], seg[-1]["h"]) and not is_short_label:
                    segments.append(seg)
                    seg = [w]
                else:
                    seg.append(w)
            segments.append(seg)

        out: List[Dict[str, Any]] = []
        for seg in segments:
            confs = [w["conf"] for w in seg if w.get("conf") is not None]
            out.append({
                "page": seg[0]["page"],
                "x": seg[0]["x0"],
                "x1": seg[-1]["x1"],
                "top": min(w["top"] for w in seg),
                "h": statistics.median(w["h"] for w in seg),
                "text": " ".join(w["text"] for w in seg),
                "conf": statistics.median(confs) if confs else None,
                "source": source,
                "words": seg,
            })
        return out

    @classmethod
    def _ocr_tsv_words_oriented(
        cls,
        tesseract_bin: str,
        gray: Image.Image,
        page: int = 0,
        psm: str = "3",
        min_conf: float = 10.0,
    ) -> List[Dict[str, Any]]:
        """Run TSV OCR and auto-orient if bounding boxes indicate 90°/270° rotated text."""
        words = cls._ocr_tsv_words(tesseract_bin, gray, page=page, psm=psm, min_conf=min_conf)
        long_words = [w for w in words if len(w.get("text", "")) >= 4]
        if long_words:
            vertical_cnt = sum(1 for w in long_words if w["h"] > (w["x1"] - w["x0"]) * 1.2)
            if vertical_cnt > len(long_words) * 0.5:
                for angle in (90, 270):
                    rot_words = cls._ocr_tsv_words(
                        tesseract_bin,
                        gray.rotate(angle, expand=True),
                        page=page,
                        psm=psm,
                        min_conf=min_conf,
                    )
                    rot_long = [w for w in rot_words if len(w.get("text", "")) >= 4]
                    if rot_long:
                        rot_vert = sum(1 for w in rot_long if w["h"] > (w["x1"] - w["x0"]) * 1.2)
                        if rot_vert <= len(rot_long) * 0.3:
                            return rot_words
        return words

    @classmethod
    def extract_layout_lines_from_image(
        cls,
        image_bytes: bytes,
        page: int = 0,
        oriented_gray: Optional[Image.Image] = None,
    ) -> List[Dict[str, Any]]:
        """Extract layout-aware OCR lines (page, x, top, h, conf, text) from image bytes or pre-oriented gray image."""
        tesseract_bin = cls._find_tesseract_bin()
        if not tesseract_bin:
            return []
        gray = oriented_gray
        if gray is None:
            try:
                with Image.open(io.BytesIO(image_bytes)) as raw_img:
                    img = ImageOps.exif_transpose(raw_img)
                    if img.mode not in ("RGB", "L"):
                        img = img.convert("RGB")
                    _, gray = cls._preprocess_gray_for_ocr(img.convert("L"))
            except Exception as exc:
                logger.warning("Layout image preprocessing failed: %s", exc)
                return []

        words = cls._ocr_tsv_words_oriented(tesseract_bin, gray, page=page, psm="3", min_conf=10.0)
        return cls._group_words_into_lines(words, source="ocr")

    @classmethod
    def extract_layout_lines_from_pdf(
        cls,
        file_bytes: bytes,
        oriented_pages: Optional[Dict[int, Image.Image]] = None,
    ) -> List[Dict[str, Any]]:
        """Extract layout-aware lines using pdfplumber for digital PDFs, or pre-oriented OCR pages for scans."""
        if pdfplumber is not None:
            try:
                words: List[Dict[str, Any]] = []
                with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
                    for page_idx, page in enumerate(pdf.pages):
                        for w in page.extract_words(extra_attrs=["size"]) or []:
                            txt = (w.get("text") or "").strip()
                            if not txt:
                                continue
                            h = float(w.get("bottom", 0) - w.get("top", 0))
                            if h <= 0:
                                h = float(w.get("size") or 10.0)
                            words.append({
                                "page": page_idx,
                                "x0": float(w["x0"]),
                                "x1": float(w["x1"]),
                                "top": float(w["top"]),
                                "h": h,
                                "text": txt,
                                "conf": 100.0,
                            })
                if len(words) > 30 or (words and any("@" in w["text"] for w in words)):
                    return cls._group_words_into_lines(words, source="pdfplumber")
            except Exception as exc:
                logger.warning("pdfplumber layout extraction failed: %s", exc)

        tesseract_bin = cls._find_tesseract_bin()
        if tesseract_bin and oriented_pages:
            ocr_words: List[Dict[str, Any]] = []
            for idx in sorted(oriented_pages):
                ocr_words.extend(cls._ocr_tsv_words_oriented(tesseract_bin, oriented_pages[idx], page=idx, psm="3", min_conf=10.0))
            return cls._group_words_into_lines(ocr_words, source="ocr")

        if pymupdf is not None and tesseract_bin:
            try:
                doc = pymupdf.open(stream=file_bytes, filetype="pdf")
                if doc.needs_pass and not doc.authenticate(""):
                    doc.close()
                    return []
                ocr_words = []
                for idx, page in enumerate(doc):
                    if idx >= 5:
                        break
                    pix = page.get_pixmap(dpi=250)
                    with Image.open(io.BytesIO(pix.tobytes("png"))) as pil_img:
                        _, gray = cls._preprocess_gray_for_ocr(pil_img.convert("L"))
                    ocr_words.extend(cls._ocr_tsv_words(tesseract_bin, gray, page=idx, psm="3", min_conf=10.0))
                doc.close()
                return cls._group_words_into_lines(ocr_words, source="ocr")
            except Exception as exc:
                logger.warning("PDF OCR layout extraction failed: %s", exc)
        return []

    @classmethod
    def _build_ocr_page_images(
        cls,
        file_bytes: bytes,
        file_name: str,
        layout_lines: List[Dict[str, Any]],
        oriented_pages: Optional[Dict[int, Image.Image]] = None,
    ) -> Dict[int, Image.Image]:
        """Render or load preprocessed grayscale page images matching layout_lines coordinates for OCR verification."""
        if not any(l.get("source") == "ocr" and "@" in l.get("text", "") for l in layout_lines):
            return {}
        pages_needed = {l["page"] for l in layout_lines if l.get("source") == "ocr" and "@" in l.get("text", "")}
        if oriented_pages:
            cached = {p: oriented_pages[p] for p in pages_needed if p in oriented_pages}
            if len(cached) == len(pages_needed):
                return cached
        out: Dict[int, Image.Image] = {}
        fname_lower = (file_name or "").lower()
        if fname_lower.endswith(SUPPORTED_IMAGE_EXTENSIONS):
            try:
                with Image.open(io.BytesIO(file_bytes)) as raw_img:
                    img = ImageOps.exif_transpose(raw_img)
                    if img.mode not in ("RGB", "L"):
                        img = img.convert("RGB")
                    _, gray = cls._preprocess_gray_for_ocr(img.convert("L"))
                    out[0] = gray
            except Exception:
                pass
            return out
        if fname_lower.endswith(".pdf") and pymupdf is not None:
            try:
                doc = pymupdf.open(stream=file_bytes, filetype="pdf")
                for idx in sorted(pages_needed):
                    if 0 <= idx < len(doc) and idx < 5:
                        pix = doc[idx].get_pixmap(dpi=250)
                        with Image.open(io.BytesIO(pix.tobytes("png"))) as pil_img:
                            _, gray = cls._preprocess_gray_for_ocr(pil_img.convert("L"))
                            out[idx] = gray
                doc.close()
            except Exception:
                pass
        return out

    @classmethod
    def extract_layout_lines(
        cls,
        file_bytes: bytes,
        file_name: str,
        oriented_pages: Optional[Dict[int, Image.Image]] = None,
    ) -> List[Dict[str, Any]]:
        """Extract layout-aware lines for PDF or image resumes; returns [] for other formats."""
        fname_lower = (file_name or "").lower()
        if fname_lower.endswith(".pdf"):
            return cls.extract_layout_lines_from_pdf(file_bytes, oriented_pages=oriented_pages)
        if fname_lower.endswith(SUPPORTED_IMAGE_EXTENSIONS):
            return cls.extract_layout_lines_from_image(
                file_bytes,
                page=0,
                oriented_gray=(oriented_pages or {}).get(0),
            )
        return []

    @classmethod
    def extract_name(cls, text: str, file_name: str) -> Tuple[Optional[str], Optional[str]]:
        """Return (first_name, last_name) using deterministic extraction, or (None, None) for manual review."""
        res = cls.extract_candidate_name(text, file_name)
        return res["first_name"], res["last_name"]

    @classmethod
    def _apply_llm_fallback(
        cls,
        file_bytes: bytes,
        file_name: str,
        mime_type: str,
        parsed_obj: ParsedResume,
    ) -> ParsedResume:
        """
        Targeted Gemini fallback ONLY when candidate name is missing/'Candidate' or email is unverified/missing.
        Never overwrites valid deterministic fields; marks LLM-filled fields for manual review.
        """
        import json

        ft = parsed_obj.field_tracking or {}
        email_ft = ft.get("email") or {}
        flags = list((parsed_obj.extracted_attributes or {}).get("flags") or [])
        needs_name = not parsed_obj.first_name or parsed_obj.first_name == "Candidate"
        email_unverified = (
            email_ft.get("validation_status") == "unverified"
            or "unverified_ocr_email" in flags
            or not parsed_obj.email
        )
        if not (needs_name or email_unverified):
            return parsed_obj

        from app.services.llm_service import LLMService

        if not LLMService.is_configured():
            return parsed_obj

        prompt = (
            "Extract resume contact details into strict JSON with keys: "
            "first_name, last_name, email, phone, location, last_qualification, experience_years.\n"
            "Rules:\n"
            "- Only extract values clearly visible in the resume. Return null if blurred, cut off, or uncertain.\n"
            "- NEVER use Father's, Mother's, Husband's, Spouse's, or Guardian's name as the candidate name.\n"
            "- Phone should be 10-digit Indian mobile (e.g. +919876543210) if present.\n"
            "- Return ONLY valid JSON."
        )

        llm_res = LLMService.extract_json(
            prompt=prompt,
            file_bytes=file_bytes,
            mime_type=mime_type,
            raw_text=parsed_obj.raw_text,
        )
        data = llm_res.data
        if not isinstance(data, dict):
            parsed_obj.extracted_attributes["llm_fallback_meta"] = {
                "provider": llm_res.provider,
                "model": llm_res.model,
                "input_tokens": llm_res.input_tokens,
                "output_tokens": llm_res.output_tokens,
                "total_tokens": llm_res.total_tokens,
                "cost_usd": llm_res.cost_usd,
                "latency_ms": llm_res.latency_ms,
                "status": llm_res.status,
                "http_status": llm_res.http_status,
                "error": llm_res.error,
                "fields_filled": [],
            }
            if llm_res.status != "success":
                if "llm_fallback_failed" not in flags:
                    flags.append("llm_fallback_failed")
                parsed_obj.resume_status = "llm_fallback_failed"
                parsed_obj.needs_manual_review = True
                parsed_obj.extracted_attributes["resume_status"] = "llm_fallback_failed"
                parsed_obj.extracted_attributes["needs_manual_review"] = True
                parsed_obj.extracted_attributes["flags"] = flags
                parsed_obj.extracted_attributes["structured_profile"] = parsed_obj.to_json_dict()
            return parsed_obj

        fields_filled: List[str] = []

        # 1. Name (only when deterministic parser missed it or returned 'Candidate')
        if needs_name:
            fn_raw = (data.get("first_name") or "").strip()
            ln_raw = (data.get("last_name") or "").strip()
            full_cand = f"{fn_raw} {ln_raw}".strip()
            if full_cand and not re.search(r"(?i)\b(?:father|mother|husband|wife|spouse|guardian)\b", full_cand):
                words = full_cand.split()
                if cls._is_valid_person_name_words(words):
                    parsed_obj.first_name = words[0]
                    parsed_obj.last_name = " ".join(words[1:]) if len(words) > 1 else None
                    full_val = f"{parsed_obj.first_name} {parsed_obj.last_name or ''}".strip()
                    ft["name"] = {
                        "extracted_value": full_val,
                        "normalized_value": full_val,
                        "status": "extracted",
                        "source": "llm_fallback",
                        "extraction_channel": "llm_fallback",
                        "confidence": "medium",
                        "confidence_score": 0.7,
                        "validation_status": "llm_extracted",
                        "needs_manual_review": True,
                    }
                    ft["first_name"] = {**ft["name"], "extracted_value": parsed_obj.first_name, "normalized_value": parsed_obj.first_name}
                    if parsed_obj.last_name:
                        ft["last_name"] = {**ft["name"], "extracted_value": parsed_obj.last_name, "normalized_value": parsed_obj.last_name}
                    fields_filled.append("name")
                    flags = [f for f in flags if f not in ("name_needs_manual_review", "ambiguous_candidate_name")]

        # 2. Email (only when missing or unverified OCR email)
        if email_unverified and data.get("email"):
            valid_email = cls.extract_email(str(data.get("email")).strip())
            if valid_email:
                parsed_obj.email = valid_email
                ft["email"] = {
                    "extracted_value": str(data.get("email")).strip(),
                    "normalized_value": valid_email,
                    "status": "extracted",
                    "source": "llm_fallback",
                    "extraction_channel": "llm_fallback",
                    "confidence": 0.75,
                    "confidence_level": "medium",
                    "validation_status": "llm_extracted",
                    "needs_manual_review": True,
                }
                fields_filled.append("email")
                flags = [f for f in flags if f not in ("email_missing", "unverified_ocr_email", "variant_email_mismatch")]

        # 3. Phone (only when missing/placeholder)
        if (not parsed_obj.phone or parsed_obj.phone == "+91-0000000000") and data.get("phone"):
            valid_phone = cls.extract_phone(str(data.get("phone")).strip())
            if valid_phone:
                parsed_obj.phone = valid_phone
                ft["phone"] = {
                    "extracted_value": str(data.get("phone")).strip(),
                    "normalized_value": valid_phone,
                    "status": "extracted",
                    "source": "llm_fallback",
                    "extraction_channel": "llm_fallback",
                    "confidence": 0.75,
                    "confidence_level": "medium",
                    "validation_status": "llm_extracted",
                    "needs_manual_review": True,
                }
                fields_filled.append("phone")
                flags = [f for f in flags if f != "phone_missing"]

        if not parsed_obj.location and data.get("location"):
            loc = str(data.get("location")).strip()
            if loc:
                parsed_obj.location = loc
                fields_filled.append("location")

        if not parsed_obj.last_qualification and data.get("last_qualification"):
            qual = str(data.get("last_qualification")).strip()
            if qual:
                parsed_obj.last_qualification = qual
                fields_filled.append("last_qualification")

        parsed_obj.extracted_attributes["llm_fallback_meta"] = {
            "provider": llm_res.provider,
            "model": llm_res.model,
            "input_tokens": llm_res.input_tokens,
            "output_tokens": llm_res.output_tokens,
            "total_tokens": llm_res.total_tokens,
            "cost_usd": llm_res.cost_usd,
            "latency_ms": llm_res.latency_ms,
            "status": llm_res.status,
            "http_status": llm_res.http_status,
            "error": llm_res.error,
            "fields_filled": fields_filled,
        }

        if fields_filled:
            if "parsed_via_llm_fallback" not in flags:
                flags.append("parsed_via_llm_fallback")
            parsed_obj.needs_manual_review = True
            parsed_obj.field_tracking = ft
            parsed_obj.extracted_attributes["field_tracking"] = ft
            parsed_obj.extracted_attributes["flags"] = flags
            parsed_obj.extracted_attributes["needs_manual_review"] = True
            if parsed_obj.resume_status == "resume_unreadable" and parsed_obj.first_name and (parsed_obj.phone or parsed_obj.email):
                parsed_obj.resume_status = "parsed"
                parsed_obj.unreadable_reason = None
                parsed_obj.recruiter_message = None
                parsed_obj.extracted_attributes["resume_status"] = "parsed"
                parsed_obj.extracted_attributes.pop("unreadable_reason", None)
                parsed_obj.extracted_attributes.pop("recruiter_message", None)
                parsed_obj.extracted_attributes["flags"] = [
                    f for f in flags
                    if f != "resume_unreadable" and not str(f).startswith("unreadable_reason:")
                ]
            parsed_obj.extracted_attributes["structured_profile"] = parsed_obj.to_json_dict()

        return parsed_obj

    @classmethod
    def parse(
        cls,
        file_bytes: bytes,
        file_name: str,
        fallback_site: Optional[str] = None,
        quality_thresholds: Optional[Dict[str, Any]] = None,
        enable_llm_fallback: bool = False,
    ) -> ParsedResume:
        """Complete deterministic resume parsing pipeline with field-level confidence, validation & source tracking."""
        is_valid, detected_mime = cls.validate_file_type(file_bytes, file_name)
        if not is_valid:
            return ParsedResume(
                first_name=None,
                phone=None,
                raw_text="",
                is_corrupt=True,
                needs_manual_review=True,
                confidence="low",
                confidence_score=0.0,
                extracted_attributes={
                    "parsed_from": file_name,
                    "validation_error": detected_mime,
                    "flags": ["corrupt_or_unsupported_file", "name_needs_manual_review", "phone_missing", "email_missing"],
                },
            )

        is_pw_protected = False
        used_ocr = False
        fname_lower = file_name.lower()
        is_image_file = fname_lower.endswith(SUPPORTED_IMAGE_EXTENSIONS)
        ocr_meta: Dict[str, Any] = {}
        supplemental_texts: List[str] = []
        oriented_pages: Dict[int, Image.Image] = {}
        variant_disagreements: Dict[str, List[str]] = {"phone": [], "email": []}
        is_unreadable = False
        unreadable_reason: Optional[str] = None
        text_extraction_ms = 0.0
        ocr_ms = 0.0
        llm_ms = 0.0

        extract_t0 = time.perf_counter()
        if fname_lower.endswith(".pdf"):
            pdf_res = cls.extract_text_from_pdf_detailed(file_bytes, quality_thresholds=quality_thresholds)
            raw_text = pdf_res["text"]
            is_pw_protected = pdf_res["is_password_protected"]
            used_ocr = pdf_res["used_ocr"]
            ocr_ms = float(pdf_res.get("ocr_ms") or 0.0)
            text_extraction_ms = max(0.0, (time.perf_counter() - extract_t0) * 1000.0 - ocr_ms)
            ocr_meta = pdf_res.get("ocr_meta") or {}
            supplemental_texts = pdf_res.get("supplemental_texts") or []
            oriented_pages = pdf_res.get("oriented_pages") or {}
            variant_disagreements = pdf_res.get("variant_disagreements") or {"phone": [], "email": []}
            is_unreadable = bool(pdf_res.get("is_unreadable"))
            unreadable_reason = pdf_res.get("unreadable_reason")
            base_source = "ocr" if (used_ocr and len(raw_text.strip()) > 0) else "pdf_text"
        elif fname_lower.endswith((".docx", ".doc")):
            raw_text, used_ocr = cls.extract_text_from_docx(file_bytes)
            elapsed_ms = (time.perf_counter() - extract_t0) * 1000.0
            if used_ocr:
                ocr_ms = elapsed_ms
            else:
                text_extraction_ms = elapsed_ms
            base_source = "docx_text"
        elif is_image_file:
            ocr_res = cls.ocr_image_bytes_detailed(file_bytes, quality_thresholds=quality_thresholds)
            ocr_ms = (time.perf_counter() - extract_t0) * 1000.0
            raw_text = ocr_res["text"]
            supplemental_texts = ocr_res.get("supplemental_texts") or []
            if ocr_res.get("oriented_gray") is not None:
                oriented_pages[0] = ocr_res["oriented_gray"]
            variant_disagreements = ocr_res.get("variant_disagreements") or {"phone": [], "email": []}
            is_unreadable = bool(ocr_res.get("is_unreadable"))
            unreadable_reason = ocr_res.get("unreadable_reason")
            ocr_meta = {
                "best_variant": ocr_res.get("best_variant"),
                "best_psm": ocr_res.get("best_psm"),
                "best_angle": ocr_res.get("best_angle"),
                "best_score": ocr_res.get("best_score"),
                "quality_metrics": ocr_res.get("quality_metrics"),
                "candidates": ocr_res.get("candidates") or [],
            }
            used_ocr = True
            base_source = "ocr"
        else:
            raw_text = ""
            base_source = "none"

        if is_pw_protected:
            return ParsedResume(
                first_name=None,
                phone=None,
                raw_text="",
                is_password_protected=True,
                needs_manual_review=True,
                confidence="low",
                confidence_score=0.0,
                extracted_attributes={
                    "parsed_from": file_name,
                    "flags": ["password_protected_pdf", "needs_manual_action", "name_needs_manual_review", "phone_missing", "email_missing"],
                },
            )

        layout_lines = cls.extract_layout_lines(file_bytes, file_name, oriented_pages=oriented_pages)

        is_scanned = len(raw_text.strip()) < 30

        # Extract emails using layout-aware lines + enlarged-crop OCR verification
        ocr_page_images = cls._build_ocr_page_images(file_bytes, file_name, layout_lines, oriented_pages=oriented_pages)
        email_details = cls.extract_emails_detailed(
            raw_text,
            lines=layout_lines,
            page_images=ocr_page_images,
            is_ocr=bool(used_ocr or is_image_file),
        )
        email_source = base_source if email_details else "none"
        if not email_details and supplemental_texts:
            for s_txt in supplemental_texts:
                s_emails = cls.extract_emails_detailed(s_txt, is_ocr=True)
                if s_emails:
                    email_details = s_emails
                    email_source = "ocr_alternative"
                    break

        all_emails = [e["normalized_value"] for e in email_details]
        primary_email_detail = email_details[0] if email_details else None
        email = primary_email_detail["normalized_value"] if primary_email_detail else None
        email_unverified = bool(primary_email_detail and primary_email_detail.get("validation_status") == "unverified")

        name_info = cls.extract_candidate_name(raw_text, file_name, lines=layout_lines, email=email)

        # Extract phones from primary text, then check supplemental OCR candidates if missing
        phone_details = cls.extract_phones_detailed(raw_text)
        phone_source = base_source if phone_details else "none"
        if not phone_details and supplemental_texts:
            for s_txt in supplemental_texts:
                s_phones = cls.extract_phones_detailed(s_txt)
                if s_phones:
                    phone_details = s_phones
                    phone_source = "ocr_alternative"
                    break

        all_phones = [p["normalized_value"] for p in phone_details]
        primary_phone_detail = phone_details[0] if phone_details else None
        phone = primary_phone_detail["normalized_value"] if primary_phone_detail else None
        phone_ocr_corrected = bool(primary_phone_detail and primary_phone_detail.get("ocr_corrected"))

        dob = cls.extract_dob(raw_text)
        loc_info = cls.extract_location_detailed(raw_text, fallback_site)
        location = loc_info["location"]
        qualifications = cls.extract_qualifications(raw_text)
        qualification = qualifications[0] if qualifications else None
        skills = cls.extract_skills(raw_text)
        experience_years = cls.extract_experience(raw_text)

        phone_variant_mismatch = len(variant_disagreements.get("phone") or []) > 1
        email_variant_mismatch = len(variant_disagreements.get("email") or []) > 1

        flags: List[str] = []
        if is_unreadable:
            flags.append("resume_unreadable")
            if unreadable_reason:
                flags.append(f"unreadable_reason:{unreadable_reason}")
        if is_scanned:
            flags.append("scanned_resume_needs_ocr")
        elif used_ocr:
            flags.append("parsed_via_ocr")
        if name_info["needs_manual_review"]:
            flags.append("name_needs_manual_review")
        if name_info["source"] == "filename_fallback":
            flags.append("name_from_filename_fallback")
        if name_info.get("alternative_names") and name_info["needs_manual_review"]:
            flags.append("ambiguous_candidate_name")
        if phone is None:
            flags.append("phone_missing")
        elif phone_ocr_corrected:
            flags.append("unverified_ocr_phone")
        if phone_variant_mismatch:
            flags.append("variant_phone_mismatch")
        if email is None:
            flags.append("email_missing")
        elif email_unverified:
            flags.append("unverified_ocr_email")
        if email_variant_mismatch:
            flags.append("variant_email_mismatch")

        name_src = name_info["source"]
        name_conf_score = float(name_info.get("confidence_score", 0.0))
        name_val_status = (
            "valid"
            if name_info["status"] == "extracted"
            else ("fallback" if name_info["status"] == "fallback" else "manual_review")
        )
        full_name_val = (
            f"{name_info['first_name'] or ''} {name_info['last_name'] or ''}".strip()
            if name_info["first_name"]
            else None
        )

        phone_conf = float(primary_phone_detail["confidence"]) if primary_phone_detail else 0.0
        email_conf = float(primary_email_detail["confidence"]) if primary_email_detail else 0.0
        loc_source = loc_info["source"]

        def _conf_level(score: float) -> str:
            if score >= 0.8:
                return "high"
            if score >= 0.5:
                return "medium"
            return "low"

        field_tracking = {
            "name": {
                "extracted_value": full_name_val,
                "normalized_value": full_name_val,
                "status": name_info["status"],
                "source": name_src,
                "extraction_channel": base_source if name_src == "resume_text" else name_src,
                "confidence": name_info["confidence"],
                "confidence_score": name_conf_score,
                "validation_status": name_val_status,
                "needs_manual_review": bool(name_info["needs_manual_review"]),
            },
            "first_name": {
                "extracted_value": name_info["first_name"],
                "normalized_value": name_info["first_name"],
                "status": name_info["status"],
                "source": name_src,
                "extraction_channel": base_source if name_src == "resume_text" else name_src,
                "confidence": name_conf_score,
                "confidence_level": name_info["confidence"],
                "validation_status": name_val_status,
                "needs_manual_review": bool(name_info["needs_manual_review"]),
            },
            "last_name": {
                "extracted_value": name_info["last_name"],
                "normalized_value": name_info["last_name"],
                "status": "extracted" if name_info["last_name"] else "missing",
                "source": name_src if name_info["last_name"] else "none",
                "extraction_channel": (base_source if name_src == "resume_text" else name_src) if name_info["last_name"] else "none",
                "confidence": name_conf_score if name_info["last_name"] else 0.0,
                "confidence_level": name_info["confidence"] if name_info["last_name"] else "low",
                "validation_status": name_val_status if name_info["last_name"] else "missing",
                "needs_manual_review": bool(name_info["needs_manual_review"]),
            },
            "full_name": {
                "extracted_value": full_name_val,
                "normalized_value": full_name_val,
                "status": name_info["status"],
                "source": name_src,
                "extraction_channel": base_source if name_src == "resume_text" else name_src,
                "confidence": name_conf_score,
                "confidence_level": name_info["confidence"],
                "validation_status": name_val_status,
                "needs_manual_review": bool(name_info["needs_manual_review"]),
            },
            "phone": {
                "extracted_value": primary_phone_detail["raw_value"] if primary_phone_detail else None,
                "normalized_value": phone,
                "status": "extracted" if primary_phone_detail else "missing",
                "source": "resume_text" if primary_phone_detail else "none",
                "extraction_channel": phone_source,
                "confidence": phone_conf,
                "confidence_level": _conf_level(phone_conf),
                "validation_status": primary_phone_detail["validation_status"] if primary_phone_detail else "missing",
                "needs_manual_review": (primary_phone_detail is None) or phone_ocr_corrected or phone_variant_mismatch,
                "ocr_corrected": phone_ocr_corrected,
                "variant_disagreement": phone_variant_mismatch,
                "variant_values": variant_disagreements.get("phone") or [],
            },
            "email": {
                "extracted_value": primary_email_detail["raw_value"] if primary_email_detail else None,
                "normalized_value": email,
                "status": "extracted" if primary_email_detail else "missing",
                "source": "resume_text" if primary_email_detail else "none",
                "extraction_channel": email_source,
                "confidence": email_conf,
                "confidence_level": _conf_level(email_conf),
                "validation_status": primary_email_detail["validation_status"] if primary_email_detail else "missing",
                "needs_manual_review": (primary_email_detail is None) or email_unverified or email_variant_mismatch,
                "ocr_second_read": primary_email_detail.get("ocr_second_read") if primary_email_detail else None,
                "ocr_second_read_agreed": primary_email_detail.get("ocr_second_read_agreed") if primary_email_detail else None,
                "variant_disagreement": email_variant_mismatch,
                "variant_values": variant_disagreements.get("email") or [],
            },
            "dob": {
                "extracted_value": dob,
                "normalized_value": dob,
                "status": "extracted" if dob else "missing",
                "source": "resume_text" if dob else "none",
                "extraction_channel": base_source if dob else "none",
                "confidence": 0.9 if dob else 0.0,
                "confidence_level": "high" if dob else "low",
                "validation_status": "valid" if dob else "missing",
                "needs_manual_review": False,
            },
            "location": {
                "extracted_value": location,
                "normalized_value": location,
                "status": loc_info["status"],
                "source": loc_source,
                "extraction_channel": base_source if loc_source == "resume_text" else loc_source,
                "confidence": 0.85 if loc_info["source"] == "resume_text" else (0.55 if location else 0.0),
                "confidence_level": "high" if loc_info["source"] == "resume_text" else ("medium" if location else "low"),
                "validation_status": "valid" if loc_info["source"] == "resume_text" else ("fallback" if location else "missing"),
                "needs_manual_review": False,
            },
            "qualification": {
                "extracted_value": qualification,
                "normalized_value": qualification,
                "status": "extracted" if qualification else "missing",
                "source": "resume_text" if qualification else "none",
                "extraction_channel": base_source if qualification else "none",
                "confidence": 0.9 if qualification else 0.0,
                "confidence_level": "high" if qualification else "low",
                "validation_status": "valid" if qualification else "missing",
                "needs_manual_review": False,
            },
            "skills": {
                "extracted_value": skills,
                "normalized_value": skills,
                "status": "extracted" if skills else "missing",
                "source": "resume_text" if skills else "none",
                "extraction_channel": base_source if skills else "none",
                "confidence": 0.85 if skills else 0.0,
                "confidence_level": "high" if skills else "low",
                "validation_status": "valid" if skills else "missing",
                "needs_manual_review": False,
            },
            "experience_years": {
                "extracted_value": experience_years,
                "normalized_value": experience_years,
                "status": "extracted" if experience_years is not None else "missing",
                "source": "resume_text" if experience_years is not None else "none",
                "extraction_channel": base_source if experience_years is not None else "none",
                "confidence": 0.9 if experience_years is not None else 0.0,
                "confidence_level": "high" if experience_years is not None else "low",
                "validation_status": "valid" if experience_years is not None else "missing",
                "needs_manual_review": False,
            },
        }

        # Conservative overall confidence: one strong field must not hide missing/unverified critical fields
        overall_score = round((name_conf_score + phone_conf + email_conf) / 3.0, 2)
        if is_unreadable or is_scanned or name_info["needs_manual_review"] or (phone is None and email is None) or phone_ocr_corrected or phone_variant_mismatch or email_variant_mismatch:
            overall_conf = "low"
        elif email_unverified:
            overall_conf = "low" if (primary_email_detail and primary_email_detail.get("ocr_second_read_agreed") is False) else "medium"
        elif phone is not None and email is not None and name_info["status"] == "extracted":
            overall_conf = "high"
        else:
            overall_conf = "medium"

        overall_manual_review = bool(
            is_unreadable
            or name_info["needs_manual_review"]
            or (phone is None and email is None)
            or phone_ocr_corrected
            or email_unverified
            or phone_variant_mismatch
            or email_variant_mismatch
        )

        resume_status = "resume_unreadable" if is_unreadable else "parsed"
        recruiter_message = "Please upload a clearer resume" if is_unreadable else None

        parsed_obj = ParsedResume(
            first_name=name_info["first_name"],
            last_name=name_info["last_name"],
            email=email,
            phone=phone,
            dob=dob,
            location=location,
            last_qualification=qualification,
            qualifications=qualifications,
            skills=skills,
            experience_years=experience_years,
            raw_text=raw_text,
            field_tracking=field_tracking,
            needs_manual_review=overall_manual_review,
            resume_status=resume_status,
            unreadable_reason=unreadable_reason,
            recruiter_message=recruiter_message,
            confidence=overall_conf,
            confidence_score=overall_score,
            extracted_attributes={
                "parsed_from": file_name,
                "mime_type": detected_mime,
                "all_phones": all_phones,
                "phone_details": phone_details,
                "all_emails": all_emails,
                "email_details": email_details,
                "detected_qualification": qualification,
                "detected_qualifications": qualifications,
                "detected_skills": skills,
                "detected_location": location,
                "field_tracking": field_tracking,
                "needs_manual_review": overall_manual_review,
                "resume_status": resume_status,
                "unreadable_reason": unreadable_reason,
                "recruiter_message": recruiter_message,
                "variant_disagreements": variant_disagreements if (phone_variant_mismatch or email_variant_mismatch) else {},
                "confidence": overall_conf,
                "confidence_score": overall_score,
                "flags": flags,
                "alternative_names": name_info.get("alternative_names", []),
                "is_scanned_image": is_image_file or used_ocr,
                "used_ocr": used_ocr,
                "ocr_engine": "tesseract" if used_ocr else None,
                "ocr_meta": ocr_meta if ocr_meta else None,
                "layout_lines_count": len(layout_lines),
                "parser_version": cls.PARSER_VERSION,
                "top_name_candidates": name_info.get("top_candidates", []),
            },
        )
        parsed_obj.extracted_attributes["structured_profile"] = parsed_obj.to_json_dict()
        if enable_llm_fallback:
            llm_t0 = time.perf_counter()
            parsed_obj = cls._apply_llm_fallback(
                file_bytes=file_bytes,
                file_name=file_name,
                mime_type=detected_mime,
                parsed_obj=parsed_obj,
            )
            llm_ms = (time.perf_counter() - llm_t0) * 1000.0
        parsed_obj.timings_ms = {
            "text_extraction_ms": round(text_extraction_ms, 2),
            "ocr_ms": round(ocr_ms, 2),
            "llm_ms": round(llm_ms, 2),
        }
        return parsed_obj
