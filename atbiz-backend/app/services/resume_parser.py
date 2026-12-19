import re
import io
import os
import shutil
import subprocess
import zipfile
from typing import Optional, Dict, Any, Tuple
from pydantic import BaseModel
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError, PdfReadError
from docx import Document
from PIL import Image, ImageOps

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
    first_name: str
    last_name: Optional[str] = None
    email: Optional[str] = None
    phone: str
    dob: Optional[str] = None
    location: Optional[str] = None
    last_qualification: Optional[str] = None
    experience_years: Optional[float] = 0.0
    raw_text: str
    extracted_attributes: Dict[str, Any] = {}
    is_password_protected: bool = False
    is_corrupt: bool = False
    confidence: str = "high"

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
    def _run_tesseract_pil(tesseract_bin: str, pil_img: Image.Image, psm: str = "3") -> str:
        """Encode a PIL image as PNG and run Tesseract OCR."""
        try:
            buf = io.BytesIO()
            pil_img.save(buf, format="PNG")
            proc = subprocess.run(
                [tesseract_bin, "stdin", "stdout", "--psm", psm, "-l", "eng"],
                input=buf.getvalue(),
                capture_output=True,
                timeout=30,
                check=False,
            )
            return (proc.stdout or b"").decode("utf-8", errors="ignore").strip()
        except Exception:
            return ""

    @classmethod
    def _score_ocr_text(cls, text: str) -> int:
        """Score OCR output by contact fields and readable words (to detect rotated scans)."""
        if not text:
            return 0
        score = 0
        if cls.extract_phone(text):
            score += 50
        if cls.extract_email(text):
            score += 50
        alpha_words = re.findall(r'\b[a-zA-Z]{3,}\b', text)
        score += min(len(alpha_words), 40)
        return score

    @classmethod
    def ocr_image_bytes(cls, image_bytes: bytes) -> str:
        """
        Run Tesseract OCR on image bytes with EXIF orientation, autocontrast,
        upscaling, multi-PSM fallback, and auto-rotation for sideways phone photos.
        """
        tesseract_bin = cls._find_tesseract_bin()
        if not tesseract_bin:
            return ""

        try:
            with Image.open(io.BytesIO(image_bytes)) as raw_img:
                img = ImageOps.exif_transpose(raw_img)
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                # Upscale smaller screenshots/scans so small email/phone text is crisp
                w, h = img.size
                if w > 0 and w < 1400:
                    scale = 2 if w >= 700 else 3
                    img = img.resize((w * scale, h * scale), Image.Resampling.LANCZOS)
                img = ImageOps.autocontrast(img.convert("L"))
        except Exception:
            return ""

        best_img = img
        best_text = cls._run_tesseract_pil(tesseract_bin, img, psm="3")
        best_score = cls._score_ocr_text(best_text)

        # If 0° orientation missed contact info or produced gibberish (sideways photo), test rotations
        if cls.extract_phone(best_text) is None and cls.extract_email(best_text) is None:
            for angle in (270, 90, 180):
                rotated = img.rotate(angle, expand=True)
                rot_text = cls._run_tesseract_pil(tesseract_bin, rotated, psm="3")
                rot_score = cls._score_ocr_text(rot_text)
                if rot_score > best_score:
                    best_score = rot_score
                    best_text = rot_text
                    best_img = rotated
                if cls.extract_phone(best_text) and cls.extract_email(best_text):
                    break

        # If --psm 3 missed phone or email, also try --psm 6 on the winning orientation
        if cls.extract_phone(best_text) is None or cls.extract_email(best_text) is None:
            psm6_text = cls._run_tesseract_pil(tesseract_bin, best_img, psm="6")
            if psm6_text:
                if cls._score_ocr_text(psm6_text) > best_score:
                    best_text = psm6_text
                elif (cls.extract_phone(psm6_text) and not cls.extract_phone(best_text)) or (
                    cls.extract_email(psm6_text) and not cls.extract_email(best_text)
                ):
                    best_text = f"{best_text}\n{psm6_text}".strip()

        return best_text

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
        except Exception:
            text = ""

        # PyMuPDF text extraction fallback (handles multi-column / font-encoded PDFs better than pypdf)
        if pymupdf is not None and (
            len(text) < 50
            or (cls.extract_phone(text) is None and cls.extract_email(text) is None)
        ):
            try:
                doc = pymupdf.open(stream=file_bytes, filetype="pdf")
                if doc.needs_pass and not doc.authenticate(""):
                    return "", True, False
                mupdf_parts = [p.get_text("text") or "" for p in doc]
                mupdf_text = "\n".join(part for part in mupdf_parts if part.strip()).strip()
                if len(mupdf_text) > len(text) or (
                    (cls.extract_phone(mupdf_text) or cls.extract_email(mupdf_text))
                    and not (cls.extract_phone(text) or cls.extract_email(text))
                ):
                    text = mupdf_text
                doc.close()
            except Exception:
                pass

        # OCR fallback for scanned PDFs or PDFs where contact header is an embedded image
        used_ocr = False
        needs_ocr = (
            len(text.strip()) < 50
            or (cls.extract_phone(text) is None and cls.extract_email(text) is None)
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
            except Exception:
                pass

        return text, False, used_ocr

    @classmethod
    def extract_text_from_docx(cls, file_bytes: bytes) -> Tuple[str, bool]:
        """Extract plain text from DOCX bytes (paragraphs, tables, and OCR on embedded images if needed)."""
        text = ""
        try:
            doc = Document(io.BytesIO(file_bytes))
            parts = []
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
        if len(text.strip()) < 50 or (cls.extract_phone(text) is None and cls.extract_email(text) is None):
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
            except Exception:
                pass

        return text, used_ocr

    @staticmethod
    def extract_phone(text: str) -> Optional[str]:
        """
        Match valid 10-digit Indian phone numbers with optional +91/0 prefix.
        Avoid matching across date ranges like 2019-2021 or 01/09/2021.
        Handles labels with spacing/dashes/periods/newlines like 'MOBILE NO. +91 9646--948970' or 'MOBILE\\n8726665872'.
        """
        # First priority: labelled phone numbers (allow at most one newline between label and number)
        labelled = r'\b(?:ph(?:\s*\.?\s*no\.?)?|phone|mob(?:ile)?(?:\s*\.?\s*no\.?)?|cell|contact(?:\s*no\.?)?|call|tel(?:ephone)?|whatsapp)\b[^\d\n]*(?:\n\s*)?(?:(?:\+?91|0)[^\d\n]*)?([6-9](?:[ \t\-]*\d){9})\b'
        m = re.search(labelled, text, re.IGNORECASE)
        if m:
            digits = re.sub(r'\D', '', m.group(1))
            if len(digits) == 10:
                return '+91' + digits

        # Second priority: explicit +91 / 91 prefixed phone numbers
        explicit = r'(?:(?:\+|00)?91[\s.\-]*)([6-9](?:[ \t\-]*\d){9})\b'
        m = re.search(explicit, text)
        if m:
            digits = re.sub(r'\D', '', m.group(1))
            if len(digits) == 10:
                return '+91' + digits

        # Third priority: standalone 10-digit mobile number not embedded in longer numbers or slash-dates
        standalone = r'(?<![\d\/])([6-9](?:[ \t\-]*\d){9})(?![\d\/])'
        for match in re.finditer(standalone, text):
            digits = re.sub(r'\D', '', match.group(1))
            if len(digits) == 10:
                return '+91' + digits

        # Fourth priority: OCR digit-confusion fallback strictly after an explicit phone label
        ocr_label = r'\b(?:ph(?:\s*\.?\s*no\.?)?|phone|mob(?:ile)?(?:\s*\.?\s*no\.?)?|cell|contact(?:\s*no\.?)?|tel(?:ephone)?|whatsapp)\b\s*[:\-]?\s*([^\n|]{8,25})'
        ocr_map = str.maketrans({'O': '0', 'o': '0', 'I': '1', 'l': '1', 'S': '5', 's': '5', 'B': '8', 'Z': '2'})
        for m in re.finditer(ocr_label, text, re.IGNORECASE):
            raw_snip = m.group(1)
            if sum(1 for c in raw_snip if c.isdigit()) < 6:
                continue
            fixed = raw_snip.translate(ocr_map)
            digits = re.sub(r'\D', '', fixed)
            if len(digits) == 12 and digits.startswith('91'):
                digits = digits[2:]
            elif len(digits) == 11 and digits.startswith('0'):
                digits = digits[1:]
            if len(digits) == 10 and digits[0] in '6789':
                return '+91' + digits

        return None

    @staticmethod
    def extract_email(text: str) -> Optional[str]:
        """Match standard email addresses, stripping leading/trailing punctuation and labels."""
        # Normalize minor OCR spacing around '@' or common domain dots (e.g., 'user @gmail.com')
        normalized_text = re.sub(r'([a-zA-Z0-9_.+-])\s*@\s*([a-zA-Z0-9-]+)', r'\1@\2', text)
        pattern = r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+'
        match = re.search(pattern, normalized_text)
        if match:
            email = match.group(0).lower()
            # Strip leading/trailing hyphens, dots, colons
            email = re.sub(r'^[_\-+.:]+|[_\-+.:]+$', '', email)
            # Strip prefixes like 'emailid-', 'id-', 'gmail:'
            email = re.sub(r'^(?:email|emailid|id|gmail)[_\-+.:]+', '', email)
            if '@' in email and len(email.split('@')[0]) > 0:
                return email
        return None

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
    def extract_qualification(text: str) -> Optional[str]:
        """Detect highest academic qualification from standard terms."""
        qualifications = [
            'B.Tech', 'B.E.', 'M.Tech', 'M.E.', 'BCA', 'MCA', 'B.Sc', 'M.Sc',
            'B.Com', 'M.Com', 'BBA', 'MBA', 'Diploma', 'ITI', '12th', '10th',
            'Higher Secondary', 'Senior Secondary', 'Graduation', 'Post Graduation'
        ]
        for q in qualifications:
            # Case insensitive whole-word match
            pattern = r'\b' + re.escape(q) + r'\b'
            if re.search(pattern, text, re.IGNORECASE):
                return q
        return None

    @staticmethod
    def extract_location(text: str, fallback_site: Optional[str] = None) -> Optional[str]:
        """Match common Indian cities/states or use the site folder name."""
        common_locations = [
            'Delhi', 'New Delhi', 'Gurgaon', 'Gurugram', 'Noida', 'Ghaziabad',
            'Chandigarh', 'Punjab', 'Haryana', 'Uttar Pradesh', 'Bihar', 'Patna',
            'Jharkhand', 'Ranchi', 'Orissa', 'Odisha', 'Bhubaneswar', 'West Bengal', 'Kolkata',
            'Mumbai', 'Pune', 'Bangalore', 'Bengaluru', 'Hyderabad', 'Chennai', 'Jaipur', 'Rewari'
        ]
        for loc in common_locations:
            if re.search(r'\b' + re.escape(loc) + r'\b', text, re.IGNORECASE):
                return loc
        return fallback_site

    @staticmethod
    def extract_name_from_filename(file_name: str) -> Optional[str]:
        """Extract clean person name from file name (e.g. Naukri_KaranVeer[2y_5m].pdf -> Karan Veer)."""
        fname = re.sub(r'\.(pdf|docx?|doc|jpe?g|png|webp|bmp|tiff?)$', '', file_name, flags=re.IGNORECASE)
        fname = re.sub(r'\[.*?\]|\(.*?\)|（.*?）', ' ', fname)
        fname = re.sub(r'[_\-]+', ' ', fname).strip()
        fname = re.sub(r'\b(naukri|resume|cv|updated|full|photo|no\s*years?|screenshot|img|scan)\b', ' ', fname, flags=re.IGNORECASE)
        fname = re.sub(r'([a-z])([A-Z])', r'\1 \2', fname)
        words = [w for w in fname.split() if w.isalpha() and w.lower() not in ('resume', 'cv', 'naukri', 'pdf', 'docx', 'updated', 'jpg', 'jpeg', 'png')]
        if words:
            return " ".join(words[:3])
        return None

    @staticmethod
    def extract_name(text: str, file_name: str) -> tuple[str, Optional[str]]:
        """
        Extract candidate's first and last name from top lines or file name.
        Handles tabs, headers, labels, 2-column OCR layouts, and file naming patterns.
        """
        SKIP_HEADERS = {
            'resume', 'curriculum', 'vitae', 'curriculum vitae', 'cv', 'bio data', 'biodata',
            'profile', 'objective', 'career objective', 'summary', 'professional summary',
            'personal profile', 'personal details', 'personal information', 'personal info',
            'skills', 'technical skills', 'key skills', 'key skills & competencies',
            'basic computer knowledge', 'education', 'educational qualification',
            'educational qualifications', 'qualification', 'qualifications',
            'academic qualification', 'academic qualifications', 'extra qualification',
            'experience', 'work experience', 'employment history', 'projects', 'declaration',
            'hobbies', 'strength', 'strengths', 'accomplishments', 'contact', 'contact info',
            'contact details', 'contact information', 'details', 'address', 'mobile',
            'mobile no', 'mob no', 'contact no', 'phone', 'email', 'email id', 'gmail id',
            'father name', "father's name", 'fathers name', 'date of birth', 'dob',
            'languages', 'language known', 'languages known', 'gender', 'nationality',
            'marital status', 'religion', 'male', 'female', 'indian', 'hindi', 'english',
            'married', 'unmarried', 'single'
        }
        SKIP_WORDS = {
            'phone', 'mobile', 'email', 'gmail', 'address', 'male', 'female', 'married',
            'unmarried', 'single', 'indian', 'resume', 'cv', 'objective', 'qualification',
            'experience', 'skills', 'contact', 'details', 'father', 'mother', 'dob', 'birth',
            'nationality', 'language', 'languages', 'gender', 'hobbies', 'strength',
            'declaration', 'curriculum', 'vitae', 'post', 'dist', 'thana', 'village',
            'nagar', 'pur', 'road', 'street', 'sector', 'block', 'pin', 'pincode',
            'security', 'guard', 'supervisor', 'operator', 'graduate', 'aspiring',
            'professional', 'manager', 'engineer', 'technician', 'executive', 'helper',
            'driver', 'fitter', 'electrician', 'excel', 'disciplined', 'responsible',
            'hard', 'working', 'hardworking'
        }

        candidate_name = None
        raw_lines = [l.strip() for l in re.split(r'[\r\n]+', text) if l.strip()]

        for raw_line in raw_lines[:25]:
            # Inspect segments separated by tabs, pipes, or bullets
            segments = [s.strip() for s in re.split(r'[\t\|•]+', raw_line) if s.strip()]
            for seg in segments:
                cleaned = re.sub(r'^(?:Name|Full\s*Name|Candidate\s*Name|Applicant\s*Name)[\s:\-]+', '', seg, flags=re.IGNORECASE).strip()
                cleaned = re.sub(r'^[^a-zA-Z0-9]+|[^a-zA-Z0-9.]+$', '', cleaned)
                clean_lower = cleaned.lower()
                if not clean_lower or clean_lower in SKIP_HEADERS:
                    continue
                if any(clean_lower.startswith(h) for h in (
                    'resume', 'curriculum', 'career objective', 'objective',
                    'technical skills', 'academic qualification', 'educational qualification',
                    'personal detail', 'personal info', 'contact detail', 'work experience',
                    'father', 'date of birth', 'address', 'gmail', 'email', 'mob', 'contact no'
                )):
                    continue
                cleaned = re.sub(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+', '', cleaned)
                cleaned = re.sub(r'(?:(?:\+?91|0)[\s\-]?)?[6-9]\d{9}', '', cleaned)
                cleaned = re.sub(r'https?://\S+', '', cleaned).strip()
                words = cleaned.split()
                if 1 <= len(words) <= 4 and all(w.replace('.', '').isalpha() for w in words):
                    # Skip 1-word 1-2 char OCR noise (e.g. 'Ee', 'Ad') from decorative icons/borders
                    if len(words) == 1 and len(words[0].replace('.', '')) <= 2:
                        continue
                    w_lowers = [w.replace('.', '').lower() for w in words]
                    if not any(wl in SKIP_HEADERS or wl in SKIP_WORDS for wl in w_lowers):
                        candidate_name = " ".join(words)
                        break
            if candidate_name:
                break

        if not candidate_name:
            candidate_name = ResumeParser.extract_name_from_filename(file_name)

        if not candidate_name:
            candidate_name = "Candidate"

        parts = candidate_name.split()
        first_name = parts[0].capitalize() if parts[0].islower() else parts[0]
        last_name = " ".join(p.capitalize() if p.islower() else p for p in parts[1:]) if len(parts) > 1 else None
        return first_name, last_name

    @classmethod
    def parse(cls, file_bytes: bytes, file_name: str, fallback_site: Optional[str] = None) -> ParsedResume:
        """Complete resume parsing pipeline with integrity, image OCR, and scanned PDF handling."""
        is_valid, detected_mime = cls.validate_file_type(file_bytes, file_name)
        if not is_valid:
            return ParsedResume(
                first_name="Candidate",
                phone="+91-0000000000",
                raw_text="",
                is_corrupt=True,
                confidence="low",
                extracted_attributes={
                    "parsed_from": file_name,
                    "validation_error": detected_mime,
                    "flags": ["corrupt_or_unsupported_file"]
                }
            )

        is_pw_protected = False
        used_ocr = False
        fname_lower = file_name.lower()
        is_image_file = fname_lower.endswith(SUPPORTED_IMAGE_EXTENSIONS)

        if fname_lower.endswith(".pdf"):
            raw_text, is_pw_protected, used_ocr = cls.extract_text_from_pdf(file_bytes)
        elif fname_lower.endswith((".docx", ".doc")):
            raw_text, used_ocr = cls.extract_text_from_docx(file_bytes)
        elif is_image_file:
            raw_text = cls.ocr_image_bytes(file_bytes)
            used_ocr = True
        else:
            raw_text = ""

        if is_pw_protected:
            return ParsedResume(
                first_name="Candidate",
                phone="+91-0000000000",
                raw_text="",
                is_password_protected=True,
                confidence="low",
                extracted_attributes={
                    "parsed_from": file_name,
                    "flags": ["password_protected_pdf", "needs_manual_action"]
                }
            )

        is_scanned = len(raw_text.strip()) < 30
        first_name, last_name = cls.extract_name(raw_text, file_name)
        phone = cls.extract_phone(raw_text) or "+91-0000000000"
        email = cls.extract_email(raw_text)
        dob = cls.extract_dob(raw_text)
        location = cls.extract_location(raw_text, fallback_site)
        qualification = cls.extract_qualification(raw_text)

        flags = []
        if is_scanned:
            flags.append("scanned_resume_needs_ocr")
        elif used_ocr:
            flags.append("parsed_via_ocr")

        return ParsedResume(
            first_name=first_name,
            last_name=last_name,
            email=email,
            phone=phone,
            dob=dob,
            location=location,
            last_qualification=qualification,
            raw_text=raw_text,
            confidence="low" if is_scanned else "high",
            extracted_attributes={
                "parsed_from": file_name,
                "mime_type": detected_mime,
                "detected_qualification": qualification,
                "detected_location": location,
                "flags": flags,
                "is_scanned_image": is_image_file or used_ocr,
                "used_ocr": used_ocr,
                "ocr_engine": "tesseract" if used_ocr else None,
            }
        )
