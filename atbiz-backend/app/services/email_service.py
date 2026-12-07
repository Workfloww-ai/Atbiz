import base64
import html
import httpx
from typing import Any, Dict, Optional
from app.config import settings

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
        assigned_modules: Optional[list] = None
    ) -> bool:
        login_url = f"{settings.FRONTEND_URL}/login"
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
            try:
                res = httpx.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "from": settings.RESEND_FROM_EMAIL,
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
    ) -> Dict[str, Any]:
        """
        Dispatches an offer letter email with PDF attachment via Resend.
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

        html_content = f"""
        <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; max-width: 620px; margin: 0 auto; padding: 24px; border: 1px solid #e2e8f0; border-radius: 8px;">
            <div style="border-bottom: 2px solid #0f172a; padding-bottom: 12px; margin-bottom: 20px;">
                <h2 style="color: #0f172a; margin: 0; font-size: 20px; font-weight: 700;">{safe_org}</h2>
                <p style="color: #64748b; margin: 4px 0 0 0; font-size: 13px;">Official Employment Offer • Powered by Workfloww.ai</p>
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

        if settings.RESEND_API_KEY:
            payload: Dict[str, Any] = {
                "from": settings.RESEND_FROM_EMAIL,
                "to": [to_email],
                "subject": subject,
                "html": html_content,
            }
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
                    print(f"✅ Offer email sent via Resend to: {to_email} (id={msg_id})")
                    return {
                        "success": True,
                        "delivery_status": "sent",
                        "provider_message_id": msg_id,
                        "subject": subject,
                        "error": None,
                    }
                err_text = f"Resend API error ({res.status_code}): {res.text}"
                print(f"❌ {err_text}")
                return {
                    "success": False,
                    "delivery_status": "failed",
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
                    "provider_message_id": None,
                    "subject": subject,
                    "error": err_text,
                }

        # Development Fallback when RESEND_API_KEY is not configured
        print("\n" + "=" * 65)
        print("📧 [SPARQ OFFER EMAIL - DEVELOPMENT MODE]")
        print(f"To:          {to_email} ({candidate_name})")
        print(f"Subject:     {subject}")
        print(f"Attachment:  {pdf_filename} ({len(pdf_bytes or b'')} bytes)")
        print("=" * 65 + "\n")
        return {
            "success": True,
            "delivery_status": "dev_logged",
            "provider_message_id": None,
            "subject": subject,
            "error": None,
        }
