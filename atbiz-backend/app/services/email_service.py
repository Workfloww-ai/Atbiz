import base64
import html
import ipaddress
import json
import os
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
import httpx
from typing import Any, Dict, List, Optional, Tuple
from app.config import settings

GMAIL_SEND_SCOPES = ["https://www.googleapis.com/auth/gmail.send"]

class EmailService:
    """
    Handles transactional emails for Sparq Platform.
    Sends via Resend API when RESEND_API_KEY is configured.
    Falls back to structured console logging during local development.
    """

    @staticmethod
    def send_welcome_email(
        to_email: str,
        full_name: str,
        temporary_password: str,
        organization_name: Optional[str] = None,
        role_name: str = "Team Member",
        assigned_modules: Optional[list] = None,
        from_email: Optional[str] = None,
        from_name: Optional[str] = None,
    ) -> bool:
        base_url = (settings.FRONTEND_URL or "https://sparq.workfloww.ai").strip().rstrip("/")
        login_url = f"{base_url}/login"
        modules_str = ", ".join(assigned_modules) if assigned_modules else "Standard Access"
        org_name = (organization_name or "").strip() or None

        safe_full_name = html.escape(full_name)
        safe_role_name = html.escape(role_name)
        safe_email = html.escape(to_email)
        safe_modules = html.escape(modules_str)
        safe_password = html.escape(temporary_password)

        if org_name:
            safe_org = html.escape(org_name)
            header_subtitle = f"Enterprise Recruitment &amp; Operations &bull; Client Workspace: {safe_org}"
            invite_line = (
                f"You have been invited to join <strong>{safe_org}</strong> on the "
                f"<strong>sparq</strong> platform as <strong>{safe_role_name}</strong>."
            )
            footer_line = f"Powered by Workfloww.ai for {safe_org}. This is an automated system notification."
            subject = f"Welcome to {org_name} - Your sparq Credentials"
        else:
            header_subtitle = "Enterprise Recruitment &amp; Operations Platform"
            invite_line = (
                f"You have been invited to join the <strong>sparq</strong> platform "
                f"as <strong>{safe_role_name}</strong>."
            )
            footer_line = "Powered by Workfloww.ai. This is an automated system notification."
            subject = "Welcome to sparq - Your sparq Credentials"

        html_content = f"""
        <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 8px;">
            <div style="border-bottom: 2px solid #0f172a; padding-bottom: 12px; margin-bottom: 20px;">
                <h2 style="color: #0f172a; margin: 0; font-size: 20px; font-weight: 700;">sparq</h2>
                <p style="color: #64748b; margin: 4px 0 0 0; font-size: 13px;">{header_subtitle}</p>
            </div>
            <p style="color: #334155; font-size: 15px;">Hello <strong>{safe_full_name}</strong>,</p>
            <p style="color: #334155; font-size: 14px; line-height: 1.5;">
                {invite_line}
            </p>
            
            <div style="background-color: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 16px; margin: 20px 0;">
                <p style="margin: 0 0 8px 0; font-size: 13px; color: #475569;"><strong>Your Account Credentials:</strong></p>
                <p style="margin: 4px 0; font-size: 14px; color: #1e293b;"><strong>Email:</strong> {safe_email}</p>
                <p style="margin: 4px 0; font-size: 14px; color: #1e293b;"><strong>Temporary Password:</strong> <code style="background: #e2e8f0; padding: 2px 6px; border-radius: 4px; font-size: 15px; font-weight: 600;">{safe_password}</code></p>
                <p style="margin: 8px 0 0 0; font-size: 12px; color: #b45309;">⚠️ You will be prompted to choose a permanent password upon your first sign in.</p>
            </div>

            <p style="font-size: 13px; color: #64748b; margin: 12px 0;">
                <strong>Assigned Modules:</strong> {safe_modules}
            </p>

            <div style="margin: 24px 0;">
                <a href="{login_url}" style="background-color: #0f172a; color: #ffffff; padding: 10px 20px; text-decoration: none; border-radius: 6px; font-size: 14px; font-weight: 600; display: inline-block;">
                    Log In to sparq &rarr;
                </a>
            </div>

            <hr style="border: 0; border-top: 1px solid #e2e8f0; margin: 24px 0;" />
            <p style="font-size: 11px; color: #94a3b8; margin: 0;">
                {footer_line}
            </p>
        </div>
        """

        if settings.RESEND_API_KEY:
            custom_from_email = (from_email or "").strip()
            custom_from_name = (from_name or "").strip()
            if custom_from_email and "@" in custom_from_email and "\r" not in custom_from_email and "\n" not in custom_from_email:
                from_header = (
                    formataddr((custom_from_name, custom_from_email))
                    if custom_from_name and "\r" not in custom_from_name and "\n" not in custom_from_name
                    else custom_from_email
                )
            else:
                from_header = settings.RESEND_FROM_EMAIL
            try:
                res = httpx.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "from": from_header,
                        "to": [to_email],
                        "subject": subject,
                        "html": html_content
                    },
                    timeout=10.0
                )
                if res.status_code in (200, 201):
                    print(f"✅ Welcome email sent via Resend to: {to_email}")
                    return True
                else:
                    print(f"❌ Resend API error ({res.status_code}): {res.text}")
            except Exception as e:
                print(f"❌ Failed to dispatch email via Resend: {e}")

        # Development Fallback: Structured Console Output
        print("\n" + "=" * 65)
        print("📧 [SPARQ EMAIL SERVICE - DEVELOPMENT MODE]")
        print(f"To:                 {to_email} ({full_name})")
        if org_name:
            print(f"Organization/Client:{org_name}")
        print(f"Role:               {role_name}")
        print(f"Assigned Modules:   {modules_str}")
        print(f"Temporary Password: {temporary_password}")
        print(f"Login URL:          {login_url}")
        print("=" * 65 + "\n")
        return True

    @staticmethod
    def send_password_reset_email(
        to_email: str,
        reset_url: str,
        full_name: Optional[str] = None,
    ) -> bool:
        safe_name = html.escape((full_name or "").strip() or "there")
        safe_url = html.escape(reset_url, quote=True)
        subject = "Reset your sparq password"

        html_content = f"""
        <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 8px;">
            <div style="border-bottom: 2px solid #0f172a; padding-bottom: 12px; margin-bottom: 20px;">
                <h2 style="color: #0f172a; margin: 0; font-size: 20px; font-weight: 700;">sparq</h2>
                <p style="color: #64748b; margin: 4px 0 0 0; font-size: 13px;">Enterprise Recruitment &amp; Operations Platform</p>
            </div>
            <p style="color: #334155; font-size: 15px;">Hello <strong>{safe_name}</strong>,</p>
            <p style="color: #334155; font-size: 14px; line-height: 1.5;">
                We received a request to reset the password for your <strong>sparq</strong> account.
                Click the button below to choose a new password:
            </p>
            <div style="margin: 24px 0;">
                <a href="{safe_url}" style="background-color: #0f172a; color: #ffffff; padding: 10px 20px; text-decoration: none; border-radius: 6px; font-size: 14px; font-weight: 600; display: inline-block;">
                    Reset Password &rarr;
                </a>
            </div>
            <p style="font-size: 12px; color: #64748b; line-height: 1.5;">
                If you didn&apos;t request a password reset, you can safely ignore this email.
            </p>
            <hr style="border: 0; border-top: 1px solid #e2e8f0; margin: 24px 0;" />
            <p style="font-size: 11px; color: #94a3b8; margin: 0;">
                Powered by Workfloww.ai. This is an automated system notification.
            </p>
        </div>
        """

        if settings.RESEND_API_KEY:
            try:
                res = httpx.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "from": settings.RESEND_FROM_EMAIL,
                        "to": [to_email],
                        "subject": subject,
                        "html": html_content,
                    },
                    timeout=10.0,
                )
                if res.status_code in (200, 201):
                    print(f"✅ Password reset email sent via Resend to: {to_email}")
                    return True
                else:
                    print(f"❌ Resend API error ({res.status_code}): {res.text}")
                    return False
            except Exception as e:
                print(f"❌ Failed to dispatch password reset email via Resend: {e}")
                return False

        print("\n" + "=" * 65)
        print("📧 [SPARQ PASSWORD RESET - DEVELOPMENT MODE]")
        print(f"To:        {to_email}")
        print(f"Reset URL: {reset_url}")
        print("=" * 65 + "\n")
        return True

    @staticmethod
    def _format_sender(from_email: str, from_name: Optional[str] = None) -> str:
        clean_email = (from_email or "").strip()
        clean_name = (from_name or "").strip()
        if clean_name and "<" not in clean_email:
            return formataddr((clean_name, clean_email))
        return clean_email

    @staticmethod
    def _validate_single_line_header(value: str, field_name: str) -> str:
        if "\r" in value or "\n" in value:
            raise ValueError(f"Invalid {field_name}: header must not contain newlines.")
        return value

    @staticmethod
    def _is_disallowed_ip(ip_obj: ipaddress._BaseAddress) -> bool:
        return (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        )

    @staticmethod
    def _resolve_vetted_smtp_ip(smtp_host: str, smtp_port: int) -> Tuple[Optional[str], Optional[str]]:
        host = (smtp_host or "").strip().lower().rstrip(".")
        if not host:
            return None, "Offer email settings missing smtp_host."
        if smtp_port <= 0 or smtp_port > 65535:
            return None, "Invalid SMTP port."
        if host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
            return None, f"SMTP host '{smtp_host}' is not allowed."

        try:
            ip_literal = ipaddress.ip_address(host)
            if EmailService._is_disallowed_ip(ip_literal):
                return None, f"SMTP host '{smtp_host}' resolves to a restricted network address."
            return str(ip_literal), None
        except ValueError:
            pass

        try:
            addr_info = socket.getaddrinfo(host, smtp_port, type=socket.SOCK_STREAM)
        except socket.gaierror:
            return None, f"Could not resolve SMTP host '{smtp_host}'."

        vetted_ips: List[str] = []
        for _, _, _, _, sockaddr in addr_info:
            ip_str = sockaddr[0].split("%", 1)[0]
            ip_obj = ipaddress.ip_address(ip_str)
            if EmailService._is_disallowed_ip(ip_obj):
                return None, f"SMTP host '{smtp_host}' resolves to a restricted network address."
            vetted_ips.append(ip_str)

        if not vetted_ips:
            return None, f"Could not resolve SMTP host '{smtp_host}'."
        return vetted_ips[0], None

    @staticmethod
    def _validate_smtp_destination(smtp_host: str, smtp_port: int) -> Optional[str]:
        _, err = EmailService._resolve_vetted_smtp_ip(smtp_host, smtp_port)
        return err

    @staticmethod
    def _match_tenant_sender_map(raw_map: str, tenant_id: str, from_email: str) -> bool:
        try:
            tenant_map = json.loads(raw_map)
        except json.JSONDecodeError:
            return False
        allowed = tenant_map.get(tenant_id, [])
        if isinstance(allowed, str):
            allowed = [allowed]
        norm_email = from_email.strip().lower()
        for entry in allowed:
            rule = str(entry).strip().lower()
            if not rule:
                continue
            if rule.startswith("@") and norm_email.endswith(rule):
                return True
            if norm_email == rule:
                return True
        return False

    @staticmethod
    def _is_gmail_sender_authorized(from_email: str, email_config: Dict[str, Any]) -> bool:
        tenant_id = str(email_config.get("tenant_id") or "").strip()
        if not tenant_id:
            return False
        raw_map = (getattr(settings, "GMAIL_DELEGATION_TENANT_MAP", "") or "").strip()
        if raw_map:
            return EmailService._match_tenant_sender_map(raw_map, tenant_id, from_email)

        allowed_default = (getattr(settings, "OFFER_FROM_EMAIL", "") or "").strip().lower()
        return bool(allowed_default and from_email.strip().lower() == allowed_default)

    @staticmethod
    def _is_resend_sender_authorized(from_email: str, email_config: Optional[Dict[str, Any]]) -> bool:
        if not email_config:
            return True
        raw_map = (getattr(settings, "RESEND_TENANT_SENDER_MAP", "") or "").strip()
        if not raw_map:
            return True
        tenant_id = str(email_config.get("tenant_id") or "").strip()
        if not tenant_id:
            return False
        return EmailService._match_tenant_sender_map(raw_map, tenant_id, from_email)

    @staticmethod
    def _build_offer_mime_message(
        *,
        from_email: str,
        from_name: Optional[str],
        to_email: str,
        reply_to: Optional[str],
        subject: str,
        html_content: str,
        pdf_bytes: Optional[bytes] = None,
        pdf_filename: str = "Offer_Letter.pdf",
        cc_emails: Optional[List[str]] = None,
        bcc_emails: Optional[List[str]] = None,
    ) -> Tuple[EmailMessage, str]:
        EmailService._validate_single_line_header(from_email, "from_email")
        if from_name:
            EmailService._validate_single_line_header(from_name, "from_name")
        EmailService._validate_single_line_header(to_email, "to_email")
        EmailService._validate_single_line_header(subject, "subject")
        if reply_to:
            EmailService._validate_single_line_header(reply_to, "reply_to")
        for addr in (cc_emails or []):
            EmailService._validate_single_line_header(addr, "cc")
        for addr in (bcc_emails or []):
            EmailService._validate_single_line_header(addr, "bcc")

        msg = EmailMessage()
        msg_id = make_msgid(domain=from_email.split("@", 1)[1])
        msg["Subject"] = subject
        msg["From"] = EmailService._format_sender(from_email, from_name)
        msg["To"] = to_email
        if cc_emails:
            msg["Cc"] = ", ".join(cc_emails)
        if bcc_emails:
            msg["Bcc"] = ", ".join(bcc_emails)
        msg["Message-ID"] = msg_id
        if reply_to:
            msg["Reply-To"] = reply_to

        msg.set_content("Please view this offer letter in an HTML-capable email client.")
        msg.add_alternative(html_content, subtype="html")

        if pdf_bytes:
            msg.add_attachment(
                pdf_bytes,
                maintype="application",
                subtype="pdf",
                filename=pdf_filename,
            )
        return msg, msg_id

    @staticmethod
    def _build_gmail_service(from_email: str, email_config: Dict[str, Any]):
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        auth_mode = (email_config.get("google_auth_mode") or "service_account").strip().lower()
        creds = None

        if auth_mode == "oauth":
            refresh_token = (email_config.get("google_oauth_refresh_token") or "").strip()
            if refresh_token and os.path.exists(settings.OAUTH_CLIENT_FILE):
                with open(settings.OAUTH_CLIENT_FILE, "r", encoding="utf-8") as f:
                    client_cfg = json.load(f)
                oauth_section = client_cfg.get("installed") or client_cfg.get("web") or {}
                creds = Credentials(
                    token=None,
                    refresh_token=refresh_token,
                    token_uri=oauth_section.get("token_uri", "https://oauth2.googleapis.com/token"),
                    client_id=oauth_section.get("client_id"),
                    client_secret=oauth_section.get("client_secret"),
                    scopes=GMAIL_SEND_SCOPES,
                )
            elif os.path.exists(settings.OFFER_GMAIL_TOKEN_FILE):
                if not EmailService._is_gmail_sender_authorized(from_email, email_config):
                    raise RuntimeError(
                        f"Sender '{from_email}' is not authorized for shared Google OAuth credentials."
                    )
                creds = Credentials.from_authorized_user_file(settings.OFFER_GMAIL_TOKEN_FILE, GMAIL_SEND_SCOPES)

            if not creds:
                raise RuntimeError(
                    "Google OAuth credentials for offer email are not configured "
                    "(provide google_oauth_refresh_token + credentials.json, or token_offer_gmail.json)."
                )
            if not creds.valid and creds.refresh_token:
                creds.refresh(Request())
        else:
            sa_json_env = (getattr(settings, "GOOGLE_SERVICE_ACCOUNT_JSON", "") or "").strip()
            if sa_json_env:
                sa_info = json.loads(sa_json_env)
                base_creds = service_account.Credentials.from_service_account_info(
                    sa_info, scopes=GMAIL_SEND_SCOPES
                )
            elif os.path.exists(settings.GOOGLE_SERVICE_ACCOUNT_FILE):
                base_creds = service_account.Credentials.from_service_account_file(
                    settings.GOOGLE_SERVICE_ACCOUNT_FILE, scopes=GMAIL_SEND_SCOPES
                )
            else:
                raise RuntimeError(
                    "Google Service Account credentials not found for Gmail API "
                    "(set GOOGLE_SERVICE_ACCOUNT_JSON or place service_account.json)."
                )
            if not EmailService._is_gmail_sender_authorized(from_email, email_config):
                raise RuntimeError(
                    f"Sender '{from_email}' is not authorized for Google Workspace service-account delegation."
                )
            creds = base_creds.with_subject(from_email)

        return build("gmail", "v1", credentials=creds, cache_discovery=False)

    @staticmethod
    def _send_offer_via_gmail(
        *,
        to_email: str,
        subject: str,
        html_content: str,
        email_config: Dict[str, Any],
        pdf_bytes: Optional[bytes] = None,
        pdf_filename: str = "Offer_Letter.pdf",
        cc_emails: Optional[List[str]] = None,
        bcc_emails: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        from_email = (email_config.get("from_email") or "").strip()
        from_name = (email_config.get("from_name") or "").strip() or None
        reply_to = (email_config.get("reply_to_email") or "").strip() or None

        if not from_email or "@" not in from_email:
            return {
                "success": False,
                "delivery_status": "failed",
                "provider": "gmail",
                "from_email": from_email or None,
                "provider_message_id": None,
                "subject": subject,
                "error": "Offer email settings missing a valid from_email.",
            }

        try:
            msg, _ = EmailService._build_offer_mime_message(
                from_email=from_email,
                from_name=from_name,
                to_email=to_email,
                reply_to=reply_to,
                subject=subject,
                html_content=html_content,
                pdf_bytes=pdf_bytes,
                pdf_filename=pdf_filename,
                cc_emails=cc_emails,
                bcc_emails=bcc_emails,
            )
            raw_message = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
            gmail = EmailService._build_gmail_service(from_email, email_config)
            sent = gmail.users().messages().send(userId="me", body={"raw": raw_message}).execute()
            gmail_msg_id = sent.get("id")
            print(f"✅ Offer email sent via Google Workspace Gmail API ({from_email}) to: {to_email} (id={gmail_msg_id})")
            return {
                "success": True,
                "delivery_status": "sent",
                "provider": "gmail",
                "from_email": from_email,
                "provider_message_id": gmail_msg_id,
                "subject": subject,
                "error": None,
            }
        except Exception as e:
            err_text = f"Failed to dispatch offer email via Gmail API: {e}"
            print(f"❌ {err_text}")
            return {
                "success": False,
                "delivery_status": "failed",
                "provider": "gmail",
                "from_email": from_email,
                "provider_message_id": None,
                "subject": subject,
                "error": err_text,
            }

    @staticmethod
    def _send_offer_via_smtp(
        *,
        to_email: str,
        subject: str,
        html_content: str,
        email_config: Dict[str, Any],
        pdf_bytes: Optional[bytes] = None,
        pdf_filename: str = "Offer_Letter.pdf",
        cc_emails: Optional[List[str]] = None,
        bcc_emails: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        from_email = (email_config.get("from_email") or "").strip()
        from_name = (email_config.get("from_name") or "").strip() or None
        reply_to = (email_config.get("reply_to_email") or "").strip() or None
        smtp_host = (email_config.get("smtp_host") or "").strip()
        smtp_port = int(email_config.get("smtp_port") or 587)
        smtp_username = (email_config.get("smtp_username") or from_email).strip()
        smtp_password = (email_config.get("smtp_password") or "").strip()
        use_ssl = bool(email_config.get("smtp_use_ssl", False))
        use_tls = bool(email_config.get("smtp_use_tls", True))

        if not from_email or "@" not in from_email:
            return {
                "success": False,
                "delivery_status": "failed",
                "provider": "smtp",
                "from_email": from_email or None,
                "provider_message_id": None,
                "subject": subject,
                "error": "Offer email settings missing a valid from_email.",
            }

        dest_error = EmailService._validate_smtp_destination(smtp_host, smtp_port)
        if dest_error:
            return {
                "success": False,
                "delivery_status": "failed",
                "provider": "smtp",
                "from_email": from_email,
                "provider_message_id": None,
                "subject": subject,
                "error": dest_error,
            }

        if not use_ssl and not use_tls:
            return {
                "success": False,
                "delivery_status": "failed",
                "provider": "smtp",
                "from_email": from_email,
                "provider_message_id": None,
                "subject": subject,
                "error": "SMTP requires either SSL or TLS (STARTTLS) to be enabled.",
            }

        if smtp_username and not smtp_password:
            return {
                "success": False,
                "delivery_status": "failed",
                "provider": "smtp",
                "from_email": from_email,
                "provider_message_id": None,
                "subject": subject,
                "error": "SMTP password is not configured for this tenant.",
            }

        try:
            msg, msg_id = EmailService._build_offer_mime_message(
                from_email=from_email,
                from_name=from_name,
                to_email=to_email,
                reply_to=reply_to,
                subject=subject,
                html_content=html_content,
                pdf_bytes=pdf_bytes,
                pdf_filename=pdf_filename,
                cc_emails=cc_emails,
                bcc_emails=bcc_emails,
            )
            ssl_ctx = ssl.create_default_context()
            if use_ssl:
                with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15, context=ssl_ctx) as server:
                    if smtp_username and smtp_password:
                        server.login(smtp_username, smtp_password)
                    refused = server.send_message(msg) or {}
            else:
                with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
                    if use_tls:
                        server.starttls(context=ssl_ctx)
                    if smtp_username and smtp_password:
                        server.login(smtp_username, smtp_password)
                    refused = server.send_message(msg) or {}

            refused_lower = {k.strip().lower(): v for k, v in refused.items()}
            if to_email.strip().lower() in refused_lower:
                code, resp = refused_lower[to_email.strip().lower()]
                return {
                    "success": False,
                    "delivery_status": "failed",
                    "provider": "smtp",
                    "from_email": from_email,
                    "provider_message_id": None,
                    "subject": subject,
                    "error": f"Primary recipient '{to_email}' was refused by SMTP server ({code}: {resp}).",
                }

            print(f"✅ Offer email sent via SMTP ({from_email}) to: {to_email} (id={msg_id})")
            return {
                "success": True,
                "delivery_status": "sent",
                "provider": "smtp",
                "from_email": from_email,
                "provider_message_id": msg_id,
                "subject": subject,
                "error": None,
            }
        except Exception as e:
            err_text = f"Failed to dispatch offer email via SMTP: {e}"
            print(f"❌ {err_text}")
            return {
                "success": False,
                "delivery_status": "failed",
                "provider": "smtp",
                "from_email": from_email,
                "provider_message_id": None,
                "subject": subject,
                "error": err_text,
            }

    @staticmethod
    def send_offer_email(
        to_email: str,
        candidate_name: str,
        designation: str,
        client_name: str,
        site_name: str,
        organization_name: str = "AT BiZ Workforce Solutions Ltd.",
        joining_date: str = "",
        valid_until: str = "",
        gross_salary_monthly: str = "",
        ctc_annual: str = "",
        pdf_bytes: Optional[bytes] = None,
        pdf_filename: str = "Offer_Letter.pdf",
        custom_subject: Optional[str] = None,
        custom_message: Optional[str] = None,
        custom_body: Optional[str] = None,
        email_config: Optional[Dict[str, Any]] = None,
        cc_emails: Optional[List[str]] = None,
        bcc_emails: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Dispatches an offer letter email with PDF attachment.
        Uses tenant DB email_config (SMTP or Resend) when active, otherwise falls back
        to OFFER_FROM_EMAIL / RESEND_FROM_EMAIL via Resend or dev console logging.
        Returns structured delivery metadata for offer_email_logs.
        """
        subject = (custom_subject or "").strip() or (
            f"Offer of Employment: {designation} ({client_name}) - {organization_name}"
        )
        safe_name = html.escape(candidate_name or "Candidate")
        safe_designation = html.escape(designation or "Team Member")
        safe_client = html.escape(client_name or "")
        safe_site = html.escape(site_name or "")
        safe_org = html.escape(organization_name or "AT BiZ Workforce Solutions Ltd.")
        safe_joining = html.escape(joining_date or "TBD")
        safe_valid = html.escape(valid_until or "TBD")
        safe_custom_msg = (
            f'<p style="color: #334155; font-size: 14px; line-height: 1.5; white-space: pre-line;">'
            f"{html.escape(custom_message.strip())}</p>"
            if custom_message and custom_message.strip()
            else ""
        )

        if custom_body and custom_body.strip():
            safe_body = html.escape(custom_body.strip())
            html_content = f"""
            <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; max-width: 620px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 8px;">
                <div style="border-bottom: 2px solid #0f172a; padding-bottom: 12px; margin-bottom: 20px;">
                    <h2 style="color: #0f172a; margin: 0; font-size: 20px; font-weight: 700;">{safe_org}</h2>
                </div>
                <div style="color: #334155; font-size: 14px; line-height: 1.6; white-space: pre-line;">{safe_body}</div>
                <hr style="border: 0; border-top: 1px solid #e2e8f0; margin: 24px 0;" />
                <p style="font-size: 11px; color: #94a3b8; margin: 0;">
                    Dispatched via Sparq for {safe_org}.
                </p>
            </div>
            """
        else:
            html_content = f"""
            <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; max-width: 620px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 8px;">
                <div style="border-bottom: 2px solid #0f172a; padding-bottom: 12px; margin-bottom: 20px;">
                    <h2 style="color: #0f172a; margin: 0; font-size: 20px; font-weight: 700;">{safe_org}</h2>
                </div>
                <p style="color: #334155; font-size: 15px;">Dear <strong>{safe_name}</strong>,</p>
                <p style="color: #334155; font-size: 14px; line-height: 1.5;">
                    Congratulations! We are pleased to extend an offer for the position of <strong>{safe_designation}</strong>
                    for <strong>{safe_client}</strong> ({safe_site}).
                </p>
                {safe_custom_msg}
                <div style="background-color: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 16px; margin: 20px 0;">
                    <p style="margin: 0 0 8px 0; font-size: 13px; color: #475569;"><strong>Offer Summary:</strong></p>
                    <p style="margin: 4px 0; font-size: 13px; color: #1e293b;"><strong>Role:</strong> {safe_designation}</p>
                    <p style="margin: 4px 0; font-size: 13px; color: #1e293b;"><strong>Client &amp; Site:</strong> {safe_client} — {safe_site}</p>
                    <p style="margin: 4px 0; font-size: 13px; color: #1e293b;"><strong>Monthly Gross / Annual CTC:</strong> INR {html.escape(gross_salary_monthly)} / INR {html.escape(ctc_annual)}</p>
                    <p style="margin: 4px 0; font-size: 13px; color: #1e293b;"><strong>Expected Joining Date:</strong> {safe_joining}</p>
                    <p style="margin: 4px 0; font-size: 13px; color: #b45309;"><strong>Offer Valid Until:</strong> {safe_valid}</p>
                </div>
                <p style="color: #334155; font-size: 13px; line-height: 1.5;">
                    Please find your detailed Offer Letter attached as a PDF document. Kindly review all terms and reply to confirm your acceptance before <strong>{safe_valid}</strong>.
                </p>
                <hr style="border: 0; border-top: 1px solid #e2e8f0; margin: 24px 0;" />
                <p style="font-size: 11px; color: #94a3b8; margin: 0;">
                    Dispatched via Sparq for {safe_org}.
                </p>
            </div>
            """

        clean_cc = [e.strip() for e in (cc_emails or []) if e and e.strip()]
        clean_bcc = [e.strip() for e in (bcc_emails or []) if e and e.strip()]

        active_cfg = email_config if (email_config and email_config.get("is_active", True)) else None
        active_provider = (active_cfg.get("provider") or "gmail").lower() if active_cfg else None
        if active_cfg and active_provider == "gmail":
            return EmailService._send_offer_via_gmail(
                to_email=to_email,
                subject=subject,
                html_content=html_content,
                email_config=active_cfg,
                pdf_bytes=pdf_bytes,
                pdf_filename=pdf_filename,
                cc_emails=clean_cc,
                bcc_emails=clean_bcc,
            )
        if active_cfg and active_provider == "smtp":
            return EmailService._send_offer_via_smtp(
                to_email=to_email,
                subject=subject,
                html_content=html_content,
                email_config=active_cfg,
                pdf_bytes=pdf_bytes,
                pdf_filename=pdf_filename,
                cc_emails=clean_cc,
                bcc_emails=clean_bcc,
            )

        if active_cfg and active_cfg.get("from_email"):
            from_email_raw = active_cfg["from_email"].strip()
            from_header = EmailService._format_sender(from_email_raw, active_cfg.get("from_name"))
            reply_to = (active_cfg.get("reply_to_email") or "").strip() or None
        else:
            from_header = settings.OFFER_FROM_EMAIL or settings.RESEND_FROM_EMAIL
            from_email_raw = from_header
            reply_to = settings.OFFER_REPLY_TO_EMAIL or None

        if active_cfg and active_provider == "resend":
            if not EmailService._is_resend_sender_authorized(from_email_raw, active_cfg):
                return {
                    "success": False,
                    "delivery_status": "failed",
                    "provider": "resend",
                    "from_email": from_email_raw,
                    "provider_message_id": None,
                    "subject": subject,
                    "error": f"Sender '{from_email_raw}' is not authorized for this tenant's Resend dispatch.",
                }
            if not settings.RESEND_API_KEY:
                return {
                    "success": False,
                    "delivery_status": "failed",
                    "provider": "resend",
                    "from_email": from_email_raw,
                    "provider_message_id": None,
                    "subject": subject,
                    "error": "RESEND_API_KEY is not configured in backend .env.",
                }

        if settings.RESEND_API_KEY:
            payload: Dict[str, Any] = {
                "from": from_header,
                "to": [to_email],
                "subject": subject,
                "html": html_content,
            }
            if clean_cc:
                payload["cc"] = clean_cc
            if clean_bcc:
                payload["bcc"] = clean_bcc
            if reply_to:
                payload["reply_to"] = reply_to
            if pdf_bytes:
                payload["attachments"] = [
                    {
                        "filename": pdf_filename,
                        "content": base64.b64encode(pdf_bytes).decode("ascii"),
                    }
                ]
            try:
                res = httpx.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=15.0,
                )
                if res.status_code in (200, 201):
                    resp_json = res.json() if res.content else {}
                    msg_id = resp_json.get("id")
                    print(f"✅ Offer email sent via Resend ({from_header}) to: {to_email} (id={msg_id})")
                    return {
                        "success": True,
                        "delivery_status": "sent",
                        "provider": "resend",
                        "from_email": from_email_raw,
                        "provider_message_id": msg_id,
                        "subject": subject,
                        "error": None,
                    }
                err_text = f"Resend API error ({res.status_code}): {res.text}"
                print(f"❌ {err_text}")
                return {
                    "success": False,
                    "delivery_status": "failed",
                    "provider": "resend",
                    "from_email": from_email_raw,
                    "provider_message_id": None,
                    "subject": subject,
                    "error": err_text,
                }
            except Exception as e:
                err_text = f"Failed to dispatch offer email via Resend: {e}"
                print(f"❌ {err_text}")
                return {
                    "success": False,
                    "delivery_status": "failed",
                    "provider": "resend",
                    "from_email": from_email_raw,
                    "provider_message_id": None,
                    "subject": subject,
                    "error": err_text,
                }

        # Development Fallback when RESEND_API_KEY is not configured
        print("\n" + "=" * 65)
        print("📧 [SPARQ OFFER EMAIL - DEVELOPMENT MODE]")
        print(f"From:        {from_header}")
        print(f"To:          {to_email} ({candidate_name})")
        if clean_cc:
            print(f"CC:          {', '.join(clean_cc)}")
        if clean_bcc:
            print(f"BCC:         {', '.join(clean_bcc)}")
        print(f"Subject:     {subject}")
        print(f"Attachment:  {pdf_filename} ({len(pdf_bytes or b'')} bytes)")
        print("=" * 65 + "\n")
        return {
            "success": True,
            "delivery_status": "dev_logged",
            "provider": "resend",
            "from_email": from_email_raw,
            "provider_message_id": None,
            "subject": subject,
            "error": None,
        }
