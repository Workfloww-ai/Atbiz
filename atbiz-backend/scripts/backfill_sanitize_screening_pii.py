"""
Safe historical PII remediation script for screening_call_interactions and screening_webhook_events.
Defaults to --dry-run (read-only). Use --apply to back up, sanitize via pii_sanitizer,
update by primary key, and verify zero prohibited keys remain. Supports --rollback <backup.json>.
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from app.database import get_supabase
from app.utils.pii_sanitizer import is_prohibited_key, sanitize_sarvam_payload

PROHIBITED_CHECK_KEYS = ("user_phone_number", "agent_phone_number", "user_identifier")


def _has_prohibited_keys(obj: Any) -> bool:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if is_prohibited_key(k) or _has_prohibited_keys(v):
                return True
    elif isinstance(obj, list):
        return any(_has_prohibited_keys(item) for item in obj)
    return False


def run_backfill(apply: bool, backup_dir: Path) -> None:
    sb = get_supabase()
    interactions = sb.table("screening_call_interactions").select("id, raw_payload, failure_reason").execute().data or []
    webhook_events = sb.table("screening_webhook_events").select("id, payload").execute().data or []

    affected_interactions = [
        r for r in interactions
        if isinstance(r.get("raw_payload"), dict) and _has_prohibited_keys(r["raw_payload"])
    ]
    affected_events = [
        r for r in webhook_events
        if isinstance(r.get("payload"), dict) and _has_prohibited_keys(r["payload"])
    ]

    print(f"Found {len(affected_interactions)}/{len(interactions)} screening_call_interactions with prohibited keys.")
    print(f"Found {len(affected_events)}/{len(webhook_events)} screening_webhook_events with prohibited keys.")

    if not apply:
        print("Dry-run mode: no database changes made. Pass --apply to execute with backup.")
        return

    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"screening_pii_backup_{ts}.json"
    backup_payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "screening_call_interactions": affected_interactions,
        "screening_webhook_events": affected_events,
    }
    backup_path.write_text(json.dumps(backup_payload, indent=2), encoding="utf-8")
    print(f"Backup written to {backup_path}")

    for row in affected_interactions:
        sanitized = sanitize_sarvam_payload(row["raw_payload"])
        sb.table("screening_call_interactions").update({
            "raw_payload": sanitized,
        }).eq("id", row["id"]).execute()

    for row in affected_events:
        sanitized = sanitize_sarvam_payload(row["payload"])
        sb.table("screening_webhook_events").update({
            "payload": sanitized,
        }).eq("id", row["id"]).execute()

    # Post-update verification
    verify_int = sb.table("screening_call_interactions").select("id, raw_payload").execute().data or []
    verify_evt = sb.table("screening_webhook_events").select("id, payload").execute().data or []
    rem_int = sum(1 for r in verify_int if isinstance(r.get("raw_payload"), dict) and _has_prohibited_keys(r["raw_payload"]))
    rem_evt = sum(1 for r in verify_evt if isinstance(r.get("payload"), dict) and _has_prohibited_keys(r["payload"]))
    print(f"Verification: remaining prohibited interactions={rem_int}, webhook_events={rem_evt}")


def run_rollback(backup_path: Path) -> None:
    sb = get_supabase()
    data = json.loads(backup_path.read_text(encoding="utf-8"))
    for row in data.get("screening_call_interactions", []):
        sb.table("screening_call_interactions").update({
            "raw_payload": row["raw_payload"],
        }).eq("id", row["id"]).execute()
    for row in data.get("screening_webhook_events", []):
        sb.table("screening_webhook_events").update({
            "payload": row["payload"],
        }).eq("id", row["id"]).execute()
    print(f"Rolled back records from {backup_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Historical PII sanitizer for screening tables")
    parser.add_argument("--apply", action="store_true", help="Apply updates after creating JSON backup")
    parser.add_argument("--rollback", type=Path, help="Restore original rows from a backup JSON file")
    parser.add_argument("--backup-dir", type=Path, default=Path("backups"), help="Directory for backup JSON")
    args = parser.parse_args()

    if args.rollback:
        run_rollback(args.rollback)
    else:
        run_backfill(apply=args.apply, backup_dir=args.backup_dir)
