"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import AppHeader from "@/src/components/AppHeader";
import {
  AlertCircle,
  ArrowDown,
  ArrowUp,
  Calendar,
  CheckCircle2,
  Clock,
  Eye,
  FileCheck,
  FileText,
  Info,
  Mic,
  MicOff,
  Plus,
  RefreshCw,
  Search,
  Send,
  Settings2,
  ShieldCheck,
  Trash2,
  Upload,
  X,
  XCircle,
} from "lucide-react";

interface ChecklistDoc {
  id: string;
  name: string;
  description: string;
  is_mandatory: boolean;
  order: number;
}

interface OnboardingCaseSummary {
  id: string;
  tenant_id: string;
  application_id: string;
  candidate_id: string;
  candidate_name: string;
  candidate_email: string;
  candidate_phone: string;
  client_id: string;
  client_name: string;
  site_id: string;
  site_name: string;
  designation: string;
  target_joining_date: string | null;
  overall_status: "documents_pending" | "under_review" | "verified" | "approved" | "rejected";
  is_past_joining: boolean;
  pending_doc_ids?: string[];
  total_required: number;
  uploaded_count: number;
  verified_count: number;
  rejected_count: number;
  progress_pct: number;
  completed_at?: string | null;
  completed_by?: string | null;
}

interface CandidateDocumentItem {
  doc_id: string;
  name: string;
  description: string;
  is_mandatory: boolean;
  order: number;
  submission_id: string | null;
  status: "pending" | "verified" | "rejected";
  ui_status: "pending" | "done" | "na";
  notes: string;
  note_by_name?: string | null;
  note_updated_at?: string | null;
  has_file: boolean;
  file_name: string | null;
  uploaded_at: string | null;
  rejection_reason: string | null;
}

interface OnboardingCaseDetail {
  case: OnboardingCaseSummary & { offer_status?: string };
  documents: CandidateDocumentItem[];
}

interface ClientOption {
  id: string;
  name: string;
}

const PRESET_DOCUMENTS: Array<{ name: string; description: string; is_mandatory: boolean }> = [
  { name: "Aadhaar Card", description: "Front and back copy of Aadhaar card", is_mandatory: true },
  { name: "PAN Card", description: "Clear copy of PAN card", is_mandatory: true },
  { name: "Bank Passbook / Cancelled Cheque", description: "Account number & IFSC clearly visible", is_mandatory: true },
  { name: "Passport Size Photo", description: "Recent color photograph", is_mandatory: true },
  { name: "Educational Certificates", description: "Highest qualification mark sheet / certificate", is_mandatory: true },
  { name: "Previous Experience / Relieving Letter", description: "If applicable from prior employer", is_mandatory: false },
  { name: "Police Verification", description: "Police clearance certificate", is_mandatory: false },
  { name: "Medical Fitness Certificate", description: "Signed medical fitness report", is_mandatory: false },
];

function formatShortDate(dateStr?: string | null): string {
  if (!dateStr) return "-";
  const d = new Date(dateStr);
  if (Number.isNaN(d.getTime())) return dateStr;
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export default function OnboardingPage() {
  const router = useRouter();
  const { user, session, profile, loading: authLoading, isAdmin, isDeveloper, canAccessModule } = useAuth();
  const hasAccess = isAdmin || canAccessModule("onboarding");

  // Filters
  const [searchQuery, setSearchQuery] = useState("");
  const [clientFilter, setClientFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [pendingDocFilter, setPendingDocFilter] = useState<string | null>(null);
  const [pastJoiningOnly, setPastJoiningOnly] = useState(false);

  // Data
  const [cases, setCases] = useState<OnboardingCaseSummary[]>([]);
  const [checklist, setChecklist] = useState<ChecklistDoc[]>([]);
  const [docPendingCounts, setDocPendingCounts] = useState<Record<string, number>>({});
  const [clients, setClients] = useState<ClientOption[]>([]);
  const [stats, setStats] = useState({
    active_onboarding: 0,
    past_joining_pending: 0,
    avg_progress: 0,
    verified_ready: 0,
  });
  const [loading, setLoading] = useState(true);

  // Banners
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [bannerSuccess, setBannerSuccess] = useState<string | null>(null);

  // Developer Checklist Config Modal
  const [configModalOpen, setConfigModalOpen] = useState(false);
  const [draftChecklist, setDraftChecklist] = useState<ChecklistDoc[]>([]);
  const [newDocName, setNewDocName] = useState("");
  const [newDocDesc, setNewDocDesc] = useState("");
  const [newDocMandatory, setNewDocMandatory] = useState(true);
  const [savingChecklist, setSavingChecklist] = useState(false);

  // Candidate Document Verification Modal
  const [verifyModalOpen, setVerifyModalOpen] = useState(false);
  const [activeCaseDetail, setActiveCaseDetail] = useState<OnboardingCaseDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [verifyingDocId, setVerifyingDocId] = useState<string | null>(null);
  const [docNotes, setDocNotes] = useState<Record<string, string>>({});
  const [approvingCase, setApprovingCase] = useState(false);

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace("/login");
    }
  }, [authLoading, user, router]);

  const authHeaders = (): Record<string, string> => {
    const h: Record<string, string> = {};
    if (session?.access_token) h["Authorization"] = `Bearer ${session.access_token}`;
    if (isDeveloper && profile?.tenant_id) h["X-Tenant-Id"] = profile.tenant_id;
    return h;
  };

  const [listeningDocId, setListeningDocId] = useState<string | null>(null);
  const [speechSupported, setSpeechSupported] = useState(false);
  const speechRecRef = useRef<any>(null);

  useEffect(() => {
    if (typeof window !== "undefined") {
      const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
      setSpeechSupported(Boolean(SR));
    }
    return () => {
      try {
        speechRecRef.current?.stop?.();
      } catch {}
    };
  }, []);

  const toggleVoiceNote = (docId: string) => {
    if (typeof window === "undefined") return;
    if (listeningDocId === docId) {
      try {
        speechRecRef.current?.stop?.();
      } catch {}
      setListeningDocId(null);
      return;
    }

    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) {
      setBannerError("Voice dictation is not supported in this browser. Please use Chrome or Edge.");
      return;
    }

    try {
      speechRecRef.current?.stop?.();
    } catch {}

    const recognition = new SR();
    recognition.lang = "en-IN";
    recognition.interimResults = false;
    recognition.continuous = false;

    recognition.onresult = (event: any) => {
      const transcript = Array.from(event.results || [])
        .map((r: any) => r?.[0]?.transcript || "")
        .join(" ")
        .trim();
      if (transcript) {
        setDocNotes((prev) => {
          const existing = (prev[docId] || "").trim();
          return {
            ...prev,
            [docId]: existing ? `${existing} ${transcript}` : transcript,
          };
        });
      }
    };
    recognition.onerror = () => {
      setListeningDocId(null);
    };
    recognition.onend = () => {
      setListeningDocId((cur) => (cur === docId ? null : cur));
    };

    speechRecRef.current = recognition;
    setListeningDocId(docId);
    recognition.start();
  };

  const cacheKey = `atbiz_onboarding_cache_${profile?.tenant_id || "default"}`;

  // Hydrate immediately from sessionStorage so switching to Onboarding never flashes a loading state
  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const raw = sessionStorage.getItem(cacheKey);
      if (raw) {
        const cached = JSON.parse(raw);
        if (Array.isArray(cached.cases)) {
          setCases(cached.cases);
          setChecklist(cached.checklist || []);
          setDocPendingCounts(cached.doc_pending_counts || {});
          if (cached.stats) setStats(cached.stats);
          if (Array.isArray(cached.clients)) setClients(cached.clients);
          setLoading(false);
        }
      }
    } catch {}
  }, [cacheKey]);

  const fetchClients = async () => {
    try {
      const res = await fetch("/api/candidates/meta/tree", { headers: authHeaders() });
      if (res.ok) {
        const data = await res.json();
        const mapped = (data.tree || []).map((c: any) => ({ id: c.id, name: c.name }));
        setClients(mapped);
        try {
          const raw = sessionStorage.getItem(cacheKey);
          const prev = raw ? JSON.parse(raw) : {};
          sessionStorage.setItem(cacheKey, JSON.stringify({ ...prev, clients: mapped }));
        } catch {}
      }
    } catch (e) {
      console.error("Failed to fetch clients:", e);
    }
  };

  const fetchCases = async (showSpinner = false) => {
    if (showSpinner) setLoading(true);
    try {
      const res = await fetch("/api/onboarding/cases", {
        headers: authHeaders(),
      });
      if (res.ok) {
        const data = await res.json();
        const nextCases = data.cases || [];
        const nextChecklist = data.checklist || [];
        const nextCounts = data.doc_pending_counts || {};
        const nextStats = data.stats || stats;

        setCases(nextCases);
        setChecklist(nextChecklist);
        setDocPendingCounts(nextCounts);
        if (data.stats) setStats(nextStats);

        try {
          const raw = sessionStorage.getItem(cacheKey);
          const prev = raw ? JSON.parse(raw) : {};
          sessionStorage.setItem(
            cacheKey,
            JSON.stringify({
              ...prev,
              cases: nextCases,
              checklist: nextChecklist,
              doc_pending_counts: nextCounts,
              stats: nextStats,
            })
          );
        } catch {}
      } else {
        const err = await res.json().catch(() => ({}));
        setBannerError(err.detail || "Failed to load onboarding cases.");
      }
    } catch (e) {
      console.error("Error fetching onboarding cases:", e);
      setBannerError("Failed to load onboarding cases.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!authLoading && user && hasAccess && session?.access_token) {
      fetchClients();
      fetchCases(cases.length === 0);
    }
  }, [authLoading, user, hasAccess, session?.access_token, profile?.tenant_id]);

  const filteredCases = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return cases.filter((c) => {
      if (clientFilter && c.client_id !== clientFilter) return false;
      if (statusFilter !== "all" && c.overall_status !== statusFilter) return false;
      if (pastJoiningOnly && !c.is_past_joining) return false;
      if (pendingDocFilter && !(c.pending_doc_ids || []).includes(pendingDocFilter)) return false;
      if (q) {
        const hay = `${c.candidate_name} ${c.candidate_email} ${c.candidate_phone} ${c.client_name} ${c.site_name} ${c.designation}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [cases, clientFilter, statusFilter, pastJoiningOnly, pendingDocFilter, searchQuery]);

  // Developer Checklist Modal Handlers
  const openConfigModal = () => {
    setDraftChecklist(checklist.map((d) => ({ ...d })));
    setNewDocName("");
    setNewDocDesc("");
    setNewDocMandatory(true);
    setConfigModalOpen(true);
  };

  const handleAddDraftDoc = () => {
    const trimmed = newDocName.trim();
    if (!trimmed) return;
    const slug = trimmed
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .slice(0, 48);
    const uniqueId = draftChecklist.some((d) => d.id === slug)
      ? `${slug}_${draftChecklist.length + 1}`
      : slug || `doc_${draftChecklist.length + 1}`;

    setDraftChecklist((prev) => [
      ...prev,
      {
        id: uniqueId,
        name: trimmed,
        description: newDocDesc.trim(),
        is_mandatory: newDocMandatory,
        order: prev.length + 1,
      },
    ]);
    setNewDocName("");
    setNewDocDesc("");
    setNewDocMandatory(true);
  };

  const handleAddPreset = (preset: { name: string; description: string; is_mandatory: boolean }) => {
    if (draftChecklist.some((d) => d.name.toLowerCase() === preset.name.toLowerCase())) return;
    const slug = preset.name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .slice(0, 48);
    setDraftChecklist((prev) => [
      ...prev,
      {
        id: slug,
        name: preset.name,
        description: preset.description,
        is_mandatory: preset.is_mandatory,
        order: prev.length + 1,
      },
    ]);
  };

  const moveDraftDoc = (index: number, direction: -1 | 1) => {
    const target = index + direction;
    if (target < 0 || target >= draftChecklist.length) return;
    const copy = [...draftChecklist];
    const [moved] = copy.splice(index, 1);
    copy.splice(target, 0, moved);
    setDraftChecklist(copy.map((d, i) => ({ ...d, order: i + 1 })));
  };

  const removeDraftDoc = (index: number) => {
    setDraftChecklist((prev) =>
      prev.filter((_, i) => i !== index).map((d, i) => ({ ...d, order: i + 1 }))
    );
  };

  const handleSaveChecklist = async () => {
    setSavingChecklist(true);
    setBannerError(null);
    try {
      const res = await fetch("/api/onboarding/checklist", {
        method: "PUT",
        headers: {
          "Content-Type": "application/json",
          ...authHeaders(),
        },
        body: JSON.stringify({
          tenant_id: profile?.tenant_id,
          documents: draftChecklist.map((d, idx) => ({
            id: d.id,
            name: d.name,
            description: d.description,
            is_mandatory: d.is_mandatory,
            order: idx + 1,
          })),
        }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setBannerError(
          data?.detail || `Failed to save tenant document checklist (HTTP ${res.status}).`
        );
        return;
      }
      setChecklist(data?.documents || []);
      setConfigModalOpen(false);
      setBannerSuccess(
        `Saved ${(data?.documents || []).length} document(s) to ${profile?.tenant_name || "tenant"} checklist.`
      );
      fetchCases();
    } catch (e) {
      console.error("Failed to save checklist:", e);
      setBannerError("Failed to save tenant document checklist.");
    } finally {
      setSavingChecklist(false);
    }
  };

  // Candidate Document Verification Modal Handlers
  const openVerifyModal = async (caseId: string) => {
    setVerifyModalOpen(true);
    setLoadingDetail(true);
    try {
      const res = await fetch(`/api/onboarding/cases/${caseId}`, {
        headers: authHeaders(),
      });
      if (res.ok) {
        const data: OnboardingCaseDetail = await res.json();
        setActiveCaseDetail(data);
        const notesMap: Record<string, string> = {};
        for (const d of data.documents || []) {
          notesMap[d.doc_id] = d.notes || "";
        }
        setDocNotes(notesMap);
      } else {
        setBannerError("Failed to load candidate document checklist.");
        setVerifyModalOpen(false);
      }
    } catch (e) {
      console.error("Failed to load case detail:", e);
      setBannerError("Failed to load candidate document checklist.");
      setVerifyModalOpen(false);
    } finally {
      setLoadingDetail(false);
    }
  };

  const refreshActiveCaseDetail = async (caseId: string) => {
    const res = await fetch(`/api/onboarding/cases/${caseId}`, { headers: authHeaders() });
    if (res.ok) {
      const data: OnboardingCaseDetail = await res.json();
      setActiveCaseDetail(data);
      const notesMap: Record<string, string> = {};
      for (const d of data.documents || []) {
        notesMap[d.doc_id] = d.notes || "";
      }
      setDocNotes(notesMap);
    }
    fetchCases();
  };

  const handleUpdateDocumentChecklistItem = async (
    caseId: string,
    docId: string,
    nextStatus: "pending" | "done" | "na",
    notesValue?: string
  ) => {
    setVerifyingDocId(docId);
    setBannerError(null);
    try {
      const res = await fetch(`/api/onboarding/cases/${caseId}/documents/${docId}/verify`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          ...authHeaders(),
        },
        body: JSON.stringify({
          status: nextStatus,
          notes: notesValue !== undefined ? notesValue : docNotes[docId] || "",
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        setBannerError(err.detail || "Failed to update document status.");
        return;
      }
      await refreshActiveCaseDetail(caseId);
    } catch (e) {
      console.error("Update failed:", e);
      setBannerError("Failed to update document status.");
    } finally {
      setVerifyingDocId(null);
    }
  };

  const handleApproveOnboarding = async (caseId: string) => {
    setApprovingCase(true);
    try {
      const res = await fetch(`/api/onboarding/cases/${caseId}/status`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          ...authHeaders(),
        },
        body: JSON.stringify({ overall_status: "approved" }),
      });
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        const codeMsg = data?.employee_code
          ? ` Moved to Employees Headcount (${data.employee_code}).`
          : "";
        setBannerSuccess(`Candidate onboarding marked as Approved.${codeMsg}`);
        if (verifyModalOpen) {
          await refreshActiveCaseDetail(caseId);
        } else {
          await fetchCases(false);
        }
      } else {
        const err = await res.json().catch(() => ({}));
        setBannerError(err.detail || "Failed to approve onboarding.");
      }
    } finally {
      setApprovingCase(false);
    }
  };

  if (authLoading) {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center">
        <div className="text-xs font-medium text-slate-500">Loading onboarding...</div>
      </div>
    );
  }

  if (!hasAccess) {
    return (
      <div className="min-h-screen bg-slate-50">
        <AppHeader activeNav="onboarding" />
        <div className="max-w-3xl mx-auto p-8 mt-10 bg-white border border-slate-200 rounded-xl text-center">
          <AlertCircle className="w-8 h-8 text-rose-500 mx-auto mb-2" />
          <h2 className="text-sm font-bold text-slate-900">Access Denied</h2>
          <p className="text-xs text-slate-500 mt-1">
            You do not have permission to access the Onboarding module.
          </p>
        </div>
      </div>
    );
  }

  const renderStatusBadge = (c: OnboardingCaseSummary) => {
    if (c.is_past_joining) {
      return (
        <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-rose-50 text-rose-700 border border-rose-200">
          Past joining date
        </span>
      );
    }
    switch (c.overall_status) {
      case "approved":
        return (
          <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
            Approved
          </span>
        );
      case "verified":
        return (
          <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-teal-50 text-teal-700 border border-teal-200">
            Docs Verified
          </span>
        );
      case "under_review":
        return (
          <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-sky-50 text-sky-700 border border-sky-200">
            In Progress
          </span>
        );
      default:
        return (
          <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-amber-50 text-amber-700 border border-amber-200">
            Docs Pending
          </span>
        );
    }
  };

  const renderDocsPill = (c: OnboardingCaseSummary) => {
    if (c.total_required === 0) {
      return (
        <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-slate-100 text-slate-600 border border-slate-200">
          No checklist set
        </span>
      );
    }
    if (c.verified_count >= c.total_required) {
      return (
        <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
          {c.verified_count}/{c.total_required} Verified ({c.uploaded_count} Uploaded)
        </span>
      );
    }
    if (c.verified_count > 0 || c.uploaded_count > 0) {
      return (
        <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-sky-50 text-sky-700 border border-sky-200">
          {c.verified_count}/{c.total_required} Verified ({c.uploaded_count} Uploaded)
        </span>
      );
    }
    return (
      <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-rose-50 text-rose-700 border border-rose-200">
        {c.verified_count}/{c.total_required} Verified ({c.uploaded_count} Uploaded)
      </span>
    );
  };

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col">
      <AppHeader activeNav="onboarding" />

      <main className="max-w-7xl w-full mx-auto px-4 sm:px-6 py-6 space-y-5 flex-1">
        {/* Feedback Banners */}
        {bannerError && (
          <div className="p-3 bg-rose-50 border border-rose-200 text-rose-800 rounded-xl text-xs flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <AlertCircle className="w-4 h-4 text-rose-600 shrink-0" />
              <span>{bannerError}</span>
            </div>
            <button onClick={() => setBannerError(null)} className="text-rose-600 hover:text-rose-800 cursor-pointer">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {bannerSuccess && (
          <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-xl text-xs flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
              <span>{bannerSuccess}</span>
            </div>
            <button onClick={() => setBannerSuccess(null)} className="text-emerald-600 hover:text-emerald-800 cursor-pointer">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* Top Banner */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 bg-white border border-slate-200 p-5 rounded-xl shadow-xs">
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-lg font-bold text-slate-900">Onboarding</h1>
              <span className="px-2 py-0.5 text-[11px] font-semibold bg-slate-100 text-slate-700 rounded-full border border-slate-200">
                {checklist.length} Required Doc{checklist.length === 1 ? "" : "s"}
              </span>
            </div>
            <p className="text-xs text-slate-500 mt-1">
              Candidates who accepted their offer letter move here for tenant-level document verification.
            </p>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            {isDeveloper && (
              <button
                type="button"
                onClick={openConfigModal}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold border border-slate-300 bg-white hover:bg-slate-50 text-slate-800 rounded-lg transition shadow-2xs cursor-pointer"
              >
                <Settings2 className="w-3.5 h-3.5 text-slate-600" />
                <span>Configure Document Checklist</span>
              </button>
            )}
            <div className="relative group">
              <button
                type="button"
                onClick={() => fetchCases(true)}
                aria-label="Refresh Onboarding Cases"
                title="Refresh Onboarding Cases"
                className="p-2 border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 rounded-lg transition cursor-pointer"
              >
                <RefreshCw className={`w-4 h-4 text-slate-500 ${loading ? "animate-spin" : ""}`} />
              </button>
              <span className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity absolute right-0 top-full mt-1.5 whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-[11px] font-medium text-white shadow-md z-20">
                Refresh
              </span>
            </div>
          </div>
        </div>

        {/* 4 KPI Cards */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-2xl font-bold text-slate-900">{stats.active_onboarding}</div>
            <div className="text-xs text-slate-500 mt-1">In Active Onboarding</div>
          </div>

          <div
            className={`rounded-xl p-4 shadow-2xs border ${
              stats.past_joining_pending > 0
                ? "bg-rose-50/40 border-rose-300"
                : "bg-white border-slate-200"
            }`}
          >
            <div
              className={`text-2xl font-bold ${
                stats.past_joining_pending > 0 ? "text-rose-600" : "text-slate-900"
              }`}
            >
              {stats.past_joining_pending}
            </div>
            <div className="text-xs text-slate-500 mt-1">Past Joining Date Pending</div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-2xl font-bold text-slate-900">{stats.avg_progress}%</div>
            <div className="text-xs text-slate-500 mt-1">Average Document Progress</div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-2xl font-bold text-emerald-700">{stats.verified_ready}</div>
            <div className="text-xs text-slate-500 mt-1">Documents Verified / Approved</div>
          </div>
        </div>

        {/* Document Filter Pills (Click to filter candidates whose document is pending) */}
        {checklist.length > 0 && (
          <div className="flex items-center gap-2 flex-wrap">
            {checklist.map((doc, idx) => {
              const isSelected = pendingDocFilter === doc.id;
              const pendingCount = docPendingCounts[doc.id] ?? 0;
              return (
                <button
                  key={doc.id}
                  type="button"
                  onClick={() => setPendingDocFilter(isSelected ? null : doc.id)}
                  className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs border transition cursor-pointer ${
                    isSelected
                      ? "bg-slate-900 text-white border-slate-900 shadow-xs"
                      : "bg-white text-slate-700 border-slate-200 hover:bg-slate-50"
                  }`}
                >
                  <span className="font-medium">
                    {idx + 1}. {doc.name}
                  </span>
                  <span
                    className={`font-bold ${
                      isSelected ? "text-amber-300" : "text-slate-900"
                    }`}
                  >
                    {pendingCount}
                  </span>
                </button>
              );
            })}
            {pendingDocFilter && (
              <button
                type="button"
                onClick={() => setPendingDocFilter(null)}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-full text-[11px] font-medium text-slate-500 hover:text-slate-800 cursor-pointer"
              >
                <X className="w-3 h-3" />
                <span>Clear filter</span>
              </button>
            )}
          </div>
        )}

        {/* Table Card */}
        <div className="bg-white border border-slate-200 rounded-xl shadow-xs overflow-hidden">
          {/* Filter Bar */}
          <div className="p-4 border-b border-slate-200 flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 bg-slate-50/50">
            <div className="flex items-center gap-2.5 flex-1 flex-wrap">
              <div className="relative flex-1 min-w-[210px] max-w-sm">
                <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search candidate, email, role, site..."
                  className="w-full pl-9 pr-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-slate-400"
                />
              </div>

              <select
                value={clientFilter}
                onChange={(e) => setClientFilter(e.target.value)}
                className="px-2.5 py-1.5 text-xs bg-white border border-slate-200 rounded-lg text-slate-700 font-medium"
              >
                <option value="">All Clients</option>
                {clients.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>

              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="px-2.5 py-1.5 text-xs bg-white border border-slate-200 rounded-lg text-slate-700 font-medium"
              >
                <option value="all">All Statuses</option>
                <option value="documents_pending">Docs Pending</option>
                <option value="under_review">In Progress</option>
                <option value="verified">Docs Verified</option>
                <option value="approved">Approved</option>
              </select>

              <label className="inline-flex items-center gap-1.5 text-xs text-slate-700 font-medium cursor-pointer select-none ml-1">
                <input
                  type="checkbox"
                  checked={pastJoiningOnly}
                  onChange={(e) => setPastJoiningOnly(e.target.checked)}
                  className="rounded border-slate-300 text-slate-900 focus:ring-slate-500"
                />
                <span>Past joining date only</span>
              </label>
            </div>
          </div>

          {/* Empty Checklist Notice */}
          {checklist.length === 0 && !loading && (
            <div className="px-4 py-3 bg-amber-50 border-b border-amber-200 text-amber-800 text-xs flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <AlertCircle className="w-4 h-4 text-amber-600 shrink-0" />
                <span>
                  No onboarding document checklist is configured for{" "}
                  <strong>{profile?.tenant_name || "this tenant"}</strong> yet.
                  {isDeveloper
                    ? " Click 'Configure Document Checklist' to add the required documents."
                    : " Ask a platform developer to configure the tenant document checklist."}
                </span>
              </div>
              {isDeveloper && (
                <button
                  type="button"
                  onClick={openConfigModal}
                  className="px-2.5 py-1 bg-amber-900 text-white rounded-md text-[11px] font-semibold hover:bg-amber-950 transition shrink-0 cursor-pointer"
                >
                  Configure Now
                </button>
              )}
            </div>
          )}

          {/* Candidates Table */}
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/80 text-[11px] font-semibold text-slate-500 uppercase tracking-wider whitespace-nowrap">
                  <th className="py-3 px-4">Candidate</th>
                  <th className="py-3 px-3">Client</th>
                  <th className="py-3 px-3">Site / Store</th>
                  <th className="py-3 px-3">Role</th>
                  <th className="py-3 px-3">Joining</th>
                  <th className="py-3 px-3">Overall Progress</th>
                  <th className="py-3 px-3">Client Documents</th>
                  <th className="py-3 px-3">Status</th>
                  <th className="py-3 px-4 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-xs">
                {loading && cases.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="py-12 text-center text-slate-400">
                      Loading onboarding candidates...
                    </td>
                  </tr>
                ) : filteredCases.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="py-12 text-center text-slate-400">
                      No onboarding candidates found. Candidates appear here once their offer letter is marked{" "}
                      <span className="font-semibold text-slate-600">Accepted</span>.
                    </td>
                  </tr>
                ) : (
                  filteredCases.map((c) => (
                    <tr key={c.id} className="hover:bg-slate-50/70 transition">
                      <td className="py-3 px-4 whitespace-nowrap">
                        <button
                          type="button"
                          onClick={() => openVerifyModal(c.id)}
                          className="font-semibold text-rose-700 hover:text-rose-900 hover:underline text-left cursor-pointer block truncate max-w-[220px]"
                          title={c.candidate_name}
                        >
                          {c.candidate_name}
                        </button>
                        <div className="text-[11px] text-slate-400 truncate max-w-[220px]">
                          {c.candidate_email || c.candidate_phone || "-"}
                        </div>
                      </td>
                      <td className="py-3 px-3 whitespace-nowrap">
                        <span
                          title={c.client_name}
                          className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-slate-100 text-slate-700 border border-slate-200 whitespace-nowrap max-w-[200px] truncate"
                        >
                          {c.client_name}
                        </span>
                      </td>
                      <td className="py-3 px-3 text-slate-700 font-medium whitespace-nowrap">
                        <span className="block truncate max-w-[180px]" title={c.site_name}>
                          {c.site_name}
                        </span>
                      </td>
                      <td className="py-3 px-3 text-slate-600 whitespace-nowrap">{c.designation}</td>
                      <td className="py-3 px-3 text-slate-600 whitespace-nowrap">
                        {formatShortDate(c.target_joining_date)}
                      </td>
                      <td className="py-3 px-3 whitespace-nowrap">
                        <div className="flex items-center gap-2 min-w-[120px]">
                          <div className="flex-1 h-1.5 bg-slate-100 rounded-full overflow-hidden">
                            <div
                              className={`h-full rounded-full transition-all ${
                                c.progress_pct >= 100
                                  ? "bg-emerald-500"
                                  : c.progress_pct > 0
                                  ? "bg-amber-500"
                                  : "bg-slate-300"
                              }`}
                              style={{ width: `${Math.min(100, c.progress_pct)}%` }}
                            />
                          </div>
                          <span
                            className={`text-[11px] font-semibold w-9 text-right ${
                              c.progress_pct >= 100
                                ? "text-emerald-600"
                                : c.progress_pct > 0
                                ? "text-amber-600"
                                : "text-slate-500"
                            }`}
                          >
                            {c.progress_pct}%
                          </span>
                        </div>
                      </td>
                      <td className="py-3 px-3 whitespace-nowrap">{renderDocsPill(c)}</td>
                      <td className="py-3 px-3 whitespace-nowrap">
                        <div>{renderStatusBadge(c)}</div>
                        {c.overall_status === "approved" && c.completed_at && (
                          <div className="text-[10px] text-slate-400 mt-0.5">
                            Onboarded {new Date(c.completed_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
                          </div>
                        )}
                      </td>
                      <td className="py-3 px-4 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1.5">
                          {c.overall_status !== "approved" && (isAdmin || hasAccess) && (
                            <button
                              type="button"
                              disabled={approvingCase}
                              onClick={() => handleApproveOnboarding(c.id)}
                              className="inline-flex items-center gap-1 px-2.5 py-1.5 text-[11px] font-semibold bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white rounded-lg transition shadow-2xs cursor-pointer"
                            >
                              <FileCheck className="w-3.5 h-3.5" />
                              <span>Approve</span>
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => openVerifyModal(c.id)}
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 text-[11px] font-semibold bg-white hover:bg-slate-100 text-slate-800 border border-slate-200 rounded-lg transition shadow-2xs cursor-pointer"
                          >
                            <ShieldCheck className="w-3.5 h-3.5 text-slate-600" />
                            <span>Audit &amp; Verify</span>
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </main>

      {/* DEVELOPER MODAL: CONFIGURE TENANT DOCUMENT CHECKLIST */}
      {configModalOpen && isDeveloper && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-[1px] flex items-center justify-center p-4">
          <div className="bg-white border border-slate-200 rounded-2xl shadow-xl w-full max-w-2xl max-h-[90vh] flex flex-col overflow-hidden">
            <div className="px-6 py-4 border-b border-slate-200 flex items-center justify-between">
              <div>
                <h2 className="text-base font-bold text-slate-900">
                  Tenant Document Checklist Configuration
                </h2>
                <p className="text-xs text-slate-500 mt-0.5">
                  Tenant: <span className="font-semibold text-slate-700">{profile?.tenant_name || "Active Tenant"}</span>{" "}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setConfigModalOpen(false)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 overflow-y-auto space-y-5 flex-1">
              {/* Quick-Add Presets */}
              <div>
                <div className="text-[11px] font-semibold text-slate-500 uppercase tracking-wider mb-2">
                  Quick Add Common Documents
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {PRESET_DOCUMENTS.map((preset) => {
                    const alreadyAdded = draftChecklist.some(
                      (d) => d.name.toLowerCase() === preset.name.toLowerCase()
                    );
                    return (
                      <button
                        key={preset.name}
                        type="button"
                        disabled={alreadyAdded}
                        onClick={() => handleAddPreset(preset)}
                        className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-medium border transition ${
                          alreadyAdded
                            ? "bg-emerald-50 text-emerald-700 border-emerald-200 opacity-75 cursor-default"
                            : "bg-slate-50 hover:bg-slate-100 text-slate-700 border-slate-200 cursor-pointer"
                        }`}
                      >
                        {alreadyAdded ? (
                          <CheckCircle2 className="w-3 h-3 text-emerald-600" />
                        ) : (
                          <Plus className="w-3 h-3 text-slate-500" />
                        )}
                        <span>{preset.name}</span>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Add Custom Document */}
              <div className="bg-slate-50 border border-slate-200 rounded-xl p-3.5 space-y-2.5">
                <div className="text-[11px] font-semibold text-slate-700">Add Custom Document</div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <input
                    type="text"
                    value={newDocName}
                    onChange={(e) => setNewDocName(e.target.value)}
                    placeholder="Document name (e.g. Driving Licence)"
                    className="px-3 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 bg-white border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-slate-400"
                  />
                  <input
                    type="text"
                    value={newDocDesc}
                    onChange={(e) => setNewDocDesc(e.target.value)}
                    placeholder="Optional instructions / note"
                    className="px-3 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 bg-white border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-slate-400"
                  />
                </div>
                <div className="flex items-center justify-between">
                  <label className="inline-flex items-center gap-1.5 text-xs text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={newDocMandatory}
                      onChange={(e) => setNewDocMandatory(e.target.checked)}
                      className="rounded border-slate-300"
                    />
                    <span>Mandatory for onboarding</span>
                  </label>
                  <button
                    type="button"
                    onClick={handleAddDraftDoc}
                    disabled={!newDocName.trim()}
                    className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-semibold bg-slate-900 hover:bg-black disabled:opacity-40 text-white rounded-lg transition cursor-pointer"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    <span>Add Document</span>
                  </button>
                </div>
              </div>

              {/* Configured Checklist */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <div className="text-[11px] font-semibold text-slate-500 uppercase tracking-wider">
                    Tenant Document List ({draftChecklist.length})
                  </div>
                </div>

                {draftChecklist.length === 0 ? (
                  <div className="border border-dashed border-slate-300 rounded-xl p-6 text-center text-xs text-slate-400">
                    No documents added yet. Use Quick Add or Add Custom Document above.
                  </div>
                ) : (
                  <div className="divide-y divide-slate-200 border border-slate-200 rounded-xl overflow-hidden">
                    <div className="px-3 py-2 bg-slate-50 flex items-center gap-1.5 text-[11px] text-slate-500">
                      <Info className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                      <span>
                        <span className="text-rose-600 font-bold">*</span> means mandatory
                      </span>
                    </div>
                    {draftChecklist.map((doc, idx) => (
                      <div key={doc.id + idx} className="p-3 bg-white flex items-center justify-between gap-3">
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span className="text-[11px] font-bold text-slate-400 w-5">{idx + 1}.</span>
                            <span className="text-xs font-semibold text-slate-900 truncate">
                              {doc.name}
                              {doc.is_mandatory && (
                                <span className="text-rose-600 font-bold ml-0.5" title="Mandatory">*</span>
                              )}
                            </span>
                          </div>
                          {doc.description && (
                            <div className="text-[11px] text-slate-500 ml-7 mt-0.5 truncate">
                              {doc.description}
                            </div>
                          )}
                        </div>

                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            onClick={() =>
                              setDraftChecklist((prev) =>
                                prev.map((d, i) =>
                                  i === idx ? { ...d, is_mandatory: !d.is_mandatory } : d
                                )
                              )
                            }
                            className="px-2 py-0.5 rounded text-[10px] font-medium text-slate-500 hover:text-slate-800 hover:bg-slate-100 transition cursor-pointer mr-1"
                            title={doc.is_mandatory ? "Switch to optional" : "Switch to mandatory"}
                          >
                            {doc.is_mandatory ? "Set optional" : "Set mandatory"}
                          </button>
                          <button
                            type="button"
                            disabled={idx === 0}
                            onClick={() => moveDraftDoc(idx, -1)}
                            className="p-1 text-slate-400 hover:text-slate-700 disabled:opacity-30 cursor-pointer"
                            title="Move up"
                          >
                            <ArrowUp className="w-3.5 h-3.5" />
                          </button>
                          <button
                            type="button"
                            disabled={idx === draftChecklist.length - 1}
                            onClick={() => moveDraftDoc(idx, 1)}
                            className="p-1 text-slate-400 hover:text-slate-700 disabled:opacity-30 cursor-pointer"
                            title="Move down"
                          >
                            <ArrowDown className="w-3.5 h-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => removeDraftDoc(idx)}
                            className="p-1 text-rose-500 hover:text-rose-700 cursor-pointer"
                            title="Remove"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            <div className="px-6 py-4 border-t border-slate-200 bg-slate-50 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfigModalOpen(false)}
                className="px-4 py-2 text-xs font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-100 rounded-lg transition cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleSaveChecklist}
                disabled={savingChecklist}
                className="px-4 py-2 text-xs font-semibold text-white bg-slate-900 hover:bg-black disabled:opacity-50 rounded-lg transition cursor-pointer"
              >
                {savingChecklist ? "Saving..." : "Save Tenant Checklist"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* CANDIDATE DOCUMENT VERIFICATION MODAL (ONLY DOC CHECKLIST) */}
      {verifyModalOpen && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-[1px] flex items-center justify-center p-4">
          <div className="bg-white border border-slate-200 rounded-2xl shadow-xl w-full max-w-3xl max-h-[90vh] flex flex-col overflow-hidden">
            {loadingDetail || !activeCaseDetail ? (
              <div className="p-12 text-center text-xs text-slate-500">
                Loading candidate document checklist...
              </div>
            ) : (
              <>
                {/* Modal Header */}
                <div className="px-6 py-4 border-b border-slate-200 flex items-start justify-between gap-4">
                  <div>
                    <div className="flex items-center gap-2.5 flex-wrap">
                      <h2 className="text-base font-bold text-slate-900">
                        Document Checklist: {activeCaseDetail.case.candidate_name}
                      </h2>
                      <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-sky-50 text-sky-700 border border-sky-200">
                        Offer Accepted
                      </span>
                    </div>
                    <p className="text-xs text-slate-500 mt-1">
                      Client: <strong className="text-slate-700">{activeCaseDetail.case.client_name}</strong> · Site:{" "}
                      <strong className="text-slate-700">{activeCaseDetail.case.site_name}</strong> · Role:{" "}
                      <strong className="text-slate-700">{activeCaseDetail.case.designation}</strong>
                      {activeCaseDetail.case.candidate_phone ? ` · Phone: ${activeCaseDetail.case.candidate_phone}` : ""}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setVerifyModalOpen(false)}
                    className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 cursor-pointer"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>

                {/* Modal Body */}
                <div className="p-6 overflow-y-auto space-y-5 flex-1">
                  {/* Progress Summary Box (like screenshot 2) */}
                  <div className="bg-slate-50 border border-slate-200 rounded-xl p-4 space-y-2.5">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-semibold text-slate-800">Document Verification Progress</span>
                      <span className="font-bold text-amber-600">
                        {activeCaseDetail.case.progress_pct}% Complete
                      </span>
                    </div>
                    <div className="w-full h-2 bg-slate-200 rounded-full overflow-hidden">
                      <div
                        className={`h-full rounded-full transition-all ${
                          activeCaseDetail.case.progress_pct >= 100
                            ? "bg-emerald-500"
                            : "bg-amber-500"
                        }`}
                        style={{ width: `${Math.min(100, activeCaseDetail.case.progress_pct)}%` }}
                      />
                    </div>
                    <div className="flex items-center justify-between text-[11px] text-slate-500 flex-wrap gap-2">
                      <span>
                        Required Documents:{" "}
                        <strong className="text-slate-800">
                          {activeCaseDetail.case.verified_count}/{activeCaseDetail.case.total_required} HR Verified
                        </strong>
                      </span>
                      <span>
                        Uploaded:{" "}
                        <strong className="text-slate-800">
                          {activeCaseDetail.case.uploaded_count}/{activeCaseDetail.case.total_required}
                        </strong>
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <Calendar className="w-3 h-3" />
                        Joining: <strong className="text-slate-800">{formatShortDate(activeCaseDetail.case.target_joining_date)}</strong>
                      </span>
                      {activeCaseDetail.case.overall_status === "approved" && activeCaseDetail.case.completed_at && (
                        <span className="inline-flex items-center gap-1">
                          Onboarded: <strong className="text-slate-800">{new Date(activeCaseDetail.case.completed_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}</strong>
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Document Checklist Items */}
                  {activeCaseDetail.documents.length === 0 ? (
                    <div className="border border-dashed border-slate-300 rounded-xl p-8 text-center text-xs text-slate-500">
                      No documents configured for this tenant yet.
                    </div>
                  ) : (
                    <div className="space-y-2">
                      <div className="flex items-center gap-1.5 text-[11px] text-slate-500 px-1">
                        <Info className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                        <span>
                          <span className="text-rose-600 font-bold">*</span> means mandatory
                        </span>
                      </div>
                      <div className="divide-y divide-slate-200 border border-slate-200 rounded-xl overflow-hidden">
                        {activeCaseDetail.documents.map((doc, idx) => {
                          const isVerifying = verifyingDocId === doc.doc_id;
                          const currentStatus = doc.ui_status || "pending";
                          const noteVal = docNotes[doc.doc_id] ?? doc.notes ?? "";

                          return (
                            <div
                              key={doc.doc_id}
                              className="p-4 bg-white flex flex-col sm:flex-row sm:items-center justify-between gap-3"
                            >
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-2 flex-wrap">
                                  <span className="text-xs font-bold text-slate-900">
                                    {idx + 1}. {doc.name}
                                    {doc.is_mandatory && (
                                      <span className="text-rose-600 font-bold ml-0.5" title="Mandatory">*</span>
                                    )}
                                  </span>
                                </div>
                              {doc.description && (
                                <p className="text-[11px] text-slate-500 mt-0.5">{doc.description}</p>
                              )}
                            </div>

                            {/* Dropdown (Pending / Done / N/A) + Note input + Mic + Submit */}
                            <div className="flex flex-col items-end gap-1 shrink-0">
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <select
                                  value={currentStatus}
                                  disabled={isVerifying}
                                  onChange={(e) =>
                                    handleUpdateDocumentChecklistItem(
                                      activeCaseDetail.case.id,
                                      doc.doc_id,
                                      e.target.value as "pending" | "done" | "na"
                                    )
                                  }
                                  className="px-3 py-1.5 text-xs font-medium bg-white border border-slate-200 rounded-lg text-slate-800 focus:outline-none focus:ring-1 focus:ring-slate-400 cursor-pointer disabled:opacity-50 min-w-[105px]"
                                >
                                  <option value="pending">Pending</option>
                                  <option value="done">Done</option>
                                  <option value="na">N/A</option>
                                </select>

                                <input
                                  type="text"
                                  value={noteVal}
                                  disabled={isVerifying}
                                  onChange={(e) =>
                                    setDocNotes((prev) => ({
                                      ...prev,
                                      [doc.doc_id]: e.target.value,
                                    }))
                                  }
                                  onKeyDown={(e) => {
                                    if (e.key === "Enter") {
                                      e.preventDefault();
                                      handleUpdateDocumentChecklistItem(
                                        activeCaseDetail.case.id,
                                        doc.doc_id,
                                        currentStatus,
                                        noteVal
                                      );
                                    }
                                  }}
                                  placeholder="Note / Ref"
                                  className="w-36 sm:w-44 px-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg text-slate-700 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-slate-400"
                                />

                                <button
                                  type="button"
                                  disabled={isVerifying || !speechSupported}
                                  onClick={() => toggleVoiceNote(doc.doc_id)}
                                  title={
                                    !speechSupported
                                      ? "Voice input not supported in this browser"
                                      : listeningDocId === doc.doc_id
                                      ? "Stop recording"
                                      : "Speak note"
                                  }
                                  className={`p-1.5 rounded-lg border transition cursor-pointer disabled:opacity-40 ${
                                    listeningDocId === doc.doc_id
                                      ? "bg-rose-50 border-rose-300 text-rose-600 animate-pulse"
                                      : "bg-white border-slate-200 text-slate-600 hover:bg-slate-50"
                                  }`}
                                >
                                  {listeningDocId === doc.doc_id ? (
                                    <MicOff className="w-3.5 h-3.5" />
                                  ) : (
                                    <Mic className="w-3.5 h-3.5" />
                                  )}
                                </button>

                                <button
                                  type="button"
                                  disabled={isVerifying}
                                  onClick={() =>
                                    handleUpdateDocumentChecklistItem(
                                      activeCaseDetail.case.id,
                                      doc.doc_id,
                                      currentStatus,
                                      noteVal
                                    )
                                  }
                                  title="Submit note"
                                  className={`inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium rounded-lg border transition cursor-pointer disabled:opacity-50 ${
                                    noteVal !== (doc.notes || "")
                                      ? "bg-slate-900 border-slate-900 text-white hover:bg-slate-800"
                                      : "bg-slate-50 border-slate-200 text-slate-600 hover:bg-slate-100"
                                  }`}
                                >
                                  <Send className="w-3 h-3" />
                                  <span>{isVerifying ? "Saving..." : "Save"}</span>
                                </button>
                              </div>

                              {doc.notes && (
                                <div className="text-[10px] text-slate-500 pr-0.5">
                                  Note by{" "}
                                  <span className="font-semibold text-slate-700">
                                    {doc.note_by_name || "HR Team"}
                                  </span>
                                  {doc.note_updated_at ? ` · ${formatShortDate(doc.note_updated_at)}` : ""}
                                </div>
                              )}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>

                {/* Modal Footer */}
                <div className="px-6 py-4 border-t border-slate-200 bg-slate-50 flex items-center justify-between gap-3">
                  <div className="text-[11px] text-slate-500">
                    Status:{" "}
                    <strong className="text-slate-800 uppercase">
                      {activeCaseDetail.case.overall_status.replace("_", " ")}
                    </strong>
                  </div>
                  <div className="flex items-center gap-2">
                    {activeCaseDetail.case.overall_status !== "approved" && (
                      <button
                        type="button"
                        disabled={approvingCase}
                        onClick={() => handleApproveOnboarding(activeCaseDetail.case.id)}
                        className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white rounded-lg transition cursor-pointer"
                      >
                        <FileCheck className="w-3.5 h-3.5" />
                        <span>{approvingCase ? "Approving..." : "Approve Onboarding"}</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setVerifyModalOpen(false)}
                      className="px-4 py-2 text-xs font-semibold text-slate-700 bg-white border border-slate-200 hover:bg-slate-100 rounded-lg transition cursor-pointer"
                    >
                      Close
                    </button>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
