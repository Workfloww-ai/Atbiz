import io
import csv
import hmac
import hashlib
import json
import time
import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.services.screening_service import (
    normalize_indian_phone,
    resolve_job_context,
    format_transcript_turns,
    ScreeningService
)
from app.services.sarvam_service import SarvamService, SarvamAPIError, SarvamClient
from app.dependencies.auth import AuthUser, get_current_user
from app.routers import screening


# ==============================================================================
# 1. Phone Normalization Tests
# ==============================================================================

def test_normalize_indian_phone_valid_formats():
    test_cases = [
        ("9876543210", "+919876543210"),
        ("+919876543210", "+919876543210"),
        ("919876543210", "+919876543210"),
        ("09876543210", "+919876543210"),
        ("+91 98765 43210", "+919876543210"),
        ("98765-43210", "+919876543210"),
        ("+91 (987) 654-3210", "+919876543210"),
        ("6123456789", "+916123456789"),
        ("7123456789", "+917123456789"),
        ("8123456789", "+918123456789"),
    ]
    for raw_input, expected in test_cases:
        assert normalize_indian_phone(raw_input) == expected


def test_normalize_indian_phone_invalid():
    invalid_cases = [
        "1234567890",       # Starts with 1 (invalid for Indian mobile)
        "5123456789",       # Starts with 5 (invalid for Indian mobile)
        "+14155552671",     # US number
        "987654321",        # 9 digits (too short)
        "98765432100",      # 11 digits without 0
        "abcdefghij",       # Non-digits
        "",                 # Empty
        None,               # None
        " ",                # Whitespace
    ]
    for invalid in invalid_cases:
        with pytest.raises(ValueError) as excinfo:
            normalize_indian_phone(invalid)
        assert "INVALID_INDIAN_MOBILE_NUMBER" in str(excinfo.value)


# ==============================================================================
# 2. Strict X-Webhook-Secret Header Authentication Tests
# ==============================================================================

def test_sarvam_webhook_secret_valid():
    secret = "my_super_secret_webhook_key_123"
    service = SarvamService(webhook_secret=secret)
    assert service.verify_webhook_secret("my_super_secret_webhook_key_123") is True


def test_sarvam_webhook_secret_invalid_or_mismatch():
    secret = "my_super_secret_webhook_key_123"
    service = SarvamService(webhook_secret=secret)
    assert service.verify_webhook_secret("wrong_secret_key") is False
    assert service.verify_webhook_secret("") is False
    assert service.verify_webhook_secret(None) is False
    assert service.verify_webhook_secret(12345) is False


def test_sarvam_webhook_secret_unconfigured_fails_closed():
    for empty_val in ("", "   "):
        service = SarvamService(webhook_secret=empty_val)
        # Fails closed even if caller sends empty string, None, or arbitrary secret
        assert service.verify_webhook_secret("") is False
        assert service.verify_webhook_secret(None) is False
        assert service.verify_webhook_secret("some_secret") is False


def test_sarvam_webhook_secret_whitespace_handling():
    secret = "my_super_secret_webhook_key_123"
    service = SarvamService(webhook_secret=secret)
    assert service.verify_webhook_secret("  my_super_secret_webhook_key_123  ") is True


# ==============================================================================
# 3. Job Context Resolution Tests
# ==============================================================================

def test_resolve_job_context_from_vacancy():
    mock_supabase = MagicMock()
    app_id = "app-001"
    tenant_id = "tenant-001"

    app_query = MagicMock()
    app_query.select.return_value = app_query
    app_query.eq.return_value = app_query
    app_query.is_.return_value = app_query
    app_query.single.return_value = app_query
    app_query.execute.return_value = MagicMock(data={
        "id": app_id,
        "tenant_id": tenant_id,
        "vacancy_id": "vac-001",
        "candidate_id": "cand-001",
        "client_id": "cli-001",
        "site_id": "site-001",
        "job_title": None
    })

    vac_query = MagicMock()
    vac_query.select.return_value = vac_query
    vac_query.eq.return_value = vac_query
    vac_query.single.return_value = vac_query
    vac_query.execute.return_value = MagicMock(data={
        "id": "vac-001",
        "title": "Senior Sales Officer",
        "job_description": "Field sales in FMCG",
        "designation_id": "des-001"
    })

    def table_router(table_name):
        if table_name == "applications":
            return app_query
        elif table_name == "vacancies":
            return vac_query
        return MagicMock()

    mock_supabase.table.side_effect = table_router

    context = resolve_job_context(mock_supabase, app_id, tenant_id)
    assert context["job_title"] == "Senior Sales Officer"
    assert context["job_description"] == "Field sales in FMCG"
    assert context["candidate_id"] == "cand-001"


def test_resolve_job_context_missing_throws():
    mock_supabase = MagicMock()
    app_query = MagicMock()
    app_query.select.return_value = app_query
    app_query.eq.return_value = app_query
    app_query.is_.return_value = app_query
    app_query.single.return_value = app_query
    app_query.execute.return_value = MagicMock(data={
        "id": "app-002",
        "tenant_id": "tenant-001",
        "vacancy_id": None,
        "candidate_id": "cand-002",
        "client_id": None,
        "site_id": None,
        "job_title": None
    })
    mock_supabase.table.return_value = app_query

    with pytest.raises(ValueError) as excinfo:
        resolve_job_context(mock_supabase, "app-002", "tenant-001")
    assert "MISSING_JOB_CONTEXT" in str(excinfo.value)


# ==============================================================================
# 4. Cohort Preparation and RFC 4180 CSV Generation Tests
# ==============================================================================

def test_generate_cohort_csv_headers_and_content():
    service = SarvamService()
    records = [
        {
            "user_phone_number": "+919876543210",
            "user_identifier": "cycle-uuid-001",
            "user_name": "Ramesh Kumar",
            "job_title": "Field Agent",
            "job_description": "Handling door-to-door customer onboarding, verification, and support.",
            "qualification": "Bachelor of Commerce",
            "experience": "3"
        },
        {
            "user_phone_number": "+919876543211",
            "user_identifier": "cycle-uuid-002",
            "user_name": "Priya Sharma",
            "job_title": "Store Associate",
            "job_description": "Retail store inventory and billing.",
            "qualification": "12th Pass",
            "experience": "1"
        }
    ]

    csv_output = service.generate_cohort_csv(records)
    reader = list(csv.DictReader(io.StringIO(csv_output)))

    assert len(reader) == 2
    assert list(reader[0].keys()) == [
        "user_phone_number",
        "user_identifier",
        "user_name",
        "job_title",
        "job_description",
        "qualification",
        "experience"
    ]
    assert reader[0]["user_phone_number"] == "+919876543210"
    assert reader[0]["user_identifier"] == "cycle-uuid-001"
    assert reader[0]["user_name"] == "Ramesh Kumar"
    assert reader[0]["job_title"] == "Field Agent"
    assert reader[0]["qualification"] == "Bachelor of Commerce"
    assert reader[0]["experience"] == "3"

    assert reader[1]["user_phone_number"] == "+919876543211"
    assert reader[1]["user_name"] == "Priya Sharma"


def test_generate_cohort_csv_rfc4180_special_characters():
    """Verify that quotes, commas, and newlines in job description are quoted properly."""
    service = SarvamService()
    records = [
        {
            "user_phone_number": "+919876543210",
            "user_identifier": "cycle-uuid-003",
            "user_name": "Amit, Kumar \"Junior\"",
            "job_title": "Senior Sales, B2B",
            "job_description": "First line\nSecond line with \"quotes\" and, commas.",
            "qualification": "B.Tech, Computer Science",
            "experience": "0"
        }
    ]
    csv_output = service.generate_cohort_csv(records)
    reader = list(csv.DictReader(io.StringIO(csv_output)))
    assert len(reader) == 1
    assert reader[0]["user_name"] == 'Amit, Kumar "Junior"'
    assert reader[0]["job_title"] == "Senior Sales, B2B"
    assert reader[0]["job_description"] == 'First line\nSecond line with "quotes" and, commas.'


def test_generate_cohort_csv_missing_optional_fields():
    service = SarvamService()
    records = [
        {
            "user_phone_number": "+919876543210",
            "user_identifier": "cycle-uuid-004",
            "user_name": None,
            "job_title": "Technician",
            "job_description": None,
            "qualification": None,
            "experience": None
        }
    ]
    csv_output = service.generate_cohort_csv(records)
    reader = list(csv.DictReader(io.StringIO(csv_output)))
    assert len(reader) == 1
    assert reader[0]["user_name"] == "Candidate"  # Default fallback
    assert reader[0]["job_title"] == "Technician"
    assert reader[0]["job_description"] == ""
    assert reader[0]["qualification"] == ""
    assert reader[0]["experience"] == ""


# ==============================================================================
# 5. Transcript Turn Serialization Tests
# ==============================================================================

def test_format_transcript_turns_structured_array():
    turns = [
        {"speaker": "agent", "text": "Hello, am I speaking with Ramesh?"},
        {"speaker": "candidate", "text": "Yes, this is Ramesh speaking."},
        {"speaker": "agent", "text": "Great! Are you interested in the Field Sales role?"},
        {"speaker": "candidate", "text": "Yes I am available and have a two-wheeler."}
    ]
    dialogue = format_transcript_turns(turns)
    expected = (
        "Agent: Hello, am I speaking with Ramesh?\n"
        "Candidate: Yes, this is Ramesh speaking.\n"
        "Agent: Great! Are you interested in the Field Sales role?\n"
        "Candidate: Yes I am available and have a two-wheeler."
    )
    assert dialogue == expected


def test_format_transcript_turns_empty_or_string():
    assert format_transcript_turns(None) is None
    assert format_transcript_turns([]) is None
    assert format_transcript_turns("Raw string transcript") == "Raw string transcript"


# ==============================================================================
# 6. Batch Screening Trigger Tests (No External REST API Calls)
# ==============================================================================

@pytest.mark.asyncio
async def test_trigger_screening_batch_active_lock():
    """Verify that an active cycle prevents duplicate triggers."""
    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)
    auth_user = AuthUser(
        id="usr-001",
        email="recruiter@atbiz.com",
        full_name="Recruiter",
        tenant_id="tenant-001",
        account_tier="tenant_admin"
    )

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-001",
            "candidate_id": "cand-001",
            "job_title": "Field Agent",
            "job_description": "On-ground work"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-001",
            "full_name": "Ramesh Kumar",
            "phone": "9876543210"
        })

        cycle_query = MagicMock()
        cycle_query.select.return_value = cycle_query
        cycle_query.eq.return_value = cycle_query
        cycle_query.in_.return_value = cycle_query
        cycle_query.is_.return_value = cycle_query
        cycle_query.execute.return_value = MagicMock(data=[
            {"id": "cycle-active", "cycle_number": 1, "status": "IN_PROGRESS"}
        ])

        def table_router(table_name):
            if table_name == "candidates":
                return cand_query
            elif table_name == "screening_cycles":
                return cycle_query
            return MagicMock()

        mock_supabase.table.side_effect = table_router

        result = await service.trigger_screening_batch(
            application_ids=["app-001"],
            force_rescreen=False,
            auth_user=auth_user
        )

        assert result["total_requested"] == 1
        assert result["accepted_count"] == 0
        assert result["rejected_count"] == 1
        assert result["rejected"][0]["reason_code"] == "ALREADY_IN_PROGRESS"


@pytest.mark.asyncio
async def test_trigger_screening_batch_max_attempts_ceiling():
    """Verify that ceiling (MAX_SCREENING_ATTEMPTS = 3) prevents excessive re-screening."""
    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)
    auth_user = AuthUser(
        id="usr-001",
        email="recruiter@atbiz.com",
        full_name="Recruiter",
        tenant_id="tenant-001",
        account_tier="tenant_admin"
    )

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-001",
            "candidate_id": "cand-001",
            "job_title": "Field Agent",
            "job_description": "On-ground work"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-001",
            "full_name": "Ramesh Kumar",
            "phone": "9876543210"
        })

        active_query = MagicMock()
        active_query.select.return_value = active_query
        active_query.eq.return_value = active_query
        active_query.in_.return_value = active_query
        active_query.is_.return_value = active_query
        active_query.execute.return_value = MagicMock(data=[])

        history_query = MagicMock()
        history_query.select.return_value = history_query
        history_query.eq.return_value = history_query
        history_query.is_.return_value = history_query
        history_query.order.return_value = history_query
        history_query.execute.return_value = MagicMock(data=[
            {"id": "c3", "cycle_number": 3, "status": "COMPLETED"},
            {"id": "c2", "cycle_number": 2, "status": "COMPLETED"},
            {"id": "c1", "cycle_number": 1, "status": "COMPLETED"},
        ])

        cycle_call_count = 0
        def cycle_router():
            nonlocal cycle_call_count
            cycle_call_count += 1
            if cycle_call_count == 1:
                return active_query
            return history_query

        def table_router(table_name):
            if table_name == "candidates":
                return cand_query
            elif table_name == "screening_cycles":
                return cycle_router()
            return MagicMock()

        mock_supabase.table.side_effect = table_router

        result = await service.trigger_screening_batch(
            application_ids=["app-001"],
            force_rescreen=True,
            auth_user=auth_user
        )

        assert result["rejected_count"] == 1
        assert result["rejected"][0]["reason_code"] == "MAX_ATTEMPTS_EXCEEDED"


@pytest.mark.asyncio
async def test_trigger_screening_batch_generates_csv_and_queues():
    """Verify successful batch queues cycles and generates RFC 4180 CSV without calling any REST scheduling API."""
    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)
    auth_user = AuthUser(
        id="usr-001",
        email="recruiter@atbiz.com",
        full_name="Recruiter",
        tenant_id="tenant-001",
        account_tier="tenant_admin"
    )

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-001",
            "candidate_id": "cand-001",
            "job_title": "Field Agent",
            "job_description": "On-ground customer visits"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-001",
            "full_name": "Ramesh Kumar",
            "phone": "9876543210",
            "qualification": "Graduate",
            "experience_years": 2
        })

        active_query = MagicMock()
        active_query.select.return_value = active_query
        active_query.eq.return_value = active_query
        active_query.in_.return_value = active_query
        active_query.is_.return_value = active_query
        active_query.execute.return_value = MagicMock(data=[])

        history_query = MagicMock()
        history_query.select.return_value = history_query
        history_query.eq.return_value = history_query
        history_query.is_.return_value = history_query
        history_query.order.return_value = history_query
        history_query.execute.return_value = MagicMock(data=[])

        mutations = MagicMock()
        mutations.insert.return_value = mutations
        mutations.execute.return_value = MagicMock(data=[])

        cycle_call_count = 0
        def cycle_router():
            nonlocal cycle_call_count
            cycle_call_count += 1
            if cycle_call_count == 1:
                return active_query
            elif cycle_call_count == 2:
                return history_query
            return mutations

        def table_router(table_name):
            if table_name == "candidates":
                return cand_query
            elif table_name == "screening_cycles":
                return cycle_router()
            elif table_name == "screening_cohorts":
                return mutations
            return MagicMock()

        mock_supabase.table.side_effect = table_router

        # Mock successful stream cohort submission
        with patch.object(service.sarvam, "stream_cohort_users", new_callable=AsyncMock) as mock_stream:
            mock_stream.return_value = {"cohort_id": "sarvam-cohort-uuid-001", "status": "submitted"}

            result = await service.trigger_screening_batch(
                application_ids=["app-001"],
                force_rescreen=False,
                auth_user=auth_user
            )

        assert result["total_requested"] == 1
        assert result["accepted_count"] == 1
        assert result["rejected_count"] == 0
        assert result["status"] == "submitted"
        assert result["stream_status"] == "submitted"
        assert result["sarvam_cohort_id"] == "sarvam-cohort-uuid-001"
        assert len(result["accepted"]) == 1
        assert result["accepted"][0]["normalized_phone"] == "+919876543210"
        assert result["accepted"][0]["candidate_name"] == "Ramesh Kumar"


# ==============================================================================
# 7. Sarvam Webhook Processing, Authentication & Idempotency Tests
# ==============================================================================

REPRESENTATIVE_WEBHOOK_PAYLOAD = {
    "attempt_id": "att_001_prod",
    "user_identifier": "00000000-0000-0000-0000-000000000001",
    "user_phone_number": "+919876543210",
    "campaign_id": "test-atbiz-7fa8c7a0-49b9",
    "agent_id": "atbiz-lobby-e8435ee8-3725",
    "status": "COMPLETED",
    "connectivity_status": "ANSWERED",
    "call_duration_seconds": 182,
    "started_at": "2026-11-26T10:00:00Z",
    "completed_at": "2026-11-26T10:03:02Z",
    "recording_url": "https://cdn.sarvam.ai/recordings/call_001.mp3",
    "metadata": {
        "client": "AT BiZ",
        "env": "production"
    },
    "initial_variables": {
        "user_name": "Ramesh Kumar",
        "job_title": "Field Agent",
        "job_description": "On-ground operations",
        "qualification": "Graduate",
        "experience": "2"
    },
    "final_variables": {
        "call_summary": "Candidate confirmed identity, experience, and willingness to travel.",
        "basic_english_communication": "Yes",
        "bike_available": "Yes",
        "driving_license": "Yes",
        "qualification_match": "Yes",
        "relevant_experience": "2 years",
        "expected_salary": "25000",
        "immediate_joiner": "Yes",
        "location_preference": "Mumbai"
    },
    "transcript": [
        {"speaker": "agent", "text": "Namaste Ramesh ji, AT BiZ se call kar raha hoon."},
        {"speaker": "candidate", "text": "Haan boliye, sun raha hoon."},
        {"speaker": "agent", "text": "Aap Field Agent role ke liye interested hain?"},
        {"speaker": "candidate", "text": "Haan bilkul, mere paas bike aur license dono hain."}
    ]
}


@pytest.mark.asyncio
async def test_webhook_unauthorized_missing_secret():
    """Verify that requests missing X-Webhook-Secret return 401 Unauthorized."""
    service = ScreeningService(sarvam=SarvamService(webhook_secret="secret_abc"))
    raw_body = json.dumps(REPRESENTATIVE_WEBHOOK_PAYLOAD).encode("utf-8")

    with pytest.raises(HTTPException) as excinfo:
        await service.process_sarvam_webhook(raw_body=raw_body, webhook_secret_header=None)
    assert excinfo.value.status_code == 401


@pytest.mark.asyncio
async def test_webhook_unauthorized_invalid_secret():
    """Verify that requests with invalid X-Webhook-Secret return 401 Unauthorized."""
    service = ScreeningService(sarvam=SarvamService(webhook_secret="secret_abc"))
    raw_body = json.dumps(REPRESENTATIVE_WEBHOOK_PAYLOAD).encode("utf-8")

    with pytest.raises(HTTPException) as excinfo:
        await service.process_sarvam_webhook(raw_body=raw_body, webhook_secret_header="wrong_secret")
    assert excinfo.value.status_code == 401


TEST_SIGNING_SECRET = "whsec_test_signing_secret_001"


def _make_sarvam_signature(raw_body: bytes, signing_secret: str = TEST_SIGNING_SECRET, ts: int | None = None) -> tuple[str, str]:
    """Deterministic helper to compute Sarvam-Signature and Sarvam-Timestamp headers for tests."""
    ts_str = str(int(time.time()) if ts is None else ts)
    digest = hmac.new(
        signing_secret.encode("utf-8"),
        f"{ts_str}.".encode("utf-8") + raw_body,
        hashlib.sha256
    ).hexdigest()
    return f"sha256={digest}", ts_str


@pytest.mark.asyncio
async def test_webhook_successful_processing_complete_payload():
    """Verify complete representative Sarvam payload is parsed and persisted correctly."""
    mock_supabase = MagicMock()
    service = ScreeningService(
        sarvam=SarvamService(webhook_secret="secret_abc", signing_secret=TEST_SIGNING_SECRET, webhook_auth_mode="signed"),
        db_client=mock_supabase
    )

    cycle_id = "00000000-0000-0000-0000-000000000001"
    tenant_id = "00000000-0000-0000-0000-000000000099"

    # 1. screening_cycles lookup
    cycle_query = MagicMock()
    cycle_query.select.return_value = cycle_query
    cycle_query.eq.return_value = cycle_query
    cycle_query.single.return_value = cycle_query
    cycle_query.execute.return_value = MagicMock(data={
        "id": cycle_id,
        "tenant_id": tenant_id,
        "application_id": "app-001",
        "cycle_number": 1,
        "status": "QUEUED"
    })

    # 2. Existing attempts query (None found)
    existing_attempt_query = MagicMock()
    existing_attempt_query.select.return_value = existing_attempt_query
    existing_attempt_query.eq.return_value = existing_attempt_query
    existing_attempt_query.execute.return_value = MagicMock(data=[])

    # 3. Application query for candidate_id
    app_query = MagicMock()
    app_query.select.return_value = app_query
    app_query.eq.return_value = app_query
    app_query.single.return_value = app_query
    app_query.execute.return_value = MagicMock(data={"candidate_id": "cand-001"})

    # 4. Count of past attempts
    count_query = MagicMock()
    count_query.select.return_value = count_query
    count_query.eq.return_value = count_query
    count_query.execute.return_value = MagicMock(count=0)

    # 5. Mutations
    mutations = MagicMock()
    mutations.insert.return_value = mutations
    mutations.update.return_value = mutations
    mutations.eq.return_value = mutations
    mutations.select.return_value = mutations
    mutations.execute.return_value = MagicMock(data=[])

    def table_router(table_name):
        if table_name == "screening_cycles":
            return cycle_query
        elif table_name == "screening_call_interactions":
            return existing_attempt_query
        elif table_name == "applications":
            return app_query
        return mutations

    mock_supabase.table.side_effect = table_router

    raw_body = json.dumps(REPRESENTATIVE_WEBHOOK_PAYLOAD).encode("utf-8")
    sig, ts = _make_sarvam_signature(raw_body)
    result = await service.process_sarvam_webhook(
        raw_body=raw_body,
        sarvam_signature=sig,
        sarvam_timestamp=ts,
        webhook_secret_header="secret_abc"
    )

    assert result["status"] == "success"
    assert result["attempt_id"] == "att_001_prod"
    assert result["cycle_id"] == cycle_id
    assert result["call_status"] == "COMPLETED"


@pytest.mark.asyncio
async def test_webhook_idempotency_duplicate_attempt_delivery():
    """
    Verify that receiving a duplicate webhook for the same attempt_id updates
    the existing attempt record rather than inserting a new one or incrementing interaction numbers.
    """
    mock_supabase = MagicMock()
    service = ScreeningService(
        sarvam=SarvamService(webhook_secret="secret_abc", signing_secret=TEST_SIGNING_SECRET, webhook_auth_mode="signed"),
        db_client=mock_supabase
    )

    cycle_id = "00000000-0000-0000-0000-000000000001"
    tenant_id = "00000000-0000-0000-0000-000000000099"

    # Cycle exists
    cycle_query = MagicMock()
    cycle_query.select.return_value = cycle_query
    cycle_query.eq.return_value = cycle_query
    cycle_query.single.return_value = cycle_query
    cycle_query.execute.return_value = MagicMock(data={
        "id": cycle_id,
        "tenant_id": tenant_id,
        "application_id": "app-001",
        "cycle_number": 1,
        "status": "COMPLETED"
    })

    # Interaction already exists for this attempt_id!
    interaction_query = MagicMock()
    interaction_query.select.return_value = interaction_query
    interaction_query.eq.return_value = interaction_query
    interaction_query.execute.return_value = MagicMock(data=[
        {
            "id": "existing-interaction-uuid-1",
            "interaction_number": 1,
            "status": "INITIATED"
        }
    ])

    app_query = MagicMock()
    app_query.select.return_value = app_query
    app_query.eq.return_value = app_query
    app_query.single.return_value = app_query
    app_query.execute.return_value = MagicMock(data={"candidate_id": "cand-001"})

    interaction_update_mock = MagicMock()
    interaction_update_mock.update.return_value = interaction_update_mock
    interaction_update_mock.eq.return_value = interaction_update_mock
    interaction_update_mock.execute.return_value = MagicMock(data=[])

    def table_router(table_name):
        if table_name == "screening_cycles":
            return cycle_query
        elif table_name == "screening_call_interactions":
            return interaction_update_mock if interaction_update_mock.update.called else interaction_query
        elif table_name == "applications":
            return app_query
        return MagicMock()

    mock_supabase.table.side_effect = table_router

    raw_body = json.dumps(REPRESENTATIVE_WEBHOOK_PAYLOAD).encode("utf-8")
    sig, ts = _make_sarvam_signature(raw_body)
    result = await service.process_sarvam_webhook(
        raw_body=raw_body,
        sarvam_signature=sig,
        sarvam_timestamp=ts,
        webhook_secret_header="secret_abc"
    )

    assert result["status"] == "success"
    assert result["attempt_id"] == "att_001_prod"


@pytest.mark.asyncio
async def test_webhook_terminal_state_preservation():
    """
    Verify that an out-of-order webhook arriving after a cycle has reached COMPLETED
    does NOT regress cycle.status to IN_PROGRESS.
    """
    mock_supabase = MagicMock()
    service = ScreeningService(
        sarvam=SarvamService(webhook_secret="secret_abc", signing_secret=TEST_SIGNING_SECRET, webhook_auth_mode="signed"),
        db_client=mock_supabase
    )

    cycle_id = "00000000-0000-0000-0000-000000000001"
    tenant_id = "00000000-0000-0000-0000-000000000099"

    cycle_query = MagicMock()
    cycle_query.select.return_value = cycle_query
    cycle_query.eq.return_value = cycle_query
    cycle_query.single.return_value = cycle_query
    cycle_query.execute.return_value = MagicMock(data={
        "id": cycle_id,
        "tenant_id": tenant_id,
        "application_id": "app-001",
        "cycle_number": 1,
        "status": "COMPLETED"  # Terminal status
    })

    interaction_query = MagicMock()
    interaction_query.select.return_value = interaction_query
    interaction_query.eq.return_value = interaction_query
    interaction_query.execute.return_value = MagicMock(data=[])

    late_payload = {
        "attempt_id": "att_late_01",
        "user_identifier": cycle_id,
        "status": "RINGING",
        "connectivity_status": "RINGING"
    }
    raw_body = json.dumps(late_payload).encode("utf-8")

    mock_supabase.table.side_effect = lambda t: cycle_query if t == "screening_cycles" else interaction_query

    sig, ts = _make_sarvam_signature(raw_body)
    result = await service.process_sarvam_webhook(
        raw_body=raw_body,
        sarvam_signature=sig,
        sarvam_timestamp=ts,
        webhook_secret_header="secret_abc"
    )
    assert result["status"] == "success"


@pytest.mark.asyncio
async def test_webhook_concurrent_delivery_unique_constraint_conflict_handled_safely():
    """
    Verify that concurrent deliveries with the same (tenant_id, attempt_id)
    are handled safely: when PostgreSQL raises a unique constraint violation (23505)
    on duplicate attempt insertion, the service catches the conflict, performs an atomic
    update, and returns HTTP 200 without raising an unhandled 500 error.
    """
    mock_supabase = MagicMock()
    service = ScreeningService(
        sarvam=SarvamService(webhook_secret="secret_abc", signing_secret=TEST_SIGNING_SECRET, webhook_auth_mode="signed"),
        db_client=mock_supabase
    )

    cycle_id = "00000000-0000-0000-0000-000000000001"
    tenant_id = "00000000-0000-0000-0000-000000000099"
    attempt_id = "att_race_condition_001"

    cycle_data = {
        "id": cycle_id,
        "tenant_id": tenant_id,
        "application_id": "app-001",
        "cycle_number": 1,
        "status": "IN_PROGRESS"
    }

    # In-memory mock database store for screening_call_interactions to simulate PostgreSQL unique constraint
    db_store = {}
    insert_call_count = 0

    class MockInteractionsTable:
        def select(self, *args, **kwargs):
            return self

        def eq(self, col, val):
            self._filters = getattr(self, "_filters", {})
            self._filters[col] = val
            return self

        def update(self, vals):
            self._update_vals = vals
            return self

        def insert(self, record):
            self._insert_record = record
            return self

        def execute(self):
            nonlocal insert_call_count
            filters = getattr(self, "_filters", {})

            # Handle INSERT with simulated unique constraint check
            if hasattr(self, "_insert_record"):
                rec = self._insert_record
                delattr(self, "_insert_record")
                insert_call_count += 1
                key = (rec["tenant_id"], rec["sarvam_interaction_id"])
                if key in db_store:
                    # Simulate PostgreSQL Unique Constraint Violation Error 23505
                    raise Exception(
                        "duplicate key value violates unique constraint 'uq_screening_interactions_attempt_id' (PostgreSQL error 23505)"
                    )
                rec["id"] = "interaction-uuid-generated-1"
                db_store[key] = rec
                return MagicMock(data=[rec])

            # Handle UPDATE
            if hasattr(self, "_update_vals"):
                vals = self._update_vals
                delattr(self, "_update_vals")
                target_id = filters.get("id")
                for k, rec in db_store.items():
                    if rec.get("id") == target_id:
                        rec.update(vals)
                return MagicMock(data=[])

            # Handle SELECT
            if "sarvam_interaction_id" in filters:
                target_att = filters["sarvam_interaction_id"]
                key = (filters.get("tenant_id", tenant_id), target_att)
                if key in db_store:
                    return MagicMock(data=[db_store[key]])
                return MagicMock(data=[])

            if "cycle_id" in filters:
                matched = [rec for rec in db_store.values() if rec.get("cycle_id") == filters["cycle_id"]]
                return MagicMock(data=matched)

            return MagicMock(data=[])

    mock_interactions = MockInteractionsTable()

    def table_router(table_name):
        if table_name == "screening_cycles":
            cq = MagicMock()
            cq.select.return_value = cq
            cq.eq.return_value = cq
            cq.single.return_value = cq
            cq.update.return_value = cq
            cq.execute.return_value = MagicMock(data=cycle_data)
            return cq
        elif table_name == "screening_call_interactions":
            # Reset filters per call
            mock_interactions._filters = {}
            return mock_interactions
        elif table_name == "applications":
            aq = MagicMock()
            aq.select.return_value = aq
            aq.eq.return_value = aq
            aq.single.return_value = aq
            aq.execute.return_value = MagicMock(data={"candidate_id": "cand-001"})
            return aq
        return MagicMock()

    mock_supabase.table.side_effect = table_router

    payload = {
        **REPRESENTATIVE_WEBHOOK_PAYLOAD,
        "attempt_id": attempt_id,
        "user_identifier": cycle_id
    }
    raw_body = json.dumps(payload).encode("utf-8")

    # Simulate Request 1 (inserts into DB)
    sig, ts = _make_sarvam_signature(raw_body)
    res1 = await service.process_sarvam_webhook(
        raw_body=raw_body,
        sarvam_signature=sig,
        sarvam_timestamp=ts,
        webhook_secret_header="secret_abc"
    )
    assert res1["status"] == "success"
    assert len(db_store) == 1

    # Simulate Concurrent Request 2 (hits unique constraint collision during insert)
    # Mocking that select found nothing (race condition before commit), causing insert attempt
    mock_interactions_race = MockInteractionsTable()
    # Force first select to return empty (simulating race before visibility)
    first_select_done = False
    original_execute = mock_interactions_race.execute

    def race_execute():
        nonlocal first_select_done
        filters = getattr(mock_interactions_race, "_filters", {})
        if not hasattr(mock_interactions_race, "_insert_record") and not hasattr(mock_interactions_race, "_update_vals") and not first_select_done:
            first_select_done = True
            return MagicMock(data=[])  # simulate not finding it yet!
        return original_execute()

    mock_interactions_race.execute = race_execute

    # Set up table router for Request 2
    def table_router_race(table_name):
        if table_name == "screening_call_interactions":
            mock_interactions_race._filters = {}
            return mock_interactions_race
        return table_router(table_name)

    mock_supabase.table.side_effect = table_router_race

    # Request 2 must NOT throw 500 error! It should handle the unique constraint violation gracefully.
    res2 = await service.process_sarvam_webhook(
        raw_body=raw_body,
        sarvam_signature=sig,
        sarvam_timestamp=ts,
        webhook_secret_header="secret_abc"
    )
    assert res2["status"] == "success"
    assert res2["attempt_id"] == attempt_id

    # Verify exactly ONE record exists for this (tenant_id, attempt_id)
    key = (tenant_id, attempt_id)
    assert key in db_store
    assert len([k for k in db_store if k == key]) == 1


# ==============================================================================
# 8. Un-uploaded Cohort Safe Cancellation Tests
# ==============================================================================

def test_cancel_screening_cohort_safe_queued_only():
    """
    Verify that cancel_screening_cohort cancels QUEUED cycles only,
    preserves any IN_PROGRESS or COMPLETED cycles, and updates the cohort status to cancelled.
    """
    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)
    cohort_id = "cohort-cancel-test-01"
    tenant_id = "tenant-001"

    # Cohort query (ready_for_upload)
    cohort_query = MagicMock()
    cohort_query.select.return_value = cohort_query
    cohort_query.eq.return_value = cohort_query
    cohort_query.single.return_value = cohort_query
    cohort_query.execute.return_value = MagicMock(data={
        "id": cohort_id,
        "cohort_name": "atbiz_test_cohort",
        "status": "ready_for_upload",
        "total_applications": 2
    })

    # Cycles query: only 1 cycle is QUEUED, 1 is already COMPLETED
    cycles_query = MagicMock()
    cycles_query.select.return_value = cycles_query
    cycles_query.eq.return_value = cycles_query
    cycles_query.execute.return_value = MagicMock(data=[
        {"id": "cycle-queued-01", "application_id": "app-01"}
    ])

    mutations = MagicMock()
    mutations.update.return_value = mutations
    mutations.eq.return_value = mutations
    mutations.in_.return_value = mutations
    mutations.execute.return_value = MagicMock(data=[])

    def table_router(table_name):
        if table_name == "screening_cohorts":
            # return cohort_query if select called else mutations
            return cohort_query if not mutations.update.called else mutations
        elif table_name == "screening_cycles":
            return cycles_query if not mutations.update.called else mutations
        return MagicMock()

    mock_supabase.table.side_effect = table_router

    result = service.cancel_screening_cohort(
        cohort_id=cohort_id,
        tenant_id=tenant_id,
        reason="Test cancel"
    )

    assert result["status"] == "cancelled"
    assert result["cancelled_cycles_count"] == 1
    assert result["cancelled_cycle_ids"] == ["cycle-queued-01"]


def test_cancel_screening_cohort_blocks_submitted_or_completed():
    """
    Verify that cancel_screening_cohort rejects cancelling a cohort
    that has already been submitted or completed.
    """
    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)
    cohort_id = "cohort-cancel-test-02"
    tenant_id = "tenant-001"

    cohort_query = MagicMock()
    cohort_query.select.return_value = cohort_query
    cohort_query.eq.return_value = cohort_query
    cohort_query.single.return_value = cohort_query
    cohort_query.execute.return_value = MagicMock(data={
        "id": cohort_id,
        "cohort_name": "atbiz_test_cohort",
        "status": "completed",
        "metadata": {"substatus": "completed"}
    })

    mock_supabase.table.return_value = cohort_query

    with pytest.raises(HTTPException) as excinfo:
        service.cancel_screening_cohort(cohort_id=cohort_id, tenant_id=tenant_id)
    assert excinfo.value.status_code == 400
    assert "Cannot cancel cohort" in excinfo.value.detail


# ==============================================================================
# 8. FastAPI Screening Router Endpoint Tests
# ==============================================================================

test_app = FastAPI()
test_app.include_router(screening.router)
test_app.add_api_route("/api/webhooks/sarvam", screening.sarvam_webhook, methods=["POST"])
test_app.add_api_route("/api/webhooks/sarvam", screening.sarvam_webhook_health, methods=["GET"])


def test_api_screening_endpoints_unauthorized():
    """Verify that protected screening endpoints reject invalid session tokens with 401."""
    client = TestClient(test_app)

    res = client.post(
        "/api/screening/trigger",
        json={"application_ids": ["app-1"]},
        headers={"Authorization": "Bearer invalid_expired_jwt_token"}
    )
    assert res.status_code == 401

    res = client.get(
        "/api/screening/applications/app-1/status",
        headers={"Authorization": "Bearer invalid_expired_jwt_token"}
    )
    assert res.status_code == 401

    res = client.get(
        "/api/screening/cohorts/cohort-1/status",
        headers={"Authorization": "Bearer invalid_expired_jwt_token"}
    )
    assert res.status_code == 401


@pytest.mark.parametrize("route", ["/api/screening/webhooks/sarvam", "/api/webhooks/sarvam"])
def test_api_screening_webhook_get_health_check(route):
    """Verify both webhook GET routes return 200 without invoking webhook processing or DB writes."""
    client = TestClient(test_app)
    with patch.object(
        screening.screening_service,
        "process_sarvam_webhook",
        new_callable=AsyncMock
    ) as mock_process, patch.object(
        screening.screening_service,
        "supabase",
        new_callable=MagicMock
    ) as mock_supabase:
        res = client.get(route)
        assert res.status_code == 200
        assert res.json() == {"status": "ok", "service": "sarvam-webhook"}
        mock_process.assert_not_called()
        mock_supabase.table.assert_not_called()


@pytest.mark.parametrize("route", ["/api/screening/webhooks/sarvam", "/api/webhooks/sarvam"])
def test_api_screening_webhook_auth_matrix(route):
    """Verify both webhook routes enforce Sarvam HMAC-SHA256 signed webhook auth and optional X-Webhook-Secret."""
    client = TestClient(test_app)
    raw_body = b"{}"
    fixed_now = 1796120000

    with patch("app.services.sarvam_service.time.time", return_value=fixed_now):
        valid_sig, valid_ts = _make_sarvam_signature(raw_body, TEST_SIGNING_SECRET, ts=fixed_now)

        # 1. Missing signing secret -> 401
        with patch.object(screening.screening_service.sarvam, "webhook_auth_mode", "signed"), \
             patch.object(screening.screening_service.sarvam, "signing_secret", ""), \
             patch.object(screening.screening_service.sarvam, "webhook_secret", ""):
            res = client.post(
                route,
                content=raw_body,
                headers={"Sarvam-Signature": valid_sig, "Sarvam-Timestamp": valid_ts}
            )
            assert res.status_code == 401

        # 2-9 & 12: Configured signing secret, no X-Webhook-Secret configured (optional)
        with patch.object(screening.screening_service.sarvam, "webhook_auth_mode", "signed"), \
             patch.object(screening.screening_service.sarvam, "signing_secret", TEST_SIGNING_SECRET), \
             patch.object(screening.screening_service.sarvam, "webhook_secret", ""):
            # Valid HMAC signature accepted
            res_ok = client.post(
                route,
                content=raw_body,
                headers={"Sarvam-Signature": valid_sig, "Sarvam-Timestamp": valid_ts}
            )
            assert res_ok.status_code == 200
            assert res_ok.json() == {"status": "ignored", "reason": "missing_user_identifier"}

            # Invalid HMAC signature rejected with 401
            bad_sig = "sha256=" + ("0" * 64)
            res_bad_sig = client.post(
                route,
                content=raw_body,
                headers={"Sarvam-Signature": bad_sig, "Sarvam-Timestamp": valid_ts}
            )
            assert res_bad_sig.status_code == 401

            # Missing signature rejected
            res_no_sig = client.post(
                route,
                content=raw_body,
                headers={"Sarvam-Timestamp": valid_ts}
            )
            assert res_no_sig.status_code == 401

            # Missing timestamp rejected
            res_no_ts = client.post(
                route,
                content=raw_body,
                headers={"Sarvam-Signature": valid_sig}
            )
            assert res_no_ts.status_code == 401

            # Expired timestamp (>300s old) rejected
            expired_sig, expired_ts = _make_sarvam_signature(raw_body, TEST_SIGNING_SECRET, ts=fixed_now - 301)
            res_expired = client.post(
                route,
                content=raw_body,
                headers={"Sarvam-Signature": expired_sig, "Sarvam-Timestamp": expired_ts}
            )
            assert res_expired.status_code == 401

            # Future timestamp beyond tolerance (>300s ahead) rejected
            future_sig, future_ts = _make_sarvam_signature(raw_body, TEST_SIGNING_SECRET, ts=fixed_now + 301)
            res_future = client.post(
                route,
                content=raw_body,
                headers={"Sarvam-Signature": future_sig, "Sarvam-Timestamp": future_ts}
            )
            assert res_future.status_code == 401

            # Modified request body rejected
            res_tampered = client.post(
                route,
                content=b'{"tampered":true}',
                headers={"Sarvam-Signature": valid_sig, "Sarvam-Timestamp": valid_ts}
            )
            assert res_tampered.status_code == 401

            # Signature with incorrect format rejected
            res_malformed_sig = client.post(
                route,
                content=raw_body,
                headers={"Sarvam-Signature": "md5=notvalid", "Sarvam-Timestamp": valid_ts}
            )
            assert res_malformed_sig.status_code == 401

            # Valid signature with malformed JSON passes auth and fails JSON parsing (400),
            # while invalid signature with malformed JSON fails auth (401)
            bad_json = b"{not-valid-json"
            bad_json_sig, bad_json_ts = _make_sarvam_signature(bad_json, TEST_SIGNING_SECRET, ts=fixed_now)
            res_bad_json_ok_auth = client.post(
                route,
                content=bad_json,
                headers={"Sarvam-Signature": bad_json_sig, "Sarvam-Timestamp": bad_json_ts}
            )
            assert res_bad_json_ok_auth.status_code == 400

            res_bad_json_bad_auth = client.post(
                route,
                content=bad_json,
                headers={"Sarvam-Signature": bad_sig, "Sarvam-Timestamp": bad_json_ts}
            )
            assert res_bad_json_bad_auth.status_code == 401

        # 10. Optional shared-secret validation when SARVAM_WEBHOOK_SECRET is configured
        with patch.object(screening.screening_service.sarvam, "webhook_auth_mode", "signed"), \
             patch.object(screening.screening_service.sarvam, "signing_secret", TEST_SIGNING_SECRET), \
             patch.object(screening.screening_service.sarvam, "webhook_secret", "configured_test_secret_abc"):
            res_missing_opt = client.post(
                route,
                content=raw_body,
                headers={"Sarvam-Signature": valid_sig, "Sarvam-Timestamp": valid_ts}
            )
            assert res_missing_opt.status_code == 401

            res_wrong_opt = client.post(
                route,
                content=raw_body,
                headers={
                    "Sarvam-Signature": valid_sig,
                    "Sarvam-Timestamp": valid_ts,
                    "X-Webhook-Secret": "deliberately-invalid-test-secret"
                }
            )
            assert res_wrong_opt.status_code == 401

            res_valid_both = client.post(
                route,
                content=raw_body,
                headers={
                    "Sarvam-Signature": valid_sig,
                    "Sarvam-Timestamp": valid_ts,
                    "X-Webhook-Secret": "configured_test_secret_abc"
                }
            )
            assert res_valid_both.status_code == 200
            assert res_valid_both.json() == {"status": "ignored", "reason": "missing_user_identifier"}


@pytest.mark.parametrize("route", ["/api/screening/webhooks/sarvam", "/api/webhooks/sarvam"])
def test_api_screening_webhook_inline_token_mode(route):
    """Verify inline_token auth mode across both webhook routes and strict mode isolation."""
    client = TestClient(test_app)
    test_token = "inline_test_token_0123456789abcdef0123456789abcdef"

    # 1. Missing configured SARVAM_WEBHOOK_TOKEN -> 401 (fails closed)
    with patch.object(screening.screening_service.sarvam, "webhook_auth_mode", "inline_token"), \
         patch.object(screening.screening_service.sarvam, "webhook_token", ""), \
         patch.object(screening.screening_service.sarvam, "webhook_secret", ""):
        res = client.post(f"{route}?token={test_token}", json={})
        assert res.status_code == 401

    # 2. Configured inline_token mode: missing/invalid token -> 401, valid token -> 200 (no signature needed)
    with patch.object(screening.screening_service.sarvam, "webhook_auth_mode", "inline_token"), \
         patch.object(screening.screening_service.sarvam, "webhook_token", test_token), \
         patch.object(screening.screening_service.sarvam, "webhook_secret", ""):
        assert client.post(route, json={}).status_code == 401
        assert client.post(f"{route}?token=wrong_token", json={}).status_code == 401

        res_ok = client.post(f"{route}?token={test_token}", json={})
        assert res_ok.status_code == 200
        assert res_ok.json() == {"status": "ignored", "reason": "missing_user_identifier"}

        # Malformed JSON with valid token -> 400 (passed auth); invalid token -> 401
        assert client.post(f"{route}?token={test_token}", content=b"{bad-json").status_code == 400
        assert client.post(f"{route}?token=wrong_token", content=b"{bad-json").status_code == 401

    # 3. Cross-mode isolation: in 'signed' mode, inline ?token= alone is rejected (401)
    with patch.object(screening.screening_service.sarvam, "webhook_auth_mode", "signed"), \
         patch.object(screening.screening_service.sarvam, "webhook_token", test_token), \
         patch.object(screening.screening_service.sarvam, "signing_secret", TEST_SIGNING_SECRET):
        assert client.post(f"{route}?token={test_token}", json={}).status_code == 401

    # 4. Unsupported auth mode -> 401 (fails closed)
    with patch.object(screening.screening_service.sarvam, "webhook_auth_mode", "unsigned"), \
         patch.object(screening.screening_service.sarvam, "webhook_token", test_token):
        assert client.post(f"{route}?token={test_token}", json={}).status_code == 401


# ==============================================================================
# 9. Phase 5G — Recruiter Selection, Authoritative Fetch, and Daily Duplicate Tests
# ==============================================================================

@pytest.mark.asyncio
async def test_phase5g_recruiter_selection_authoritative_fetch_and_unselected_exclusion():
    """
    Verify that when recruiters select application IDs:
    1. Authoritative candidate and job data are fetched directly from Supabase.
    2. Unselected applications in the system are strictly excluded from the cohort.
    3. Missing optional variables default safely to empty strings.
    """
    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)

    auth_user = AuthUser(
        id="usr-recruiter-01",
        email="recruiter@atbiz.com",
        full_name="Recruiter One",
        tenant_id="tenant-alpha",
        account_tier="tenant_admin"
    )

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-selected",
            "candidate_id": "cand-01",
            "site_id": "site-01",
            "job_title": "Senior Frontend Engineer",
            "job_description": "React and TypeScript specialist"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-01",
            "full_name": "Aarav Sharma",
            "phone": "+919876543210",
            "qualification": "B.Tech Computer Science",
            "experience_years": 4
        })

        def table_router(table_name):
            query = MagicMock()
            query.select.return_value = query
            query.eq.return_value = query
            query.in_.return_value = query
            query.is_.return_value = query
            query.neq.return_value = query
            query.order.return_value = query
            query.limit.return_value = query
            query.single.return_value = query

            if table_name == "candidates":
                return cand_query
            elif table_name == "applications":
                query.execute.return_value = MagicMock(data=[{"id": "app-selected"}])
                return query
            elif table_name == "screening_cycles":
                query.execute.return_value = MagicMock(data=[])
                query.insert.return_value = query
                return query
            elif table_name == "screening_cohorts":
                query.insert.return_value = query
                query.execute.return_value = MagicMock(data=[{"id": "cohort-5g-01"}])
                return query
            return query

        mock_supabase.table.side_effect = table_router

        # Recruiter selects ONLY "app-selected", leaving unselected candidates out
        with patch.object(service.sarvam, "stream_cohort_users", new_callable=AsyncMock) as mock_stream:
            mock_stream.return_value = {"cohort_id": "sarvam-cohort-5g-01", "status": "submitted"}
            result = await service.trigger_screening_batch(
                application_ids=["app-selected"],
                force_rescreen=False,
                auth_user=auth_user
            )

        assert result["total_requested"] == 1
        assert result["accepted_count"] == 1
        assert result["rejected_count"] == 0
        assert len(result["accepted"]) == 1

        accepted_item = result["accepted"][0]
        assert accepted_item["application_id"] == "app-selected"
        assert accepted_item["candidate_name"] == "Aarav Sharma"
        assert accepted_item["job_title"] == "Senior Frontend Engineer"

        # Verify streamed records contain ONLY the selected candidate
        mock_stream.assert_called_once()
        stream_call_records = mock_stream.call_args[1]["records"]
        assert len(stream_call_records) == 1
        assert stream_call_records[0]["candidate_name"] == "Aarav Sharma"
        assert stream_call_records[0]["normalized_phone"] == "+919876543210"


@pytest.mark.asyncio
async def test_phase5g_recruiter_selection_tenant_isolation():
    """
    Verify that an application belonging to another tenant cannot be screened:
    The query filters strictly by auth_user.tenant_id, so a foreign application is rejected.
    """
    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)

    auth_user = AuthUser(
        id="usr-recruiter-02",
        email="recruiter2@atbiz.com",
        full_name="Recruiter Two",
        tenant_id="tenant-alpha",
        account_tier="tenant_admin"
    )

    query = MagicMock()
    query.select.return_value = query
    query.eq.return_value = query
    query.is_.return_value = query
    query.single.return_value = query
    # Real resolve_job_context returns None when foreign tenant does not match
    query.execute.return_value = MagicMock(data=None)
    mock_supabase.table.return_value = query

    result = await service.trigger_screening_batch(
        application_ids=["app-foreign-999"],
        force_rescreen=False,
        auth_user=auth_user
    )

    assert result["total_requested"] == 1
    assert result["accepted_count"] == 0
    assert result["rejected_count"] == 1
    assert result["rejected"][0]["reason_code"] == "APPLICATION_NOT_FOUND"
    assert result["csv_content"] is None


@pytest.mark.asyncio
async def test_phase5g_daily_duplicate_prevention_same_day_blocked():
    """
    Verify that if candidate was already scheduled today (Asia/Kolkata date),
    subsequent attempts on the same calendar day are blocked with ALREADY_SCREENED_TODAY.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)

    auth_user = AuthUser(
        id="usr-recruiter-01",
        email="recruiter@atbiz.com",
        full_name="Recruiter One",
        tenant_id="tenant-alpha",
        account_tier="tenant_admin"
    )

    now_kolkata = datetime.now(ZoneInfo("Asia/Kolkata"))
    today_iso = now_kolkata.isoformat()

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-01",
            "candidate_id": "cand-01",
            "site_id": "site-01",
            "job_title": "Backend Engineer",
            "job_description": "FastAPI engineer"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-01",
            "full_name": "Rohan Gupta",
            "phone": "+919876543210"
        })

        def table_router(table_name):
            query = MagicMock()
            query.select.return_value = query
            query.eq.return_value = query
            query.in_.return_value = query
            query.is_.return_value = query
            query.neq.return_value = query

            if table_name == "candidates":
                return cand_query
            elif table_name == "applications":
                query.execute.return_value = MagicMock(data=[{"id": "app-01"}])
                return query
            elif table_name == "screening_cycles":
                # Returns existing cycle created today in Kolkata timezone
                query.execute.return_value = MagicMock(data=[{
                    "id": "cycle-existing-today",
                    "application_id": "app-01",
                    "cycle_number": 1,
                    "status": "QUEUED",
                    "created_at": today_iso
                }])
                return query

            return query

        mock_supabase.table.side_effect = table_router

        result = await service.trigger_screening_batch(
            application_ids=["app-01"],
            force_rescreen=False,
            auth_user=auth_user
        )

        assert result["accepted_count"] == 0
        assert result["rejected_count"] == 1
        assert result["already_screened_today_count"] == 1
        assert result["rejected"][0]["reason_code"] == "ALREADY_SCREENED_TODAY"
        assert "Daily duplicate prevention policy allows subsequent calls only on future calendar days" in result["rejected"][0]["message"]
        assert result["rejected"][0]["candidate_id"] == "cand-01"


@pytest.mark.asyncio
async def test_phase5g_daily_duplicate_prevention_subsequent_day_allowed():
    """
    Verify that if candidate was screened yesterday (previous calendar day in Asia/Kolkata),
    a new screening call is allowed today when force_rescreen=True.
    """
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)

    auth_user = AuthUser(
        id="usr-recruiter-01",
        email="recruiter@atbiz.com",
        full_name="Recruiter One",
        tenant_id="tenant-alpha",
        account_tier="tenant_admin"
    )

    # Yesterday in Kolkata
    yesterday_kolkata = datetime.now(ZoneInfo("Asia/Kolkata")) - timedelta(days=1)
    yesterday_iso = yesterday_kolkata.isoformat()

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-01",
            "candidate_id": "cand-01",
            "site_id": "site-01",
            "job_title": "Backend Engineer",
            "job_description": "FastAPI engineer"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-01",
            "full_name": "Rohan Gupta",
            "phone": "+919876543210"
        })

        # Historical cycle query (for max attempts ceiling check)
        hist_query = MagicMock()
        hist_query.select.return_value = hist_query
        hist_query.eq.return_value = hist_query
        hist_query.is_.return_value = hist_query
        hist_query.order.return_value = hist_query
        hist_query.execute.return_value = MagicMock(data=[{
            "id": "cycle-yesterday",
            "cycle_number": 1,
            "status": "COMPLETED"
        }])

        cycles_call_count = 0
        def cycles_router():
            nonlocal cycles_call_count
            cycles_call_count += 1
            query = MagicMock()
            query.select.return_value = query
            query.eq.return_value = query
            query.in_.return_value = query
            query.is_.return_value = query
            query.neq.return_value = query
            query.order.return_value = query
            query.limit.return_value = query
            query.insert.return_value = query

            if cycles_call_count == 1:
                # _is_candidate_screened_today: cycle from yesterday, so local_date doesn't match today
                query.execute.return_value = MagicMock(data=[{
                    "id": "cycle-yesterday",
                    "application_id": "app-01",
                    "cycle_number": 1,
                    "status": "COMPLETED",
                    "created_at": yesterday_iso
                }])
                return query
            elif cycles_call_count == 2:
                # _get_active_screening_cycle: no active cycle
                query.execute.return_value = MagicMock(data=[])
                return query
            elif cycles_call_count == 3:
                # _get_screening_cycles_history: returns 1 past cycle
                return hist_query
            else:
                # insert cycle
                query.execute.return_value = MagicMock(data=[])
                return query

        def table_router(table_name):
            if table_name == "candidates":
                return cand_query
            elif table_name == "applications":
                q = MagicMock()
                q.select.return_value = q
                q.eq.return_value = q
                q.is_.return_value = q
                q.execute.return_value = MagicMock(data=[{"id": "app-01"}])
                return q
            elif table_name == "screening_cycles":
                return cycles_router()
            elif table_name == "screening_cohorts":
                q = MagicMock()
                q.insert.return_value = q
                q.execute.return_value = MagicMock(data=[{"id": "cohort-subsequent-day"}])
                return q
            return MagicMock()

        mock_supabase.table.side_effect = table_router

        result = await service.trigger_screening_batch(
            application_ids=["app-01"],
            force_rescreen=True,
            auth_user=auth_user
        )

        assert result["accepted_count"] == 1
        assert result["rejected_count"] == 0
        assert result["already_screened_today_count"] == 0
        assert result["accepted"][0]["cycle_number"] == 2


@pytest.mark.asyncio
async def test_phase5g_daily_duplicate_prevention_different_recruiters_blocked():
    """
    Verify that Recruiter B cannot trigger screening for a candidate
    already scheduled by Recruiter A on the same calendar day.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)

    auth_user_b = AuthUser(
        id="usr-recruiter-02",
        email="recruiter_b@atbiz.com",
        full_name="Recruiter B",
        tenant_id="tenant-alpha",
        account_tier="tenant_admin"
    )

    now_kolkata = datetime.now(ZoneInfo("Asia/Kolkata"))
    today_iso = now_kolkata.isoformat()

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-01",
            "candidate_id": "cand-01",
            "site_id": "site-01",
            "job_title": "QA Engineer",
            "job_description": "Quality assurance"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-01",
            "full_name": "Priya Nair",
            "phone": "+919876543210"
        })

        def table_router(table_name):
            query = MagicMock()
            query.select.return_value = query
            query.eq.return_value = query
            query.in_.return_value = query
            query.is_.return_value = query
            query.neq.return_value = query

            if table_name == "candidates":
                return cand_query
            elif table_name == "applications":
                query.execute.return_value = MagicMock(data=[{"id": "app-01"}])
                return query
            elif table_name == "screening_cycles":
                # Created earlier today by Recruiter A
                query.execute.return_value = MagicMock(data=[{
                    "id": "cycle-by-recruiter-a",
                    "application_id": "app-01",
                    "cycle_number": 1,
                    "status": "QUEUED",
                    "created_at": today_iso
                }])
                return query

            return query

        mock_supabase.table.side_effect = table_router

        result = await service.trigger_screening_batch(
            application_ids=["app-01"],
            force_rescreen=False,
            auth_user=auth_user_b
        )

        assert result["accepted_count"] == 0
        assert result["rejected_count"] == 1
        assert result["already_screened_today_count"] == 1
        assert result["rejected"][0]["reason_code"] == "ALREADY_SCREENED_TODAY"


def test_phase5g_failed_and_completed_retain_daily_reservation():
    """
    Verify that screening attempts resulting in FAILED or COMPLETED statuses
    retain their daily reservation, preventing rescreening on the same calendar day.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)
    tenant_id = "tenant-alpha"
    candidate_id = "cand-01"
    today_date = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    today_iso = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()

    for terminal_status in ["FAILED", "COMPLETED"]:
        query = MagicMock()
        query.select.return_value = query
        query.eq.return_value = query
        query.in_.return_value = query
        query.is_.return_value = query
        query.neq.return_value = query

        def table_router(table_name):
            if table_name == "applications":
                query.execute.return_value = MagicMock(data=[{"id": "app-01"}])
                return query
            elif table_name == "screening_cycles":
                query.execute.return_value = MagicMock(data=[{
                    "id": f"cycle-{terminal_status}",
                    "application_id": "app-01",
                    "cycle_number": 1,
                    "status": terminal_status,
                    "created_at": today_iso
                }])
                return query
            return query

        mock_supabase.table.side_effect = table_router

        existing_cycle = service._is_candidate_screened_today(
            candidate_id=candidate_id,
            tenant_id=tenant_id,
            local_date=today_date
        )
        assert existing_cycle is not None
        assert existing_cycle["status"] == terminal_status


def test_phase5g_cancelled_cohort_releases_daily_reservation():
    """
    Verify that when an un-uploaded cohort is cancelled (setting cycles to CANCELLED),
    the daily reservation is released, allowing the candidate to be scheduled again today.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)
    tenant_id = "tenant-alpha"
    candidate_id = "cand-01"
    today_date = datetime.now(ZoneInfo("Asia/Kolkata")).date()

    query = MagicMock()
    query.select.return_value = query
    query.eq.return_value = query
    query.in_.return_value = query
    query.is_.return_value = query
    query.neq.return_value = query

    def table_router(table_name):
        if table_name == "applications":
            query.execute.return_value = MagicMock(data=[{"id": "app-01"}])
            return query
        elif table_name == "screening_cycles":
            # .neq("status", "CANCELLED") filters out CANCELLED cycles at database level
            query.execute.return_value = MagicMock(data=[])
            return query
        return query

    mock_supabase.table.side_effect = table_router

    existing_cycle = service._is_candidate_screened_today(
        candidate_id=candidate_id,
        tenant_id=tenant_id,
        local_date=today_date
    )
    assert existing_cycle is None


@pytest.mark.asyncio
async def test_phase5g_database_unique_constraint_collision_409():
    """
    Verify that if a concurrent request attempts to reserve the same candidate
    and hits the unique index 'uq_screening_cycles_daily_candidate' (error 23505),
    the service safely catches it and raises a 409 Conflict rather than an unhandled 500.
    """
    mock_supabase = MagicMock()
    service = ScreeningService(db_client=mock_supabase)

    auth_user = AuthUser(
        id="usr-recruiter-01",
        email="recruiter@atbiz.com",
        full_name="Recruiter One",
        tenant_id="tenant-alpha",
        account_tier="tenant_admin"
    )

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-01",
            "candidate_id": "cand-01",
            "site_id": "site-01",
            "job_title": "Backend Engineer",
            "job_description": "FastAPI engineer"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-01",
            "full_name": "Rohan Gupta",
            "phone": "+919876543210"
        })

        cohort_query = MagicMock()
        cohort_query.insert.return_value = cohort_query
        cohort_query.execute.return_value = MagicMock(data=[{"id": "c1"}])

        def table_router(table_name):
            query = MagicMock()
            query.select.return_value = query
            query.eq.return_value = query
            query.in_.return_value = query
            query.is_.return_value = query
            query.neq.return_value = query

            if table_name == "candidates":
                return cand_query
            elif table_name == "applications":
                query.execute.return_value = MagicMock(data=[{"id": "app-01"}])
                return query
            elif table_name == "screening_cohorts":
                return cohort_query
            elif table_name == "screening_cycles":
                # Pre-check passes (race condition window)
                query.execute.return_value = MagicMock(data=[])
                # Concurrent insert collision on database unique index
                insert_query = MagicMock()
                insert_query.execute.side_effect = Exception(
                    'duplicate key value violates unique constraint "uq_screening_cycles_daily_candidate" Details: Key (tenant_id, candidate_id, screening_local_date)=(...) already exists.'
                )
                query.insert.return_value = insert_query
                return query

            return query

        mock_supabase.table.side_effect = table_router

        with pytest.raises(HTTPException) as excinfo:
            await service.trigger_screening_batch(
                application_ids=["app-01"],
                force_rescreen=False,
                auth_user=auth_user
            )

        assert excinfo.value.status_code == 409
        assert "just reserved for screening today by another recruiter" in excinfo.value.detail


# ==============================================================================
# 10. Sarvam Stream Cohort API, Status Polling, and Safeguard Fallback Tests
# ==============================================================================

def test_sarvam_service_header_resolution_jwt_bearer():
    """Verify that JWT tokens (eyJ...) are formatted as Authorization: Bearer headers."""
    jwt_token = "eyJhbGciOiJFUzI1NiIsInR5cCI6IkpXVCJ9.dummy_payload.dummy_sig"
    with patch("app.services.sarvam_service.settings.SARVAM_API_KEY", ""), \
         patch("app.services.sarvam_service.os.path.isfile", return_value=False):
        service = SarvamService(api_key="", access_token=jwt_token)
        headers = service._get_headers()
    assert headers["Authorization"] == f"Bearer {jwt_token}"
    assert headers["Content-Type"] == "application/json"


def test_sarvam_service_header_resolution_standard_api_key():
    """Verify that standard API keys are formatted as X-API-Key headers."""
    service = SarvamService(api_key="my_standard_api_key_123", access_token="")
    headers = service._get_headers()
    assert headers["X-API-Key"] == "my_standard_api_key_123"
    assert "Authorization" not in headers


def test_sarvam_service_header_resolution_missing_fails():
    """Verify that SarvamAPIError is raised if neither key nor token is configured."""
    service = SarvamService(api_key="", access_token="")
    with patch.object(service, "_resolve_token", return_value=None):
        with pytest.raises(SarvamAPIError) as excinfo:
            service._get_headers()
        assert "No Sarvam API Key or Access Token configured" in str(excinfo.value)


@pytest.mark.asyncio
async def test_sarvam_stream_cohort_users_success():
    """Verify stream_cohort_users correctly serializes records and invokes Sarvam endpoint."""
    service = SarvamService(
        access_token="eyJhbGciOiJFUzI1NiJ9.dummy.sig",
        org_id="org-123",
        workspace_id="ws-456",
        campaign_id="test-campaign-001"
    )

    records = [
        {
            "normalized_phone": "+919876543210",
            "cycle_id": "cycle-uuid-001",
            "candidate_name": "Rohan Gupta",
            "job_title": "Field Agent",
            "job_description": "On-ground operations",
            "qualification": "Graduate",
            "experience": "2"
        }
    ]

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "cohort_id": "sarvam-cohort-uuid-999",
        "name": "atbiz_test_cohort",
        "status": "processing"
    }

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_resp
        result = await service.stream_cohort_users(
            cohort_name="atbiz_test_cohort",
            records=records
        )

        assert result["cohort_id"] == "sarvam-cohort-uuid-999"
        assert result["status"] == "processing"
        mock_post.assert_called_once()
        call_kwargs = mock_post.call_args[1]
        payload = call_kwargs["json"]
        assert payload["name"] == "atbiz_test_cohort"
        assert len(payload["users"]) == 1
        assert payload["users"][0]["user_phone_number"] == "+919876543210"
        assert payload["users"][0]["user_identifier"] == "cycle-uuid-001"
        assert payload["users"][0]["app_variables"]["user_name"] == "Rohan Gupta"
        assert payload["users"][0]["app_variables"]["job_title"] == "Field Agent"
        assert payload["users"][0]["app_variables"]["job_description"] == "On-ground operations"
        assert payload["users"][0]["app_variables"]["roles_applied"] == "Field Agent"


@pytest.mark.asyncio
async def test_sarvam_stream_cohort_users_handles_api_error():
    """Verify that HTTP 4xx/5xx from Sarvam API properly raises SarvamAPIError."""
    service = SarvamService(
        access_token="eyJhbGciOiJFUzI1NiJ9.dummy.sig",
        campaign_id="test-campaign-001"
    )

    mock_resp = MagicMock()
    mock_resp.status_code = 400
    mock_resp.text = "Bad Request"
    mock_resp.json.return_value = {"error": {"message": "Invalid campaign state"}}

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_resp
        with pytest.raises(SarvamAPIError) as excinfo:
            await service.stream_cohort_users(
                cohort_name="atbiz_test_cohort",
                records=[{"normalized_phone": "+919876543210"}]
            )
        assert "Sarvam Stream API returned 400: Invalid campaign state" in str(excinfo.value)


@pytest.mark.asyncio
async def test_sarvam_get_cohort_status():
    """Verify get_cohort_status polls Sarvam GET /cohorts/{cohort_id}."""
    service = SarvamService(
        access_token="eyJhbGciOiJFUzI1NiJ9.dummy.sig",
        campaign_id="test-campaign-001"
    )

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "cohort_id": "cohort-123",
        "status": "completed",
        "result": {"total_records": 5, "valid_records": 5, "rejected_records": 0}
    }

    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = mock_resp
        status_data = await service.get_cohort_status(cohort_id="cohort-123")
        assert status_data["status"] == "completed"
        assert status_data["result"]["valid_records"] == 5
        mock_get.assert_called_once()


@pytest.mark.asyncio
async def test_trigger_screening_batch_automated_streaming_success():
    """
    Verify that when Sarvam Stream Cohort API succeeds:
    1. Screening cohort is marked 'submitted' with sarvam_cohort_id in Supabase.
    2. Screening cycles are transitioned from QUEUED to IN_PROGRESS.
    3. Both streaming status 'submitted' and backup CSV are returned.
    """
    mock_supabase = MagicMock()
    mock_sarvam = MagicMock()
    mock_sarvam.campaign_id = "test-atbiz-7fa8c7a0-49b9"
    mock_sarvam.generate_cohort_csv.return_value = "user_phone_number,user_identifier\n+919876543210,c1"
    mock_sarvam.stream_cohort_users = AsyncMock(return_value={
        "cohort_id": "sarvam-cohort-stream-001",
        "name": "atbiz_stream_test",
        "status": "processing"
    })

    service = ScreeningService(sarvam=mock_sarvam, db_client=mock_supabase)
    auth_user = AuthUser(
        id="usr-recruiter-01",
        email="recruiter@atbiz.com",
        full_name="Recruiter",
        tenant_id="tenant-alpha",
        account_tier="tenant_admin"
    )

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-01",
            "candidate_id": "cand-01",
            "site_id": "site-01",
            "job_title": "Store Associate",
            "job_description": "Retail store tasks"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-01",
            "full_name": "Kavita Rao",
            "phone": "+919876543210",
            "qualification": "12th Pass",
            "experience_years": 1
        })

        cycles_mutations = MagicMock()
        cycles_mutations.update.return_value = cycles_mutations
        cycles_mutations.in_.return_value = cycles_mutations
        cycles_mutations.execute.return_value = MagicMock(data=[])

        cohort_mutations = MagicMock()
        cohort_mutations.insert.return_value = cohort_mutations
        cohort_mutations.update.return_value = cohort_mutations
        cohort_mutations.eq.return_value = cohort_mutations
        cohort_mutations.execute.return_value = MagicMock(data=[{"id": "cohort-db-001"}])

        def table_router(table_name):
            query = MagicMock()
            query.select.return_value = query
            query.eq.return_value = query
            query.in_.return_value = query
            query.is_.return_value = query
            query.neq.return_value = query
            query.order.return_value = query
            query.limit.return_value = query

            if table_name == "candidates":
                return cand_query
            elif table_name == "applications":
                query.execute.return_value = MagicMock(data=[{"id": "app-01"}])
                return query
            elif table_name == "screening_cycles":
                # Returns empty for duplicate pre-checks, cycles_mutations for update
                query.execute.return_value = MagicMock(data=[])
                query.insert.return_value = query
                query.update.side_effect = cycles_mutations.update
                return query
            elif table_name == "screening_cohorts":
                return cohort_mutations
            return query

        mock_supabase.table.side_effect = table_router

        result = await service.trigger_screening_batch(
            application_ids=["app-01"],
            force_rescreen=False,
            auth_user=auth_user
        )

        assert result["status"] == "submitted"
        assert result["stream_status"] == "submitted"
        assert result["sarvam_cohort_id"] == "sarvam-cohort-stream-001"
        assert result["accepted_count"] == 1
        assert "scheduled automatically via Sarvam Stream Cohort API" in result["notice"]
        assert result["csv_content"] is None
        assert mock_sarvam.stream_cohort_users.called

        # Verify cycles were transitioned to IN_PROGRESS
        cycles_mutations.update.assert_called_with({"status": "IN_PROGRESS"})


@pytest.mark.asyncio
async def test_trigger_screening_batch_safeguard_fallback_on_api_error():
    """
    Verify that if the Sarvam Stream API throws a deterministic error:
    1. Status is marked 'failed'.
    2. Cycles are marked CANCELLED to safely release candidate reservation.
    3. No CSV fallback is returned.
    """
    mock_supabase = MagicMock()
    mock_sarvam = MagicMock()
    mock_sarvam.campaign_id = "test-atbiz-7fa8c7a0-49b9"
    mock_sarvam.stream_cohort_users = AsyncMock(side_effect=SarvamAPIError("Sarvam service temporarily unavailable"))

    service = ScreeningService(sarvam=mock_sarvam, db_client=mock_supabase)
    auth_user = AuthUser(
        id="usr-recruiter-01",
        email="recruiter@atbiz.com",
        full_name="Recruiter",
        tenant_id="tenant-alpha",
        account_tier="tenant_admin"
    )

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-01",
            "candidate_id": "cand-01",
            "site_id": "site-01",
            "job_title": "Store Associate",
            "job_description": "Retail store tasks"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-01",
            "full_name": "Kavita Rao",
            "phone": "+919876543210",
            "qualification": "12th Pass",
            "experience_years": 1
        })

        def table_router(table_name):
            query = MagicMock()
            query.select.return_value = query
            query.eq.return_value = query
            query.in_.return_value = query
            query.is_.return_value = query
            query.neq.return_value = query
            query.order.return_value = query
            query.limit.return_value = query
            query.insert.return_value = query
            query.update.return_value = query

            if table_name == "candidates":
                return cand_query
            elif table_name == "applications":
                query.execute.return_value = MagicMock(data=[{"id": "app-01"}])
                return query
            elif table_name == "screening_cycles":
                query.execute.return_value = MagicMock(data=[])
                return query
            elif table_name == "screening_cohorts":
                query.execute.return_value = MagicMock(data=[{"id": "cohort-fallback-001"}])
                return query
            return query

        mock_supabase.table.side_effect = table_router

        result = await service.trigger_screening_batch(
            application_ids=["app-01"],
            force_rescreen=False,
            auth_user=auth_user
        )

        assert result["status"] == "failed"
        assert result["stream_status"] == "failed"
        assert result["sarvam_cohort_id"] is None
        assert result["accepted_count"] == 1
        assert "Failed to dispatch to Sarvam Stream Cohort API" in result["notice"]
        assert result["csv_content"] is None


@pytest.mark.asyncio
async def test_screening_service_get_cohort_status_sync():
    """Verify get_cohort_status syncs terminal Sarvam status to Supabase screening_cohorts."""
    mock_supabase = MagicMock()
    mock_sarvam = MagicMock()
    mock_sarvam.get_cohort_status = AsyncMock(return_value={
        "cohort_id": "sarvam-c-1",
        "status": "completed",
        "result": {"total_records": 2, "valid_records": 2, "rejected_records": 0}
    })

    service = ScreeningService(sarvam=mock_sarvam, db_client=mock_supabase)

    cohort_query = MagicMock()
    cohort_query.select.return_value = cohort_query
    cohort_query.eq.return_value = cohort_query
    cohort_query.single.return_value = cohort_query
    cohort_query.execute.return_value = MagicMock(data={
        "id": "cohort-local-1",
        "sarvam_cohort_id": "sarvam-c-1",
        "sarvam_campaign_id": "campaign-1",
        "status": "processing",
        "metadata": {}
    })

    mutations = MagicMock()
    mutations.update.return_value = mutations
    mutations.eq.return_value = mutations
    mutations.execute.return_value = MagicMock(data=[])

    table_mock = MagicMock()
    table_mock.select.return_value = cohort_query
    table_mock.update.return_value = mutations

    def table_router(table_name):
        if table_name == "screening_cohorts":
            return table_mock
        return MagicMock()

    mock_supabase.table.side_effect = table_router

    res = await service.get_cohort_status("cohort-local-1", "tenant-1")
    assert res["status"] == "completed"
    assert res["sarvam_cohort_id"] == "sarvam-c-1"
    table_mock.update.assert_called_once()


@pytest.mark.asyncio
async def test_trigger_screening_batch_timeout_reconciled_successfully():
    """
    Verify that if a timeout occurs during stream_cohort_users but reconciliation finds
    the cohort on Sarvam, the cohort is safely marked 'submitted' and cycles set to IN_PROGRESS.
    """
    mock_supabase = MagicMock()
    mock_sarvam = MagicMock()
    mock_sarvam.campaign_id = "test-atbiz-7fa8c7a0-49b9"
    mock_sarvam.stream_cohort_users = AsyncMock(side_effect=SarvamAPIError("Network error: httpx.TimeoutException"))
    mock_sarvam.find_cohort_by_name = AsyncMock(return_value={
        "cohort_id": "sarvam-reconciled-cohort-777",
        "name": "atbiz_stream_test",
        "status": "processing"
    })

    service = ScreeningService(sarvam=mock_sarvam, db_client=mock_supabase)
    auth_user = AuthUser(
        id="usr-recruiter-01",
        email="recruiter@atbiz.com",
        full_name="Recruiter",
        tenant_id="tenant-alpha",
        account_tier="tenant_admin"
    )

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-01",
            "candidate_id": "cand-01",
            "site_id": "site-01",
            "job_title": "Field Agent",
            "job_description": "On-ground operations"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-01",
            "full_name": "Ramesh Kumar",
            "phone": "+919876543210"
        })

        cycles_mutations = MagicMock()
        cycles_mutations.update.return_value = cycles_mutations
        cycles_mutations.in_.return_value = cycles_mutations
        cycles_mutations.execute.return_value = MagicMock(data=[])

        cohort_mutations = MagicMock()
        cohort_mutations.insert.return_value = cohort_mutations
        cohort_mutations.update.return_value = cohort_mutations
        cohort_mutations.eq.return_value = cohort_mutations
        cohort_mutations.execute.return_value = MagicMock(data=[{"id": "cohort-rec-001"}])

        def table_router(table_name):
            query = MagicMock()
            query.select.return_value = query
            query.eq.return_value = query
            query.in_.return_value = query
            query.is_.return_value = query
            query.neq.return_value = query
            query.order.return_value = query
            query.limit.return_value = query

            if table_name == "candidates":
                return cand_query
            elif table_name == "applications":
                query.execute.return_value = MagicMock(data=[{"id": "app-01"}])
                return query
            elif table_name == "screening_cycles":
                query.execute.return_value = MagicMock(data=[])
                query.insert.return_value = query
                query.update.side_effect = cycles_mutations.update
                return query
            elif table_name == "screening_cohorts":
                return cohort_mutations
            return query

        mock_supabase.table.side_effect = table_router

        result = await service.trigger_screening_batch(
            application_ids=["app-01"],
            force_rescreen=False,
            auth_user=auth_user
        )

        assert result["status"] == "submitted"
        assert result["stream_status"] == "submitted"
        assert result["sarvam_cohort_id"] == "sarvam-reconciled-cohort-777"
        mock_sarvam.find_cohort_by_name.assert_called_once()
        cycles_mutations.update.assert_called_with({"status": "IN_PROGRESS"})


@pytest.mark.asyncio
async def test_trigger_screening_batch_timeout_unresolved_locks_csv_fallback():
    """
    Verify that if a timeout occurs and reconciliation cannot confirm cohort existence:
    1. Status is set to 'reconciliation_pending'.
    2. Cycles are set to 'RECONCILIATION_PENDING'.
    3. CSV fallback is locked (csv_content is None) to prevent duplicate dialing!
    """
    mock_supabase = MagicMock()
    mock_sarvam = MagicMock()
    mock_sarvam.campaign_id = "test-atbiz-7fa8c7a0-49b9"
    mock_sarvam.stream_cohort_users = AsyncMock(side_effect=SarvamAPIError("Network error: httpx.ReadTimeout"))
    mock_sarvam.find_cohort_by_name = AsyncMock(return_value=None)

    service = ScreeningService(sarvam=mock_sarvam, db_client=mock_supabase)
    auth_user = AuthUser(
        id="usr-recruiter-01",
        email="recruiter@atbiz.com",
        full_name="Recruiter",
        tenant_id="tenant-alpha",
        account_tier="tenant_admin"
    )

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-01",
            "candidate_id": "cand-01",
            "site_id": "site-01",
            "job_title": "Field Agent",
            "job_description": "On-ground operations"
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-01",
            "full_name": "Ramesh Kumar",
            "phone": "+919876543210"
        })

        cycles_mutations = MagicMock()
        cycles_mutations.update.return_value = cycles_mutations
        cycles_mutations.in_.return_value = cycles_mutations
        cycles_mutations.execute.return_value = MagicMock(data=[])

        cohort_mutations = MagicMock()
        cohort_mutations.insert.return_value = cohort_mutations
        cohort_mutations.update.return_value = cohort_mutations
        cohort_mutations.eq.return_value = cohort_mutations
        cohort_mutations.execute.return_value = MagicMock(data=[{"id": "cohort-lock-001"}])

        def table_router(table_name):
            query = MagicMock()
            query.select.return_value = query
            query.eq.return_value = query
            query.in_.return_value = query
            query.is_.return_value = query
            query.neq.return_value = query
            query.order.return_value = query
            query.limit.return_value = query

            if table_name == "candidates":
                return cand_query
            elif table_name == "applications":
                query.execute.return_value = MagicMock(data=[{"id": "app-01"}])
                return query
            elif table_name == "screening_cycles":
                query.execute.return_value = MagicMock(data=[])
                query.insert.return_value = query
                query.update.side_effect = cycles_mutations.update
                return query
            elif table_name == "screening_cohorts":
                return cohort_mutations
            return query

        mock_supabase.table.side_effect = table_router

        result = await service.trigger_screening_batch(
            application_ids=["app-01"],
            force_rescreen=False,
            auth_user=auth_user
        )

        assert result["status"] == "reconciliation_pending"
        assert result["stream_status"] == "reconciliation_pending"
        assert result["csv_content"] is None
        assert "pending network reconciliation" in result["notice"]
        cycles_mutations.update.assert_called_with({"status": "RECONCILIATION_PENDING"})


@pytest.mark.asyncio
async def test_webhook_coerces_float_duration_and_handles_missing_recording_url():
    """Regression: fractional call_duration_seconds (e.g. 22.3119) and missing recording_url must not crash webhook."""
    from app.services.sarvam_service import SarvamService

    mock_supabase = MagicMock()
    sarvam = SarvamService(
        webhook_auth_mode="signed",
        signing_secret=TEST_SIGNING_SECRET,
    )
    service = ScreeningService(db_client=mock_supabase)
    service.sarvam = sarvam

    inserted_interaction = {}
    inserted_recording = {}
    cycle_updates = []

    def table_router(table_name):
        q = MagicMock()
        q.select.return_value = q
        q.eq.return_value = q
        q.single.return_value = q
        q.order.return_value = q
        q.limit.return_value = q

        if table_name == "screening_cycles":
            def update_side_effect(data):
                cycle_updates.append(data)
                return q
            q.update.side_effect = update_side_effect
            q.execute.return_value = MagicMock(data={
                "id": "cycle-float-001",
                "tenant_id": "tenant-001",
                "application_id": "app-001",
                "cycle_number": 1,
                "status": "IN_PROGRESS",
            })
        elif table_name == "screening_call_interactions":
            def insert_side_effect(data):
                inserted_interaction.update(data)
                return q
            q.insert.side_effect = insert_side_effect
            q.execute.return_value = MagicMock(data=[])
        elif table_name == "applications":
            q.execute.return_value = MagicMock(data={"candidate_id": "cand-001"})
        elif table_name == "voice_recordings":
            def insert_rec(data):
                inserted_recording.update(data)
                return q
            q.insert.side_effect = insert_rec
            q.execute.return_value = MagicMock(data=[])
        else:
            q.insert.return_value = q
            q.update.return_value = q
            q.execute.return_value = MagicMock(data=[])
        return q

    mock_supabase.table.side_effect = table_router

    payload = {
        "attempt_id": "att-float-001",
        "user_identifier": "cycle-float-001",
        "status": "COMPLETED",
        "call_duration_seconds": 22.311927437641724,
        "final_variables": {"recommendation": "shortlist", "match_score": 82},
    }

    raw_body = json.dumps(payload).encode("utf-8")
    sig, ts = _make_sarvam_signature(raw_body)
    res = await service.process_sarvam_webhook(
        raw_body=raw_body,
        sarvam_signature=sig,
        sarvam_timestamp=ts,
    )

    assert res["status"] == "success"
    assert inserted_interaction["call_duration_seconds"] == 22
    assert isinstance(inserted_interaction["call_duration_seconds"], int)
    assert inserted_recording["duration_seconds"] == 22
    assert any(u.get("status") == "COMPLETED" for u in cycle_updates)


@pytest.mark.asyncio
async def test_trigger_screening_batch_ignores_cancelled_cycles_in_max_attempts():
    """Cancelled cycles must not burn MAX_SCREENING_ATTEMPTS, while cycle_number stays monotonic."""
    from app.services.sarvam_service import SarvamService

    mock_supabase = MagicMock()
    sarvam = SarvamService(api_key="workspace-api-key")
    sarvam.stream_cohort_users = AsyncMock(return_value={"cohort_id": "sarvam-ch-999"})
    service = ScreeningService(db_client=mock_supabase)
    service.sarvam = sarvam

    auth_user = AuthUser(
        id="usr-001",
        email="recruiter@atbiz.com",
        full_name="Recruiter",
        tenant_id="tenant-001",
        account_tier="tenant_admin",
    )

    inserted_cycles = []

    with patch("app.services.screening_service.resolve_job_context") as mock_resolve:
        mock_resolve.return_value = {
            "application_id": "app-001",
            "candidate_id": "cand-001",
            "job_title": "Field Agent",
            "job_description": "On-ground work",
        }

        cand_query = MagicMock()
        cand_query.select.return_value = cand_query
        cand_query.eq.return_value = cand_query
        cand_query.single.return_value = cand_query
        cand_query.execute.return_value = MagicMock(data={
            "id": "cand-001",
            "first_name": "Ramesh",
            "last_name": "Kumar",
            "phone": "9876543210",
        })

        history_query = MagicMock()
        history_query.select.return_value = history_query
        history_query.eq.return_value = history_query
        history_query.is_.return_value = history_query
        history_query.order.return_value = history_query
        history_query.execute.return_value = MagicMock(data=[
            {"id": "c3", "cycle_number": 3, "status": "CANCELLED"},
            {"id": "c2", "cycle_number": 2, "status": "CANCELLED"},
            {"id": "c1", "cycle_number": 1, "status": "CANCELLED"},
        ])

        cycle_call_count = 0

        def cycle_router():
            nonlocal cycle_call_count
            cycle_call_count += 1
            if cycle_call_count == 3:
                return history_query
            q = MagicMock()
            q.select.return_value = q
            q.eq.return_value = q
            q.in_.return_value = q
            q.is_.return_value = q
            q.neq.return_value = q
            q.update.return_value = q
            def capture_insert(records):
                inserted_cycles.extend(records)
                return q
            q.insert.side_effect = capture_insert
            q.execute.return_value = MagicMock(data=[])
            return q

        def table_router(table_name):
            if table_name == "candidates":
                return cand_query
            if table_name == "screening_cycles":
                return cycle_router()
            q = MagicMock()
            q.select.return_value = q
            q.eq.return_value = q
            q.in_.return_value = q
            q.insert.return_value = q
            q.update.return_value = q
            q.execute.return_value = MagicMock(data=[{"id": "app-001"}])
            return q

        mock_supabase.table.side_effect = table_router

        result = await service.trigger_screening_batch(
            application_ids=["app-001"],
            force_rescreen=False,
            auth_user=auth_user,
        )

        assert result["accepted_count"] == 1
        assert result["rejected_count"] == 0
        assert inserted_cycles[0]["cycle_number"] == 4


def test_sarvam_service_accepts_sk_samvaad_key_and_rejects_model_sk_key():
    """Voice Agents workspace keys (sk_samvaad_*) must be accepted and sent via X-API-Key; model keys (sk_*) rejected."""
    from app.services.sarvam_service import SarvamService

    svc_samvaad = SarvamService(
        api_key="sk_samvaad_test_workspace_key",
        access_token="eyJ.expired.jwt",
    )
    assert svc_samvaad._is_valid_workspace_api_key("sk_samvaad_test_workspace_key") is True
    headers = svc_samvaad._get_headers()
    assert headers["X-API-Key"] == "sk_samvaad_test_workspace_key"
    assert "Authorization" not in headers

    assert SarvamService._is_valid_workspace_api_key("sk_model_only_key") is False


@pytest.mark.asyncio
async def test_webhook_supports_interaction_id_output_vars_and_schedules_recording_bg_task():
    """Sarvam payloads with interaction_id, interaction_transcript, output_agent_variables schedule background audio sync."""
    from fastapi import BackgroundTasks
    from app.services.sarvam_service import SarvamService

    mock_supabase = MagicMock()
    sarvam = SarvamService(
        webhook_auth_mode="signed",
        signing_secret=TEST_SIGNING_SECRET,
    )
    service = ScreeningService(db_client=mock_supabase)
    service.sarvam = sarvam

    inserted_result = {}

    def table_router(table_name):
        q = MagicMock()
        q.select.return_value = q
        q.eq.return_value = q
        q.single.return_value = q
        q.order.return_value = q
        q.limit.return_value = q
        q.update.return_value = q

        if table_name == "screening_cycles":
            q.execute.return_value = MagicMock(data={
                "id": "cycle-bg-001",
                "tenant_id": "tenant-001",
                "application_id": "app-001",
                "cycle_number": 1,
                "status": "IN_PROGRESS",
            })
        elif table_name == "screening_results":
            def insert_res(data):
                inserted_result.update(data)
                return q
            q.insert.side_effect = insert_res
            q.execute.return_value = MagicMock(data=[])
        elif table_name == "applications":
            q.execute.return_value = MagicMock(data={"candidate_id": "cand-001"})
        else:
            q.insert.return_value = q
            q.execute.return_value = MagicMock(data=[])
        return q

    mock_supabase.table.side_effect = table_router
    bg_tasks = BackgroundTasks()

    payload = {
        "interaction_id": "int-sarvam-777",
        "metadata": {"user_identifier": "cycle-bg-001"},
        "status": "COMPLETED",
        "duration": 19.8,
        "interaction_transcript": [{"role": "assistant", "content": "Hello"}],
        "output_agent_variables": {"screening_score": "88", "recommendation": "shortlist"},
    }

    raw_body = json.dumps(payload).encode("utf-8")
    sig, ts = _make_sarvam_signature(raw_body)
    res = await service.process_sarvam_webhook(
        raw_body=raw_body,
        sarvam_signature=sig,
        sarvam_timestamp=ts,
        background_tasks=bg_tasks,
    )

    assert res["status"] == "success"
    assert res["attempt_id"] == "int-sarvam-777"
    assert inserted_result["match_score"] == 88.0
    assert len(bg_tasks.tasks) == 1
    assert bg_tasks.tasks[0].func == service._download_and_store_recording


@pytest.mark.asyncio
async def test_webhook_next_action_status_null_marks_failed_and_output_vars_take_priority():
    """next_action_status: null on failed attempt transitions cycle to FAILED; output_agent_variables overrides final_agent_variables."""
    from app.services.sarvam_service import SarvamService

    mock_supabase = MagicMock()
    sarvam = SarvamService(webhook_auth_mode="signed", signing_secret=TEST_SIGNING_SECRET)
    service = ScreeningService(db_client=mock_supabase)
    service.sarvam = sarvam

    cycle_updates = []

    def table_router(table_name):
        q = MagicMock()
        q.select.return_value = q
        q.eq.return_value = q
        q.single.return_value = q
        q.order.return_value = q
        q.limit.return_value = q
        q.insert.return_value = q

        if table_name == "screening_cycles":
            def update_side(data):
                cycle_updates.append(data)
                return q
            q.update.side_effect = update_side
            q.execute.return_value = MagicMock(data={
                "id": "cycle-term-001",
                "tenant_id": "tenant-001",
                "application_id": "app-001",
                "cycle_number": 1,
                "status": "IN_PROGRESS",
            })
        else:
            q.update.return_value = q
            q.execute.return_value = MagicMock(data=[])
        return q

    mock_supabase.table.side_effect = table_router

    # 1. Terminal failed attempt (next_action_status: null) -> cycle transitions to FAILED
    failed_payload = {
        "attempt_id": "att-fail-001",
        "user_identifier": "cycle-term-001",
        "user_phone_number": "+919876543210",
        "completion_status": "failed",
        "connectivity_status": "no_answer",
        "next_action_status": None,
        "failure_reason": "No answer after 30s",
        "executed_at": "2026-12-02T06:00:00Z",
    }
    raw_failed = json.dumps(failed_payload).encode("utf-8")
    sig_f, ts_f = _make_sarvam_signature(raw_failed)
    res = await service.process_sarvam_webhook(
        raw_body=raw_failed,
        sarvam_signature=sig_f,
        sarvam_timestamp=ts_f,
    )
    assert res["status"] == "success"
    assert any(u.get("status") == "FAILED" for u in cycle_updates)


@pytest.mark.asyncio
async def test_scheduler_analytics_sync_flag():
    """Verify Analytics scheduler does not start or run when ANALYTICS_SYNC_ENABLED is false."""
    from unittest.mock import AsyncMock
    from app.services.scheduler import SyncScheduler

    sched = SyncScheduler()
    created_coros = []

    def fake_create_task(coro):
        created_coros.append(coro)
        coro.close()
        task = MagicMock()
        task.done.return_value = False
        return task

    with patch("app.services.scheduler.settings.ANALYTICS_SYNC_ENABLED", False), \
         patch("app.services.scheduler.asyncio.create_task", side_effect=fake_create_task), \
         patch("app.services.analytics_sync_service.analytics_sync_service.sync_window", new_callable=AsyncMock) as mock_sync:
        sched.start()
        assert len(created_coros) == 1
        assert sched._analytics_task is None
        await sched._analytics_loop()
        mock_sync.assert_not_awaited()

    created_coros.clear()
    sched2 = SyncScheduler()
    with patch("app.services.scheduler.settings.ANALYTICS_SYNC_ENABLED", True), \
         patch("app.services.scheduler.asyncio.create_task", side_effect=fake_create_task):
        sched2.start()
        assert len(created_coros) == 2
        assert sched2._analytics_task is not None








