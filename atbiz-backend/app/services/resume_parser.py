import re
import io
import os
import logging
import shutil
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
    confidence: str = "high"
    confidence_score: float = 1.0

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
            "field_tracking": self.field_tracking,
            "needs_manual_review": self.needs_manual_review,
            "confidence": self.confidence,
            "confidence_score": self.confidence_score,
            "flags": self.extracted_attributes.get("flags", []),
        }

class ResumeParser:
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
        """Correct slight tilt (-3° to +3°) using horizontal projection variance on a downsampled copy."""
        try:
            w, h = gray_img.size
            if w < 100 or h < 100:
                return gray_img
            scale = min(1.0, 600.0 / max(w, h))
            small = gray_img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.BILINEAR)
            arr = 255.0 - np.asarray(small, dtype=np.float32)

            def _proj_var(a: np.ndarray) -> float:
                row_sums = a.sum(axis=1)
                return float(np.var(row_sums))

            base_var = _proj_var(arr)
            best_angle = 0.0
            best_var = base_var
            for angle in (-3.0, -1.5, 1.5, 3.0):
                rot = small.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=255)
                rot_arr = 255.0 - np.asarray(rot, dtype=np.float32)
                v = _proj_var(rot_arr)
                if v > best_var:
                    best_var = v
                    best_angle = angle
            if best_angle != 0.0 and best_var > base_var * 1.12:
                return gray_img.rotate(best_angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
        except Exception:
            pass
        return gray_img

    @classmethod
    def _build_ocr_variants(cls, gray_img: Image.Image) -> Dict[str, Image.Image]:
        """Generate selective preprocessing variants (autocontrast, adaptive threshold, high-contrast sharp)."""
        variants: Dict[str, Image.Image] = {}
        auto = ImageOps.autocontrast(gray_img)
        variants["autocontrast"] = auto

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
    def ocr_image_bytes_detailed(cls, image_bytes: bytes) -> Dict[str, Any]:
        """
        Run multi-variant, orientation-aware Tesseract OCR and select the highest-quality
        candidate without blindly concatenating outputs. Preserves alternative candidates.
        """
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
            }

        try:
            with Image.open(io.BytesIO(image_bytes)) as raw_img:
                img = ImageOps.exif_transpose(raw_img)
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                w, h = img.size
                if w > 0 and w < 1400:
                    scale = 3 if w < 1050 else 2
                    new_w = min(3600, w * scale)
                    new_h = min(3600, int(h * (new_w / w)))
                    img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
                gray = cls._deskew_image(img.convert("L"))
                gray = ImageOps.expand(gray, border=24, fill=255)
        except Exception as exc:
            logger.warning("Failed to preprocess image for OCR: %s", exc)
            return {
                "text": "",
                "best_variant": None,
                "best_psm": None,
                "best_angle": 0,
                "best_score": 0,
                "candidates": [],
                "supplemental_texts": [],
            }

        variants = cls._build_ocr_variants(gray)
        candidates: List[Dict[str, Any]] = []

        def _try_candidate(pil_img: Image.Image, variant_name: str, psm: str, angle: int) -> Dict[str, Any]:
            txt = cls._run_tesseract_pil(tesseract_bin, pil_img, psm=psm)
            sc = cls._score_ocr_text(txt)
            has_p = bool(cls.extract_phones_detailed(txt))
            has_e = bool(cls.extract_emails_detailed(txt))
            cand = {
                "variant": variant_name,
                "psm": psm,
                "angle": angle,
                "score": sc,
                "has_phone": has_p,
                "has_email": has_e,
                "text": txt,
            }
            candidates.append(cand)
            return cand

        # 1. Baseline: autocontrast @ 0 deg, psm 3
        best = _try_candidate(variants["autocontrast"], "autocontrast", "3", 0)

        # 2. Check rotations if 0 deg has poor text or is missing BOTH phone and email,
        #    OR if either contact field is missing and 0 deg has low readable word density.
        alpha_count_0 = len(re.findall(r'\b[a-zA-Z]{3,}\b', best["text"]))
        if (not best["has_phone"] and not best["has_email"]) or alpha_count_0 < 12:
            for angle in (270, 90, 180):
                rot_img = variants["autocontrast"].rotate(angle, expand=True)
                rot_cand = _try_candidate(rot_img, "autocontrast", "3", angle)
                if rot_cand["score"] > best["score"]:
                    best = rot_cand
                if best["has_phone"] and best["has_email"] and len(re.findall(r'\b[a-zA-Z]{3,}\b', best["text"])) >= 15:
                    break

        winning_angle = best["angle"]
        base_gray = gray.rotate(winning_angle, expand=True) if winning_angle else gray
        oriented_variants = cls._build_ocr_variants(base_gray) if winning_angle else variants

        # 3. If EITHER phone OR email is still missing, try alternate PSMs (6=block, 11=sparse/sidebars)
        if not best["has_phone"] or not best["has_email"]:
            for psm in ("6", "11"):
                cand = _try_candidate(oriented_variants["autocontrast"], "autocontrast", psm, winning_angle)
                if cand["score"] > best["score"]:
                    best = cand
                if best["has_phone"] and best["has_email"]:
                    break

        # 4. If EITHER phone OR email is still missing (or low score), try adaptive_thresh & high_contrast_sharp
        if not best["has_phone"] or not best["has_email"] or best["score"] < 80:
            for vname in ("adaptive_thresh", "high_contrast_sharp"):
                vimg = oriented_variants.get(vname)
                if vimg is None:
                    continue
                for psm in ("3", "6"):
                    cand = _try_candidate(vimg, vname, psm, winning_angle)
                    if cand["score"] > best["score"]:
                        best = cand
                    if best["has_phone"] and best["has_email"]:
                        break
                if best["has_phone"] and best["has_email"]:
                    break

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
        }

    @classmethod
    def ocr_image_bytes(cls, image_bytes: bytes) -> str:
        """
        Run Tesseract OCR on image bytes with EXIF orientation, deskewing,
        multi-variant preprocessing, multi-PSM fallback, and auto-rotation.
        """
        return cls.ocr_image_bytes_detailed(image_bytes)["text"]

    @classmethod
    def extract_text_from_pdf(cls, file_bytes: bytes) -> Tuple[str, bool, bool]:
        """
        Extract text from PDF bytes using pypdf, PyMuPDF fallback, and OCR for scanned/image PDFs.
        Returns (text, is_password_protected, used_ocr).
        """
        text = ""
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            if reader.is_encrypted:
                try:
                    reader.decrypt("")
                except Exception:
                    return "", True, False
            text_parts = []
            for page in reader.pages:
                extracted = page.extract_text()
                if extracted:
                    text_parts.append(extracted)
            text = "\n".join(text_parts).strip()
        except (FileNotDecryptedError, PdfReadError):
            return "", True, False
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
                    return "", True, False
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
        needs_ocr = (
            len(text.strip()) < 50
            or cls.extract_phone(text) is None
            or cls.extract_email(text) is None
        )
        if needs_ocr and pymupdf is not None:
            try:
                doc = pymupdf.open(stream=file_bytes, filetype="pdf")
                ocr_parts = []
                for idx, page in enumerate(doc):
                    if idx >= 5:
                        break
                    pix = page.get_pixmap(dpi=250)
                    page_ocr = cls.ocr_image_bytes(pix.tobytes("png"))
                    if page_ocr:
                        ocr_parts.append(page_ocr)
                doc.close()
                ocr_text = "\n".join(ocr_parts).strip()
                if ocr_text:
                    used_ocr = True
                    text = f"{text}\n{ocr_text}".strip() if text.strip() else ocr_text
            except Exception as exc:
                logger.warning("PDF OCR fallback failed: %s", exc)

        return text, False, used_ocr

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

    @staticmethod
    def extract_emails_detailed(text: str) -> List[Dict[str, Any]]:
        """
        Extract valid email addresses with raw and normalized values, handling
        spaces around @/dots and OCR line-breaks around @ without merging unrelated text.
        """
        if not text:
            return []
        # Normalize spaces and single line-break around @ (e.g. "john @ gmail.com" or "john@\ngmail.com")
        normalized_text = re.sub(
            r'([a-zA-Z0-9_.+-])[ \t]*(?:\r?\n[ \t]*)?@[ \t]*(?:\r?\n[ \t]*)?([a-zA-Z0-9-]+)',
            r'\1@\2',
            text,
        )
        # Normalize spaces around dots inside domain/local parts (e.g. "gmail . com")
        normalized_text = re.sub(
            r'([a-zA-Z0-9])[ \t]*\.[ \t]*([a-zA-Z0-9])',
            r'\1.\2',
            normalized_text,
        )
        pattern = r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+'
        results: List[Dict[str, Any]] = []
        seen: set = set()
        domain_re = re.compile(r'^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,10}$')

        for match in re.finditer(pattern, normalized_text):
            raw_val = match.group(0)
            email = raw_val.lower()
            email = re.sub(r'^[_\-+.:]+|[_\-+.:]+$', '', email)
            email = re.sub(r'^(?:e-?mail|emailid|mail|id|gmail)[_\-+.:]+', '', email)
            if '@' not in email:
                continue
            local, domain = email.split('@', 1)
            if not local or not domain_re.match(domain):
                continue
            if email not in seen:
                seen.add(email)
                results.append({
                    "raw_value": raw_val,
                    "normalized_value": email,
                    "confidence": 0.95,
                    "validation_status": "valid",
                })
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
        'ms excel', 'data entry', 'customer service', 'lobby assistant'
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
    _SKIP_WORDS = _ROLE_WORDS | _COMPANY_WORDS | {
        'phone', 'mobile', 'email', 'gmail', 'yahoo', 'outlook', 'hotmail',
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
        w_lowers = [w.replace('.', '').lower() for w in words]
        if any(wl in cls._SKIP_HEADERS or wl in cls._SKIP_WORDS for wl in w_lowers):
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

    @classmethod
    def extract_candidate_name(cls, text: str, file_name: str) -> Dict[str, Any]:
        """
        Deterministic, positional & contextual candidate name extractor:
        1. Explicit 'Name: ...' labels across the document (high confidence)
        2. Context-scored header/contact-adjacent lines across top 60 lines (supports 2-column & tables)
        3. Ambiguity check: flags manual review if top candidates tie/near-tie
        4. Cleaned filename fallback (marked low confidence + needs_manual_review)
        5. None + manual review flag
        """
        def _clean_segment(seg: str) -> Optional[str]:
            cleaned = re.sub(
                r'^(?:Name|Full\s*Name|Candidate\s*Name|Applicant\s*Name)[\s:\-]+',
                '', seg, flags=re.IGNORECASE
            ).strip()
            cleaned = re.sub(r'^[^a-zA-Z0-9]+|[^a-zA-Z0-9.]+$', '', cleaned)
            clean_lower = cleaned.lower()
            if not clean_lower or clean_lower in cls._SKIP_HEADERS:
                return None
            if any(clean_lower.startswith(h) for h in (
                'resume', 'curriculum', 'career objective', 'objective',
                'technical skills', 'academic qualification', 'educational qualification',
                'personal detail', 'personal info', 'contact detail', 'work experience',
                'father', 'date of birth', 'address', 'gmail', 'email', 'mob', 'contact no',
                'key skills', 'core competencies', 'professional summary', 'declaration'
            )):
                return None
            cleaned = re.sub(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+', '', cleaned)
            cleaned = re.sub(r'(?:(?:\+?91|0)[\s\-]?)?[6-9]\d{9}', '', cleaned)
            cleaned = re.sub(r'https?://\S+', '', cleaned).strip()
            # Separate glued initial+surname like "A.Kumar" -> "A. Kumar" if not a degree acronym
            if cleaned.lower() not in cls._DEGREE_DOT_ACRONYMS:
                cleaned = re.sub(r'\b([A-Za-z])\.([A-Za-z]{2,})', r'\1. \2', cleaned)
            words = cleaned.split()
            # Strip leading sidebar/template label words (e.g. "CONTACT SURAJ KUMAR JHA" from 2-column OCR)
            while len(words) > 1 and words[0].replace('.', '').lower() in {
                'contact', 'resume', 'cv', 'profile', 'biodata', 'bio', 'summary', 'header', 'details'
            }:
                words.pop(0)
            if not (1 <= len(words) <= 5):
                return None
            if not all(w.replace('.', '').replace('-', '').replace("'", '').isalpha() for w in words):
                return None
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
                return None
            return " ".join(words)

        def _format_parts(name_str: str) -> Tuple[str, Optional[str]]:
            parts = name_str.split()
            first_n = parts[0].capitalize() if parts[0].islower() else parts[0]
            last_n = " ".join(p.capitalize() if p.islower() else p for p in parts[1:]) if len(parts) > 1 else None
            return first_n, last_n

        raw_lines = [l.strip() for l in re.split(r'[\r\n]+', text or "") if l.strip()]
        email_local = ""
        first_email = cls.extract_email(text or "")
        if first_email and "@" in first_email:
            email_local = re.sub(r'[^a-z]', '', first_email.split("@")[0].lower())

        # Pass 1: Explicit "Name: ..." labels across the resume
        for raw_line in raw_lines[:80]:
            segments = [s.strip() for s in re.split(r'(?:[\t\|•]+|\s{3,})', raw_line) if s.strip()]
            for seg in segments:
                if re.match(r'^(?:Name|Full\s*Name|Candidate\s*Name|Applicant\s*Name)[\s:\-]+', seg, flags=re.IGNORECASE):
                    cand = _clean_segment(seg)
                    if cand:
                        fn, ln = _format_parts(cand)
                        return {
                            "first_name": fn,
                            "last_name": ln,
                            "source": "resume_text",
                            "status": "extracted",
                            "confidence": "high",
                            "confidence_score": 0.95,
                            "needs_manual_review": False,
                            "alternative_names": [],
                        }

        # Pass 2: Contextual & positional scoring across top 60 lines (supports 2-column & sidebars)
        scored_candidates: Dict[str, int] = {}
        for idx, raw_line in enumerate(raw_lines[:60]):
            segments = [s.strip() for s in re.split(r'(?:[\t\|•]+|\s{3,})', raw_line) if s.strip()]
            for seg in segments:
                cand = _clean_segment(seg)
                if not cand:
                    continue
                words = cand.split()
                score = 0
                if idx <= 2:
                    score += 8
                elif idx <= 8:
                    score += 5
                elif idx <= 20:
                    score += 2
                else:
                    score += 1
                if 2 <= len(words) <= 3:
                    score += 4
                if all(w.isupper() or w.istitle() for w in words):
                    score += 2
                nearby_start = max(0, idx - 3)
                nearby_text = "\n".join(raw_lines[nearby_start: idx + 4])
                if cls.extract_phone(nearby_text) or cls.extract_email(nearby_text):
                    score += 6
                if email_local and any(len(w.replace('.', '')) >= 3 and w.replace('.', '').lower() in email_local for w in words):
                    score += 7
                norm_key = cand.lower()
                if score > scored_candidates.get(norm_key, -1):
                    scored_candidates[norm_key] = score
                    # Store display casing
                    scored_candidates[f"__disp__{norm_key}"] = cand  # type: ignore[assignment]

        ranked = sorted(
            ((k, v) for k, v in scored_candidates.items() if not k.startswith("__disp__")),
            key=lambda x: x[1],
            reverse=True,
        )

        if ranked:
            best_key, best_score = ranked[0]
            best_cand = str(scored_candidates[f"__disp__{best_key}"])
            second_score = ranked[1][1] if len(ranked) > 1 else -999
            is_ambiguous = len(ranked) > 1 and (best_score - second_score) <= 1 and best_score < 14
            alt_names = [str(scored_candidates[f"__disp__{k}"]) for k, _ in ranked[1:3]]

            if is_ambiguous:
                return {
                    "first_name": None,
                    "last_name": None,
                    "source": "resume_text",
                    "status": "manual_review",
                    "confidence": "low",
                    "confidence_score": 0.45,
                    "needs_manual_review": True,
                    "alternative_names": [best_cand] + alt_names,
                }

            fn, ln = _format_parts(best_cand)
            conf_score = min(0.95, round(0.55 + (best_score / 30.0), 2))
            return {
                "first_name": fn,
                "last_name": ln,
                "source": "resume_text",
                "status": "extracted",
                "confidence": "high" if best_score >= 8 else "medium",
                "confidence_score": conf_score,
                "needs_manual_review": False,
                "alternative_names": alt_names,
            }

        # Pass 3: Filename fallback (never trusted automatically; flagged for review)
        fn_cand = cls.extract_name_from_filename(file_name)
        if fn_cand:
            fn, ln = _format_parts(fn_cand)
            return {
                "first_name": fn,
                "last_name": ln,
                "source": "filename_fallback",
                "status": "fallback",
                "confidence": "low",
                "confidence_score": 0.35,
                "needs_manual_review": True,
                "alternative_names": [],
            }

        # Pass 4: Manual review required (no invented name)
        return {
            "first_name": None,
            "last_name": None,
            "source": "none",
            "status": "manual_review",
            "confidence": "low",
            "confidence_score": 0.0,
            "needs_manual_review": True,
            "alternative_names": [],
        }

    @classmethod
    def extract_name(cls, text: str, file_name: str) -> Tuple[Optional[str], Optional[str]]:
        """Return (first_name, last_name) using deterministic extraction, or (None, None) for manual review."""
        res = cls.extract_candidate_name(text, file_name)
        return res["first_name"], res["last_name"]

    @classmethod
    def parse(cls, file_bytes: bytes, file_name: str, fallback_site: Optional[str] = None) -> ParsedResume:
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

        if fname_lower.endswith(".pdf"):
            raw_text, is_pw_protected, used_ocr = cls.extract_text_from_pdf(file_bytes)
            base_source = "ocr" if (used_ocr and len(raw_text.strip()) > 0) else "pdf_text"
        elif fname_lower.endswith((".docx", ".doc")):
            raw_text, used_ocr = cls.extract_text_from_docx(file_bytes)
            base_source = "docx_text"
        elif is_image_file:
            ocr_res = cls.ocr_image_bytes_detailed(file_bytes)
            raw_text = ocr_res["text"]
            supplemental_texts = ocr_res.get("supplemental_texts") or []
            ocr_meta = {
                "best_variant": ocr_res.get("best_variant"),
                "best_psm": ocr_res.get("best_psm"),
                "best_angle": ocr_res.get("best_angle"),
                "best_score": ocr_res.get("best_score"),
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

        is_scanned = len(raw_text.strip()) < 30
        name_info = cls.extract_candidate_name(raw_text, file_name)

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

        # Extract emails from primary text, then check supplemental OCR candidates if missing
        email_details = cls.extract_emails_detailed(raw_text)
        email_source = base_source if email_details else "none"
        if not email_details and supplemental_texts:
            for s_txt in supplemental_texts:
                s_emails = cls.extract_emails_detailed(s_txt)
                if s_emails:
                    email_details = s_emails
                    email_source = "ocr_alternative"
                    break

        all_emails = [e["normalized_value"] for e in email_details]
        primary_email_detail = email_details[0] if email_details else None
        email = primary_email_detail["normalized_value"] if primary_email_detail else None

        dob = cls.extract_dob(raw_text)
        loc_info = cls.extract_location_detailed(raw_text, fallback_site)
        location = loc_info["location"]
        qualifications = cls.extract_qualifications(raw_text)
        qualification = qualifications[0] if qualifications else None
        skills = cls.extract_skills(raw_text)
        experience_years = cls.extract_experience(raw_text)

        flags: List[str] = []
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
        if email is None:
            flags.append("email_missing")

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
                "needs_manual_review": (primary_phone_detail is None) or phone_ocr_corrected,
                "ocr_corrected": phone_ocr_corrected,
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
                "needs_manual_review": primary_email_detail is None,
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

        # Conservative overall confidence: one strong field must not hide missing critical fields
        overall_score = round((name_conf_score + phone_conf + email_conf) / 3.0, 2)
        if is_scanned or name_info["needs_manual_review"] or (phone is None and email is None) or phone_ocr_corrected:
            overall_conf = "low"
        elif phone is not None and email is not None and name_info["status"] == "extracted":
            overall_conf = "high"
        else:
            overall_conf = "medium"

        overall_manual_review = bool(
            name_info["needs_manual_review"]
            or (phone is None and email is None)
            or phone_ocr_corrected
        )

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
                "confidence": overall_conf,
                "confidence_score": overall_score,
                "flags": flags,
                "alternative_names": name_info.get("alternative_names", []),
                "is_scanned_image": is_image_file or used_ocr,
                "used_ocr": used_ocr,
                "ocr_engine": "tesseract" if used_ocr else None,
                "ocr_meta": ocr_meta if ocr_meta else None,
            },
        )
        parsed_obj.extracted_attributes["structured_profile"] = parsed_obj.to_json_dict()
        return parsed_obj
