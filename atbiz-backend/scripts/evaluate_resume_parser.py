"""Evaluate ResumeParser against a labelled CSV and report accuracy + unflagged errors.

Usage:
    PYTHONPATH=atbiz-backend ./atbiz-backend/venv/bin/python atbiz-backend/scripts/evaluate_resume_parser.py \
        <labelled.csv> [--save-baseline baseline.json] [--compare baseline.json]

CSV columns:
    file_path,expected_name,expected_email,expected_phone
"""

import argparse
import csv
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.services.resume_parser import ResumeParser


def _norm_name(val: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (val or "").strip()).lower()


def _norm_email(val: Optional[str]) -> str:
    return (val or "").strip().lower()


def _norm_phone(val: Optional[str]) -> str:
    digits = re.sub(r"\D", "", val or "")
    if len(digits) >= 10:
        return digits[-10:]
    return digits


def _is_flagged_for_review(parsed: Any, field_key: str) -> bool:
    ft = (parsed.field_tracking or {}).get(field_key) or {}
    if "needs_manual_review" in ft:
        return bool(ft["needs_manual_review"])
    return bool(parsed.needs_manual_review)


def evaluate_csv(csv_path: str) -> Dict[str, Any]:
    csv_dir = os.path.dirname(os.path.abspath(csv_path))
    counts: Dict[str, Dict[str, int]] = {
        f: {"correct": 0, "wrong": 0, "blank": 0, "wrong_but_not_flagged": 0}
        for f in ("name", "email", "phone")
    }
    rows_out: List[Dict[str, Any]] = []
    parser_version = getattr(ResumeParser, "PARSER_VERSION", "1.0.0")

    with open(csv_path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            raw_path = (row.get("file_path") or "").strip()
            if not raw_path:
                continue
            resolved_path = raw_path if os.path.isabs(raw_path) else os.path.join(csv_dir, raw_path)
            if not os.path.exists(resolved_path):
                resolved_path = os.path.abspath(raw_path)
            with open(resolved_path, "rb") as rf:
                file_bytes = rf.read()

            parsed = ResumeParser.parse(file_bytes, os.path.basename(resolved_path))
            parser_version = (parsed.extracted_attributes or {}).get("parser_version", parser_version)

            actual_name = f"{parsed.first_name or ''} {parsed.last_name or ''}".strip() or None
            actual_email = parsed.email
            actual_phone = parsed.phone

            checks = [
                ("name", row.get("expected_name", ""), actual_name, _norm_name),
                ("email", row.get("expected_email", ""), actual_email, _norm_email),
                ("phone", row.get("expected_phone", ""), actual_phone, _norm_phone),
            ]
            row_detail: Dict[str, Any] = {
                "file": os.path.basename(resolved_path),
                "needs_manual_review": bool(parsed.needs_manual_review),
                "confidence": parsed.confidence,
            }
            for field, exp_raw, act_raw, norm_fn in checks:
                exp_n = norm_fn(exp_raw)
                act_n = norm_fn(act_raw)
                flagged = _is_flagged_for_review(parsed, field)
                if exp_n == act_n:
                    status = "correct"
                    counts[field]["correct"] += 1
                elif not act_n:
                    status = "blank"
                    counts[field]["blank"] += 1
                else:
                    status = "wrong"
                    counts[field]["wrong"] += 1
                    if not flagged:
                        counts[field]["wrong_but_not_flagged"] += 1
                row_detail[field] = {
                    "expected": exp_raw.strip() or None,
                    "actual": act_raw,
                    "status": status,
                    "flagged": flagged,
                }
            rows_out.append(row_detail)

    return {
        "parser_version": parser_version,
        "total_files": len(rows_out),
        "counts": counts,
        "rows": rows_out,
    }


def print_report(result: Dict[str, Any], baseline: Optional[Dict[str, Any]] = None) -> None:
    print(f"Parser version: {result['parser_version']} | Files evaluated: {result['total_files']}")
    header = f"{'Field':<8} {'Correct':>8} {'Wrong':>8} {'Blank':>8} {'Wrong(Unflagged)':>18}"
    print(header)
    print("-" * len(header))
    for field in ("name", "email", "phone"):
        c = result["counts"][field]
        if baseline:
            b = baseline["counts"][field]
            print(
                f"{field:<8} "
                f"{b['correct']}->{c['correct']:>4} "
                f"{b['wrong']}->{c['wrong']:>4} "
                f"{b['blank']}->{c['blank']:>4} "
                f"{b['wrong_but_not_flagged']}->{c['wrong_but_not_flagged']:>12}"
            )
        else:
            print(
                f"{field:<8} {c['correct']:>8} {c['wrong']:>8} {c['blank']:>8} {c['wrong_but_not_flagged']:>18}"
            )

    print("\nPer-file details:")
    for r in result["rows"]:
        print(f"  {r['file']} (review={r['needs_manual_review']}, conf={r['confidence']})")
        for field in ("name", "email", "phone"):
            info = r[field]
            if info["status"] != "correct":
                print(
                    f"    [{field}] {info['status'].upper()} "
                    f"(flagged={info['flagged']}): expected={info['expected']!r} actual={info['actual']!r}"
                )


def main() -> None:
    ap = argparse.ArgumentParser(description="Evaluate ResumeParser against a labelled CSV.")
    ap.add_argument("csv_path", help="Path to labelled CSV (file_path,expected_name,expected_email,expected_phone)")
    ap.add_argument("--save-baseline", help="Save JSON summary to this path")
    ap.add_argument("--compare", help="Compare against a previously saved baseline JSON")
    args = ap.parse_args()

    result = evaluate_csv(args.csv_path)
    baseline = None
    if args.compare and os.path.exists(args.compare):
        with open(args.compare, encoding="utf-8") as fh:
            baseline = json.load(fh)

    print_report(result, baseline=baseline)

    if args.save_baseline:
        with open(args.save_baseline, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
        print(f"\nSaved baseline to {args.save_baseline}")


if __name__ == "__main__":
    main()
