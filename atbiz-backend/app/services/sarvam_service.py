import asyncio
import io
import csv
import glob
import hashlib
import hmac
import json
import os
import re
import time
import base64
import logging
import httpx
from urllib.parse import quote
from typing import Dict, Any, List, Optional
from app.config import settings

logger = logging.getLogger("sarvam_service")
logger.setLevel(logging.INFO)


class SarvamAPIError(Exception):
    """Exception raised for Sarvam integration errors."""
    pass


class SarvamService:
    """
    Service for Sarvam Voice Agent integration.
    Supports automated streaming cohort API dispatch, cohort status polling,
    CSV generation for manual fallback, and strict webhook authentication.
    """

    CSV_HEADERS = [
        "user_phone_number",
        "user_identifier",
        "user_name",
        "job_title",
        "job_description",
        "qualification",
        "experience"
    ]

    def __init__(
        self,
        api_key: Optional[str] = None,
        access_token: Optional[str] = None,
        org_id: Optional[str] = None,
        workspace_id: Optional[str] = None,
        campaign_id: Optional[str] = None,
        webhook_secret: Optional[str] = None,
        signing_secret: Optional[str] = None,
        webhook_token: Optional[str] = None,
        webhook_auth_mode: Optional[str] = None,
        base_url: Optional[str] = None
    ):
        self.api_key = api_key if api_key is not None else getattr(settings, "SARVAM_API_KEY", "")
        self.access_token = access_token if access_token is not None else getattr(settings, "SARVAM_ACCESS_TOKEN", "")
        self.org_id = org_id if org_id is not None else getattr(settings, "SARVAM_ORG_ID", "01a12f81-9826-7a7e-b651-b385b5409531")
        self.workspace_id = workspace_id if workspace_id is not None else getattr(settings, "SARVAM_WORKSPACE_ID", "01a12f81-982c-7e96-a0c4-2ab8a36aff22")
        self.campaign_id = campaign_id if campaign_id is not None else getattr(settings, "SARVAM_CAMPAIGN_ID", "test-atbiz-7fa8c7a0-49b9")
        self.webhook_secret = webhook_secret if webhook_secret is not None else getattr(settings, "SARVAM_WEBHOOK_SECRET", "")
        self.signing_secret = signing_secret if signing_secret is not None else getattr(settings, "SARVAM_SIGNING_SECRET", "")
        self.webhook_token = webhook_token if webhook_token is not None else getattr(settings, "SARVAM_WEBHOOK_TOKEN", "")
        raw_mode = webhook_auth_mode if webhook_auth_mode is not None else getattr(settings, "SARVAM_WEBHOOK_AUTH_MODE", "inline_token")
        self.webhook_auth_mode = (raw_mode or "inline_token").strip().lower()
        self.base_url = (base_url or getattr(settings, "SARVAM_BASE_URL", "https://apps.sarvam.ai")).rstrip("/")
        self.app_id = getattr(settings, "SARVAM_APP_ID", "atbiz-lobby-e8435ee8-3725")

    @staticmethod
    def _is_valid_token(token: Optional[str]) -> bool:
        """
        Validates token format and checks JWT expiration with a safety buffer.
        """
        if not token or not token.strip():
            return False
        tok = token.strip()
        if tok.startswith("Bearer "):
            tok = tok[7:].strip()
        if tok.startswith("eyJ"):
            try:
                parts = tok.split(".")
                if len(parts) >= 2:
                    padding = "=" * (-len(parts[1]) % 4)
                    payload_bytes = base64.urlsafe_b64decode(parts[1] + padding)
                    payload = json.loads(payload_bytes)
                    exp = payload.get("exp")
                    if exp and exp <= (time.time() + 30):
                        logger.warning(f"Sarvam JWT token has expired (exp: {exp}, now: {int(time.time())}).")
                        return False
            except Exception as e:
                logger.debug(f"Failed to decode Sarvam JWT payload for expiry check: {e}")
        return True

    @staticmethod
    def _is_valid_workspace_api_key(api_key: Optional[str]) -> bool:
        """
        Validates that a configured SARVAM_API_KEY is a Voice Agents Workspace API key
        (e.g. 'sk_samvaad_...') for apps.sarvam.ai rather than an empty value or a
        Sarvam Model API key ('sk_...' without 'sk_samvaad_').
        """
        if not api_key or not api_key.strip():
            return False
        key = api_key.strip()
        if key.startswith("sk_") and not key.startswith("sk_samvaad_"):
            logger.warning(
                "SARVAM_API_KEY starts with 'sk_' (Sarvam Model API key), which apps.sarvam.ai rejects with 401. "
                "Generate a Voice Agents Workspace API Key ('sk_samvaad_...') in apps.sarvam.ai -> Settings -> API Key."
            )
            return False
        return True

    def _resolve_token(self) -> Optional[str]:
        """
        Resolves the most authoritative credential for Sarvam Voice Agent API calls.
        Prioritizes a non-expiring Workspace API key (SARVAM_API_KEY) for production
        reliability, then falls back to an unexpired OAuth JWT (SARVAM_ACCESS_TOKEN)
        from instance/settings/.env or local MCP auth cache for local development.
        """
        # 1. Prefer non-expiring Workspace API Key (production-safe)
        if self._is_valid_workspace_api_key(self.api_key):
            return self.api_key.strip()

        settings_key = getattr(settings, "SARVAM_API_KEY", "")
        if self._is_valid_workspace_api_key(settings_key):
            return settings_key.strip()

        # 2. Check .env on disk for an updated Workspace API Key or Access Token
        env_paths = [
            os.path.join(os.path.dirname(__file__), "..", "..", ".env"),
            os.path.abspath(".env"),
            os.path.abspath("atbiz-backend/.env")
        ]
        env_access_token: Optional[str] = None
        try:
            for ep in env_paths:
                if os.path.isfile(ep):
                    with open(ep, "r") as ef:
                        for line in ef:
                            line = line.strip()
                            if line.startswith("SARVAM_API_KEY="):
                                file_key = line.split("=", 1)[1].strip().strip('"').strip("'")
                                if self._is_valid_workspace_api_key(file_key):
                                    return file_key
                            elif line.startswith("SARVAM_ACCESS_TOKEN=") and not env_access_token:
                                file_token = line.split("=", 1)[1].strip().strip('"').strip("'")
                                if self._is_valid_token(file_token):
                                    env_access_token = file_token
        except Exception as e:
            logger.debug(f"Could not inspect .env for fresh token: {e}")

        # 3. Fall back to unexpired OAuth JWT (instance -> settings -> .env)
        if self._is_valid_token(self.access_token):
            return self.access_token.strip()

        settings_token = getattr(settings, "SARVAM_ACCESS_TOKEN", "")
        if self._is_valid_token(settings_token):
            return settings_token.strip()

        if env_access_token:
            return env_access_token

        # 4. Local cached MCP token fallback (local developer runtime only)
        try:
            mcp_auth_dir = os.path.expanduser("~/.mcp-auth/mcp-remote-v1")
            if os.path.isdir(mcp_auth_dir):
                for token_file in glob.glob(os.path.join(mcp_auth_dir, "*_tokens.json")):
                    with open(token_file, "r") as tf:
                        data = json.load(tf)
                        tok = data.get("access_token")
                        issuer = data.get("issuer", "")
                        if tok and ("sarvam" in issuer or "sarvam" in token_file):
                            if self._is_valid_token(tok):
                                return tok.strip()
        except Exception as e:
            logger.debug(f"Could not load local MCP auth token: {e}")

        return None

    def _get_headers(self) -> Dict[str, str]:
        """
        Constructs HTTP headers with correct Authorization or X-API-Key scheme.
        """
        token = self._resolve_token()
        if not token:
            raise SarvamAPIError("No Sarvam API Key or Access Token configured.")

        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if token.startswith("Bearer "):
            headers["Authorization"] = token
        elif token.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {token}"
        else:
            headers["X-API-Key"] = token

        return headers

    async def stream_cohort_users(
        self,
        cohort_name: str,
        records: List[Dict[str, Any]],
        campaign_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Streams candidate user records directly into an active Sarvam Campaign
        via the official Stream Cohort API (POST /cohorts/stream).
        
        Args:
            cohort_name: Name of the cohort (max 50 chars, alphanumeric, dashes, spaces, underscores).
            records: Candidate records containing normalized_phone, user_identifier, and agent variables.
            campaign_id: Target Sarvam Campaign ID.
            
        Returns:
            Dict containing cohort metadata, including 'cohort_id' and 'status'.
        """
        target_campaign_id = campaign_id or self.campaign_id
        if not target_campaign_id:
            raise SarvamAPIError("No Sarvam Campaign ID configured for cohort streaming.")

        headers = self._get_headers()

        # Build users array matching Sarvam CohortUser schema.
        # Maps the 4 confirmed input variables configured on Sarvam Campaign test-atbiz:
        # - user_name: Candidate full name
        # - job_title: Role applied for
        # - roles_applied: Specific designation / position applied to
        # - job_description: Role context and requirements
        users = []
        for rec in records:
            inputs = rec.get("inputs") if isinstance(rec.get("inputs"), dict) else {}
            phone = str(rec.get("user_phone_number") or rec.get("normalized_phone") or inputs.get("user_phone_number") or "").strip()
            identifier = str(rec.get("user_identifier") or rec.get("cycle_id") or inputs.get("user_identifier") or "").strip()
            name = str(rec.get("user_name") or rec.get("candidate_name") or inputs.get("user_name") or "Candidate").strip()
            job_title = str(rec.get("job_title") or inputs.get("job_title") or "").strip()
            job_description = str(rec.get("job_description") or inputs.get("job_description") or "").strip()
            roles_applied = str(rec.get("roles_applied") or inputs.get("roles_applied") or job_title).strip()

            if phone:
                app_vars: Dict[str, str] = {
                    "user_name": name,
                    "job_title": job_title,
                    "job_description": job_description,
                    "roles_applied": roles_applied or job_title
                }
                user_item: Dict[str, Any] = {
                    "user_phone_number": phone,
                    "app_variables": app_vars
                }
                if identifier:
                    user_item["user_identifier"] = identifier
                users.append(user_item)

        if not users:
            raise SarvamAPIError("No candidate records with valid phone numbers provided for cohort streaming.")

        # Format cohort name according to regex ^[\w\- ]{1,50}$
        clean_name = re.sub(r"[^\w\- ]", "_", cohort_name)[:50]

        url = f"{self.base_url}/api/scheduling/v1/orgs/{self.org_id}/workspaces/{self.workspace_id}/campaigns/{target_campaign_id}/cohorts/stream"
        payload = {
            "name": clean_name,
            "users": users
        }

        max_connect_retries = 2
        backoff_seconds = (0.5, 1.0)
        for attempt in range(max_connect_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    res = await client.post(url, json=payload, headers=headers)
                    if res.status_code >= 400:
                        err_msg = res.text
                        try:
                            err_json = res.json()
                            err_msg = (
                                err_json.get("error", {}).get("message")
                                or err_json.get("error", {}).get("data", {}).get("details")
                                or err_json.get("message")
                                or err_msg
                            )
                        except Exception:
                            pass
                        logger.error(f"Sarvam Stream Cohort API failed ({res.status_code}): {err_msg}")
                        raise SarvamAPIError(f"Sarvam Stream API returned {res.status_code}: {err_msg}")

                    data = res.json()
                    logger.info(
                        f"Successfully streamed cohort '{clean_name}' with {len(users)} contact(s) "
                        f"to Sarvam Campaign '{target_campaign_id}': cohort_id={data.get('cohort_id')}"
                    )
                    return data
            except (httpx.ConnectError, OSError) as exc:
                err_lower = str(exc).lower()
                is_transient_connect = isinstance(exc, httpx.ConnectError) or (
                    getattr(exc, "errno", None) == 11
                    or "resource temporarily unavailable" in err_lower
                    or "eagain" in err_lower
                )
                if is_transient_connect and attempt < max_connect_retries:
                    delay = backoff_seconds[attempt]
                    logger.warning(
                        f"Transient pre-connection error calling Sarvam Stream Cohort API "
                        f"(attempt {attempt + 1}/{max_connect_retries + 1}): {exc}. Retrying in {delay}s."
                    )
                    await asyncio.sleep(delay)
                    continue
                logger.error(f"Network error calling Sarvam Stream Cohort API: {exc}")
                raise SarvamAPIError(f"Network error connecting to Sarvam API: {exc}")
            except httpx.RequestError as exc:
                logger.error(f"Network error calling Sarvam Stream Cohort API: {exc}")
                raise SarvamAPIError(f"Network error connecting to Sarvam API: {exc}")

    async def find_cohort_by_name(
        self,
        cohort_name: str,
        campaign_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Queries campaign cohorts to reconcile whether a cohort with the given name
        was accepted by Sarvam despite a client timeout or network drop.
        """
        target_campaign_id = campaign_id or self.campaign_id
        if not target_campaign_id:
            return None

        clean_name = re.sub(r"[^\w\- ]", "_", cohort_name)[:50]
        url = f"{self.base_url}/api/scheduling/v1/orgs/{self.org_id}/workspaces/{self.workspace_id}/campaigns/{target_campaign_id}/cohorts"

        try:
            headers = self._get_headers()
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.get(url, headers=headers)
                if res.status_code == 200:
                    data = res.json()
                    items = data.get("items", []) if isinstance(data, dict) else []
                    for item in items:
                        if item.get("name") == clean_name:
                            return item
        except Exception as exc:
            logger.warning(f"Failed to reconcile cohort by name from Sarvam API: {exc}")
        return None

    async def get_cohort_status(
        self,
        cohort_id: str,
        campaign_id: Optional[str] = None,
        file_type: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Polls the status of a cohort from Sarvam Campaign (GET /cohorts/{cohort_id}).
        Optionally retrieves rejection records or files via file_type parameter.
        """
        target_campaign_id = campaign_id or self.campaign_id
        if not target_campaign_id:
            raise SarvamAPIError("No Sarvam Campaign ID configured for cohort status.")

        headers = self._get_headers()
        url = f"{self.base_url}/api/scheduling/v1/orgs/{self.org_id}/workspaces/{self.workspace_id}/campaigns/{target_campaign_id}/cohorts/{cohort_id}"
        params = {"file_type": file_type} if file_type else None

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                res = await client.get(url, headers=headers, params=params)
                if res.status_code >= 400:
                    raise SarvamAPIError(f"Sarvam Get Cohort API returned {res.status_code}: {res.text}")
                return res.json()
        except httpx.RequestError as exc:
            raise SarvamAPIError(f"Network error polling Sarvam cohort status: {exc}")

    async def download_recording(
        self,
        interaction_id: str,
        app_id: Optional[str] = None
    ) -> Optional[bytes]:
        """
        Downloads raw dual-channel WAV audio recording for an interaction
        from Sarvam Voice Agent Analytics API:
        GET https://apps.sarvam.ai/api/analytics/v1/{org_id}/{workspace_id}/{app_id}/recordings/{interaction_id}
        Requires X-API-Key with workspace API key.
        """
        if not interaction_id or not interaction_id.strip():
            return None

        clean_interaction_id = interaction_id.strip()
        encoded_interaction_id = quote(clean_interaction_id, safe="")
        target_app = (app_id or "").strip() or getattr(settings, "SARVAM_APP_ID", "atbiz-lobby-e8435ee8-3725")
        url = f"{self.base_url}/api/analytics/v1/{self.org_id}/{self.workspace_id}/{target_app}/recordings/{encoded_interaction_id}"

        # Resolve authentication header (X-API-Key)
        token = self._resolve_token()
        headers = {}
        if token:
            headers["X-API-Key"] = token

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                res = await client.get(url, headers=headers)
                if res.status_code == 200 and len(res.content) > 0:
                    logger.info(f"Successfully downloaded audio recording for {clean_interaction_id} ({len(res.content)} bytes)")
                    return res.content
                else:
                    logger.warning(
                        f"Failed to download audio recording for {clean_interaction_id}: "
                        f"Status {res.status_code}, Response: {res.text[:150]}"
                    )
                    return None
        except Exception as exc:
            logger.error(f"Error fetching audio recording for {clean_interaction_id}: {exc}")
            return None

    def generate_cohort_csv(self, records: List[Dict[str, Any]]) -> str:
        """
        Generates a standard RFC 4180 compliant CSV string ready for Sarvam Campaign cohort upload.
        (Preserved as a safety fallback if automated API streaming fails or is offline).
        """
        output = io.StringIO()
        writer = csv.DictWriter(
            output,
            fieldnames=self.CSV_HEADERS,
            quoting=csv.QUOTE_MINIMAL,
            lineterminator="\n"
        )
        writer.writeheader()

        for rec in records:
            inputs = rec.get("inputs") if isinstance(rec.get("inputs"), dict) else {}
            row = {
                "user_phone_number": str(rec.get("user_phone_number") or rec.get("normalized_phone") or inputs.get("user_phone_number") or "").strip(),
                "user_identifier": str(rec.get("user_identifier") or rec.get("cycle_id") or inputs.get("user_identifier") or "").strip(),
                "user_name": str(rec.get("user_name") or rec.get("candidate_name") or inputs.get("user_name") or "Candidate").strip(),
                "job_title": str(rec.get("job_title") or inputs.get("job_title") or "").strip(),
                "job_description": str(rec.get("job_description") or inputs.get("job_description") or "").strip(),
                "qualification": str(rec.get("qualification") or inputs.get("qualification") or "").strip(),
                "experience": str(rec.get("experience") or inputs.get("experience") or "").strip()
            }
            writer.writerow(row)

        return output.getvalue()

    def verify_webhook_secret(self, provided_secret: Optional[str]) -> bool:
        """
        Strictly verifies incoming X-Webhook-Secret header against SARVAM_WEBHOOK_SECRET.
        Always fails closed (returns False) if the configured secret is missing/empty,
        the header is missing/invalid, or the constant-time comparison fails.
        """
        configured = (self.webhook_secret or "").strip()
        if not configured:
            logger.warning("Webhook authentication failed: SARVAM_WEBHOOK_SECRET is not configured.")
            return False

        if not provided_secret or not isinstance(provided_secret, str):
            logger.warning("Webhook authentication failed: Missing or invalid X-Webhook-Secret header.")
            return False

        is_valid = hmac.compare_digest(provided_secret.strip(), configured)
        if not is_valid:
            logger.warning("Webhook authentication failed: Provided X-Webhook-Secret does not match.")
        return is_valid

    def verify_signed_webhook(
        self,
        raw_body: bytes,
        signature: Optional[str],
        timestamp: Optional[str],
        webhook_secret_header: Optional[str] = None,
        tolerance_seconds: int = 300,
        now: Optional[float] = None
    ) -> bool:
        """
        Verifies Sarvam HMAC-SHA256 signed webhook deliveries using Sarvam-Signature
        and Sarvam-Timestamp headers against the raw request body bytes.
        Optionally also enforces X-Webhook-Secret if SARVAM_WEBHOOK_SECRET is configured.
        Always fails closed on unsupported auth mode, missing secrets, missing/malformed headers,
        replay window violations (> tolerance_seconds in past or future), or signature mismatches.
        """
        if self.webhook_auth_mode != "signed":
            logger.warning(f"Webhook authentication failed: Unsupported SARVAM_WEBHOOK_AUTH_MODE '{self.webhook_auth_mode}'.")
            return False

        configured_signing_secret = (self.signing_secret or "").strip()
        if not configured_signing_secret:
            logger.warning("Webhook authentication failed: SARVAM_SIGNING_SECRET is not configured.")
            return False

        if not isinstance(raw_body, (bytes, bytearray)):
            logger.warning("Webhook authentication failed: Raw request body must be bytes.")
            return False

        if not timestamp or not isinstance(timestamp, str) or not timestamp.strip():
            logger.warning("Webhook authentication failed: Missing or invalid Sarvam-Timestamp header.")
            return False

        try:
            ts_int = int(timestamp.strip())
        except ValueError:
            logger.warning("Webhook authentication failed: Sarvam-Timestamp is not a valid integer.")
            return False

        current_time = time.time() if now is None else float(now)
        if abs(current_time - ts_int) > tolerance_seconds:
            logger.warning("Webhook authentication failed: Sarvam-Timestamp outside tolerance window.")
            return False

        if not signature or not isinstance(signature, str):
            logger.warning("Webhook authentication failed: Missing or invalid Sarvam-Signature header.")
            return False

        sig_str = signature.strip()
        if not re.fullmatch(r"sha256=[0-9a-f]{64}", sig_str):
            logger.warning("Webhook authentication failed: Malformed Sarvam-Signature format.")
            return False

        message = f"{timestamp}.".encode("utf-8") + bytes(raw_body)
        expected_hex = hmac.new(
            configured_signing_secret.encode("utf-8"),
            message,
            hashlib.sha256
        ).hexdigest()
        expected_signature = f"sha256={expected_hex}"

        if not hmac.compare_digest(expected_signature, sig_str):
            logger.warning("Webhook authentication failed: Sarvam-Signature mismatch.")
            return False

        # Optional additional shared-secret check if SARVAM_WEBHOOK_SECRET is configured
        if (self.webhook_secret or "").strip():
            if not self.verify_webhook_secret(webhook_secret_header):
                return False

        return True

    def verify_inline_webhook_token(self, provided_token: Optional[str]) -> bool:
        """
        Verifies an inline webhook URL token (?token=...) against SARVAM_WEBHOOK_TOKEN
        using constant-time comparison. Fails closed when unconfigured or mismatched.
        """
        configured_token = (self.webhook_token or "").strip()
        if not configured_token:
            logger.warning("Webhook authentication failed: SARVAM_WEBHOOK_TOKEN is not configured.")
            return False

        if not provided_token or not isinstance(provided_token, str) or not provided_token.strip():
            logger.warning("Webhook authentication failed: Missing or invalid inline webhook token.")
            return False

        is_valid = hmac.compare_digest(provided_token.strip(), configured_token)
        if not is_valid:
            logger.warning("Webhook authentication failed: Inline webhook token mismatch.")
        return is_valid

    async def _analytics_get_with_backoff(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        max_retries: int = 3,
        timeout_seconds: float = 20.0,
    ) -> Optional[Dict[str, Any]]:
        """
        Executes a rate-limit-aware GET against Sarvam Analytics API with
        bounded exponential backoff on HTTP 429 and transient 5xx responses.
        """
        import asyncio

        token = self._resolve_token()
        headers: Dict[str, str] = {}
        if token:
            headers["X-API-Key"] = token

        for attempt in range(max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                    res = await client.get(url, headers=headers, params=params)
                if res.status_code == 200:
                    return res.json()
                if res.status_code == 429 or res.status_code >= 500:
                    if attempt < max_retries:
                        retry_after = res.headers.get("Retry-After")
                        try:
                            delay = min(float(retry_after), 30.0) if retry_after else min(2.0 ** attempt, 16.0)
                        except (TypeError, ValueError):
                            delay = min(2.0 ** attempt, 16.0)
                        await asyncio.sleep(delay)
                        continue
                    raise SarvamAPIError(f"Sarvam Analytics API rate-limited/failed ({res.status_code})")
                if res.status_code == 404:
                    return None
                raise SarvamAPIError(f"Sarvam Analytics API returned {res.status_code}")
            except httpx.RequestError as exc:
                if attempt < max_retries:
                    await asyncio.sleep(min(2.0 ** attempt, 16.0))
                    continue
                raise SarvamAPIError(f"Network error calling Sarvam Analytics API: {exc}")
        return None

    async def fetch_analytics_attempts(
        self,
        start_datetime: str,
        end_datetime: str,
        offset: int = 0,
        limit: int = 500,
        app_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Fetches paginated call attempts from Sarvam Analytics API."""
        target_app = (app_id or "").strip() or self.app_id
        url = f"{self.base_url}/api/analytics/v1/{self.org_id}/{self.workspace_id}/{target_app}/attempts"
        params = {
            "start_datetime": start_datetime,
            "end_datetime": end_datetime,
            "offset": offset,
            "limit": min(max(limit, 1), 500),
        }
        data = await self._analytics_get_with_backoff(url, params=params)
        return data if isinstance(data, dict) else {"items": [], "pagination": {"more": False}}

    async def fetch_analytics_interaction(
        self,
        interaction_id: str,
        app_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Fetches full interaction details (output variables, metadata) from Sarvam Analytics API."""
        if not interaction_id or not interaction_id.strip():
            return None
        target_app = (app_id or "").strip() or self.app_id
        encoded_id = quote(interaction_id.strip(), safe="")
        url = f"{self.base_url}/api/analytics/v1/{self.org_id}/{self.workspace_id}/{target_app}/interactions/{encoded_id}"
        return await self._analytics_get_with_backoff(url)

    async def fetch_analytics_transcript(
        self,
        interaction_id: str,
        app_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Fetches transcript turns for an interaction from Sarvam Analytics API."""
        if not interaction_id or not interaction_id.strip():
            return None
        target_app = (app_id or "").strip() or self.app_id
        encoded_id = quote(interaction_id.strip(), safe="")
        url = f"{self.base_url}/api/analytics/v1/{self.org_id}/{self.workspace_id}/{target_app}/interactions/{encoded_id}/transcript"
        return await self._analytics_get_with_backoff(url)

    def verify_webhook_request(
        self,
        raw_body: bytes,
        signature: Optional[str] = None,
        timestamp: Optional[str] = None,
        webhook_secret_header: Optional[str] = None,
        inline_token: Optional[str] = None,
        tolerance_seconds: int = 300,
        now: Optional[float] = None
    ) -> bool:
        """
        Dispatches webhook authentication strictly according to SARVAM_WEBHOOK_AUTH_MODE:
        - 'signed': enforces Sarvam-Signature + Sarvam-Timestamp HMAC-SHA256 verification.
        - 'inline_token': enforces ?token= against SARVAM_WEBHOOK_TOKEN (plus optional X-Webhook-Secret).
        Always fails closed for unknown modes or missing credentials.
        """
        if self.webhook_auth_mode == "signed":
            return self.verify_signed_webhook(
                raw_body=raw_body,
                signature=signature,
                timestamp=timestamp,
                webhook_secret_header=webhook_secret_header,
                tolerance_seconds=tolerance_seconds,
                now=now
            )

        if self.webhook_auth_mode == "inline_token":
            if not self.verify_inline_webhook_token(inline_token):
                return False
            if (self.webhook_secret or "").strip():
                return self.verify_webhook_secret(webhook_secret_header)
            return True

        logger.warning(f"Webhook authentication failed: Unsupported SARVAM_WEBHOOK_AUTH_MODE '{self.webhook_auth_mode}'.")
        return False

    def verify_webhook_authenticity(
        self,
        raw_body: bytes = b"",
        signature: Optional[str] = None,
        timestamp: Optional[str] = None,
        token: Optional[str] = None,
        payload_meta: Optional[Dict[str, Any]] = None,
        tolerance_seconds: int = 300
    ) -> bool:
        """
        Authenticity check delegating to verify_signed_webhook.
        """
        return self.verify_signed_webhook(
            raw_body=raw_body,
            signature=signature,
            timestamp=timestamp,
            webhook_secret_header=token,
            tolerance_seconds=tolerance_seconds
        )


# Singleton instance
sarvam_service = SarvamService()
# Alias for backwards compatibility
sarvam_client = sarvam_service
SarvamClient = SarvamService
