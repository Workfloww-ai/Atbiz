"use client";

import React from "react";
import { Download, X, FileText } from "lucide-react";

export interface ScreeningReportRequirement {
  requirement: string;
  status: string;
  evidence: string;
  question?: string;
  answer?: string;
}

export interface ScreeningReportData {
  schema_version?: string;
  candidate?: {
    name?: string;
    phone?: string;
    email?: string;
    experience?: string;
    qualification?: string;
    location?: string;
  };
  role_title?: string;
  site_name?: string;
  recommendation?: string;
  screened_at?: string;
  call_duration?: string;
  executive_summary?: string;
  requirements?: ScreeningReportRequirement[];
  strengths?: string[];
  concerns?: string[];
  candidate_open_questions?: { question: string; answer: string }[];
  logistics?: {
    location?: string;
    availability?: string;
    compensation_shift_fit?: string;
  };
  metadata?: {
    report_generated_at?: string;
    attempt_ref?: string;
    has_transcript?: boolean;
  };
}

interface ScreeningReportModalProps {
  isOpen: boolean;
  onClose: () => void;
  reportData: ScreeningReportData | null;
  reportStatus: string;
  onDownloadPdf: () => void;
  downloadingPdf?: boolean;
}

function statusBadgeClass(status: string): string {
  const norm = (status || "").trim().toLowerCase();
  if (norm === "met") return "bg-emerald-100 text-emerald-800";
  if (norm === "partial") return "bg-amber-100 text-amber-800";
  if (norm === "not met") return "bg-rose-100 text-rose-800";
  return "bg-slate-100 text-slate-600";
}

export default function ScreeningReportModal({
  isOpen,
  onClose,
  reportData,
  reportStatus,
  onDownloadPdf,
  downloadingPdf = false,
}: ScreeningReportModalProps) {
  if (!isOpen || !reportData) return null;

  const cand = reportData.candidate || {};
  const logistics = reportData.logistics || {};
  const meta = reportData.metadata || {};
  const requirements = reportData.requirements || [];
  const strengths = reportData.strengths?.length ? reportData.strengths : ["Not Available"];
  const concerns = reportData.concerns?.length ? reportData.concerns : ["Not Available"];

  return (
    <div
      className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-xs flex items-center justify-center p-4 overflow-y-auto"
      role="dialog"
      aria-modal="true"
      aria-label="Candidate Screening Report"
    >
      <div className="bg-white w-full max-w-4xl rounded-lg shadow-2xl border border-slate-200 flex flex-col max-h-[92vh]">
        {/* Top Action Bar */}
        <div className="px-5 py-3 border-b border-slate-200 flex items-center justify-between bg-slate-50 rounded-t-lg shrink-0">
          <div className="flex items-center gap-2">
            <FileText className="w-4 h-4 text-slate-700" />
            <span className="text-sm font-semibold text-slate-800">
              Candidate Screening Report
            </span>
            <span className="text-[11px] px-2 py-0.5 rounded bg-slate-200 text-slate-700 capitalize">
              {reportStatus}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onDownloadPdf}
              disabled={downloadingPdf}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded text-xs font-medium bg-slate-900 text-white hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
            >
              <Download className="w-3.5 h-3.5" />
              <span>{downloadingPdf ? "Generating PDF..." : "Download PDF"}</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded text-slate-500 hover:text-slate-800 hover:bg-slate-200 cursor-pointer"
              aria-label="Close report"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Read-Only Compact A4-Styled Body */}
        <div className="p-6 overflow-y-auto space-y-4 text-slate-800">
          {/* Header Strip */}
          <div className="border-b-2 border-slate-900 pb-3 flex items-start justify-between gap-4 flex-wrap">
            <div>
              <div className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                Candidate Screening Report
              </div>
              <h2 className="text-lg font-bold text-slate-900 mt-0.5">
                {cand.name || "Not Available"}
              </h2>
              <p className="text-xs text-slate-600">
                {reportData.role_title || "Not Available"} &middot; {reportData.site_name || "Not Available"}
              </p>
              <p className="text-[11px] text-slate-500 mt-1">
                Phone: {cand.phone || "Not Available"} | Email: {cand.email || "Not Available"} | Qual:{" "}
                {cand.qualification || "Not Available"} | Exp: {cand.experience || "Not Available"} | Screened:{" "}
                {reportData.screened_at || "Not Available"} ({reportData.call_duration || "Not Available"})
              </p>
            </div>
            <div className="text-right shrink-0">
              <div className="text-[10px] uppercase tracking-wider text-slate-500 mb-1">
                Recommendation
              </div>
              <span className="inline-block px-3 py-1 rounded border border-slate-300 bg-slate-100 text-xs font-bold text-slate-900 uppercase">
                {reportData.recommendation || "Not Available"}
              </span>
            </div>
          </div>

          {/* Executive Summary */}
          <div>
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900 border-b border-slate-200 pb-1 mb-1.5">
              Executive Summary
            </h3>
            <p className="text-xs text-slate-700 leading-relaxed whitespace-pre-wrap">
              {reportData.executive_summary || "Not Available"}
            </p>
          </div>

          {/* Requirement-Wise Screening Q&A */}
          <div>
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900 border-b border-slate-200 pb-1 mb-2">
              Requirement-Wise Screening Q&amp;A
            </h3>
            <div className="border border-slate-200 rounded overflow-hidden">
              <table className="w-full text-left border-collapse text-xs">
                <thead className="bg-slate-50 text-slate-700">
                  <tr>
                    <th className="p-2 border-b border-slate-200 w-[26%] font-semibold">Requirement</th>
                    <th className="p-2 border-b border-slate-200 w-[14%] font-semibold text-center">Status</th>
                    <th className="p-2 border-b border-slate-200 w-[60%] font-semibold">
                      Candidate Response &amp; Evidence
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {requirements.length > 0 ? (
                    requirements.map((row, idx) => (
                      <tr key={idx} className="border-b border-slate-100 last:border-b-0 align-top">
                        <td className="p-2 font-medium text-slate-900">{row.requirement || "Not Available"}</td>
                        <td className="p-2 text-center">
                          <span
                            className={`inline-block px-2 py-0.5 rounded text-[10px] font-bold ${statusBadgeClass(
                              row.status
                            )}`}
                          >
                            {row.status || "Not Assessed"}
                          </span>
                        </td>
                        <td className="p-2 text-slate-700">
                          {row.answer && row.answer !== row.evidence ? (
                            <div>
                              <div>{row.answer}</div>
                              <div className="text-[11px] text-slate-500 mt-0.5">Evidence: {row.evidence || "Not Available"}</div>
                            </div>
                          ) : (
                            row.evidence || "Not Available"
                          )}
                        </td>
                      </tr>
                    ))
                  ) : (
                    <tr>
                      <td colSpan={3} className="p-3 text-center text-slate-500">
                        Requirement-wise breakdown: Not Available
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* Strengths & Concerns */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div className="p-3 bg-slate-50 border border-slate-200 rounded">
              <h4 className="text-[11px] font-bold uppercase text-slate-900 mb-1.5">
                Verified Strengths
              </h4>
              <ul className="list-disc pl-4 space-y-1 text-xs text-slate-700">
                {strengths.map((s, idx) => (
                  <li key={idx}>{s}</li>
                ))}
              </ul>
            </div>
            <div className="p-3 bg-slate-50 border border-slate-200 rounded">
              <h4 className="text-[11px] font-bold uppercase text-slate-900 mb-1.5">
                Concerns &amp; Follow-Up Questions
              </h4>
              <ul className="list-disc pl-4 space-y-1 text-xs text-slate-700">
                {concerns.map((c, idx) => (
                  <li key={idx}>{c}</li>
                ))}
              </ul>
            </div>
          </div>

          {/* Candidate Open Questions */}
          {reportData.candidate_open_questions && reportData.candidate_open_questions.length > 0 && (
            <div>
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-900 border-b border-slate-200 pb-1 mb-1.5">
                Candidate Open Questions
              </h3>
              <ul className="list-disc pl-4 space-y-1 text-xs text-slate-700">
                {reportData.candidate_open_questions.map((oq, idx) => (
                  <li key={idx}>
                    <span className="font-medium text-slate-900">{oq.question}:</span> {oq.answer}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* Logistics & Metadata Footer */}
          <div className="pt-2 border-t border-slate-200 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
            <span>Location: {logistics.location || "Not Available"}</span>
            <span>Availability: {logistics.availability || "Not Available"}</span>
            <span>Compensation / Shift Fit: {logistics.compensation_shift_fit || "Not Available"}</span>
            <span>Generated: {meta.report_generated_at || "Not Available"}</span>
            <span>Attempt Ref: {meta.attempt_ref || "Not Available"}</span>
          </div>
        </div>
      </div>
    </div>
  );
}
