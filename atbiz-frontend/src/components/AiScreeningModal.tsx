"use client";

import React, { useState, useEffect } from "react";
import {
  Mic,
  CheckCircle2,
  AlertCircle,
  Clock,
  X,
  PhoneCall,
  AlertTriangle,
  RotateCcw,
  Ban,
  Users
} from "lucide-react";

export interface CandidateItem {
  id: string;
  first_name: string;
  last_name: string | null;
  phone: string;
  application_id?: string | null;
  display_status?: string;
  contextual_role?: string;
}

export interface ScreeningBatchResult {
  cohort_id: string | null;
  sarvam_cohort_id?: string | null;
  cohort_name: string | null;
  status: string;
  stream_status?: string;
  total_requested: number;
  accepted_count: number;
  rejected_count: number;
  already_screened_today_count: number;
  accepted: Array<{
    application_id: string;
    candidate_id: string;
    candidate_name: string;
    normalized_phone: string;
    job_title: string;
    cycle_number: number;
  }>;
  rejected: Array<{
    application_id: string;
    candidate_id?: string;
    candidate_name?: string;
    reason_code: string;
    message: string;
  }>;
  skipped: Array<{
    application_id: string;
    candidate_id?: string;
    candidate_name?: string;
    reason_code: string;
    message: string;
  }>;
  csv_content?: string | null;
  csv_filename?: string | null;
  screening_local_date: string;
  notice: string;
}

interface AiScreeningModalProps {
  isOpen: boolean;
  onClose: () => void;
  selectedCandidates: CandidateItem[];
  token?: string;
  onSuccess?: () => void;
}

export default function AiScreeningModal({
  isOpen,
  onClose,
  selectedCandidates,
  token,
  onSuccess
}: AiScreeningModalProps) {
  const [step, setStep] = useState<"confirm" | "submitting" | "results">("confirm");
  const [results, setResults] = useState<ScreeningBatchResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [isCancelled, setIsCancelled] = useState(false);
  const [forceRescreen, setForceRescreen] = useState(false);

  // Reset modal state every time it is opened fresh
  useEffect(() => {
    if (isOpen) {
      setStep("confirm");
      setResults(null);
      setError(null);
      setIsCancelled(false);
      setForceRescreen(false);
    }
  }, [isOpen]);

  if (!isOpen) return null;

  const validCandidates = selectedCandidates.filter((c) => !!c.application_id);
  const applicationIds = validCandidates.map((c) => c.application_id as string);

  const handleTriggerScreening = async () => {
    if (!applicationIds.length) {
      setError("No valid candidate applications selected.");
      return;
    }

    setStep("submitting");
    setError(null);

    try {
      const headers: Record<string, string> = {
        "Content-Type": "application/json"
      };
      if (token) {
        headers["Authorization"] = `Bearer ${token}`;
      }

      const res = await fetch("/api/screening/trigger", {
        method: "POST",
        headers,
        body: JSON.stringify({
          application_ids: applicationIds,
          force_rescreen: forceRescreen
        })
      });

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        let msg = errData.detail || `Server error (${res.status})`;
        if (typeof msg === "string" && (msg.includes("Session from session_id claim") || msg.includes("Invalid or expired session token"))) {
          msg = "Your login session has expired. Please sign out and sign in again.";
        } else if (res.status === 409 || (typeof msg === "string" && msg.includes("reserved for screening today"))) {
          msg = "These candidate(s) were already screened today (daily duplicate prevention policy). If you wish to test or call them again today, check the 'Force re-screen' box below and click Start.";
        }
        throw new Error(msg);
      }

      const data: ScreeningBatchResult = await res.json();
      setResults(data);
      setStep("results");
      if (onSuccess) onSuccess();
    } catch (err: any) {
      console.error("Screening trigger error:", err);
      setError(err.message || "Failed to trigger AI screening.");
      setStep("confirm");
    }
  };

  const handleCancelCohort = async () => {
    if (!results?.cohort_id) return;
    setCancelling(true);
    try {
      const headers: Record<string, string> = {};
      if (token) {
        headers["Authorization"] = `Bearer ${token}`;
      }

      const res = await fetch(`/api/screening/cohorts/${results.cohort_id}/cancel`, {
        method: "POST",
        headers
      });

      if (res.ok) {
        setIsCancelled(true);
        if (onSuccess) onSuccess();
      } else {
        const errData = await res.json().catch(() => ({}));
        alert(errData.detail || "Failed to cancel cohort.");
      }
    } catch (err: any) {
      console.error("Cancel cohort error:", err);
      alert(err.message || "Failed to cancel cohort.");
    } finally {
      setCancelling(false);
    }
  };

  const getReasonBadge = (code: string) => {
    switch (code) {
      case "ALREADY_SCREENED_TODAY":
        return <span className="bg-amber-100 text-amber-800 text-[10px] font-semibold px-2 py-0.5 rounded-full border border-amber-200">Screened Today</span>;
      case "INVALID_INDIAN_MOBILE_NUMBER":
        return <span className="bg-rose-100 text-rose-800 text-[10px] font-semibold px-2 py-0.5 rounded-full border border-rose-200">Invalid Mobile</span>;
      case "MISSING_JOB_CONTEXT":
        return <span className="bg-orange-100 text-orange-800 text-[10px] font-semibold px-2 py-0.5 rounded-full border border-orange-200">Missing Job Title</span>;
      case "MAX_ATTEMPTS_EXCEEDED":
        return <span className="bg-purple-100 text-purple-800 text-[10px] font-semibold px-2 py-0.5 rounded-full border border-purple-200">Max Attempts (3)</span>;
      case "ALREADY_IN_PROGRESS":
        return <span className="bg-blue-100 text-blue-800 text-[10px] font-semibold px-2 py-0.5 rounded-full border border-blue-200">In Progress</span>;
      default:
        return <span className="bg-slate-100 text-slate-800 text-[10px] font-semibold px-2 py-0.5 rounded-full border border-slate-200">{code}</span>;
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-sm p-4 animate-in fade-in duration-150">
      <div className="bg-white rounded-xl shadow-2xl border border-slate-200 w-full max-w-2xl overflow-hidden flex flex-col max-h-[90vh]">
        
        {/* Modal Header */}
        <div className="px-6 py-4 border-b border-slate-100 flex items-center justify-between bg-slate-50/50">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-rose-600 flex items-center justify-center text-white shadow-sm">
              <Mic className="w-4 h-4" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                AI Candidate Screening
              </h3>
              <p className="text-xs text-slate-500">
                Sarvam Voice Agent Campaign • Outbound Telephony
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="text-slate-400 hover:text-slate-600 transition-colors p-1 rounded-md hover:bg-slate-100"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Modal Body */}
        <div className="p-6 overflow-y-auto space-y-5 text-xs text-slate-700">
          {error && (
            <div className="p-3 bg-rose-50 border border-rose-200 text-rose-700 rounded-lg flex items-start gap-2">
              <AlertCircle className="w-4 h-4 text-rose-600 mt-0.5 shrink-0" />
              <div>
                <p className="font-semibold text-rose-800">Screening Error</p>
                <p className="text-[11px] mt-0.5">{error}</p>
              </div>
            </div>
          )}

          {step === "confirm" && (
            <div className="space-y-4">
              {/* Overview Box */}
              <div className="grid grid-cols-2 gap-3">
                <div className="p-3 bg-slate-50 rounded-lg border border-slate-200">
                  <span className="text-slate-500 text-[11px]">Selected Candidates</span>
                  <p className="text-lg font-bold text-slate-800 mt-0.5">
                    {selectedCandidates.length}
                  </p>
                </div>
                <div className="p-3 bg-emerald-50 rounded-lg border border-emerald-200">
                  <span className="text-emerald-700 text-[11px]">Valid for Screening</span>
                  <p className="text-lg font-bold text-emerald-800 mt-0.5">
                    {validCandidates.length}
                  </p>
                </div>
              </div>

              {selectedCandidates.length !== validCandidates.length && (
                <div className="p-2.5 bg-amber-50 border border-amber-200 text-amber-800 rounded-lg text-[11px] flex items-center gap-2">
                  <AlertTriangle className="w-3.5 h-3.5 text-amber-600 shrink-0" />
                  <span>
                    {selectedCandidates.length - validCandidates.length} candidate(s) lack an active application record and will be skipped.
                  </span>
                </div>
              )}

              {/* Policy Banner */}
              <div className="p-3 bg-blue-50/70 border border-blue-200 rounded-lg space-y-2 text-blue-900">
                <p className="font-semibold text-blue-950 flex items-center gap-1.5 text-xs">
                  <Clock className="w-3.5 h-3.5 text-blue-700" />
                  Daily Duplicate Prevention Policy (Asia/Kolkata)
                </p>
                <p className="text-[11px] text-blue-800 leading-relaxed">
                  Candidates cannot be screened more than once per calendar day. If a candidate was already screened or queued today by any recruiter, they will be automatically skipped to prevent repeat nuisance calls.
                </p>
                <div className="pt-2 border-t border-blue-200/60 flex items-center gap-2">
                  <input
                    type="checkbox"
                    id="force-rescreen-toggle"
                    checked={forceRescreen}
                    onChange={(e) => setForceRescreen(e.target.checked)}
                    className="w-3.5 h-3.5 text-rose-600 rounded border-slate-300 focus:ring-rose-500 cursor-pointer"
                  />
                  <label htmlFor="force-rescreen-toggle" className="text-[11px] font-medium text-slate-800 cursor-pointer select-none">
                    Force re-screen (bypass duplicate check for testing)
                  </label>
                </div>
              </div>

              {/* Selected List Preview */}
              <div>
                <span className="text-[11px] font-semibold text-slate-600 uppercase tracking-wider block mb-2">
                  Candidates Selected ({selectedCandidates.length})
                </span>
                <div className="border border-slate-200 rounded-lg divide-y divide-slate-100 max-h-48 overflow-y-auto">
                  {selectedCandidates.map((c) => (
                    <div key={c.id} className="p-2.5 flex items-center justify-between hover:bg-slate-50 transition-colors">
                      <div>
                        <p className="font-medium text-slate-900 text-xs">
                          {c.first_name} {c.last_name || ""}
                        </p>
                        <p className="text-[11px] text-slate-500 font-mono">
                          {c.phone} • {c.contextual_role || "General"}
                        </p>
                      </div>
                      <span className="text-[10px] bg-slate-100 text-slate-600 font-medium px-2 py-0.5 rounded border border-slate-200">
                        {c.display_status || "Selected"}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {step === "submitting" && (
            <div className="py-12 flex flex-col items-center justify-center space-y-3">
              <div className="w-10 h-10 border-4 border-rose-600 border-t-transparent rounded-full animate-spin"></div>
              <p className="font-semibold text-slate-800 text-sm">Streaming to Sarvam Voice Dialer...</p>
              <p className="text-xs text-slate-500 text-center max-w-sm">
                Validating daily duplicate policies and dispatching candidate records directly to campaign test-atbiz.
              </p>
            </div>
          )}

          {step === "results" && results && (
            <div className="space-y-4">
              {/* Metric Counters */}
              <div className="grid grid-cols-3 gap-2.5">
                <div className="p-2.5 bg-emerald-50 border border-emerald-200 rounded-lg">
                  <span className="text-emerald-700 text-[10px] font-medium block">Eligible & Queued</span>
                  <span className="text-lg font-bold text-emerald-800">{results.accepted_count}</span>
                </div>
                <div className="p-2.5 bg-amber-50 border border-amber-200 rounded-lg">
                  <span className="text-amber-700 text-[10px] font-medium block">Screened Today (Skipped)</span>
                  <span className="text-lg font-bold text-amber-800">{results.already_screened_today_count}</span>
                </div>
                <div className="p-2.5 bg-slate-50 border border-slate-200 rounded-lg">
                  <span className="text-slate-600 text-[10px] font-medium block">Other Skipped</span>
                  <span className="text-lg font-bold text-slate-700">
                    {Math.max(0, results.rejected_count - results.already_screened_today_count)}
                  </span>
                </div>
              </div>

              {/* Skipped Candidates List */}
              {results.rejected_count > 0 && (
                <div>
                  <span className="text-[11px] font-semibold text-slate-700 block mb-1.5 flex items-center gap-1.5">
                    <Ban className="w-3.5 h-3.5 text-slate-500" />
                    Skipped Candidates ({results.rejected_count})
                  </span>
                  <div className="border border-slate-200 rounded-lg divide-y divide-slate-100 max-h-36 overflow-y-auto">
                    {results.rejected.map((r, i) => (
                      <div key={i} className="p-2 flex items-center justify-between text-[11px]">
                        <div>
                          <p className="font-medium text-slate-900">{r.candidate_name || r.application_id}</p>
                          <p className="text-slate-500 text-[10px]">{r.message}</p>
                        </div>
                        <div>{getReasonBadge(r.reason_code)}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Cohort Stream Status Card */}
              {results.accepted_count > 0 && !isCancelled && (
                <div className="p-4 bg-gradient-to-r from-slate-900 to-slate-800 text-white rounded-xl shadow-md space-y-3">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2.5">
                      <div className="w-9 h-9 rounded-lg bg-emerald-500/20 flex items-center justify-center text-emerald-400 border border-emerald-500/30">
                        <PhoneCall className="w-4 h-4" />
                      </div>
                      <div>
                        <h4 className="font-semibold text-xs text-slate-100">
                          {results.cohort_name}
                        </h4>
                        <p className="text-[10px] text-slate-400">
                          Campaign: test-atbiz-7fa8c7a0-49b9 (+918064260770) • Date: {results.screening_local_date}
                        </p>
                      </div>
                    </div>
                    {results.stream_status === "submitted" || results.status === "submitted" ? (
                      <span className="bg-emerald-500/20 text-emerald-300 text-[10px] font-semibold px-2.5 py-1 rounded-full border border-emerald-500/30 flex items-center gap-1.5">
                        <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                        Live in Dialer
                      </span>
                    ) : (
                      <span className="bg-rose-500/20 text-rose-300 text-[10px] font-semibold px-2.5 py-1 rounded-full border border-rose-500/30">
                        Stream Error
                      </span>
                    )}
                  </div>

                  <div className="pt-2 border-t border-slate-700/60 flex items-center justify-between text-[11px] text-slate-300">
                    <span>
                      {results.accepted_count} candidate(s) streamed to Sarvam dialer.
                    </span>
                    {results.sarvam_cohort_id && (
                      <span className="text-[10px] font-mono text-slate-400">
                        ID: {results.sarvam_cohort_id.slice(0, 16)}...
                      </span>
                    )}
                  </div>
                </div>
              )}

              {/* Cancelled Banner */}
              {isCancelled && (
                <div className="p-3 bg-slate-100 border border-slate-300 text-slate-700 rounded-lg text-xs flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4 text-slate-600" />
                  <span>
                    Cohort cancelled. All queued reservations have been released for today.
                  </span>
                </div>
              )}

              {/* Instructions / Confirmation Notice */}
              {results.accepted_count > 0 && !isCancelled && (
                results.stream_status === "submitted" || results.status === "submitted" ? (
                  <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-900 rounded-lg text-[11px] flex items-start gap-2">
                    <CheckCircle2 className="w-4 h-4 text-emerald-600 mt-0.5 shrink-0" />
                    <div>
                      <span className="font-semibold block text-emerald-950">Automated Outbound Dialing Active:</span>
                      <span>
                        Candidate records have been successfully submitted to the Sarvam Campaign via the Stream Cohort API
                        {results.sarvam_cohort_id ? ` (Cohort: ${results.sarvam_cohort_id})` : ""}.
                        Outbound screening calls will be dispatched automatically according to the active campaign schedule (09:00 - 18:00 IST).
                      </span>
                    </div>
                  </div>
                ) : (
                  <div className="p-3 bg-rose-50 border border-rose-200 text-rose-900 rounded-lg text-[11px] flex items-start gap-2">
                    <AlertTriangle className="w-4 h-4 text-rose-700 mt-0.5 shrink-0" />
                    <div>
                      <span className="font-semibold block text-rose-950">Stream Dispatch Failed:</span>
                      <span>
                        {results.notice || "Failed to submit candidate to Sarvam Stream Cohort API. All reservation locks have been released so you can retry."}
                      </span>
                    </div>
                  </div>
                )
              )}
            </div>
          )}
        </div>

        {/* Modal Footer */}
        <div className="px-6 py-3.5 border-t border-slate-100 bg-slate-50/50 flex items-center justify-between">
          {step === "confirm" && (
            <>
              <button
                onClick={onClose}
                className="px-3.5 py-1.5 border border-slate-200 hover:bg-slate-100 text-slate-700 rounded-lg text-xs font-medium transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={handleTriggerScreening}
                disabled={validCandidates.length === 0}
                className="flex items-center gap-1.5 px-4 py-1.5 bg-rose-600 hover:bg-rose-700 disabled:bg-slate-300 text-white rounded-lg text-xs font-semibold shadow-sm transition-all cursor-pointer disabled:cursor-not-allowed"
              >
                <Mic className="w-3.5 h-3.5" />
                Queue AI Screening ({validCandidates.length})
              </button>
            </>
          )}

          {step === "submitting" && (
            <div className="w-full text-center text-xs text-slate-400">
              Processing selection...
            </div>
          )}

          {step === "results" && (
            <div className="w-full flex items-center justify-between">
              {results?.accepted_count ? (
                !isCancelled ? (
                  <button
                    onClick={handleCancelCohort}
                    disabled={cancelling}
                    className="text-xs text-rose-600 hover:text-rose-700 font-medium flex items-center gap-1 hover:underline cursor-pointer"
                  >
                    <RotateCcw className="w-3 h-3" />
                    {cancelling ? "Cancelling..." : "Cancel Cohort (Release Reservation)"}
                  </button>
                ) : <span />
              ) : <span />}
              <button
                onClick={onClose}
                className="px-4 py-1.5 bg-slate-800 hover:bg-slate-900 text-white rounded-lg text-xs font-medium transition-colors cursor-pointer"
              >
                Done
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
