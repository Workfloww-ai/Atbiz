"use client";

import React, { useState, useEffect, useMemo } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import { supabase } from "@/src/lib/supabase";
import TeamManagementModal from "@/src/components/TeamManagementModal";
import AiScreeningModal from "@/src/components/AiScreeningModal";
import ScreeningReportModal, { ScreeningReportData } from "@/src/components/ScreeningReportModal";
import AppHeader from "@/src/components/AppHeader";
import ConfirmDialog from "@/src/components/ConfirmDialog";
import {
  Search,
  RefreshCw,
  Folder,
  Building2,
  ChevronDown,
  ChevronRight,
  Phone,
  Mail,
  MapPin,
  GraduationCap,
  FileText,
  AlertCircle,
  CheckCircle2,
  MinusCircle,
  XCircle,
  Download,
  Mic,
  ExternalLink,
  X,
  SlidersHorizontal,
  ChevronLeft,
  Calendar,
  Clock,
  Send,
  Plus,
  Kanban,
  LayoutGrid,
  GripVertical,
  Users,
  LogOut,
  ShieldCheck,
  KeyRound,
  Eye,
  EyeOff,
  Square,
  Pencil,
} from "lucide-react";

interface RoleItem {
  name: string;
  count: number;
}

interface SiteItem {
  id: string;
  state: string;
  name: string;
  count: number;
  roles?: RoleItem[];
}

interface ClientItem {
  id: string;
  code: string;
  name: string;
  count: number;
  sites: SiteItem[];
}

interface CandidateNote {
  id: number;
  text: string;
  author: string;
  created_at: string;
}

interface StatusHistoryEntry {
  id?: string;
  application_id?: string;
  from_stage?: string | null;
  to_stage: string;
  from_status?: string | null;
  to_status: string;
  changed_by?: string | null;
  changed_by_name?: string | null;
  changed_by_email?: string | null;
  remarks?: string | null;
  changed_at: string;
}

interface Candidate {
  id: string;
  first_name: string;
  last_name: string | null;
  email: string | null;
  phone: string;
  dob: string | null;
  location: string | null;
  last_qualification: string | null;
  experience_years?: number | null;
  drive_folder_path: string | null;
  drive_file_id?: string | null;
  resume_url?: string | null;
  extracted_attributes: Record<string, any> | null;
  created_at: string;
  application_id?: string | null;
  stage?: string;
  app_status?: string;
  display_status?: string;
  last_status_change?: StatusHistoryEntry | null;
  flags?: string[];
  resume_status?: string;
  unreadable_reason?: string | null;
  recruiter_message?: string | null;
  is_renamed?: boolean;
  notes?: CandidateNote[];
  comments_count?: number;
  ai_call_badge?: string;
  screening_status?: string | null;
  screening_recommendation?: string | null;
  locations_present?: {
    client_id?: string;
    site_id?: string;
    client_name?: string;
    site_name?: string;
    role_name?: string;
    path?: string;
    file_id?: string;
  }[];
  is_multi_location?: boolean;
  contextual_role?: string;
  contextual_path?: string;
  contextual_site?: string;
  other_locations?: any[];
}

interface DuplicateAuditEvent {
  id: string;
  candidate_id: string;
  candidate_name?: string;
  candidate_phone?: string;
  candidate_email?: string;
  uploaded_file_id: string;
  matched_file_id?: string | null;
  detection_type: "drive_file_id_match" | "file_hash_match" | "identity_match" | string;
  matched_fields: string[];
  matching_score?: number | null;
  uploaded_file_name?: string | null;
  matched_file_name?: string | null;
  uploaded_folder_path?: string | null;
  matched_folder_path?: string | null;
  action_taken: string;
  fields_backfilled?: string[];
  fields_changed?: Record<string, { existing?: string; uploaded?: string }>;
  application_id?: string | null;
  application_created?: boolean;
  created_at: string;
}

interface SyncStatus {
  is_scheduler_active: boolean;
  sync_interval_hours: number;
  last_synced_at: string | null;
  next_scheduled_sync: string | null;
  seconds_until_next_sync: number | null;
  total_candidates: number;
  total_scanned?: number;
  total_duplicates?: number;
  candidates_with_duplicates?: number;
  last_synced_resumes_count?: number;
}

const DETECTION_LABELS: Record<string, string> = {
  drive_file_id_match: "Duplicate – File ID Match",
  file_hash_match: "Duplicate – Content Match",
  identity_match: "Duplicate – Identity Match",
};

const ACTION_LABELS: Record<string, string> = {
  skipped: "Skipped",
  path_updated: "Path Updated",
  duplicate_content_detected: "Duplicate Content Detected",
  existing_candidate_updated: "Existing Candidate Updated",
  existing_candidate_matched: "Existing Candidate Matched",
  application_created: "Application Created",
};

const API_BASE = "";

const STATUS_OPTIONS = [
  { label: "New", color: "bg-slate-500", text: "text-slate-700" },
  { label: "AI Call Initiated", color: "bg-amber-500", text: "text-amber-700" },
  { label: "AI Call Completed", color: "bg-emerald-500", text: "text-emerald-700" },
  { label: "AI Calling Failed", color: "bg-red-500", text: "text-red-700" },
  { label: "Offer Sent", color: "bg-teal-500", text: "text-teal-700" },
  { label: "Accepted", color: "bg-indigo-600", text: "text-indigo-700" },
  { label: "Rejected", color: "bg-rose-500", text: "text-rose-700" },
];

const MODULE_OPTIONS: { name: string; active: boolean; href?: string }[] = [
  { name: "Resume Desk", active: true },
  { name: "Pipeline", active: true },
  { name: "Offers", active: true, href: "/offers" },
  { name: "Rejected", active: false },
  { name: "Onboarding", active: false },
  { name: "Headcount", active: false },
  { name: "Employees", active: false },
  { name: "Exits", active: false },
  { name: "Attendance", active: false },
  { name: "MIS", active: false },
];

export default function ResumeDeskDashboard() {
  const router = useRouter();
  const {
    user,
    session,
    profile,
    loading: authLoading,
    logout,
    changePassword,
    isDeveloper,
    isSuperAdmin,
    isAdmin,
    canAccessClient,
    canAccessModule,
    refreshProfile,
  } = useAuth();

  // Route protection
  useEffect(() => {
    if (!authLoading) {
      if (!user) {
        router.push("/login");
      } else if (profile?.must_change_password) {
        router.push("/login");
      }
    }
  }, [authLoading, user, profile, router]);

  // Team Management & User Profile state
  const [teamModalOpen, setTeamModalOpen] = useState(false);
  const [userDropdownOpen, setUserDropdownOpen] = useState(false);

  // Change Password state
  const [changePasswordModalOpen, setChangePasswordModalOpen] = useState(false);
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showNewPassword, setShowNewPassword] = useState(false);
  const [pwdError, setPwdError] = useState<string | null>(null);
  const [pwdSuccess, setPwdSuccess] = useState(false);
  const [pwdSubmitting, setPwdSubmitting] = useState(false);

  const handleUpdatePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setPwdError(null);

    if (newPassword.length < 6) {
      setPwdError("New password must be at least 6 characters.");
      return;
    }

    if (newPassword !== confirmPassword) {
      setPwdError("Passwords do not match.");
      return;
    }

    setPwdSubmitting(true);
    try {
      const res = await changePassword(newPassword);
      if (res.error) {
        setPwdError(res.error);
        setPwdSubmitting(false);
        return;
      }

      setPwdSuccess(true);
      setTimeout(() => {
        setPwdSuccess(false);
        setNewPassword("");
        setConfirmPassword("");
        setChangePasswordModalOpen(false);
      }, 1400);
    } catch (err: any) {
      setPwdError(err.message || "Failed to update password.");
    } finally {
      setPwdSubmitting(false);
    }
  };

  // Navigation & View state
  const [activeTab, setActiveTab] = useState("Resume Desk");
  useEffect(() => {
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      if (params.get("tab") === "pipeline") {
        setActiveTab("Pipeline");
      }
    }
  }, []);
  const [moduleDropdownOpen, setModuleDropdownOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);

  // Filters state
  const [selectedClientId, setSelectedClientId] = useState<string | null>(null);
  const [selectedSiteId, setSelectedSiteId] = useState<string | null>(null);
  const [selectedRole, setSelectedRole] = useState<string | null>(null);
  const [expandedClients, setExpandedClients] = useState<Record<string, boolean>>({});
  const [expandedSites, setExpandedSites] = useState<Record<string, boolean>>({});
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("All");
  const [statusMenuLocation, setStatusMenuLocation] = useState<"toolbar" | "header" | null>(null);

  useEffect(() => {
    if (!statusMenuLocation) return;
    const close = () => setStatusMenuLocation(null);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    window.addEventListener("click", close);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("click", close);
      window.removeEventListener("keydown", onKey);
    };
  }, [statusMenuLocation]);

  // Pagination & Sorting state
  const [page, setPage] = useState(1);
  const [limit, setLimit] = useState(10);
  const [sortBy, setSortBy] = useState("created_at");
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">("desc");

  // Sort handler
  const handleSort = (column: string) => {
    if (sortBy === column) {
      setSortOrder((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortBy(column);
      setSortOrder("asc");
    }
    setPage(1);
  };

  // Selection state
  const [selectedCandidates, setSelectedCandidates] = useState<Record<string, boolean>>({});

  // Resizable Sidebar & Excel-style Resizable Table Columns state
  const [sidebarWidth, setSidebarWidth] = useState(280);
  const [isResizingSidebar, setIsResizingSidebar] = useState(false);
  const [colWidths, setColWidths] = useState<Record<string, number>>({
    checkbox: 40,
    name: 300,
    phone: 190,
    location: 120,
    email: 200,
    status: 195,
    comments: 145,
    added: 125,
  });

  const startSidebarResize = (e: React.MouseEvent) => {
    e.preventDefault();
    setIsResizingSidebar(true);
    const startX = e.clientX;
    const startWidth = sidebarWidth;
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";

    const onMouseMove = (moveEvent: MouseEvent) => {
      const nextWidth = Math.min(520, Math.max(180, startWidth + (moveEvent.clientX - startX)));
      setSidebarWidth(nextWidth);
    };

    const onMouseUp = () => {
      setIsResizingSidebar(false);
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };

    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
  };

  const startColResize = (colKey: string, e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    const startX = e.clientX;
    const startWidth = colWidths[colKey] || 150;
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";

    const onMouseMove = (moveEvent: MouseEvent) => {
      const nextWidth = Math.min(700, Math.max(70, startWidth + (moveEvent.clientX - startX)));
      setColWidths((prev) => ({ ...prev, [colKey]: nextWidth }));
    };

    const onMouseUp = () => {
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };

    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
  };

  // Data state
  const [clientTree, setClientTree] = useState<ClientItem[]>(() => {
    if (typeof window !== "undefined") {
      try {
        const cached = sessionStorage.getItem("atbiz_cached_tree");
        if (cached) return JSON.parse(cached);
      } catch {}
    }
    return [];
  });

  // Filter client tree based on user permissions
  const filteredClientTree = useMemo(() => {
    if (isAdmin) return clientTree;
    return clientTree.filter((client) => canAccessClient(client.id));
  }, [clientTree, isAdmin, canAccessClient]);

  // Clients list for Team Management
  const allClientsList = useMemo(() => {
    return clientTree.map((c) => ({ id: c.id, name: c.name }));
  }, [clientTree]);

  const [totalCount, setTotalCount] = useState<number>(() => {
    if (typeof window !== "undefined") {
      try {
        const cached = sessionStorage.getItem("atbiz_cached_total_count");
        if (cached) return Number(cached);
      } catch {}
    }
    return 0;
  });

  const [candidates, setCandidates] = useState<Candidate[]>(() => {
    if (typeof window !== "undefined") {
      try {
        const cached = sessionStorage.getItem("atbiz_cached_candidates");
        if (cached) return JSON.parse(cached);
      } catch {}
    }
    return [];
  });

  const [candidatesCount, setCandidatesCount] = useState<number>(() => {
    if (typeof window !== "undefined") {
      try {
        const cached = sessionStorage.getItem("atbiz_cached_candidates_count");
        if (cached) return Number(cached);
      } catch {}
    }
    return 0;
  });
  const [syncStatus, setSyncStatus] = useState<SyncStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [syncNotice, setSyncNotice] = useState<string | null>(null);
  const [driveChanges, setDriveChanges] = useState<
    { id: string; event_type: "added" | "edited" | "deleted"; file_name?: string; candidate_id?: string | null; created_at: string }[]
  >([]);

  // Modals & Drawers
  const [activeCandidate, setActiveCandidate] = useState<Candidate | null>(null);
  const [candidateDuplicates, setCandidateDuplicates] = useState<DuplicateAuditEvent[]>([]);
  const [loadingCandidateDuplicates, setLoadingCandidateDuplicates] = useState(false);
  const [expandedDuplicateId, setExpandedDuplicateId] = useState<string | null>(null);
  const [showDuplicateAuditModal, setShowDuplicateAuditModal] = useState(false);
  const [duplicateAuditEvents, setDuplicateAuditEvents] = useState<DuplicateAuditEvent[]>([]);
  const [loadingDuplicateAudit, setLoadingDuplicateAudit] = useState(false);
  const [showSyncedFilesModal, setShowSyncedFilesModal] = useState(false);
  const [loadingSyncedFiles, setLoadingSyncedFiles] = useState(false);
  const [syncedFiles, setSyncedFiles] = useState<{
    id: string;
    candidate_id?: string | null;
    candidate_name: string;
    phone?: string | null;
    email?: string | null;
    file_name?: string | null;
    folder_path?: string | null;
    role_name?: string | null;
    client_name?: string | null;
    site_name?: string | null;
    created_at?: string | null;
    updated_at?: string | null;
  }[]>([]);
  const [duplicateTypeFilter, setDuplicateTypeFilter] = useState<string>("all");
  const [statusHistory, setStatusHistory] = useState<StatusHistoryEntry[]>([]);
  const [loadingStatusHistory, setLoadingStatusHistory] = useState(false);
  const [notesModalCandidate, setNotesModalCandidate] = useState<Candidate | null>(null);
  const [editingCandidate, setEditingCandidate] = useState<Candidate | null>(null);
  const [editForm, setEditForm] = useState({
    first_name: "",
    last_name: "",
    phone: "",
    email: "",
    location: "",
    dob: "",
    last_qualification: "",
    experience_years: "",
  });
  const [editSaving, setEditSaving] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [noticeDialog, setNoticeDialog] = useState<{
    open: boolean;
    title: string;
    message: string;
    variant: "warning" | "danger" | "primary";
  }>({ open: false, title: "", message: "", variant: "warning" });
  const [aiScreeningCandidates, setAiScreeningCandidates] = useState<Candidate[] | null>(null);
  const [screeningReport, setScreeningReport] = useState<any | null>(null);
  const [screeningReportLoading, setScreeningReportLoading] = useState(false);
  const [screeningReportError, setScreeningReportError] = useState<string | null>(null);
  const [generatedReport, setGeneratedReport] = useState<{
    application_id?: string;
    report_status: string;
    report_generated_at?: string | null;
    report_data?: ScreeningReportData | null;
    report_error?: string | null;
  } | null>(null);
  const [generatedReportLoading, setGeneratedReportLoading] = useState(false);
  const [showFullReportModal, setShowFullReportModal] = useState(false);
  const [downloadingReportPdf, setDownloadingReportPdf] = useState(false);
  const [newNoteText, setNewNoteText] = useState("");
  const [isSubmittingNote, setIsSubmittingNote] = useState(false);

  // Live Speech Recognition / Voice Dictation State (Web Speech API)
  const [isRecordingNote, setIsRecordingNote] = useState(false);
  const [speechError, setSpeechError] = useState<string | null>(null);
  const recognitionRef = React.useRef<any>(null);

  const fetchScreeningReport = async (candidateId: string) => {
    if (screeningReportLoading) return;
    setScreeningReportLoading(true);
    setScreeningReportError(null);
    try {
      const headers: Record<string, string> = {};
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      const res = await fetch(`/api/screening/candidates/${candidateId}/report`, { headers });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `Failed to load AI report (${res.status})`);
      }
      const data = await res.json();
      setScreeningReport(data);

      if (data?.application_id) {
        setGeneratedReportLoading(true);
        try {
          const repRes = await fetch(`/api/screening/applications/${data.application_id}/report`, { headers });
          if (repRes.ok) {
            const repData = await repRes.json();
            setGeneratedReport(repData);
          } else {
            setGeneratedReport(null);
          }
        } catch {
          setGeneratedReport(null);
        } finally {
          setGeneratedReportLoading(false);
        }
      } else {
        setGeneratedReport(null);
      }
    } catch (err: any) {
      setScreeningReportError(err.message || "Failed to load AI screening report");
    } finally {
      setScreeningReportLoading(false);
    }
  };

  const handleDownloadReportPdf = async () => {
    const appId = generatedReport?.application_id || screeningReport?.application_id;
    if (!appId) return;
    setDownloadingReportPdf(true);
    try {
      const headers: Record<string, string> = {};
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      const res = await fetch(`/api/screening/applications/${appId}/report/pdf`, { headers });
      if (!res.ok) throw new Error("Failed to download report PDF");
      const blob = await res.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const candidateFullName = [activeCandidate?.first_name, activeCandidate?.last_name].filter(Boolean).join("_");
      const rawName = generatedReport?.report_data?.candidate?.name || candidateFullName || "Candidate";
      const safeName = rawName.replace(/[^a-zA-Z0-9_-]/g, "_");
      a.download = `${safeName}_Screening_Report.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      console.error(err);
    } finally {
      setDownloadingReportPdf(false);
    }
  };

  useEffect(() => {
    if (activeCandidate?.id) {
      fetchScreeningReport(activeCandidate.id);
    } else {
      setScreeningReport(null);
      setScreeningReportError(null);
      setGeneratedReport(null);
      setShowFullReportModal(false);
    }
  }, [activeCandidate?.id]);

  // Pipeline Drag & Drop State
  const [draggedCandidateId, setDraggedCandidateId] = useState<string | null>(null);
  const [dragOverCol, setDragOverCol] = useState<string | null>(null);

  // 1. Fetch Hierarchy Tree & Sync Status
  const fetchMetaAndStatus = async () => {
    try {
      const headers: Record<string, string> = {};
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      const tenantQuery = isDeveloper && profile?.tenant_id ? `?tenant_id=${encodeURIComponent(profile.tenant_id)}` : "";
      const [treeRes, statusRes] = await Promise.all([
        fetch(`${API_BASE}/api/candidates/meta/tree${tenantQuery}`, { headers }),
        fetch(`${API_BASE}/api/ingest/status${tenantQuery}`, { headers }),
      ]);
      if (treeRes.ok) {
        const treeData = await treeRes.json();
        const tree = treeData.tree || [];
        const count = treeData.total_count || 0;
        setClientTree(tree);
        setTotalCount(count);
        try {
          sessionStorage.setItem("atbiz_cached_tree", JSON.stringify(tree));
          sessionStorage.setItem("atbiz_cached_total_count", String(count));
        } catch {}

        // Auto-clean any selected folder that was deleted in Drive
        setSelectedClientId((prevClient) => {
          if (prevClient && !(treeData.tree || []).some((c: ClientItem) => c.id === prevClient)) {
            setSelectedSiteId(null);
            setSelectedRole(null);
            return null;
          }
          return prevClient;
        });
        setSelectedSiteId((prevSite) => {
          if (!prevSite) return null;
          const currentClient = (treeData.tree || []).find((c: ClientItem) =>
            c.sites?.some((s: SiteItem) => s.id === prevSite)
          );
          if (!currentClient) {
            setSelectedRole(null);
            return null;
          }
          return prevSite;
        });
        setSelectedRole((prevRole) => {
          if (!prevRole) return null;
          let roleStillExists = false;
          (treeData.tree || []).forEach((c: ClientItem) => {
            (c.sites || []).forEach((s: SiteItem) => {
              if (s.roles?.some((r: RoleItem) => r.name === prevRole)) {
                roleStillExists = true;
              }
            });
          });
          return roleStillExists ? prevRole : null;
        });

        // Auto-expand all clients and sites initially
        const expClients: Record<string, boolean> = {};
        const expSites: Record<string, boolean> = {};
        (treeData.tree || []).forEach((c: ClientItem) => {
          expClients[c.id] = true;
          (c.sites || []).forEach((s: SiteItem) => {
            expSites[s.id] = true;
          });
        });
        setExpandedClients(expClients);
        setExpandedSites(expSites);
      }
      if (statusRes.ok) {
        const statusData = await statusRes.json();
        setSyncStatus(statusData);
      }
    } catch (err) {
      console.error("Error fetching metadata:", err);
    }
  };

  // 2. Fetch Candidates with active filters (Silent background revalidation if data already present)
  const fetchCandidates = async () => {
    // Only show full loading spinner/skeleton if candidates are not yet rendered
    if (candidates.length === 0) {
      setLoading(true);
    }
    try {
      const isPipeline = activeTab === "Pipeline";
      const params = new URLSearchParams({
        page: isPipeline ? "1" : String(page),
        limit: isPipeline ? "250" : String(limit),
        sort_by: sortBy,
        sort_order: sortOrder,
      });
      if (selectedClientId) params.append("client_id", selectedClientId);
      if (selectedSiteId) params.append("site_id", selectedSiteId);
      if (selectedRole) params.append("role", selectedRole);
      if (statusFilter && statusFilter !== "All") params.append("status", statusFilter);
      if (searchQuery.trim()) params.append("search", searchQuery.trim());
      if (isDeveloper && profile?.tenant_id) params.append("tenant_id", profile.tenant_id);

      const headers: Record<string, string> = {};
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      const res = await fetch(`${API_BASE}/api/candidates?${params.toString()}`, { headers });
      if (res.ok) {
        const data = await res.json();
        const candList = data.data || [];
        const candCount = data.count || 0;
        setCandidates(candList);
        setCandidatesCount(candCount);

        // Cache initial view in sessionStorage for instant loads
        try {
          if (!selectedClientId && !selectedSiteId && !selectedRole && statusFilter === "All" && !searchQuery.trim() && page === 1 && !isPipeline) {
            sessionStorage.setItem("atbiz_cached_candidates", JSON.stringify(candList));
            sessionStorage.setItem("atbiz_cached_candidates_count", String(candCount));
          }
        } catch {}
      }
    } catch (err) {
      console.error("Error fetching candidates:", err);
    } finally {
      setLoading(false);
    }
  };

  // Fetch full status change history when candidate detail modal opens
  useEffect(() => {
    if (!activeCandidate?.id) {
      setStatusHistory([]);
      return;
    }
    let cancelled = false;
    const loadHistory = async () => {
      setLoadingStatusHistory(true);
      try {
        const headers: Record<string, string> = {};
        if (session?.access_token) {
          headers["Authorization"] = `Bearer ${session.access_token}`;
        }
        if (isDeveloper && profile?.tenant_id) {
          headers["X-Tenant-Id"] = profile.tenant_id;
        }
        const [histRes, dupRes] = await Promise.all([
          fetch(`${API_BASE}/api/candidates/${activeCandidate.id}/status-history`, { headers }),
          fetch(`${API_BASE}/api/ingest/duplicates?candidate_id=${activeCandidate.id}&limit=25`, { headers }),
        ]);
        if (histRes.ok && !cancelled) {
          const data = await histRes.json();
          setStatusHistory(data.history || []);
        }
        if (dupRes.ok && !cancelled) {
          const dupData = await dupRes.json();
          const evs: DuplicateAuditEvent[] = dupData.events || [];
          setCandidateDuplicates(evs);
          setExpandedDuplicateId(evs[0]?.id || null);
        }
      } catch (err) {
        console.error("Error fetching status history:", err);
      } finally {
        if (!cancelled) {
          setLoadingStatusHistory(false);
          setLoadingCandidateDuplicates(false);
        }
      }
    };
    setCandidateDuplicates([]);
    setLoadingCandidateDuplicates(true);
    loadHistory();
    return () => {
      cancelled = true;
    };
  }, [activeCandidate?.id, session?.access_token]);

  const getUnverifiedOcrEmail = (c?: Candidate | null): string | null => {
    if (!c || c.email) return null;
    const emailFt = c.extracted_attributes?.field_tracking?.email;
    if (emailFt?.validation_status === "unverified" && emailFt?.normalized_value) {
      return String(emailFt.normalized_value);
    }
    return null;
  };

  // 3. Update Status Handler
  const openEditModal = (candidate: Candidate) => {
    const unverifiedEmail = getUnverifiedOcrEmail(candidate);
    setEditingCandidate(candidate);
    setEditForm({
      first_name: candidate.first_name || "",
      last_name: candidate.last_name || "",
      phone: candidate.phone === "+91-0000000000" ? "" : (candidate.phone || ""),
      email: candidate.email || unverifiedEmail || "",
      location: candidate.location || "",
      dob: candidate.dob || "",
      last_qualification: candidate.last_qualification || "",
      experience_years:
        candidate.experience_years !== undefined && candidate.experience_years !== null
          ? String(candidate.experience_years)
          : "",
    });
    setEditError(null);
  };

  const handleConfirmUnverifiedEmail = async (candidate: Candidate, emailToConfirm: string) => {
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      if (isDeveloper && profile?.tenant_id) {
        headers["X-Tenant-Id"] = profile.tenant_id;
      }
      const tenantQuery =
        isDeveloper && profile?.tenant_id ? `?tenant_id=${encodeURIComponent(profile.tenant_id)}` : "";
      const res = await fetch(`${API_BASE}/api/candidates/${candidate.id}${tenantQuery}`, {
        method: "PATCH",
        headers,
        body: JSON.stringify({ email: emailToConfirm.trim() }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data?.detail || "Failed to confirm email");
      }
      const updated = data?.candidate || {};
      const patchLocal = (c: Candidate): Candidate =>
        c.id === candidate.id
          ? {
              ...c,
              email: updated.email ?? emailToConfirm.trim(),
              extracted_attributes: updated.extracted_attributes ?? c.extracted_attributes,
            }
          : c;
      setCandidates((prev) => prev.map(patchLocal));
      setActiveCandidate((prev) => (prev ? patchLocal(prev) : null));
      const dups = data?.duplicate_email_candidates || [];
      if (dups.length > 0) {
        setNoticeDialog({
          open: true,
          title: "Duplicate Email Detected",
          message: `Email saved, but ${dups.length} existing candidate(s) already have ${emailToConfirm} (${dups.map((d: any) => d.name || d.id).join(", ")}).\n\nRecords were not merged automatically.`,
          variant: "warning",
        });
      }
    } catch (err: any) {
      setNoticeDialog({
        open: true,
        title: "Failed to Confirm Email",
        message: err?.message || "Failed to confirm email.",
        variant: "danger",
      });
    }
  };

  const handleSaveCandidateEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingCandidate) return;
    if (!editForm.first_name.trim()) {
      setEditError("First name is required.");
      return;
    }

    setEditSaving(true);
    setEditError(null);
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      if (isDeveloper && profile?.tenant_id) {
        headers["X-Tenant-Id"] = profile.tenant_id;
      }
      const tenantQuery =
        isDeveloper && profile?.tenant_id ? `?tenant_id=${encodeURIComponent(profile.tenant_id)}` : "";

      const payload: Record<string, any> = {
        first_name: editForm.first_name.trim(),
        last_name: editForm.last_name.trim(),
        phone: editForm.phone.trim(),
        email: editForm.email.trim(),
        location: editForm.location.trim(),
        dob: editForm.dob.trim(),
        last_qualification: editForm.last_qualification.trim(),
        experience_years: editForm.experience_years.trim() === "" ? null : Number(editForm.experience_years),
      };

      const res = await fetch(`${API_BASE}/api/candidates/${editingCandidate.id}${tenantQuery}`, {
        method: "PATCH",
        headers,
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data?.detail || "Failed to update candidate");
      }

      const updated = data?.candidate || {};
      const patchLocal = (c: Candidate): Candidate =>
        c.id === editingCandidate.id
          ? {
              ...c,
              first_name: updated.first_name ?? payload.first_name,
              last_name: updated.last_name ?? (payload.last_name || undefined),
              phone: updated.phone ?? (payload.phone || "+91-0000000000"),
              email: updated.email ?? (payload.email || undefined),
              extracted_attributes: updated.extracted_attributes ?? c.extracted_attributes,
              location: updated.location ?? (payload.location || undefined),
              dob: updated.dob ?? (payload.dob || undefined),
              last_qualification: updated.last_qualification ?? (payload.last_qualification || undefined),
              experience_years: updated.experience_years ?? payload.experience_years ?? undefined,
            }
          : c;

      setCandidates((prev) => prev.map(patchLocal));
      setActiveCandidate((prev) => (prev ? patchLocal(prev) : null));
      setEditingCandidate(null);
      const dups = data?.duplicate_email_candidates || [];
      if (dups.length > 0) {
        setNoticeDialog({
          open: true,
          title: "Duplicate Email Detected",
          message: `Saved, but ${dups.length} existing candidate(s) already use this email (${dups.map((d: any) => d.name || d.id).join(", ")}).\n\nRecords were not merged automatically.`,
          variant: "warning",
        });
      }
    } catch (err: any) {
      setEditError(err?.message || "Failed to update candidate");
    } finally {
      setEditSaving(false);
    }
  };

  const handleUpdateStatus = async (candidateId: string, newStatus: string) => {
    const existingCandidate =
      candidates.find((c) => c.id === candidateId) ||
      (activeCandidate?.id === candidateId ? activeCandidate : undefined);

    // Optimistic UI update
    setCandidates((prev) =>
      prev.map((c) => (c.id === candidateId ? { ...c, display_status: newStatus } : c))
    );
    if (activeCandidate && activeCandidate.id === candidateId) {
      setActiveCandidate((prev) => (prev ? { ...prev, display_status: newStatus } : null));
    }

    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      if (isDeveloper && profile?.tenant_id) {
        headers["X-Tenant-Id"] = profile.tenant_id;
      }
      const tenantQuery =
        isDeveloper && profile?.tenant_id ? `?tenant_id=${encodeURIComponent(profile.tenant_id)}` : "";
      const res = await fetch(`${API_BASE}/api/candidates/${candidateId}/status${tenantQuery}`, {
        method: "PATCH",
        headers,
        body: JSON.stringify({
          status: newStatus,
          application_id: existingCandidate?.application_id || undefined,
        }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        console.error("Failed to update status on server:", res.status, errBody?.detail || res.statusText);
        fetchCandidates();
        return;
      }
      const data = await res.json();
      if (data.last_status_change) {
        const change: StatusHistoryEntry = data.last_status_change;
        setCandidates((prev) =>
          prev.map((c) =>
            c.id === candidateId
              ? { ...c, display_status: newStatus, last_status_change: change }
              : c
          )
        );
        if (activeCandidate && activeCandidate.id === candidateId) {
          setActiveCandidate((prev) =>
            prev ? { ...prev, display_status: newStatus, last_status_change: change } : null
          );
          setStatusHistory((prev) => [change, ...prev]);
        }
      }
    } catch (err) {
      console.error("Error updating status:", err);
      fetchCandidates();
    }
  };

  // 4. Add Note Handler
  const handleAddNote = async (candidateId: string) => {
    if (!newNoteText.trim()) return;
    setIsSubmittingNote(true);
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      if (isDeveloper && profile?.tenant_id) {
        headers["X-Tenant-Id"] = profile.tenant_id;
      }
      const res = await fetch(`${API_BASE}/api/candidates/${candidateId}/notes`, {
        method: "POST",
        headers,
        body: JSON.stringify({ text: newNoteText.trim(), author: "Recruiter" }),
      });
      if (res.ok) {
        const data = await res.json();
        setNewNoteText("");
        // Update local candidates
        setCandidates((prev) =>
          prev.map((c) =>
            c.id === candidateId
              ? { ...c, notes: data.notes, comments_count: data.comments_count }
              : c
          )
        );
        if (notesModalCandidate && notesModalCandidate.id === candidateId) {
          setNotesModalCandidate((prev) =>
            prev ? { ...prev, notes: data.notes, comments_count: data.comments_count } : null
          );
        }
        if (activeCandidate && activeCandidate.id === candidateId) {
          setActiveCandidate((prev) =>
            prev ? { ...prev, notes: data.notes, comments_count: data.comments_count } : null
          );
        }
      }
    } catch (err) {
      console.error("Error adding note:", err);
    } finally {
      setIsSubmittingNote(false);
    }
  };

  // Voice recording & Live Transcription methods (Web Speech API)
  const startVoiceRecording = () => {
    if (typeof window === "undefined") return;
    const SpeechRecognition =
      (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;

    if (!SpeechRecognition) {
      setSpeechError(
        "Speech recognition is not supported in this browser. Please use Google Chrome or Microsoft Edge."
      );
      return;
    }

    setSpeechError(null);

    try {
      const recognition = new SpeechRecognition();
      recognition.lang = "en-IN"; // English (India) with support for Indian accents
      recognition.continuous = true;
      recognition.interimResults = true;

      recognition.onstart = () => {
        setIsRecordingNote(true);
      };

      recognition.onresult = (event: any) => {
        let transcript = "";
        for (let i = 0; i < event.results.length; i++) {
          transcript += event.results[i][0].transcript;
        }
        setNewNoteText(transcript);
      };

      recognition.onerror = (event: any) => {
        console.warn("Speech recognition notice:", event.error);
        if (event.error === "not-allowed") {
          setSpeechError("Microphone access was denied. Please allow microphone permissions in your browser.");
        } else if (event.error === "network") {
          setSpeechError("Network error during voice recognition. Check your connection.");
        } else if (event.error !== "no-speech") {
          setSpeechError(`Voice error: ${event.error}`);
        }
        setIsRecordingNote(false);
      };

      recognition.onend = () => {
        setIsRecordingNote(false);
      };

      recognitionRef.current = recognition;
      recognition.start();
    } catch (err: any) {
      console.error("Failed to start voice recognition:", err);
      setSpeechError(err.message || "Could not activate microphone.");
      setIsRecordingNote(false);
    }
  };

  const stopVoiceRecording = () => {
    if (recognitionRef.current) {
      try {
        recognitionRef.current.stop();
      } catch (e) {
        // Ignore
      }
      recognitionRef.current = null;
    }
    setIsRecordingNote(false);
  };

  const toggleVoiceRecording = () => {
    if (isRecordingNote) {
      stopVoiceRecording();
    } else {
      startVoiceRecording();
    }
  };

  // Stop recording when notes modal closes
  useEffect(() => {
    if (!notesModalCandidate && isRecordingNote) {
      stopVoiceRecording();
    }
    setSpeechError(null);
  }, [notesModalCandidate]);

  // 5. Trigger manual Google Drive sync
  const handleTriggerSync = async (force: boolean = false) => {
    setSyncing(true);
    setSyncNotice(null);

    const pollUntilDone = (initialNotice: string) => {
      setSyncNotice(initialNotice);
      let checks = 0;
      const interval = setInterval(async () => {
        checks++;
        try {
          const headers: Record<string, string> = {};
          if (session?.access_token) {
            headers["Authorization"] = `Bearer ${session.access_token}`;
          }
          const statusRes = await fetch(`${API_BASE}/api/ingest/status`, { headers });
          if (statusRes.ok) {
            const data = await statusRes.json();
            setSyncStatus(data);
            if (!data.is_syncing || checks >= 90) {
              clearInterval(interval);
              setSyncing(false);
              setSyncNotice(null);
              await fetchMetaAndStatus();
              await fetchCandidates();
            }
          }
        } catch {
          if (checks >= 90) {
            clearInterval(interval);
            setSyncing(false);
            setSyncNotice(null);
            await fetchMetaAndStatus();
            await fetchCandidates();
          }
        }
      }, 2000);
    };

    try {
      const headers: Record<string, string> = {};
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      const syncParams = new URLSearchParams();
      if (force) syncParams.append("force", "true");
      if (isDeveloper && profile?.tenant_id) syncParams.append("tenant_id", profile.tenant_id);
      const qs = syncParams.toString();
      const url = qs ? `${API_BASE}/api/ingest/sync?${qs}` : `${API_BASE}/api/ingest/sync`;
      const res = await fetch(url, { method: "POST", headers });
      if (res.status === 409) {
        pollUntilDone("Sync already active in background. Syncing Google Drive resumes and folder structure...");
        return;
      }
      if (res.ok) {
        pollUntilDone("Sync started! Scanning Drive folders for changes and removing deleted files...");
      } else {
        const err = await res.json().catch(() => ({}));
        setSyncNotice(err.detail || "Sync could not be started.");
        setSyncing(false);
        setTimeout(() => setSyncNotice(null), 5000);
      }
    } catch (err) {
      console.error("Error triggering sync:", err);
      setSyncing(false);
    }
  };

  useEffect(() => {
    if (!authLoading && user && (isAdmin || canAccessModule("resume_desk") || canAccessModule("pipeline"))) {
      fetchMetaAndStatus();
    }
  }, [authLoading, user, isAdmin, profile?.tenant_id]);

  const fetchDriveChanges = async () => {
    try {
      const headers: Record<string, string> = {};
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      const res = await fetch(`${API_BASE}/api/ingest/changes?only_unacked=true&limit=25`, { headers });
      if (res.ok) {
        const data = await res.json();
        setDriveChanges(data.events || []);
      }
    } catch {
      // Ignore transient polling errors
    }
  };

  const handleAcknowledgeChanges = async (refreshData: boolean) => {
    try {
      const headers: Record<string, string> = {};
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      await fetch(`${API_BASE}/api/ingest/changes/ack`, { method: "POST", headers });
      setDriveChanges([]);
      if (refreshData) {
        await fetchMetaAndStatus();
        await fetchCandidates();
      }
    } catch {
      setDriveChanges([]);
    }
  };

  // Drive Change Events Flagging (Supabase Realtime + 30s fallback poll)
  useEffect(() => {
    if (authLoading || !user || !(isAdmin || canAccessModule("resume_desk") || canAccessModule("pipeline"))) {
      return;
    }
    fetchDriveChanges();

    const channel = supabase
      .channel("drive-change-events-live")
      .on(
        "postgres_changes",
        { event: "INSERT", schema: "public", table: "drive_change_events" },
        (payload: any) => {
          const newEv = payload?.new;
          if (newEv && newEv.id) {
            setDriveChanges((prev) => [newEv, ...prev.filter((e) => e.id !== newEv.id)].slice(0, 25));
            fetchMetaAndStatus();
          }
        }
      )
      .subscribe();

    const fallbackInterval = setInterval(fetchDriveChanges, 30_000);
    return () => {
      clearInterval(fallbackInterval);
      supabase.removeChannel(channel);
    };
  }, [authLoading, user, isAdmin]);

  useEffect(() => {
    if (!authLoading && user && (isAdmin || canAccessModule("resume_desk") || canAccessModule("pipeline"))) {
      fetchCandidates();
    }
  }, [authLoading, user, isAdmin, profile?.tenant_id, selectedClientId, selectedSiteId, selectedRole, statusFilter, searchQuery, page, limit, sortBy, sortOrder, activeTab]);

  // Helper to determine the job role for which a candidate has applied
  const getCandidateJobRole = (c: Candidate): string => {
    if (c.contextual_role) return c.contextual_role;
    if (selectedClientId && c.locations_present && c.locations_present.length > 0) {
      const matchedRoles = Array.from(
        new Set(
          c.locations_present
            .filter((l) => l.client_id === selectedClientId)
            .map((l) => l.role_name?.trim())
            .filter(Boolean)
        )
      ) as string[];
      if (matchedRoles.length > 0) return matchedRoles.join(", ");
    }
    if (c.locations_present && c.locations_present.length > 0) {
      const roles = Array.from(
        new Set(c.locations_present.map((l) => l.role_name?.trim()).filter(Boolean))
      ) as string[];
      if (roles.length > 0) return roles.join(", ");
    }
    const pathParts = (c.drive_folder_path || "").replace(/^\/+/, "").split("/").filter(Boolean);
    if (pathParts.length >= 3 && pathParts[2]) {
      return pathParts[2].trim();
    }
    const attrs = c.extracted_attributes || {};
    const fallback = attrs.role || attrs.job_role || attrs.applied_role || attrs.position || selectedRole || "";
    return String(fallback).trim();
  };

  // Helper to determine the client company
  const getCandidateClient = (c: Candidate): string => {
    if (selectedClientId && c.locations_present && c.locations_present.length > 0) {
      const matched = c.locations_present.find((l) => l.client_id === selectedClientId);
      if (matched?.client_name) return matched.client_name;
    }
    if (c.locations_present && c.locations_present.length > 0) {
      const clients = Array.from(
        new Set(c.locations_present.map((l) => l.client_name?.trim()).filter(Boolean))
      ) as string[];
      if (clients.length > 0) return clients.join(", ");
    }
    const pathParts = (c.drive_folder_path || "").replace(/^\/+/, "").split("/").filter(Boolean);
    if (pathParts.length >= 1 && pathParts[0]) {
      return pathParts[0].trim();
    }
    return "";
  };

  // Helper to determine the site / location they were in or applied for
  const getCandidateAppliedLocation = (c: Candidate): string => {
    if (c.contextual_site) return c.contextual_site;
    if (selectedClientId && c.locations_present && c.locations_present.length > 0) {
      const matchedSites = Array.from(
        new Set(
          c.locations_present
            .filter((l) => l.client_id === selectedClientId)
            .map((l) => l.site_name?.trim())
            .filter(Boolean)
        )
      ) as string[];
      if (matchedSites.length > 0) return matchedSites.join(", ");
    }
    if (c.locations_present && c.locations_present.length > 0) {
      const sites = Array.from(
        new Set(c.locations_present.map((l) => l.site_name?.trim()).filter(Boolean))
      ) as string[];
      if (sites.length > 0) return sites.join(", ");
    }
    const pathParts = (c.drive_folder_path || "").replace(/^\/+/, "").split("/").filter(Boolean);
    if (pathParts.length >= 2 && pathParts[1]) {
      return pathParts[1].trim();
    }
    return c.location || "";
  };

  // Export current list to CSV
  const handleExportCSV = () => {
    const selectedCandidateList = candidates.filter((c) => selectedCandidates[c.id]);
    const exportCandidates = selectedCandidateList.length > 0 ? selectedCandidateList : candidates;
    if (!exportCandidates.length) return;

    const headers = [
      "Name",
      "Job Role",
      "Applied Location",
      "Client",
      "Candidate Location",
      "Phone",
      "Email",
      "Qualification",
      "Status",
      "Flags",
      "Folder Path",
      "Created At",
    ];

    const escapeCsv = (val: any) => `"${String(val ?? "").replace(/"/g, '""')}"`;

    const rows = exportCandidates.map((c) => {
      const role = getCandidateJobRole(c);
      const appliedLocation = getCandidateAppliedLocation(c);
      const client = getCandidateClient(c);
      const fullName = `${c.first_name || ""} ${c.last_name || ""}`.trim();
      return [
        escapeCsv(fullName),
        escapeCsv(role),
        escapeCsv(appliedLocation),
        escapeCsv(client),
        escapeCsv(c.location),
        escapeCsv(c.phone),
        escapeCsv(c.email),
        escapeCsv(c.last_qualification),
        escapeCsv(c.display_status || "New"),
        escapeCsv((c.flags || []).join(", ")),
        escapeCsv(c.drive_folder_path),
        escapeCsv(c.created_at),
      ];
    });

    // \uFEFF Byte Order Mark ensures Microsoft Excel displays UTF-8 characters correctly
    const csvContent = "\uFEFF" + [headers.join(","), ...rows.map((r) => r.join(","))].join("\r\n");
    const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.setAttribute("href", url);
    link.setAttribute("download", `candidates_${new Date().toISOString().slice(0, 10)}.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  // Format date helper
  const formatTime = (isoString?: string | null) => {
    if (!isoString) return "Never";
    try {
      const d = new Date(isoString);
      return d.toLocaleDateString("en-IN", {
        day: "numeric",
        month: "short",
        year: "numeric",
        hour: "numeric",
        minute: "numeric",
        hour12: true,
      });
    } catch {
      return isoString;
    }
  };

  // Toggle client accordion
  const toggleClientExpand = (clientId: string) => {
    setExpandedClients((prev) => ({
      ...prev,
      [clientId]: !prev[clientId],
    }));
  };

  // Select all checkboxes handler
  const handleSelectAll = (checked: boolean) => {
    const updated: Record<string, boolean> = {};
    if (checked) {
      candidates.forEach((c) => {
        updated[c.id] = true;
      });
    }
    setSelectedCandidates(updated);
  };

  const selectedCount = Object.values(selectedCandidates).filter(Boolean).length;
  const totalPages = Math.ceil(candidatesCount / limit) || 1;

  // Selected scope name
  const currentScopeName = useMemo(() => {
    if (selectedSiteId) {
      for (const client of clientTree) {
        const found = client.sites.find((s) => s.id === selectedSiteId);
        if (found) return `${client.name} — ${found.name}`;
      }
    }
    if (selectedClientId) {
      const found = clientTree.find((c) => c.id === selectedClientId);
      if (found) return found.name;
    }
    return "All companies";
  }, [selectedClientId, selectedSiteId, clientTree]);

  // Module permission check
  const hasResumeDeskAccess = isAdmin || canAccessModule("resume_desk");
  const hasPipelineAccess = isAdmin || canAccessModule("pipeline");
  const hasAnyModuleAccess =
    isAdmin ||
    hasResumeDeskAccess ||
    hasPipelineAccess ||
    ((profile?.assigned_modules?.length ?? 0) > 0);

  // Auto-switch to assigned module (e.g. Pipeline) if user has no Resume Desk access
  useEffect(() => {
    if (!authLoading && user) {
      if (!hasResumeDeskAccess && hasPipelineAccess && activeTab === "Resume Desk") {
        setActiveTab("Pipeline");
      }
    }
  }, [authLoading, user, hasResumeDeskAccess, hasPipelineAccess, activeTab]);

  // 1. Loading screen while authenticating
  if (authLoading) {
    return (
      <div className="flex h-screen w-full items-center justify-center bg-[#f8fafc]">
        <div className="flex flex-col items-center gap-3 text-center">
          <RefreshCw className="w-6 h-6 animate-spin text-slate-800" />
          <p className="text-xs font-semibold text-slate-700">Authenticating access to Resume Desk...</p>
        </div>
      </div>
    );
  }

  // 2. Unauthenticated check
  if (!user) {
    return (
      <div className="flex h-screen w-full items-center justify-center bg-[#f8fafc]">
        <div className="flex flex-col items-center gap-3 text-center">
          <RefreshCw className="w-5 h-5 animate-spin text-slate-400" />
          <p className="text-xs text-slate-500">Redirecting to login...</p>
        </div>
      </div>
    );
  }

  if (!hasAnyModuleAccess) {
    return (
      <div className="flex h-screen w-full items-center justify-center bg-[#f8fafc] p-4">
        <div className="max-w-md w-full bg-white border border-slate-200 rounded-2xl p-8 text-center shadow-xl">
          <div className="w-12 h-12 rounded-xl bg-amber-50 border border-amber-200 flex items-center justify-center mx-auto mb-4 text-amber-600">
            <ShieldCheck className="w-6 h-6" />
          </div>
          <h2 className="text-base font-bold text-slate-900">Workspace Access Required</h2>
          <p className="text-xs text-slate-600 mt-2 leading-relaxed">
            You are signed in as <strong>{user?.email}</strong>, but your organization administrator has not assigned any workspace modules (e.g. Hiring Pipeline, Resume Desk, Attendance) to your account yet.
          </p>
          <p className="text-[11px] text-slate-400 mt-2">
            Please ask your workspace administrator or HR Operations manager to assign you module permissions in <strong>Team Management</strong>.
          </p>
          <div className="mt-6 flex flex-col gap-2">
            <button
              onClick={() => router.push("/")}
              className="w-full bg-slate-900 hover:bg-black text-white font-semibold py-2 px-4 rounded-lg text-xs transition cursor-pointer"
            >
              Back to Welcome Page
            </button>
            <button
              onClick={() => logout()}
              className="w-full border border-slate-200 hover:bg-slate-50 text-slate-700 font-medium py-2 px-4 rounded-lg text-xs transition cursor-pointer"
            >
              Sign Out
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-[calc(100vh-33px)] w-full bg-[#f8fafc] text-slate-800 font-sans overflow-hidden">
      <AppHeader
        activeNav={activeTab === "Pipeline" ? "pipeline" : "resume_desk"}
        onSelectResumeDeskTab={(tab) => setActiveTab(tab)}
        fullWidth
      />
      <div className="flex flex-1 min-h-0 w-full overflow-hidden">
      {/* =========================================================================
          LEFT SIDEBAR: RESUME DESK HIERARCHY (Exact as Mockup)
      ========================================================================== */}
      <aside
        style={{ width: sidebarOpen ? `${sidebarWidth}px` : "0px" }}
        className={`${sidebarOpen ? "" : "-translate-x-full"
          } ${isResizingSidebar ? "" : "transition-all duration-300 ease-in-out"} border-r border-slate-200 bg-white flex flex-col flex-shrink-0 z-20 overflow-hidden shadow-xs`}
      >
        {/* Sidebar Header */}
        <div className="p-4 border-b border-slate-100 flex items-start justify-between">
          <div>
            <h1 className="font-bold text-base text-slate-900 tracking-tight">Resume Desk</h1>
            <p className="text-[11px] text-slate-400 mt-1 leading-snug">
              Tick a client for all its sites, or pick individual sites
            </p>
          </div>
          <button
            onClick={() => setSidebarOpen(false)}
            className="p-1 text-slate-400 hover:text-slate-600 hover:bg-slate-100 rounded-md transition-colors"
            title="Collapse Sidebar"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
        </div>

        {/* Tree Content */}
        <div className="flex-1 overflow-y-auto p-2 space-y-0.5 text-xs select-none">
          {/* All Companies Row (Pink highlight when active, as in mockup) */}
          <div
            onClick={() => {
              setSelectedClientId(null);
              setSelectedSiteId(null);
              setPage(1);
            }}
            className={`w-full flex items-center justify-between px-3 py-2 rounded-md cursor-pointer transition-colors ${selectedClientId === null && selectedSiteId === null
              ? "bg-[#fce7e7] text-[#991b1b] font-semibold"
              : "text-slate-700 hover:bg-slate-50 font-normal"
              }`}
          >
            <span>All companies</span>
            <span
              className={`text-xs ${selectedClientId === null && selectedSiteId === null
                ? "text-[#991b1b] font-semibold"
                : "text-slate-400 font-normal"
                }`}
            >
              {totalCount}
            </span>
          </div>

          {/* Client Rows */}
          {filteredClientTree.map((client) => {
            const isClientSelected = selectedClientId === client.id && selectedSiteId === null;
            const isExpanded = !!expandedClients[client.id];

            return (
              <div key={client.id} className="pt-0.5">
                {/* Client Row */}
                <div
                  className={`flex items-center justify-between px-2 py-1.5 rounded-md cursor-pointer transition-colors ${isClientSelected ? "bg-slate-100 font-semibold" : "hover:bg-slate-50 text-slate-700"
                    }`}
                >
                  <div className="flex items-center gap-1.5 flex-1 min-w-0">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        toggleClientExpand(client.id);
                      }}
                      className="p-0.5 hover:bg-slate-200 rounded text-slate-400"
                    >
                      {isExpanded ? (
                        <ChevronDown className="w-3.5 h-3.5" />
                      ) : (
                        <ChevronRight className="w-3.5 h-3.5" />
                      )}
                    </button>

                    <input
                      type="checkbox"
                      checked={selectedClientId === client.id}
                      onChange={() => {
                        if (selectedClientId === client.id) {
                          setSelectedClientId(null);
                          setSelectedSiteId(null);
                        } else {
                          setSelectedClientId(client.id);
                          setSelectedSiteId(null);
                        }
                        setPage(1);
                      }}
                      className="rounded border-slate-300 text-rose-500 focus:ring-rose-400 w-3.5 h-3.5 cursor-pointer"
                    />

                    <span
                      onClick={() => toggleClientExpand(client.id)}
                      className="truncate text-xs select-none"
                    >
                      {client.name}
                    </span>
                  </div>

                  <span className="text-[11px] text-slate-400 font-mono ml-2">{client.count}</span>
                </div>

                {/* Nested Sites */}
                {isExpanded && (
                  <div className="ml-5 pl-2 border-l border-slate-200 space-y-0.5 mt-0.5">
                    {client.sites.map((site) => {
                      const isSiteSelected = selectedSiteId === site.id;

                      return (
                        <div key={site.id} className="pt-0.5">
                          <div
                            onClick={() => {
                              setSelectedClientId(client.id);
                              if (isSiteSelected) {
                                setSelectedSiteId(null);
                                setSelectedRole(null);
                              } else {
                                setSelectedSiteId(site.id);
                                setSelectedRole(null);
                              }
                              setPage(1);
                            }}
                            className={`flex items-center justify-between px-2 py-1 rounded cursor-pointer text-xs transition-colors ${isSiteSelected && !selectedRole
                              ? "bg-[#fce7e7] text-[#991b1b] font-medium"
                              : "text-slate-600 hover:bg-slate-100"
                              }`}
                          >
                            <div className="flex items-center gap-2 truncate">
                              <input
                                type="checkbox"
                                checked={isSiteSelected}
                                onChange={() => { }}
                                className="rounded border-slate-300 text-rose-500 focus:ring-rose-400 w-3.5 h-3.5"
                              />
                              <span className="truncate text-[11px]">{site.name}</span>
                            </div>
                            <span className="text-[11px] text-slate-400 font-mono ml-2">
                              {site.count}
                            </span>
                          </div>

                          {/* Nested Positions / Roles under Site */}
                          {site.roles && site.roles.length > 0 && (
                            <div className="ml-4 pl-2 border-l border-slate-200 space-y-0.5 mt-0.5">
                              {site.roles.map((role) => {
                                const isRoleSelected =
                                  selectedSiteId === site.id && selectedRole === role.name;

                                return (
                                  <div
                                    key={role.name}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setSelectedClientId(client.id);
                                      setSelectedSiteId(site.id);
                                      setSelectedRole(isRoleSelected ? null : role.name);
                                      setPage(1);
                                    }}
                                    className={`flex items-center justify-between px-2 py-0.5 rounded cursor-pointer text-[11px] transition-colors ${isRoleSelected
                                      ? "bg-[#fee2e2] text-[#991b1b] font-semibold"
                                      : "text-slate-500 hover:bg-slate-100"
                                      }`}
                                  >
                                    <div className="flex items-center gap-1.5 truncate">
                                      <input
                                        type="checkbox"
                                        checked={isRoleSelected}
                                        onChange={() => { }}
                                        className="rounded border-slate-300 text-rose-500 focus:ring-rose-400 w-3 h-3"
                                      />
                                      <span className="truncate">{role.name}</span>
                                    </div>
                                    <span className="text-[10px] text-slate-400 font-mono ml-2">
                                      {role.count}
                                    </span>
                                  </div>
                                );
                              })}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {/* Sidebar Footer: "• Collapse Sidebar" */}
        <div className="p-3 border-t border-slate-100 bg-white">
          <button
            onClick={() => setSidebarOpen(false)}
            className="flex items-center gap-1.5 text-xs text-slate-500 hover:text-slate-800 transition-colors"
          >
            <span className="text-slate-400 font-bold">•</span>
            <span>Collapse Sidebar</span>
          </button>
        </div>
      </aside>

      {/* Draggable Sidebar Resize Handle */}
      {sidebarOpen && (
        <div
          onMouseDown={startSidebarResize}
          title="Drag to resize sidebar"
          className="w-1.5 -ml-0.5 cursor-col-resize hover:bg-rose-400/70 active:bg-rose-500 transition-colors z-30 flex-shrink-0 select-none"
        />
      )}

      {/* =========================================================================
          MAIN APPLICATION AREA
      ========================================================================== */}
      <div className="flex-1 flex flex-col min-w-0 overflow-hidden bg-white">
        {/* RESUME DESK TOOLBAR */}
        <div className="border-b border-slate-200 bg-white">
          <div className="px-6 py-2.5 bg-white flex items-center justify-between gap-4 flex-wrap">
            <div className="flex items-center gap-2.5 flex-1 min-w-[240px]">
              {!sidebarOpen && (
                <button
                  onClick={() => setSidebarOpen(true)}
                  className="px-2.5 py-1.5 text-xs bg-slate-100 hover:bg-slate-200 text-slate-700 rounded font-medium flex items-center gap-1.5 transition-colors shrink-0 cursor-pointer"
                >
                  <SlidersHorizontal className="w-3.5 h-3.5" />
                  <span>Filters</span>
                </button>
              )}

              {/* Search Input */}
              <div className="relative flex-1 max-w-sm">
                <Search className="w-4 h-4 absolute left-3 top-2.5 text-slate-400" />
                <input
                  type="text"
                  placeholder="Search name, phone, city"
                  value={searchQuery}
                  onChange={(e) => {
                    setSearchQuery(e.target.value);
                    setPage(1);
                  }}
                  className="w-full pl-9 pr-8 py-1.5 text-xs bg-white border border-slate-200 rounded text-slate-800 placeholder-slate-400 focus:outline-none focus:border-slate-400"
                />
                {searchQuery && (
                  <button
                    onClick={() => setSearchQuery("")}
                    className="absolute right-2.5 top-2.5 text-slate-400 hover:text-slate-600"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>

              {/* Manual Sync Button */}
              <button
                onClick={(e) => handleTriggerSync(e.shiftKey)}
                disabled={syncing}
                className="p-1.5 text-slate-500 hover:text-slate-800 hover:bg-slate-100 border border-slate-200 rounded transition-colors disabled:opacity-50 cursor-pointer shrink-0"
                title="Sync Google Drive Now (Shift+Click to force-unlock if stuck)"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${syncing ? "animate-spin text-rose-500" : ""}`} />
              </button>

              {syncNotice && (
                <span className="inline-flex items-center gap-1 text-[11px] font-medium text-blue-700 bg-blue-50 border border-blue-200 px-2 py-0.5 rounded-full animate-pulse">
                  <span>{syncNotice}</span>
                </span>
              )}
            </div>

            {/* Action Buttons: Offer template, Send offer letters, Export to Excel */}
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => router.push("/offers?tab=templates")}
                className={`px-3 py-1.5 text-xs font-medium border rounded shadow-2xs transition-colors cursor-pointer ${
                  selectedCount > 0
                    ? "bg-rose-600 hover:bg-rose-700 text-white border-rose-600"
                    : "border-slate-200 text-slate-700 bg-white hover:bg-slate-50"
                }`}
              >
                Offer template
              </button>

              <button
                type="button"
                onClick={() => {
                  const selectedIds = Object.keys(selectedCandidates).filter((id) => selectedCandidates[id]);
                  if (selectedIds.length === 1) {
                    router.push(`/offers?action=create&candidate_id=${selectedIds[0]}`);
                  } else {
                    router.push("/offers?action=create");
                  }
                }}
                className={`px-3.5 py-1.5 text-xs font-medium rounded shadow-2xs transition-colors cursor-pointer ${
                  selectedCount > 0
                    ? "bg-rose-600 hover:bg-rose-700 text-white ring-2 ring-rose-200"
                    : "bg-[#fca5a5] hover:bg-[#f87171] text-white"
                }`}
              >
                {selectedCount > 0 ? `Send offer letters (${selectedCount})` : "Send offer letters"}
              </button>

              <button
                onClick={handleExportCSV}
                className={`px-3 py-1.5 text-xs font-medium border rounded shadow-2xs transition-colors flex items-center gap-1.5 cursor-pointer ${
                  selectedCount > 0
                    ? "bg-rose-600 hover:bg-rose-700 text-white border-rose-600"
                    : "border-slate-200 text-slate-700 bg-white hover:bg-slate-50"
                }`}
              >
                <span>Export to Excel</span>
              </button>

              {selectedCount > 0 && (
                <button
                  type="button"
                  onClick={() =>
                    setAiScreeningCandidates(
                      candidates.filter((c) => selectedCandidates[c.id])
                    )
                  }
                  className="px-3 py-1.5 text-xs font-medium bg-rose-600 hover:bg-rose-700 text-white rounded shadow-2xs transition-colors cursor-pointer flex items-center gap-1.5"
                >
                  <Phone className="w-3.5 h-3.5" />
                  <span>AI Call ({selectedCount})</span>
                </button>
              )}
            </div>
          </div>
        </div>

        {/* CANDIDATES MAIN AREA (TABLE OR PIPELINE VIEW) */}
        <main className="flex-1 overflow-auto px-6 py-3 bg-white">
          {activeTab === "Pipeline" ? (
            /* PIPELINE KANBAN BOARD */
            <div className="flex flex-col h-full">
              {/* Pipeline Header Bar */}
              <div className="mb-3 flex items-center justify-between text-xs">
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-slate-800 flex items-center gap-1.5">
                    <Kanban className="w-4 h-4 text-blue-600" />
                    <span>Hiring Pipeline</span>
                  </span>
                  <span className="text-slate-400">•</span>
                  <span className="text-slate-500 font-medium">
                    {candidates.length} candidates in view
                  </span>
                  {(selectedClientId || selectedSiteId || selectedRole || searchQuery) && (
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedClientId(null);
                        setSelectedSiteId(null);
                        setSelectedRole(null);
                        setSearchQuery("");
                      }}
                      className="text-[11px] text-blue-600 hover:text-blue-800 font-medium ml-2 underline cursor-pointer"
                    >
                      Clear active filters
                    </button>
                  )}
                </div>

                <div className="text-[11px] text-slate-400 flex items-center gap-1">
                  <span>💡 Drag & drop candidate cards across columns to update their stage</span>
                </div>
              </div>

              {/* Kanban Columns (Horizontal Scroll) */}
              <div className="flex-1 overflow-x-auto pb-4">
                <div className="flex gap-3.5 min-w-max h-[calc(100vh-210px)]">
                  {STATUS_OPTIONS.map((col) => {
                    const colCandidates = candidates.filter(
                      (c) => (c.display_status || "New") === col.label
                    );
                    const isDragTarget = dragOverCol === col.label;

                    return (
                      <div
                        key={col.label}
                        onDragOver={(e) => {
                          e.preventDefault();
                          e.dataTransfer.dropEffect = "move";
                          if (dragOverCol !== col.label) {
                            setDragOverCol(col.label);
                          }
                        }}
                        onDragLeave={(e) => {
                          if (!e.currentTarget.contains(e.relatedTarget as Node)) {
                            setDragOverCol(null);
                          }
                        }}
                        onDrop={(e) => {
                          e.preventDefault();
                          setDragOverCol(null);
                          const candidateId = e.dataTransfer.getData("text/plain") || draggedCandidateId;
                          if (candidateId) {
                            handleUpdateStatus(candidateId, col.label);
                          }
                          setDraggedCandidateId(null);
                        }}
                        className={`w-[300px] flex flex-col rounded-xl border transition-all duration-150 ${isDragTarget
                            ? "bg-blue-50/70 border-blue-400 ring-2 ring-blue-300 ring-dashed shadow-md"
                            : "bg-slate-50/80 border-slate-200"
                          }`}
                      >
                        {/* Column Header */}
                        <div className="p-3 border-b border-slate-200/80 flex items-center justify-between bg-white rounded-t-xl">
                          <div className="flex items-center gap-2">
                            <span className={`w-2.5 h-2.5 rounded-full ${col.color}`} />
                            <span className="font-semibold text-xs text-slate-800">{col.label}</span>
                          </div>
                          <span className="text-[11px] font-bold text-slate-600 bg-slate-100 px-2 py-0.5 rounded-full border border-slate-200">
                            {colCandidates.length}
                          </span>
                        </div>

                        {/* Column Cards Container (Vertical Scroll) */}
                        <div className="flex-1 overflow-y-auto p-2.5 space-y-2.5">
                          {colCandidates.length === 0 ? (
                            <div
                              className={`h-28 border-2 border-dashed rounded-lg flex flex-col items-center justify-center text-xs transition-colors ${isDragTarget
                                  ? "border-blue-300 bg-blue-50/40 text-blue-500 font-medium"
                                  : "border-slate-200 text-slate-400"
                                }`}
                            >
                              <span>Drop candidate here</span>
                            </div>
                          ) : (
                            colCandidates.map((c) => {
                              const isBeingDragged = draggedCandidateId === c.id;

                              // Determine display role and site
                              const rawParts = (c.drive_folder_path || "").split("/").filter(Boolean);
                              const displayRole = getCandidateJobRole(c) || "Applicant";
                              const displaySite = c.contextual_site || (rawParts.length >= 2 ? rawParts[1] : "");

                              return (
                                <div
                                  key={c.id}
                                  draggable
                                  onDragStart={(e) => {
                                    e.dataTransfer.setData("text/plain", c.id);
                                    e.dataTransfer.effectAllowed = "move";
                                    setDraggedCandidateId(c.id);
                                  }}
                                  onDragEnd={() => {
                                    setDraggedCandidateId(null);
                                    setDragOverCol(null);
                                  }}
                                  className={`bg-white rounded-lg p-3 border shadow-2xs hover:shadow-md transition-all cursor-grab active:cursor-grabbing select-none group ${isBeingDragged
                                      ? "opacity-40 border-dashed border-blue-400 scale-[0.98]"
                                      : "border-slate-200 hover:border-slate-300"
                                    }`}
                                >
                                  {/* Top Row: Name + Drag Handle */}
                                  <div className="flex items-start justify-between gap-1 mb-1.5">
                                    <button
                                      type="button"
                                      onClick={() => setActiveCandidate(c)}
                                      className="font-semibold text-xs text-slate-900 hover:text-blue-600 transition-colors text-left line-clamp-1 cursor-pointer"
                                    >
                                      {c.first_name} {c.last_name || ""}
                                    </button>
                                    <GripVertical className="w-3.5 h-3.5 text-slate-300 group-hover:text-slate-500 flex-shrink-0 transition-colors" />
                                  </div>

                                  {/* Position & Site Badges */}
                                  <div className="flex flex-wrap items-center gap-1.5 mb-2">
                                    {displayRole && (
                                      <span className="text-[10px] font-medium bg-slate-100 text-slate-700 px-2 py-0.5 rounded border border-slate-200 line-clamp-1">
                                        {displayRole}
                                      </span>
                                    )}
                                    {displaySite && (
                                      <span className="text-[10px] font-medium bg-indigo-50 text-indigo-700 px-2 py-0.5 rounded border border-indigo-100 flex items-center gap-0.5">
                                        <MapPin className="w-2.5 h-2.5" />
                                        <span>{displaySite}</span>
                                      </span>
                                    )}
                                  </div>

                                  {/* Candidate Meta Info */}
                                  <div className="space-y-1 text-[11px] text-slate-500 mb-2.5">
                                    {c.phone && (
                                      <div className="flex items-center gap-1.5">
                                        <Phone className="w-3 h-3 text-slate-400" />
                                        <span>{c.phone}</span>
                                      </div>
                                    )}
                                    {(c.email || getUnverifiedOcrEmail(c)) && (
                                      <div className="flex items-center gap-1.5 truncate">
                                        <Mail className="w-3 h-3 text-slate-400 shrink-0" />
                                        <span className="truncate">{c.email || getUnverifiedOcrEmail(c)}</span>
                                        {!c.email && getUnverifiedOcrEmail(c) && (
                                          <span className="shrink-0 px-1 py-0.5 text-[9px] font-medium bg-amber-100 text-amber-800 rounded">
                                            Unverified (OCR)
                                          </span>
                                        )}
                                      </div>
                                    )}
                                    {((c.experience_years !== null && c.experience_years !== undefined) || c.last_qualification) && (
                                      <div className="flex items-center gap-2 pt-0.5 text-[10px] text-slate-600">
                                        {c.experience_years !== null && c.experience_years !== undefined && (
                                          <span>💼 {c.experience_years} yrs exp</span>
                                        )}
                                        {c.last_qualification && (
                                          <span>🎓 {c.last_qualification}</span>
                                        )}
                                      </div>
                                    )}
                                    {c.created_at && (
                                      <div className="text-[10px] text-slate-400 pt-0.5">
                                        Added {new Date(c.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
                                      </div>
                                    )}
                                  </div>

                                  {/* Card Footer: View Resume, Notes & Quick Move */}
                                  <div className="pt-2 border-t border-slate-100 flex items-center justify-between gap-1 text-[11px]">
                                    <div className="flex items-center gap-2">
                                      {c.drive_file_id && (
                                        <a
                                          href={`https://drive.google.com/file/d/${c.drive_file_id}/view`}
                                          target="_blank"
                                          rel="noreferrer"
                                          onClick={(e) => e.stopPropagation()}
                                          className="text-blue-600 hover:text-blue-800 flex items-center gap-1 font-medium hover:underline text-[10px]"
                                          title="View resume in Google Drive"
                                        >
                                          <FileText className="w-3 h-3" />
                                          <span>Resume</span>
                                          <ExternalLink className="w-2.5 h-2.5" />
                                        </a>
                                      )}

                                      <button
                                        type="button"
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          setNotesModalCandidate(c);
                                        }}
                                        className="text-slate-500 hover:text-slate-800 flex items-center gap-1 text-[10px] cursor-pointer"
                                        title="Notes / comments"
                                      >
                                        <Mic className="w-3 h-3" />
                                        <span>{c.comments_count || c.notes?.length || 0}</span>
                                      </button>

                                      <button
                                        type="button"
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          openEditModal(c);
                                        }}
                                        className="text-slate-500 hover:text-rose-700 flex items-center gap-1 text-[10px] cursor-pointer"
                                        title="Edit candidate details"
                                      >
                                        <Pencil className="w-3 h-3" />
                                        <span>Edit</span>
                                      </button>
                                    </div>

                                    {/* Move To Quick Selector */}
                                    <select
                                      value={c.display_status || "New"}
                                      onChange={(e) => {
                                        e.stopPropagation();
                                        handleUpdateStatus(c.id, e.target.value);
                                      }}
                                      onClick={(e) => e.stopPropagation()}
                                      className="text-[10px] font-medium border border-slate-200 rounded px-1.5 py-0.5 bg-slate-50 text-slate-700 hover:bg-white focus:outline-none focus:border-slate-400 cursor-pointer"
                                      title="Quick change status"
                                    >
                                      {STATUS_OPTIONS.map((st) => (
                                        <option key={st.label} value={st.label}>
                                          → {st.label}
                                        </option>
                                      ))}
                                    </select>
                                  </div>

                                  {c.last_status_change && (
                                    <div
                                      className="mt-1.5 pt-1.5 border-t border-slate-100/80 flex items-center justify-between gap-1 text-[10px] text-slate-400"
                                      title={`Changed from ${c.last_status_change.from_status || "Initial"} to ${c.last_status_change.to_status} by ${c.last_status_change.changed_by_name || "System"}${c.last_status_change.changed_by_email ? ` (${c.last_status_change.changed_by_email})` : ""} on ${formatTime(c.last_status_change.changed_at)}`}
                                    >
                                      <span className="truncate">
                                        by <span className="text-slate-600 font-medium">{c.last_status_change.changed_by_name || "System"}</span>
                                      </span>
                                      <span className="shrink-0">{formatTime(c.last_status_change.changed_at)}</span>
                                    </div>
                                  )}
                                </div>
                              );
                            })
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          ) : !hasResumeDeskAccess ? (
            /* RESUME DESK RESTRICTED VIEW */
            <div className="p-8 text-center bg-slate-50 border border-slate-200 rounded-xl max-w-lg mx-auto my-12 shadow-xs">
              <div className="w-12 h-12 rounded-xl bg-amber-50 border border-amber-200 flex items-center justify-center mx-auto mb-3 text-amber-600">
                <ShieldCheck className="w-6 h-6" />
              </div>
              <h3 className="text-sm font-bold text-slate-900">Resume Desk Restricted</h3>
              <p className="text-xs text-slate-600 mt-2 leading-relaxed">
                Your account ({user?.email}) does not have permission to access the raw <strong>Resume Desk</strong> intake search.
              </p>
              <p className="text-[11px] text-slate-400 mt-1.5">
                You can access your assigned module from the switcher above.
              </p>
              {hasPipelineAccess && (
                <div className="mt-5">
                  <button
                    onClick={() => setActiveTab("Pipeline")}
                    className="px-4 py-2 bg-slate-900 hover:bg-black text-white text-xs font-semibold rounded-lg shadow-xs transition cursor-pointer inline-flex items-center gap-1.5"
                  >
                    <Kanban className="w-3.5 h-3.5" />
                    <span>Go to Hiring Pipeline</span>
                  </button>
                </div>
              )}
            </div>
          ) : (
            /* RESUME DESK TABLE VIEW */
            <>
              {/* Status Filter Dropdown Bar */}
              <div className="mb-2 flex items-center justify-between text-xs">
                <div className="flex items-center gap-2">
                  <div className="relative inline-block text-left" onClick={(e) => e.stopPropagation()}>
                    <button
                      type="button"
                      onClick={() => setStatusMenuLocation((prev) => (prev === "toolbar" ? null : "toolbar"))}
                      className={`text-xs font-medium border rounded-md px-2.5 py-1 shadow-xs cursor-pointer flex items-center gap-1.5 transition-colors ${
                        statusFilter !== "All"
                          ? "text-rose-700 font-semibold bg-rose-50 border-rose-300"
                          : "text-slate-700 bg-white border-slate-300 hover:border-slate-400"
                      }`}
                    >
                      <span>Status: {statusFilter}</span>
                      <ChevronDown className="w-3.5 h-3.5 opacity-70" />
                    </button>
                    {statusMenuLocation === "toolbar" && (
                      <div className="absolute left-0 top-full mt-1 z-50 w-48 bg-white border border-slate-200 rounded-lg shadow-lg py-1">
                        <button
                          type="button"
                          onClick={() => {
                            setStatusFilter("All");
                            setPage(1);
                            setStatusMenuLocation(null);
                          }}
                          className={`w-full text-left px-3 py-1.5 text-xs flex items-center gap-2 hover:bg-slate-50 cursor-pointer ${
                            statusFilter === "All" ? "font-semibold text-rose-700 bg-rose-50/60" : "text-slate-700"
                          }`}
                        >
                          <span className="w-2 h-2 rounded-full bg-slate-300" />
                          <span>All</span>
                        </button>
                        {STATUS_OPTIONS.map((opt) => (
                          <button
                            key={opt.label}
                            type="button"
                            onClick={() => {
                              setStatusFilter(opt.label);
                              setPage(1);
                              setStatusMenuLocation(null);
                            }}
                            className={`w-full text-left px-3 py-1.5 text-xs flex items-center gap-2 hover:bg-slate-50 cursor-pointer ${
                              statusFilter === opt.label ? "font-semibold text-rose-700 bg-rose-50/60" : "text-slate-700"
                            }`}
                          >
                            <span className={`w-2 h-2 rounded-full ${opt.color}`} />
                            <span>{opt.label}</span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>

                  {selectedCount > 0 && (
                    <span className="text-[11px] bg-rose-50 text-rose-700 font-semibold px-2.5 py-0.5 rounded-full border border-rose-200">
                      {selectedCount} selected
                    </span>
                  )}
                </div>

                {/* Live Sync Details */}
                <div className="flex items-center gap-2 text-[11px] text-slate-600 flex-wrap">
                  <span className="w-2 h-2 rounded-full bg-emerald-500 inline-block" />
                  <span>
                    {syncStatus?.last_synced_at
                      ? `Last updated ${formatTime(syncStatus.last_synced_at)}`
                      : "Not synced yet"}
                  </span>
                  <span className="text-slate-300">•</span>
                  <button
                    type="button"
                    onClick={async () => {
                      setShowSyncedFilesModal(true);
                      setLoadingSyncedFiles(true);
                      try {
                        const headers: Record<string, string> = {};
                        if (session?.access_token) headers["Authorization"] = `Bearer ${session.access_token}`;
                        if (isDeveloper && profile?.tenant_id) headers["X-Tenant-Id"] = profile.tenant_id;
                        const res = await fetch(`${API_BASE}/api/ingest/synced-files?limit=200`, { headers });
                        if (res.ok) {
                          const data = await res.json();
                          setSyncedFiles(data.files || []);
                        }
                      } catch (e) {
                        console.error("Failed to fetch synced files", e);
                      } finally {
                        setLoadingSyncedFiles(false);
                      }
                    }}
                    className="inline-flex items-center gap-1 text-slate-800 font-medium bg-slate-100 hover:bg-blue-50 hover:border-blue-200 px-2 py-0.5 rounded-full border border-slate-200 transition-colors cursor-pointer"
                    title="Click to see who was synced and when"
                  >
                    <span className="w-1.5 h-1.5 rounded-full bg-blue-500" />
                    <span className="font-semibold text-slate-900">
                      {syncStatus?.total_scanned ?? syncStatus?.last_synced_resumes_count ?? 0}
                    </span>
                    <span>resumes synced</span>
                    <span className="text-slate-400 font-normal">
                      ({syncStatus?.total_candidates ?? 0} unique)
                    </span>
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      setShowDuplicateAuditModal(true);
                      setLoadingDuplicateAudit(true);
                      try {
                        const headers: Record<string, string> = {};
                        if (session?.access_token) headers["Authorization"] = `Bearer ${session.access_token}`;
                        if (isDeveloper && profile?.tenant_id) headers["X-Tenant-Id"] = profile.tenant_id;
                        const res = await fetch(`${API_BASE}/api/ingest/duplicates?limit=100`, { headers });
                        if (res.ok) {
                          const data = await res.json();
                          setDuplicateAuditEvents(data.events || []);
                        }
                      } catch (e) {
                        console.error("Error loading duplicate audit events:", e);
                      } finally {
                        setLoadingDuplicateAudit(false);
                      }
                    }}
                    className="inline-flex items-center gap-1 text-amber-900 font-medium bg-amber-50 hover:bg-amber-100 px-2 py-0.5 rounded-full border border-amber-200 transition-colors cursor-pointer"
                    title={`Click to inspect ${syncStatus?.total_duplicates ?? 0} duplicate resumes across ${syncStatus?.candidates_with_duplicates ?? 0} candidates`}
                  >
                    <span className="text-amber-500 font-bold">⚠️</span>
                    <span className="font-semibold text-amber-950">
                      {syncStatus?.total_duplicates ?? 0}
                    </span>
                    <span>duplicates</span>
                  </button>
                  {driveChanges.length > 0 && (() => {
                    const added = driveChanges.filter((e) => e.event_type === "added").length;
                    const edited = driveChanges.filter((e) => e.event_type === "edited").length;
                    const deleted = driveChanges.filter((e) => e.event_type === "deleted").length;
                    const parts: string[] = [];
                    if (added) parts.push(`${added} added`);
                    if (edited) parts.push(`${edited} moved/edited`);
                    if (deleted) parts.push(`${deleted} deleted`);
                    return (
                      <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-rose-800 bg-rose-50 border border-rose-200 px-2 py-0.5 rounded-full">
                        <span className="w-1.5 h-1.5 rounded-full bg-rose-500 animate-ping" />
                        <span>Drive: {parts.join(" • ")}</span>
                        <button
                          type="button"
                          onClick={() => handleAcknowledgeChanges(true)}
                          className="font-semibold underline hover:text-rose-950 cursor-pointer"
                        >
                          Refresh
                        </button>
                        <button
                          type="button"
                          onClick={() => handleAcknowledgeChanges(false)}
                          className="text-rose-500 hover:text-rose-800 cursor-pointer"
                          title="Dismiss"
                        >
                          <X className="w-3 h-3" />
                        </button>
                      </span>
                    );
                  })()}
                </div>
              </div>

              {/* Table Container */}
              <div className="border border-slate-200 rounded">
                <div className="overflow-x-auto overflow-y-visible">
                  <table
                    className="table-fixed text-left text-xs border-collapse"
                    style={{
                      width: `${Object.values(colWidths).reduce((sum, w) => sum + w, 0)}px`,
                      minWidth: "100%",
                    }}
                  >
                    <colgroup>
                      <col style={{ width: `${colWidths.checkbox}px` }} />
                      <col style={{ width: `${colWidths.name}px` }} />
                      <col style={{ width: `${colWidths.phone}px` }} />
                      <col style={{ width: `${colWidths.location}px` }} />
                      <col style={{ width: `${colWidths.email}px` }} />
                      <col style={{ width: `${colWidths.status}px` }} />
                      <col style={{ width: `${colWidths.comments}px` }} />
                      <col style={{ width: `${colWidths.added}px` }} />
                    </colgroup>
                    <thead className="bg-[#f8fafc] border-b border-slate-200 text-slate-600 font-medium">
                      <tr>
                        <th className="p-2.5 text-center border-r border-slate-200/70">
                          <input
                            type="checkbox"
                            checked={candidates.length > 0 && selectedCount === candidates.length}
                            onChange={(e) => handleSelectAll(e.target.checked)}
                            className="rounded border-slate-300 text-rose-500 focus:ring-rose-400 w-3.5 h-3.5 cursor-pointer"
                          />
                        </th>

                        {/* Name Header (Sortable & Resizable) */}
                        <th
                          onClick={() => handleSort("name")}
                          className="relative py-2.5 px-3 font-medium cursor-pointer hover:bg-slate-100/80 transition-colors select-none group border-r border-slate-200/70"
                          title="Click to sort by Name • Drag right edge to resize"
                        >
                          <div className="flex items-center gap-1.5 overflow-hidden">
                            <span className={`truncate ${sortBy === "name" ? "text-slate-900 font-semibold" : ""}`}>Name</span>
                            <span className="text-[10px] shrink-0">
                              {sortBy === "name" ? (
                                sortOrder === "asc" ? <span className="text-rose-600 font-bold">▲</span> : <span className="text-rose-600 font-bold">▼</span>
                              ) : (
                                <span className="text-slate-300 group-hover:text-slate-500">⇅</span>
                              )}
                            </span>
                          </div>
                          <div
                            onMouseDown={(e) => startColResize("name", e)}
                            onClick={(e) => e.stopPropagation()}
                            title="Drag to resize column"
                            className="absolute right-0 top-0 bottom-0 w-1.5 cursor-col-resize hover:bg-rose-400 active:bg-rose-500 z-10"
                          />
                        </th>

                        {/* Phone Header (Sortable & Resizable) */}
                        <th
                          onClick={() => handleSort("phone")}
                          className="relative py-2.5 px-3 font-medium cursor-pointer hover:bg-slate-100/80 transition-colors select-none group border-r border-slate-200/70"
                          title="Click to sort by Phone • Drag right edge to resize"
                        >
                          <div className="flex items-center gap-1.5 overflow-hidden">
                            <span className={`truncate ${sortBy === "phone" ? "text-slate-900 font-semibold" : ""}`}>Phone</span>
                            <span className="text-[10px] shrink-0">
                              {sortBy === "phone" ? (
                                sortOrder === "asc" ? <span className="text-rose-600 font-bold">▲</span> : <span className="text-rose-600 font-bold">▼</span>
                              ) : (
                                <span className="text-slate-300 group-hover:text-slate-500">⇅</span>
                              )}
                            </span>
                          </div>
                          <div
                            onMouseDown={(e) => startColResize("phone", e)}
                            onClick={(e) => e.stopPropagation()}
                            title="Drag to resize column"
                            className="absolute right-0 top-0 bottom-0 w-1.5 cursor-col-resize hover:bg-rose-400 active:bg-rose-500 z-10"
                          />
                        </th>

                        {/* Location Header (Sortable & Resizable) */}
                        <th
                          onClick={() => handleSort("location")}
                          className="relative py-2.5 px-3 font-medium cursor-pointer hover:bg-slate-100/80 transition-colors select-none group border-r border-slate-200/70"
                          title="Click to sort by Location • Drag right edge to resize"
                        >
                          <div className="flex items-center gap-1.5 overflow-hidden">
                            <span className={`truncate ${sortBy === "location" ? "text-slate-900 font-semibold" : ""}`}>Location</span>
                            <span className="text-[10px] shrink-0">
                              {sortBy === "location" ? (
                                sortOrder === "asc" ? <span className="text-rose-600 font-bold">▲</span> : <span className="text-rose-600 font-bold">▼</span>
                              ) : (
                                <span className="text-slate-300 group-hover:text-slate-500">⇅</span>
                              )}
                            </span>
                          </div>
                          <div
                            onMouseDown={(e) => startColResize("location", e)}
                            onClick={(e) => e.stopPropagation()}
                            title="Drag to resize column"
                            className="absolute right-0 top-0 bottom-0 w-1.5 cursor-col-resize hover:bg-rose-400 active:bg-rose-500 z-10"
                          />
                        </th>

                        {/* Email Header (Sortable & Resizable) */}
                        <th
                          onClick={() => handleSort("email")}
                          className="relative py-2.5 px-3 font-medium cursor-pointer hover:bg-slate-100/80 transition-colors select-none group border-r border-slate-200/70"
                          title="Click to sort by Email • Drag right edge to resize"
                        >
                          <div className="flex items-center gap-1.5 overflow-hidden">
                            <span className={`truncate ${sortBy === "email" ? "text-slate-900 font-semibold" : ""}`}>Email</span>
                            <span className="text-[10px] shrink-0">
                              {sortBy === "email" ? (
                                sortOrder === "asc" ? <span className="text-rose-600 font-bold">▲</span> : <span className="text-rose-600 font-bold">▼</span>
                              ) : (
                                <span className="text-slate-300 group-hover:text-slate-500">⇅</span>
                              )}
                            </span>
                          </div>
                          <div
                            onMouseDown={(e) => startColResize("email", e)}
                            onClick={(e) => e.stopPropagation()}
                            title="Drag to resize column"
                            className="absolute right-0 top-0 bottom-0 w-1.5 cursor-col-resize hover:bg-rose-400 active:bg-rose-500 z-10"
                          />
                        </th>

                        {/* Status Header (Filterable, Sortable & Resizable) */}
                        <th className="py-2 px-3 font-medium select-none relative border-r border-slate-200/70" onClick={(e) => e.stopPropagation()}>
                          <div className="flex items-center gap-1.5 overflow-hidden">
                            <button
                              type="button"
                              aria-label="Filter by Status"
                              onClick={() => setStatusMenuLocation((prev) => (prev === "header" ? null : "header"))}
                              className={`text-xs font-medium border rounded px-2 py-1 cursor-pointer flex items-center gap-1.5 transition-colors truncate ${
                                statusFilter !== "All"
                                  ? "text-rose-700 font-semibold bg-rose-50 border-rose-300"
                                  : "text-slate-700 bg-white border-slate-300 hover:border-slate-400"
                              }`}
                            >
                              <span className="truncate">Status: {statusFilter}</span>
                              <ChevronDown className="w-3.5 h-3.5 opacity-70 shrink-0" />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleSort("status")}
                              title="Click to sort by Status"
                              className="text-[10px] px-1 py-0.5 rounded hover:bg-slate-100 cursor-pointer shrink-0"
                            >
                              {sortBy === "status" ? (
                                sortOrder === "asc" ? <span className="text-rose-600 font-bold">▲</span> : <span className="text-rose-600 font-bold">▼</span>
                              ) : (
                                <span className="text-slate-400 hover:text-slate-600">⇅</span>
                              )}
                            </button>
                          </div>
                          <div
                            onMouseDown={(e) => startColResize("status", e)}
                            onClick={(e) => e.stopPropagation()}
                            title="Drag to resize column"
                            className="absolute right-0 top-0 bottom-0 w-1.5 cursor-col-resize hover:bg-rose-400 active:bg-rose-500 z-10"
                          />
                          {statusMenuLocation === "header" && (
                            <div className="absolute left-3 top-full mt-1 z-50 w-48 bg-white border border-slate-200 rounded-lg shadow-lg py-1 font-normal">
                              <button
                                type="button"
                                onClick={() => {
                                  setStatusFilter("All");
                                  setPage(1);
                                  setStatusMenuLocation(null);
                                }}
                                className={`w-full text-left px-3 py-1.5 text-xs flex items-center gap-2 hover:bg-slate-50 cursor-pointer ${
                                  statusFilter === "All" ? "font-semibold text-rose-700 bg-rose-50/60" : "text-slate-700"
                                }`}
                              >
                                <span className="w-2 h-2 rounded-full bg-slate-300" />
                                <span>All</span>
                              </button>
                              {STATUS_OPTIONS.map((opt) => (
                                <button
                                  key={opt.label}
                                  type="button"
                                  onClick={() => {
                                    setStatusFilter(opt.label);
                                    setPage(1);
                                    setStatusMenuLocation(null);
                                  }}
                                  className={`w-full text-left px-3 py-1.5 text-xs flex items-center gap-2 hover:bg-slate-50 cursor-pointer ${
                                    statusFilter === opt.label ? "font-semibold text-rose-700 bg-rose-50/60" : "text-slate-700"
                                  }`}
                                >
                                  <span className={`w-2 h-2 rounded-full ${opt.color}`} />
                                  <span>{opt.label}</span>
                                </button>
                              ))}
                            </div>
                          )}
                        </th>

                        {/* Comments Header (Sortable & Resizable) */}
                        <th
                          onClick={() => handleSort("comments")}
                          className="relative py-2.5 px-3 font-medium text-center cursor-pointer hover:bg-slate-100/80 transition-colors select-none group"
                          title="Click to sort by Comments count • Drag right edge to resize"
                        >
                          <div className="flex items-center justify-center gap-1.5 overflow-hidden">
                            <span className={`truncate ${sortBy === "comments" ? "text-slate-900 font-semibold" : ""}`}>Comments</span>
                            <span className="text-[10px] shrink-0">
                              {sortBy === "comments" ? (
                                sortOrder === "asc" ? <span className="text-rose-600 font-bold">▲</span> : <span className="text-rose-600 font-bold">▼</span>
                              ) : (
                                <span className="text-slate-300 group-hover:text-slate-500">⇅</span>
                              )}
                            </span>
                          </div>
                          <div
                            onMouseDown={(e) => startColResize("comments", e)}
                            onClick={(e) => e.stopPropagation()}
                            title="Drag to resize column"
                            className="absolute right-0 top-0 bottom-0 w-1.5 cursor-col-resize hover:bg-rose-400 active:bg-rose-500 z-10"
                          />
                        </th>

                        {/* Added Header (Sortable) */}
                        <th
                          onClick={() => handleSort("created_at")}
                          className="relative py-2.5 px-3 font-medium text-right cursor-pointer hover:bg-slate-100/80 transition-colors select-none group whitespace-nowrap"
                          title="Click to sort by Added date & time"
                        >
                          <div className="flex items-center justify-end gap-1.5 overflow-hidden">
                            <span className={`truncate ${sortBy === "created_at" ? "text-slate-900 font-semibold" : ""}`}>Added</span>
                            <span className="text-[10px] shrink-0">
                              {sortBy === "created_at" ? (
                                sortOrder === "asc" ? <span className="text-rose-600 font-bold">▲</span> : <span className="text-rose-600 font-bold">▼</span>
                              ) : (
                                <span className="text-slate-300 group-hover:text-slate-500">⇅</span>
                              )}
                            </span>
                          </div>
                          <div
                            onMouseDown={(e) => startColResize("added", e)}
                            onClick={(e) => e.stopPropagation()}
                            title="Drag to resize column"
                            className="absolute right-0 top-0 bottom-0 w-1.5 cursor-col-resize hover:bg-rose-400 active:bg-rose-500 z-10"
                          />
                        </th>
                      </tr>
                    </thead>

                    <tbody className="divide-y divide-slate-100 text-slate-700">
                      {loading ? (
                        <tr>
                          <td colSpan={8} className="py-12 text-center text-slate-400">
                            <RefreshCw className="w-5 h-5 animate-spin mx-auto mb-2 text-rose-400" />
                            Loading resumes...
                          </td>
                        </tr>
                      ) : candidates.length === 0 ? (
                        <tr>
                          <td colSpan={8} className="py-12 text-center text-slate-400">
                            No resumes found matching the selected filters.
                          </td>
                        </tr>
                      ) : (
                        candidates.map((c) => {
                          const isSelected = !!selectedCandidates[c.id];
                          const attrs = c.extracted_attributes || {};
                          const isRenamed = Boolean(
                            (c.is_renamed || attrs.is_renamed) &&
                            attrs.previous_path &&
                            attrs.previous_path.trim().replace(/^\/+/, "") !== (c.drive_folder_path || "").trim().replace(/^\/+/, "")
                          );
                          const pathSegments = (c.drive_folder_path || "").replace(/^\/+/, "").split("/");
                          const roleName = getCandidateJobRole(c) || null;
                          const displayPath = c.contextual_path || c.drive_folder_path;
                          const hasDuplicate =
                            (c.flags || []).includes("duplicate_resume_uploaded") ||
                            (attrs.duplicate_files && attrs.duplicate_files.length > 0);
                          const displayStatus = c.display_status || "New";

                          // Status indicator dot color
                          const statusConfig = STATUS_OPTIONS.find((s) => s.label === displayStatus) || {
                            color: "bg-slate-400",
                            text: "text-slate-700",
                          };

                          return (
                            <tr
                              key={c.id}
                              className={`hover:bg-slate-50/70 transition-colors ${isSelected ? "bg-rose-50/30" : ""
                                }`}
                            >
                              {/* Checkbox */}
                              <td className="p-2.5 text-center">
                                <input
                                  type="checkbox"
                                  checked={isSelected}
                                  onChange={(e) => {
                                    setSelectedCandidates((prev) => ({
                                      ...prev,
                                      [c.id]: e.target.checked,
                                    }));
                                  }}
                                  className="rounded border-slate-300 text-rose-500 focus:ring-rose-400 w-3.5 h-3.5 cursor-pointer"
                                />
                              </td>

                              {/* Candidate Name (Reddish/Coral Link as in Mockup) */}
                              <td className="py-2 px-3">
                                <div className="flex flex-col">
                                  <div className="flex items-center gap-1.5 flex-wrap">
                                    <button
                                      onClick={() => setActiveCandidate(c)}
                                      className="font-medium text-[#dc2626] hover:underline text-left"
                                    >
                                      {c.first_name} {c.last_name || ""}
                                    </button>

                                    {roleName && (
                                      <span className="px-1.5 py-0.2 text-[10px] font-medium bg-slate-100 text-slate-700 border border-slate-200 rounded">
                                        {roleName}
                                      </span>
                                    )}

                                    {/* Multi-location presence badge */}
                                    {c.is_multi_location && (
                                      <span
                                        title={`Present in: ${(c.locations_present || [])
                                          .map((l) => `${l.client_name || ""} ${l.site_name || ""} (${l.role_name || ""})`)
                                          .join(" • ")}`}
                                        className="px-1.5 py-0.2 text-[10px] font-medium bg-indigo-50 text-indigo-700 border border-indigo-200 rounded flex items-center gap-1 shadow-2xs"
                                      >
                                        <MapPin className="w-2.5 h-2.5 text-indigo-500" />
                                        <span>
                                          {selectedSiteId && c.other_locations && c.other_locations.length > 0
                                            ? `Also in ${c.other_locations.map((l) => l.site_name).join(", ")}`
                                            : `${c.locations_present?.length} locations: ${(c.locations_present || [])
                                              .map((l) => l.site_name)
                                              .join(", ")}`}
                                        </span>
                                      </span>
                                    )}

                                    {/* Duplicate & Rename Flags */}
                                    {isRenamed && (
                                      <span
                                        title={`Renamed in Google Drive: ${attrs.previous_path || ""}`}
                                        className="px-1.5 py-0.2 text-[10px] font-semibold bg-purple-50 text-purple-700 border border-purple-200 rounded"
                                      >
                                        Renamed in Drive
                                      </span>
                                    )}

                                    {hasDuplicate && (
                                      <span
                                        title={`Duplicate detected in: ${(attrs.duplicate_files || []).join(", ")}`}
                                        className="px-1.5 py-0.2 text-[10px] font-semibold bg-amber-100 text-amber-900 border border-amber-300 rounded flex items-center gap-1 shadow-2xs"
                                      >
                                        <AlertCircle className="w-2.5 h-2.5 text-amber-700" />
                                        <span>Duplicate</span>
                                      </span>
                                    )}

                                    {(c.resume_status === "resume_unreadable" ||
                                      attrs.resume_status === "resume_unreadable" ||
                                      (c.flags || []).includes("resume_unreadable")) && (
                                      <span
                                        title={`Please upload a clearer resume (${c.unreadable_reason || attrs.unreadable_reason || "unreadable"})`}
                                        className="px-1.5 py-0.2 text-[10px] font-semibold bg-rose-50 text-rose-800 border border-rose-300 rounded flex items-center gap-1 shadow-2xs"
                                      >
                                        <AlertCircle className="w-2.5 h-2.5 text-rose-600" />
                                        <span>Please upload a clearer resume</span>
                                      </span>
                                    )}
                                  </div>

                                  {displayPath && (
                                    <div className="flex items-center gap-2 mt-0.5 min-w-0">
                                      <span className="text-[10px] text-slate-400 truncate min-w-0">
                                        {displayPath}
                                      </span>
                                      {c.drive_file_id && (
                                        <a
                                          href={`https://drive.google.com/file/d/${c.drive_file_id}/view`}
                                          target="_blank"
                                          rel="noopener noreferrer"
                                          onClick={(e) => e.stopPropagation()}
                                          className="inline-flex items-center gap-0.5 text-[10px] text-rose-600 hover:text-rose-800 hover:underline font-medium shrink-0"
                                          title="Open resume in Google Drive"
                                        >
                                          <ExternalLink className="w-2.5 h-2.5" />
                                          <span>Open</span>
                                        </a>
                                      )}
                                    </div>
                                  )}
                                </div>
                              </td>

                              {/* Phone & AI Call Badge */}
                              <td className="py-2 px-3 whitespace-nowrap overflow-hidden">
                                <div className="flex items-center gap-2 overflow-hidden">
                                  <span className="font-mono text-slate-800 truncate">{c.phone}</span>
                                  <button
                                    type="button"
                                    onClick={() => setAiScreeningCandidates([c])}
                                    className="px-2 py-0.5 text-[10px] font-medium bg-white hover:bg-slate-50 text-slate-700 rounded border border-slate-200 flex items-center gap-1 cursor-pointer shrink-0"
                                  >
                                    <span>AI Call</span>
                                    {c.ai_call_badge && c.ai_call_badge.includes("/") && (
                                      <span className="text-amber-600 font-semibold">
                                        {c.ai_call_badge}
                                      </span>
                                    )}
                                  </button>
                                </div>
                              </td>

                              {/* Location */}
                              <td className="py-2 px-3 whitespace-nowrap text-slate-600 truncate overflow-hidden">
                                {c.location || "—"}
                              </td>

                              {/* Email */}
                              <td className="py-2 px-3 text-slate-600 truncate overflow-hidden">
                                {c.email ? (
                                  c.email
                                ) : getUnverifiedOcrEmail(c) ? (
                                  <span className="inline-flex items-center gap-1 truncate">
                                    <span className="truncate">{getUnverifiedOcrEmail(c)}</span>
                                    <span className="shrink-0 px-1.5 py-0.5 text-[10px] font-medium bg-amber-100 text-amber-800 rounded">
                                      Unverified (OCR)
                                    </span>
                                  </span>
                                ) : (
                                  "—"
                                )}
                              </td>

                              {/* Status Dropdown with Dot (Interactive) */}
                              <td className="py-2 px-3 whitespace-nowrap">
                                <div className="flex flex-col">
                                  <div className="flex items-center gap-1.5">
                                    {(() => {
                                      const isCallCompleted =
                                        displayStatus === "AI Call Completed" ||
                                        (c.screening_status || "").toUpperCase() === "COMPLETED";
                                      const rec = isCallCompleted
                                        ? (c.screening_recommendation || "").trim().toLowerCase()
                                        : "";
                                      const badge = ["shortlist", "ready", "proceed", "pass", "selected"].includes(rec)
                                        ? {
                                            label: "Ready",
                                            classes:
                                              "bg-emerald-500/15 text-emerald-600 ring-1 ring-emerald-500/30 shadow-[0_0_8px_rgba(16,185,129,0.28)]",
                                            icon: <CheckCircle2 className="w-3.5 h-3.5" />,
                                          }
                                        : rec === "hold"
                                        ? {
                                            label: "Hold",
                                            classes:
                                              "bg-amber-500/15 text-amber-600 ring-1 ring-amber-500/35 shadow-[0_0_8px_rgba(245,158,11,0.28)]",
                                            icon: <MinusCircle className="w-3.5 h-3.5" />,
                                          }
                                        : ["reject", "not ready", "not_ready", "not-ready", "fail", "rejected"].includes(rec)
                                        ? {
                                            label: "Not Ready",
                                            classes:
                                              "bg-rose-500/15 text-rose-600 ring-1 ring-rose-500/30 shadow-[0_0_8px_rgba(244,63,94,0.28)]",
                                            icon: <XCircle className="w-3.5 h-3.5" />,
                                          }
                                        : null;

                                      if (badge) {
                                        return (
                                          <span
                                            aria-label={badge.label}
                                            className={`relative group inline-flex items-center justify-center w-5 h-5 rounded-full shrink-0 ${badge.classes}`}
                                          >
                                            {badge.icon}
                                            <span className="pointer-events-none absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 px-2 py-0.5 rounded bg-slate-900 text-white text-[10px] font-medium whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity duration-150 delay-1000 group-hover:delay-1000 z-30 shadow-sm">
                                              {badge.label}
                                            </span>
                                          </span>
                                        );
                                      }
                                      return <span className={`w-2 h-2 rounded-full shrink-0 ${statusConfig.color}`}></span>;
                                    })()}
                                    <select
                                      value={displayStatus}
                                      onChange={(e) => handleUpdateStatus(c.id, e.target.value)}
                                      className="text-xs text-slate-700 bg-transparent border-none hover:bg-slate-100 rounded px-1 py-0.5 cursor-pointer focus:outline-none truncate max-w-full"
                                    >
                                      {STATUS_OPTIONS.map((opt) => (
                                        <option key={opt.label} value={opt.label}>
                                          {opt.label}
                                        </option>
                                      ))}
                                    </select>
                                  </div>
                                  {c.last_status_change && (
                                    <span
                                      className="text-[10px] text-slate-400 pl-3.5 truncate"
                                      title={`Changed from ${c.last_status_change.from_status || "Initial"} to ${c.last_status_change.to_status} by ${c.last_status_change.changed_by_name || "System"}${c.last_status_change.changed_by_email ? ` (${c.last_status_change.changed_by_email})` : ""} on ${formatTime(c.last_status_change.changed_at)}`}
                                    >
                                      by {c.last_status_change.changed_by_name || "System"} • {formatTime(c.last_status_change.changed_at)}
                                    </span>
                                  )}
                                </div>
                              </td>

                              {/* Comments & Edit Actions */}
                              <td className="py-2 px-3 text-center whitespace-nowrap">
                                <div className="inline-flex items-center gap-1.5">
                                  <button
                                    onClick={() => setNotesModalCandidate(c)}
                                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full border border-rose-200 text-[#dc2626] hover:bg-rose-50 transition-colors text-[11px] cursor-pointer"
                                    title="Click to view or add notes"
                                  >
                                    <Mic className="w-3.5 h-3.5" />
                                    <span>
                                      {c.comments_count || 0}{" "}
                                      {(c.comments_count || 0) === 1 ? "note" : "notes"}
                                    </span>
                                  </button>
                                  <button
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      openEditModal(c);
                                    }}
                                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full border border-slate-200 text-slate-700 hover:bg-slate-100 hover:border-slate-300 transition-colors text-[11px] cursor-pointer"
                                    title="Edit candidate details"
                                  >
                                    <Pencil className="w-3 h-3" />
                                    <span>Edit</span>
                                  </button>
                                </div>
                              </td>

                              {/* Added Date & Time */}
                              <td
                                className="py-2 px-3 text-right whitespace-nowrap text-[11px] tabular-nums"
                                title={c.created_at ? new Date(c.created_at).toLocaleString() : ""}
                              >
                                {c.created_at ? (() => {
                                  const d = new Date(c.created_at);
                                  const isToday = d.toDateString() === new Date().toDateString();
                                  const timeStr = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
                                  return isToday ? (
                                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 font-medium">
                                      Today, {timeStr}
                                    </span>
                                  ) : (
                                    <span className="text-slate-500">
                                      {d.toLocaleDateString(undefined, { day: "numeric", month: "short" })}, {timeStr}
                                    </span>
                                  );
                                })() : (
                                  <span className="text-slate-300">—</span>
                                )}
                              </td>
                            </tr>
                          );
                        })
                      )}
                    </tbody>
                  </table>
                </div>

                {/* Pagination & Rows Per Page Footer */}
                <div className="p-3 border-t border-slate-200 bg-white flex flex-wrap items-center justify-between gap-3 text-xs text-slate-600 select-none">
                  {/* Left: Summary + Rows Per Page Selector */}
                  <div className="flex items-center gap-4">
                    <span className="font-medium text-slate-700">
                      {candidatesCount > 0
                        ? `${(page - 1) * limit + 1}-${Math.min(page * limit, candidatesCount)} of ${candidatesCount} resumes`
                        : "0 of 0 resumes"}
                    </span>

                    <div className="flex items-center gap-2 text-slate-500 border-l border-slate-200 pl-4">
                      <span>Rows per page:</span>
                      <select
                        value={limit}
                        onChange={(e) => {
                          setLimit(Number(e.target.value));
                          setPage(1);
                        }}
                        className="border border-slate-200 rounded px-2 py-0.5 text-xs text-slate-700 bg-white font-medium focus:outline-none focus:border-slate-400 cursor-pointer"
                      >
                        <option value={10}>10</option>
                        <option value={20}>20</option>
                        <option value={30}>30</option>
                        <option value={50}>50</option>
                        <option value={100}>100</option>
                      </select>
                    </div>
                  </div>

                  {/* Right: Page Buttons */}
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setPage((p) => Math.max(1, p - 1))}
                      disabled={page <= 1}
                      className="px-2.5 py-1 text-xs border border-slate-200 rounded hover:bg-slate-50 text-slate-700 disabled:opacity-40 disabled:cursor-not-allowed font-medium transition-colors"
                    >
                      Previous
                    </button>

                    {/* Page Number Buttons */}
                    {Array.from({ length: totalPages }, (_, i) => i + 1).map((p) => {
                      const isCurrent = page === p;
                      if (
                        totalPages <= 7 ||
                        p === 1 ||
                        p === totalPages ||
                        (p >= page - 1 && p <= page + 1)
                      ) {
                        return (
                          <button
                            key={p}
                            type="button"
                            onClick={() => setPage(p)}
                            className={`min-w-7 h-7 px-2 flex items-center justify-center rounded text-xs transition-colors ${isCurrent
                              ? "bg-slate-900 text-white font-semibold shadow-xs"
                              : "border border-slate-200 text-slate-700 hover:bg-slate-50 font-medium"
                              }`}
                          >
                            {p}
                          </button>
                        );
                      } else if (p === page - 2 || p === page + 2) {
                        return (
                          <span key={p} className="px-1 text-slate-400 text-xs">
                            ...
                          </span>
                        );
                      }
                      return null;
                    })}

                    <button
                      type="button"
                      onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                      disabled={page >= totalPages}
                      className="px-2.5 py-1 text-xs border border-slate-200 rounded hover:bg-slate-50 text-slate-700 disabled:opacity-40 disabled:cursor-not-allowed font-medium transition-colors"
                    >
                      Next
                    </button>
                  </div>
                </div>
              </div>
            </>
          )}
        </main>
      </div>
      </div>

      {/* =========================================================================
          CANDIDATE PROFILE SLIDE-OVER DRAWER
      ========================================================================== */}
      {activeCandidate && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/20 backdrop-blur-2xs transition-opacity">
          <div className="w-full max-w-lg bg-white h-full shadow-2xl flex flex-col z-50 border-l border-slate-200">
            {/* Header */}
            <div className="p-5 border-b border-slate-100 flex items-start justify-between bg-slate-50">
              <div>
                <span className="text-[10px] font-bold text-rose-600 uppercase tracking-wider">
                  Resume Details
                </span>
                <h2 className="text-lg font-bold text-slate-900 mt-0.5">
                  {activeCandidate.first_name} {activeCandidate.last_name || ""}
                </h2>
                {activeCandidate.drive_folder_path && (
                  <p className="text-xs text-slate-500 font-mono mt-1 flex items-center gap-1">
                    <Folder className="w-3 h-3 text-slate-400" />
                    <span>{activeCandidate.drive_folder_path}</span>
                  </p>
                )}

                {/* Open Resume & Edit Buttons in Header */}
                <div className="flex items-center gap-2 mt-2.5 flex-wrap">
                  {activeCandidate.drive_file_id && (
                    <a
                      href={`https://drive.google.com/file/d/${activeCandidate.drive_file_id}/view`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-rose-50 hover:bg-rose-100 text-[#dc2626] font-semibold text-xs rounded border border-rose-200 transition-colors shadow-2xs"
                    >
                      <ExternalLink className="w-3.5 h-3.5" />
                      <span>Open Resume</span>
                    </a>
                  )}
                  <button
                    type="button"
                    onClick={() => openEditModal(activeCandidate)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-white hover:bg-slate-100 text-slate-700 font-semibold text-xs rounded border border-slate-300 transition-colors shadow-2xs cursor-pointer"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    <span>Edit Details</span>
                  </button>
                </div>
              </div>
              <button
                onClick={() => setActiveCandidate(null)}
                className="p-1.5 hover:bg-slate-200 rounded text-slate-400 hover:text-slate-700 transition-colors"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Body */}
            <div className="flex-1 overflow-y-auto p-5 space-y-5 text-xs">
              {/* Status & Quick Change */}
              <div className="p-3 bg-slate-50 border border-slate-200 rounded space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-slate-600 font-medium">Recruitment Status:</span>
                  <select
                    value={activeCandidate.display_status || "New"}
                    onChange={(e) => handleUpdateStatus(activeCandidate.id, e.target.value)}
                    className="text-xs font-semibold bg-white border border-slate-300 rounded px-2 py-1 cursor-pointer"
                  >
                    {STATUS_OPTIONS.map((opt) => (
                      <option key={opt.label} value={opt.label}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>

                {/* Status Audit History */}
                <div className="pt-2 border-t border-slate-200/80">
                  <div className="flex items-center justify-between mb-1.5">
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 flex items-center gap-1">
                      <Clock className="w-3 h-3 text-slate-400" />
                      <span>Status Change History</span>
                    </span>
                    <span className="text-[10px] text-slate-400">
                      {statusHistory.length} {statusHistory.length === 1 ? "change" : "changes"}
                    </span>
                  </div>

                  {loadingStatusHistory ? (
                    <p className="text-[11px] text-slate-400 italic">Loading status history...</p>
                  ) : statusHistory.length === 0 ? (
                    <p className="text-[11px] text-slate-400 italic">No status changes recorded yet.</p>
                  ) : (
                    <div className="space-y-1.5 max-h-36 overflow-y-auto pr-1">
                      {statusHistory.map((h, idx) => (
                        <div
                          key={h.id || `${h.changed_at}-${idx}`}
                          className="p-2 bg-white border border-slate-200/80 rounded flex items-start justify-between gap-2 text-[11px]"
                        >
                          <div className="min-w-0">
                            <div className="font-medium text-slate-800 flex items-center gap-1 flex-wrap">
                              <span className="text-slate-500">{h.from_status || "Initial"}</span>
                              <span className="text-slate-400">→</span>
                              <span className="font-semibold text-slate-900">{h.to_status}</span>
                            </div>
                            <div className="text-[10px] text-slate-500 mt-0.5">
                              Changed by{" "}
                              <span className="font-medium text-slate-700">
                                {h.changed_by_name || "System"}
                              </span>
                              {h.changed_by_email ? ` (${h.changed_by_email})` : ""}
                            </div>
                            {h.remarks && (
                              <div className="text-[10px] text-slate-400 mt-0.5 truncate" title={h.remarks}>
                                {h.remarks}
                              </div>
                            )}
                          </div>
                          <span className="text-[10px] text-slate-400 whitespace-nowrap shrink-0">
                            {formatTime(h.changed_at)}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              {/* Attributes Grid */}
              <div className="grid grid-cols-2 gap-3">
                <div className="p-3 bg-white border border-slate-200 rounded">
                  <span className="text-slate-400 block text-[11px] mb-0.5">Phone</span>
                  <span className="font-mono font-semibold text-slate-800 text-sm">
                    {activeCandidate.phone}
                  </span>
                </div>
                <div className="p-3 bg-white border border-slate-200 rounded">
                  <span className="text-slate-400 block text-[11px] mb-0.5">Email</span>
                  {activeCandidate.email ? (
                    <span className="font-medium text-slate-800 text-xs truncate block">
                      {activeCandidate.email}
                    </span>
                  ) : getUnverifiedOcrEmail(activeCandidate) ? (
                    <div className="space-y-1">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="font-medium text-slate-800 text-xs truncate">
                          {getUnverifiedOcrEmail(activeCandidate)}
                        </span>
                        <span className="px-1.5 py-0.5 text-[10px] font-medium bg-amber-100 text-amber-800 rounded">
                          Unverified (OCR)
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={() =>
                          handleConfirmUnverifiedEmail(
                            activeCandidate,
                            getUnverifiedOcrEmail(activeCandidate) || ""
                          )
                        }
                        className="text-[11px] font-medium text-blue-600 hover:underline"
                      >
                        Confirm & save email
                      </button>
                    </div>
                  ) : (
                    <span className="font-medium text-slate-800 text-xs truncate block">
                      Not Provided
                    </span>
                  )}
                </div>
                <div className="p-3 bg-white border border-slate-200 rounded">
                  <span className="text-slate-400 block text-[11px] mb-0.5">Location</span>
                  <span className="font-medium text-slate-800 text-xs">
                    {activeCandidate.location || "Unspecified"}
                  </span>
                </div>
                <div className="p-3 bg-white border border-slate-200 rounded">
                  <span className="text-slate-400 block text-[11px] mb-0.5">Qualification</span>
                  <span className="font-medium text-slate-800 text-xs">
                    {activeCandidate.last_qualification || "Not Detected"}
                  </span>
                </div>
              </div>

              {/* Unreadable Resume Alert Card */}
              {(activeCandidate.resume_status === "resume_unreadable" ||
                activeCandidate.extracted_attributes?.resume_status === "resume_unreadable" ||
                (activeCandidate.flags || []).includes("resume_unreadable")) && (
                <div className="p-3 bg-rose-50 border border-rose-300 rounded">
                  <div className="flex items-center gap-1.5 text-rose-900 font-semibold text-xs mb-1">
                    <AlertCircle className="w-4 h-4 text-rose-600" />
                    <span>
                      {activeCandidate.recruiter_message ||
                        activeCandidate.extracted_attributes?.recruiter_message ||
                        "Please upload a clearer resume"}
                    </span>
                  </div>
                  {(activeCandidate.unreadable_reason || activeCandidate.extracted_attributes?.unreadable_reason) && (
                    <p className="text-[11px] text-rose-700">
                      Reason:{" "}
                      <code className="bg-rose-100 px-1 py-0.5 rounded">
                        {activeCandidate.unreadable_reason || activeCandidate.extracted_attributes?.unreadable_reason}
                      </code>
                    </p>
                  )}
                </div>
              )}

              {/* Flags Alert Card */}
              {activeCandidate.extracted_attributes?.is_renamed && (
                <div className="p-3 bg-purple-50 border border-purple-200 rounded">
                  <div className="flex items-center gap-1.5 text-purple-900 font-semibold text-xs mb-1">
                    <AlertCircle className="w-4 h-4 text-purple-600" />
                    <span>Renamed in Google Drive</span>
                  </div>
                  <p className="text-[11px] text-purple-700">
                    Previous path:{" "}
                    <code className="bg-purple-100 px-1 py-0.5 rounded">
                      {activeCandidate.extracted_attributes?.previous_path}
                    </code>
                  </p>
                </div>
              )}

              {/* Duplicate Detection & Audit Card */}
              {(loadingCandidateDuplicates ||
                candidateDuplicates.length > 0 ||
                (activeCandidate.flags || []).includes("duplicate_resume_uploaded") ||
                ((activeCandidate.extracted_attributes?.duplicate_files || []).length > 0)) && (
                  <div className="p-3 bg-amber-50 border border-amber-300 rounded shadow-2xs space-y-2">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-1.5 text-amber-950 font-semibold text-xs">
                        <AlertCircle className="w-4 h-4 text-amber-600" />
                        <span>Duplicate Detection Audit ({candidateDuplicates.length || (activeCandidate.extracted_attributes?.duplicate_files || []).length})</span>
                      </div>
                      {loadingCandidateDuplicates && (
                        <span className="text-[10px] text-amber-700">Loading details...</span>
                      )}
                    </div>

                    {candidateDuplicates.length > 0 ? (
                      <div className="space-y-2">
                        {candidateDuplicates.map((ev) => {
                          const isExpanded = expandedDuplicateId === ev.id;
                          const matchedSet = new Set(ev.matched_fields || []);
                          const isIdentity = ev.detection_type === "identity_match";
                          return (
                            <div key={ev.id} className="bg-white/90 border border-amber-200 rounded p-2 text-[11px]">
                              <button
                                type="button"
                                onClick={() => setExpandedDuplicateId(isExpanded ? null : ev.id)}
                                className="w-full flex items-center justify-between gap-2 text-left cursor-pointer"
                              >
                                <div className="min-w-0">
                                  <div className="flex items-center gap-1.5 flex-wrap">
                                    <span className="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-amber-100 text-amber-900 border border-amber-300">
                                      {DETECTION_LABELS[ev.detection_type] || ev.detection_type}
                                    </span>
                                    <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-emerald-50 text-emerald-800 border border-emerald-200">
                                      {ACTION_LABELS[ev.action_taken] || ev.action_taken}
                                    </span>
                                    {ev.application_created && (
                                      <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-blue-50 text-blue-800 border border-blue-200">
                                        Application Created
                                      </span>
                                    )}
                                  </div>
                                  <p className="font-mono text-[10px] text-slate-700 truncate mt-1">
                                    {ev.uploaded_file_name || ev.uploaded_file_id}
                                  </p>
                                </div>
                                <span className="text-[10px] text-amber-800 font-medium shrink-0">
                                  {isExpanded ? "Hide" : "Details"}
                                </span>
                              </button>

                              {isExpanded && (
                                <div className="mt-2 pt-2 border-t border-amber-100 space-y-1.5 text-[11px]">
                                  <div className="grid grid-cols-2 gap-x-2 gap-y-1">
                                    <span className="text-slate-500">Uploaded File:</span>
                                    <span className="font-mono text-slate-900 break-all">{ev.uploaded_file_name || ev.uploaded_file_id}</span>

                                    <span className="text-slate-500">Existing Resume:</span>
                                    <span className="font-mono text-slate-900 break-all">{ev.matched_file_name || ev.matched_file_id || "—"}</span>

                                    <span className="text-slate-500">Uploaded Path:</span>
                                    <span className="font-mono text-slate-700 break-all">{ev.uploaded_folder_path || "—"}</span>

                                    <span className="text-slate-500">Existing Path:</span>
                                    <span className="font-mono text-slate-700 break-all">{ev.matched_folder_path || "—"}</span>

                                    {isIdentity && (
                                      <>
                                        <span className="text-slate-500">Mobile Match:</span>
                                        <span className={matchedSet.has("mobile") ? "text-emerald-700 font-semibold" : "text-slate-500"}>
                                          {matchedSet.has("mobile") ? "Yes (+4)" : "No"}
                                        </span>

                                        <span className="text-slate-500">Email Match:</span>
                                        <span className={matchedSet.has("email") ? "text-emerald-700 font-semibold" : "text-slate-500"}>
                                          {matchedSet.has("email") ? "Yes (+4)" : "No"}
                                        </span>

                                        <span className="text-slate-500">Name Match:</span>
                                        <span className={matchedSet.has("name") ? "text-emerald-700 font-semibold" : "text-slate-500"}>
                                          {matchedSet.has("name") ? "Yes (+2)" : "No"}
                                        </span>

                                        <span className="text-slate-500">Matching Score:</span>
                                        <span className="font-semibold text-slate-900">
                                          {ev.matching_score != null ? `${ev.matching_score}/10` : "—"}
                                        </span>
                                      </>
                                    )}

                                    {ev.fields_backfilled && ev.fields_backfilled.length > 0 && (
                                      <>
                                        <span className="text-slate-500">Fields Backfilled:</span>
                                        <span className="text-emerald-800 font-medium">{ev.fields_backfilled.join(", ")}</span>
                                      </>
                                    )}

                                    {ev.fields_changed && Object.keys(ev.fields_changed).length > 0 && (
                                      <>
                                        <span className="text-slate-500">Changed Info:</span>
                                        <span className="text-amber-900">
                                          {Object.entries(ev.fields_changed)
                                            .map(([k, v]) => `${k}: "${v?.existing || ""}" → "${v?.uploaded || ""}"`)
                                            .join("; ")}
                                        </span>
                                      </>
                                    )}
                                  </div>
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <>
                        <p className="text-[11px] text-amber-800">
                          This candidate was already present in the dashboard. Duplicate resume uploads were linked to this record:
                        </p>
                        <div className="space-y-1">
                          {(activeCandidate.extracted_attributes?.duplicate_files || []).map(
                            (p: string, i: number) => (
                              <div
                                key={i}
                                className="bg-amber-100/80 text-amber-900 px-2 py-1 rounded text-[11px] font-mono break-all border border-amber-200"
                              >
                                {p}
                              </div>
                            )
                          )}
                        </div>
                      </>
                    )}
                  </div>
                )}

              {/* All Locations & Circles Present */}
              {activeCandidate.locations_present && activeCandidate.locations_present.length > 0 && (
                <div className="p-3 bg-slate-50 border border-slate-200 rounded">
                  <div className="flex items-center justify-between mb-2">
                    <span className="font-semibold text-slate-800 uppercase tracking-wider text-[11px] flex items-center gap-1.5">
                      <MapPin className="w-3.5 h-3.5 text-rose-500" />
                      <span>Locations & Circles Present ({activeCandidate.locations_present.length})</span>
                    </span>
                    <span className="text-[10px] text-slate-400 font-mono">
                      Single candidate in database
                    </span>
                  </div>
                  <div className="space-y-2">
                    {activeCandidate.locations_present.map((loc, idx) => (
                      <div
                        key={idx}
                        className="p-2 bg-white border border-slate-200 rounded flex items-center justify-between gap-2"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="font-semibold text-slate-800 text-xs">
                              {loc.client_name} — {loc.site_name}
                            </span>
                            {loc.role_name && (
                              <span className="px-1.5 py-0.2 bg-slate-100 text-slate-700 rounded text-[10px] font-medium border border-slate-200">
                                {loc.role_name}
                              </span>
                            )}
                          </div>
                          {loc.path && (
                            <p className="text-[10px] text-slate-400 font-mono truncate mt-0.5">
                              {loc.path}
                            </p>
                          )}
                        </div>
                        {loc.file_id && (
                          <a
                            href={`https://drive.google.com/file/d/${loc.file_id}/view`}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 px-2 py-1 text-[10px] font-semibold text-rose-600 bg-rose-50 hover:bg-rose-100 border border-rose-200 rounded shrink-0 transition-colors"
                          >
                            <ExternalLink className="w-2.5 h-2.5" />
                            <span>Resume</span>
                          </a>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* AI Screening Report Section */}
              <div>
                <div className="flex items-center justify-between mb-2">
                  <span className="font-semibold text-slate-700 uppercase tracking-wider text-[11px] flex items-center gap-1.5">
                    <Mic className="w-3.5 h-3.5 text-rose-500" />
                    AI Screening Report
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => fetchScreeningReport(activeCandidate.id)}
                      disabled={screeningReportLoading}
                      className="text-slate-500 hover:text-slate-800 text-[11px] font-medium flex items-center gap-1 cursor-pointer disabled:opacity-50"
                    >
                      <RefreshCw className={`w-3 h-3 ${screeningReportLoading ? "animate-spin" : ""}`} />
                      <span>Refresh</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setAiScreeningCandidates([activeCandidate])}
                      className="text-rose-600 hover:underline text-[11px] font-medium cursor-pointer"
                    >
                      + AI Call
                    </button>
                  </div>
                </div>

                {screeningReportLoading && !screeningReport ? (
                  <div className="p-3 bg-slate-50 border border-slate-200 rounded text-slate-500 text-xs flex items-center gap-2">
                    <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                    <span>Loading AI screening report...</span>
                  </div>
                ) : screeningReportError ? (
                  <div className="p-3 bg-rose-50 border border-rose-200 rounded text-rose-700 text-xs flex items-center gap-2">
                    <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                    <span>{screeningReportError}</span>
                  </div>
                ) : !screeningReport ||
                  (!screeningReport.latest_cycle &&
                    !screeningReport.screening_result &&
                    !screeningReport.latest_recording &&
                    (!screeningReport.interactions || screeningReport.interactions.length === 0)) ? (
                  <div className="p-3 bg-slate-50 border border-slate-200 rounded text-slate-500 text-xs flex items-center justify-between">
                    <span className="italic">No AI screening report or call recorded yet.</span>
                  </div>
                ) : (
                  <div className="space-y-3">
                    {/* Latest Cycle & Assessment Summary */}
                    {(screeningReport.latest_cycle || screeningReport.screening_result) && (
                      <div className="p-3 bg-slate-50 border border-slate-200 rounded space-y-2">
                        <div className="flex items-center justify-between gap-2 flex-wrap">
                          {screeningReport.latest_cycle && (
                            <div className="flex items-center gap-1.5">
                              <span className="text-[11px] font-semibold text-slate-700">
                                Cycle #{screeningReport.latest_cycle.cycle_number}
                              </span>
                              <span
                                className={`text-[10px] font-semibold px-2 py-0.5 rounded-full ${
                                  screeningReport.latest_cycle.status === "COMPLETED"
                                    ? "bg-emerald-100 text-emerald-700"
                                    : screeningReport.latest_cycle.status === "FAILED"
                                    ? "bg-rose-100 text-rose-700"
                                    : "bg-amber-100 text-amber-700"
                                }`}
                              >
                                {screeningReport.latest_cycle.status}
                              </span>
                            </div>
                          )}

                          {screeningReport.screening_result && (
                            <div className="flex items-center gap-2">
                              {screeningReport.screening_result.match_score !== null &&
                                screeningReport.screening_result.match_score !== undefined && (
                                  <span className="text-[11px] font-semibold bg-slate-900 text-white px-2 py-0.5 rounded">
                                    Score: {screeningReport.screening_result.match_score}
                                  </span>
                                )}
                              {screeningReport.screening_result.recommendation && (
                                <span
                                  className={`text-[10px] font-semibold uppercase px-2 py-0.5 rounded border ${
                                    screeningReport.screening_result.recommendation === "shortlist"
                                      ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                                      : screeningReport.screening_result.recommendation === "reject"
                                      ? "bg-rose-50 text-rose-700 border-rose-200"
                                      : "bg-amber-50 text-amber-700 border-amber-200"
                                  }`}
                                >
                                  {screeningReport.screening_result.recommendation}
                                </span>
                              )}
                            </div>
                          )}
                        </div>

                        {screeningReport.latest_cycle?.failure_reason && (
                          <p className="text-[11px] text-rose-600 bg-rose-50 border border-rose-100 rounded px-2 py-1">
                            {screeningReport.latest_cycle.failure_reason}
                          </p>
                        )}

                        {screeningReport.screening_result?.notes && (
                          <p className="text-xs text-slate-700 leading-relaxed">
                            {screeningReport.screening_result.notes}
                          </p>
                        )}
                      </div>
                    )}

                    {/* Audio Recording & Transcript */}
                    {screeningReport.latest_recording && (
                      <div className="p-3 bg-white border border-slate-200 rounded space-y-2.5">
                        <div className="flex items-center justify-between text-[11px] text-slate-500">
                          <span className="font-semibold text-slate-700">Call Recording & Transcript</span>
                          <div className="flex items-center gap-2">
                            {screeningReport.latest_recording.duration_seconds != null && (
                              <span>{screeningReport.latest_recording.duration_seconds}s</span>
                            )}
                            {screeningReport.latest_recording.sentiment && (
                              <span className="px-1.5 py-0.5 bg-slate-100 rounded text-slate-600 capitalize">
                                {screeningReport.latest_recording.sentiment}
                              </span>
                            )}
                          </div>
                        </div>

                        {screeningReport.latest_recording.storage_url &&
                          screeningReport.latest_recording.storage_url.startsWith("http") && (
                            <audio
                              controls
                              src={screeningReport.latest_recording.storage_url}
                              className="w-full h-8"
                            />
                          )}

                        {screeningReport.latest_recording.transcription ? (
                          <div className="p-2.5 bg-slate-50 border border-slate-200 rounded max-h-48 overflow-y-auto text-[11px] text-slate-700 whitespace-pre-wrap leading-relaxed">
                            {screeningReport.latest_recording.transcription}
                          </div>
                        ) : (
                          <p className="text-[11px] text-slate-400 italic">
                            Transcript not available yet.
                          </p>
                        )}
                      </div>
                    )}

                    {/* Generated Screening Report */}
                    <div className="p-3 bg-white border border-slate-200 rounded space-y-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[11px] font-semibold text-slate-700">
                          Generated Screening Report
                        </span>
                        <span
                          className={`text-[10px] font-semibold uppercase px-2 py-0.5 rounded-full ${
                            generatedReport?.report_status === "ready"
                              ? "bg-emerald-100 text-emerald-700"
                              : generatedReport?.report_status === "partial"
                              ? "bg-amber-100 text-amber-700"
                              : generatedReport?.report_status === "failed"
                              ? "bg-rose-100 text-rose-700"
                              : "bg-slate-100 text-slate-600"
                          }`}
                        >
                          {generatedReportLoading
                            ? "Loading..."
                            : generatedReport?.report_status || "not_generated"}
                        </span>
                      </div>

                      {generatedReport?.report_generated_at && (
                        <div className="text-[10px] text-slate-500">
                          Generated: {formatTime(generatedReport.report_generated_at)}
                        </div>
                      )}

                      {generatedReport?.report_error && (
                        <p className="text-[11px] text-amber-700 bg-amber-50 border border-amber-200 rounded px-2 py-1">
                          {generatedReport.report_error}
                        </p>
                      )}

                      <div className="flex items-center gap-2 pt-0.5">
                        <button
                          type="button"
                          onClick={() => setShowFullReportModal(true)}
                          disabled={!generatedReport?.report_data}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded text-[11px] font-medium bg-slate-900 text-white hover:bg-slate-800 disabled:opacity-40 cursor-pointer"
                        >
                          <Eye className="w-3.5 h-3.5" />
                          <span>View Full Report</span>
                        </button>
                        <button
                          type="button"
                          onClick={handleDownloadReportPdf}
                          disabled={!generatedReport?.report_data || downloadingReportPdf}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded text-[11px] font-medium border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-40 cursor-pointer"
                        >
                          <Download className="w-3.5 h-3.5" />
                          <span>{downloadingReportPdf ? "Generating..." : "Download PDF"}</span>
                        </button>
                      </div>
                    </div>

                    {/* Call Attempts / Interactions */}
                    {screeningReport.interactions && screeningReport.interactions.length > 0 && (
                      <div className="space-y-1.5">
                        <span className="text-[10px] font-semibold text-slate-500 uppercase tracking-wider block">
                          Call Attempts ({screeningReport.interactions.length})
                        </span>
                        {screeningReport.interactions.map((attempt: any) => (
                          <div
                            key={attempt.id}
                            className="p-2 bg-slate-50 border border-slate-200 rounded flex items-center justify-between text-[11px]"
                          >
                            <div className="flex items-center gap-2">
                              <span className="font-medium text-slate-700">
                                Attempt #{attempt.interaction_number}
                              </span>
                              <span className="px-1.5 py-0.5 rounded bg-white border border-slate-200 text-slate-600 text-[10px] font-medium">
                                {attempt.status}
                              </span>
                              {attempt.connectivity_status && (
                                <span className="text-slate-500 text-[10px]">
                                  ({attempt.connectivity_status})
                                </span>
                              )}
                            </div>
                            <div className="text-[10px] text-slate-400 flex items-center gap-2">
                              {attempt.call_duration_seconds != null && (
                                <span>{attempt.call_duration_seconds}s</span>
                              )}
                              <span>{formatTime(attempt.completed_at || attempt.created_at)}</span>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Notes / Comments summary */}
              <div>
                <div className="flex items-center justify-between mb-2">
                  <span className="font-semibold text-slate-700 uppercase tracking-wider text-[11px]">
                    Candidate Notes ({activeCandidate.notes?.length || 0})
                  </span>
                  <button
                    onClick={() => {
                      setNotesModalCandidate(activeCandidate);
                    }}
                    className="text-rose-600 hover:underline text-[11px] font-medium"
                  >
                    + Add Note
                  </button>
                </div>
                <div className="space-y-1.5">
                  {(activeCandidate.notes || []).length === 0 ? (
                    <p className="text-slate-400 italic">No notes recorded yet.</p>
                  ) : (
                    (activeCandidate.notes || []).map((n) => (
                      <div key={n.id} className="p-2.5 bg-slate-50 border border-slate-200 rounded">
                        <p className="text-slate-800">{n.text}</p>
                        <span className="text-[10px] text-slate-400 mt-1 block">
                          {n.author} • {formatTime(n.created_at)}
                        </span>
                      </div>
                    ))
                  )}
                </div>
              </div>

              {/* Raw Parsed Content */}
              <div>
                <span className="font-semibold text-slate-700 uppercase tracking-wider text-[11px] block mb-2">
                  Extracted Resume Text
                </span>
                <div className="p-3 bg-slate-900 text-slate-100 rounded font-mono text-[11px] max-h-64 overflow-y-auto leading-relaxed">
                  <pre className="whitespace-pre-wrap">
                    {activeCandidate.extracted_attributes?.raw_preview ||
                      "Full extracted resume content stored in database."}
                  </pre>
                </div>
              </div>
            </div>

            {/* Footer */}
            <div className="p-3 border-t border-slate-200 bg-slate-50 flex items-center justify-between">
              <span className="text-[11px] text-slate-400 font-mono">
                ID: {activeCandidate.id.slice(0, 8)}...
              </span>
              <div className="flex items-center gap-2">
                {(isAdmin || canAccessModule("offers") || canAccessModule("onboarding")) && (
                  <Link
                    href={`/offers?action=create&candidate_id=${activeCandidate.id}`}
                    className="px-3 py-1.5 bg-indigo-600 hover:bg-indigo-700 text-white rounded text-xs font-semibold flex items-center gap-1.5 transition-colors"
                  >
                    <Send className="w-3.5 h-3.5" />
                    <span>Create Offer</span>
                  </Link>
                )}
                {activeCandidate.drive_file_id && (
                  <a
                    href={`https://drive.google.com/file/d/${activeCandidate.drive_file_id}/view`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="px-3 py-1.5 bg-[#fca5a5] hover:bg-[#f87171] text-white rounded text-xs font-semibold flex items-center gap-1.5 transition-colors"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                    <span>Open Resume</span>
                  </a>
                )}
                <button
                  type="button"
                  onClick={() => setActiveCandidate(null)}
                  className="px-3 py-1.5 bg-slate-800 hover:bg-slate-900 text-white rounded text-xs font-medium"
                >
                  Close
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* =========================================================================
          NOTES & AUDIO VOICE TRANSCRIPTION MODAL
      ========================================================================== */}
      {notesModalCandidate && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 backdrop-blur-2xs p-4">
          <div className="bg-white rounded-lg shadow-xl w-full max-w-md border border-slate-200 overflow-hidden">
            {/* Modal Header */}
            <div className="p-4 border-b border-slate-100 flex items-center justify-between bg-slate-50">
              <div className="flex items-center gap-2">
                <Mic className="w-4 h-4 text-rose-500" />
                <h3 className="font-semibold text-sm text-slate-900">
                  Notes & Voice for {notesModalCandidate.first_name} {notesModalCandidate.last_name || ""}
                </h3>
              </div>
              <button
                onClick={() => {
                  stopVoiceRecording();
                  setNotesModalCandidate(null);
                }}
                className="p-1 text-slate-400 hover:text-slate-600 rounded cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* Speech error notice */}
            {speechError && (
              <div className="px-4 py-2 bg-rose-50 border-b border-rose-200 text-rose-700 text-[11px] flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <AlertCircle className="w-3.5 h-3.5 text-rose-600 shrink-0" />
                  <span>{speechError}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setSpeechError(null)}
                  className="text-rose-500 hover:text-rose-800 text-[10px] font-bold"
                >
                  ✕
                </button>
              </div>
            )}

            {/* Active live recording banner */}
            {isRecordingNote && (
              <div className="px-4 py-2 bg-rose-50/80 border-b border-rose-200 text-rose-800 text-xs flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <span className="w-2.5 h-2.5 rounded-full bg-rose-600 animate-ping"></span>
                  <span className="font-semibold text-[11px]">Microphone Active — Listening & transcribing live...</span>
                </div>
                <button
                  type="button"
                  onClick={stopVoiceRecording}
                  className="px-2 py-0.5 bg-rose-600 hover:bg-rose-700 text-white text-[10px] font-semibold rounded shadow-2xs cursor-pointer"
                >
                  Stop Recording
                </button>
              </div>
            )}

            {/* Notes List */}
            <div className="p-4 max-h-72 overflow-y-auto space-y-2 text-xs">
              {(notesModalCandidate.notes || []).length === 0 ? (
                <div className="text-center py-6 text-slate-400">
                  <Mic className="w-6 h-6 mx-auto mb-1 text-slate-300" />
                  <p className="font-medium text-slate-500">No notes recorded yet.</p>
                  <p className="text-[11px] text-slate-400 mt-1">
                    Click the microphone below to speak and transcribe, or type directly.
                  </p>
                </div>
              ) : (
                notesModalCandidate.notes?.map((n) => (
                  <div key={n.id} className="p-2.5 bg-slate-50 border border-slate-200 rounded">
                    <p className="text-slate-800">{n.text}</p>
                    <span className="text-[10px] text-slate-400 mt-1 block">
                      {n.author} • {formatTime(n.created_at)}
                    </span>
                  </div>
                ))
              )}
            </div>

            {/* Dictation & Note Input Footer */}
            <div className="p-3 border-t border-slate-100 bg-white">
              <div className="flex items-center gap-2">
                {/* Voice Record Toggle Button */}
                <button
                  type="button"
                  onClick={toggleVoiceRecording}
                  className={`p-2 rounded-lg border transition-all flex items-center justify-center cursor-pointer shrink-0 ${isRecordingNote
                      ? "bg-rose-600 text-white border-rose-600 shadow-md animate-pulse"
                      : "bg-slate-100 hover:bg-slate-200 text-slate-700 border-slate-200 hover:text-slate-900"
                    }`}
                  title={isRecordingNote ? "Click to stop recording" : "Click to speak & transcribe note"}
                >
                  {isRecordingNote ? (
                    <Square className="w-4 h-4 fill-white" />
                  ) : (
                    <Mic className="w-4 h-4 text-rose-500" />
                  )}
                </button>

                {/* Input box */}
                <input
                  type="text"
                  placeholder={
                    isRecordingNote
                      ? "Listening... Speak your note now"
                      : "Type recruiter note or click mic to dictate..."
                  }
                  value={newNoteText}
                  onChange={(e) => setNewNoteText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      if (isRecordingNote) stopVoiceRecording();
                      handleAddNote(notesModalCandidate.id);
                    }
                  }}
                  className={`flex-1 px-3 py-1.5 text-xs border rounded focus:outline-none transition-colors ${isRecordingNote
                      ? "border-rose-400 bg-rose-50/20 text-slate-900 focus:border-rose-500"
                      : "border-slate-200 bg-white text-slate-800 focus:border-slate-400"
                    }`}
                />

                {/* Submit button */}
                <button
                  onClick={() => {
                    if (isRecordingNote) stopVoiceRecording();
                    handleAddNote(notesModalCandidate.id);
                  }}
                  disabled={!newNoteText.trim() || isSubmittingNote}
                  className="px-3.5 py-1.5 bg-[#fca5a5] hover:bg-[#f87171] text-white rounded text-xs font-semibold disabled:opacity-50 transition-colors flex items-center gap-1 cursor-pointer shrink-0"
                >
                  <Send className="w-3.5 h-3.5" />
                  <span>Add</span>
                </button>
              </div>

              {/* Sub-label helper */}
              <div className="mt-1.5 flex items-center justify-between text-[10px] text-slate-400 px-1">
                <span>
                  {isRecordingNote ? "🔴 Listening... Speak clearly into your mic" : "🎙️ Click mic to dictate live note"}
                </span>
                {newNoteText && (
                  <button
                    type="button"
                    onClick={() => setNewNoteText("")}
                    className="text-slate-400 hover:text-slate-600 underline cursor-pointer"
                  >
                    Clear text
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Team & User Provisioning Modal */}
      <TeamManagementModal
        isOpen={teamModalOpen}
        onClose={() => setTeamModalOpen(false)}
        token={session?.access_token}
        tenantId={profile?.tenant_id || "a0000000-0000-0000-0000-000000000001"}
        tenantName={profile?.tenant_name || "AT BiZ Workforce Solutions Ltd."}
        isDeveloper={isDeveloper}
        clients={allClientsList}
        onPermissionsUpdated={() => refreshProfile()}
      />

      {/* Change Password Modal */}
      {changePasswordModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/40 backdrop-blur-2xs">
          <div className="bg-white rounded-lg shadow-xl border border-slate-200 w-full max-w-sm overflow-hidden animate-in fade-in zoom-in-95">
            <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-semibold text-slate-900">Change Password</h3>
                <p className="text-[11px] text-slate-500 mt-0.5 truncate max-w-[240px]">
                  {user?.email}
                </p>
              </div>
              <button
                onClick={() => {
                  setChangePasswordModalOpen(false);
                  setPwdError(null);
                  setPwdSuccess(false);
                  setNewPassword("");
                  setConfirmPassword("");
                }}
                className="p-1 text-slate-400 hover:text-slate-600 hover:bg-slate-100 rounded transition cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-5">
              {pwdSuccess ? (
                <div className="py-6 text-center">
                  <CheckCircle2 className="w-8 h-8 text-emerald-600 mx-auto mb-2" />
                  <div className="text-xs font-semibold text-slate-900">Password Updated Successfully</div>
                  <div className="text-[11px] text-slate-500 mt-0.5">Your account password has been changed.</div>
                </div>
              ) : (
                <form onSubmit={handleUpdatePassword} className="space-y-3.5">
                  {pwdError && (
                    <div className="p-2.5 bg-[#fce7e7] border border-[#fca5a5] text-[#991b1b] rounded text-xs flex items-center gap-2">
                      <AlertCircle className="w-3.5 h-3.5 shrink-0 text-[#991b1b]" />
                      <span>{pwdError}</span>
                    </div>
                  )}

                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">
                      New Password
                    </label>
                    <div className="relative">
                      <input
                        type={showNewPassword ? "text" : "password"}
                        value={newPassword}
                        onChange={(e) => setNewPassword(e.target.value)}
                        placeholder="At least 6 characters"
                        required
                        className="w-full text-xs border border-slate-300 rounded px-3 py-1.5 pr-8 text-slate-900 focus:outline-none focus:border-slate-900 focus:ring-1 focus:ring-slate-900"
                      />
                      <button
                        type="button"
                        onClick={() => setShowNewPassword(!showNewPassword)}
                        className="absolute right-2.5 top-2 text-slate-400 hover:text-slate-600"
                      >
                        {showNewPassword ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                      </button>
                    </div>
                  </div>

                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">
                      Confirm New Password
                    </label>
                    <input
                      type={showNewPassword ? "text" : "password"}
                      value={confirmPassword}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      placeholder="Repeat new password"
                      required
                      className="w-full text-xs border border-slate-300 rounded px-3 py-1.5 text-slate-900 focus:outline-none focus:border-slate-900 focus:ring-1 focus:ring-slate-900"
                    />
                  </div>

                  <div className="flex justify-end gap-2 pt-2 border-t border-slate-100">
                    <button
                      type="button"
                      onClick={() => {
                        setChangePasswordModalOpen(false);
                        setPwdError(null);
                        setNewPassword("");
                        setConfirmPassword("");
                      }}
                      className="px-3 py-1.5 text-xs font-medium text-slate-600 hover:text-slate-900 hover:bg-slate-100 rounded transition cursor-pointer"
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      disabled={pwdSubmitting}
                      className="px-3.5 py-1.5 text-xs font-semibold bg-slate-900 hover:bg-black text-white rounded transition shadow-2xs cursor-pointer disabled:opacity-50"
                    >
                      {pwdSubmitting ? "Updating..." : "Update Password"}
                    </button>
                  </div>
                </form>
              )}
            </div>
          </div>
        </div>
      )}

      {editingCandidate && (
        <div
          className="fixed inset-0 z-50 bg-slate-900/40 backdrop-blur-[1px] flex items-center justify-center p-4"
          onClick={() => !editSaving && setEditingCandidate(null)}
        >
          <div
            className="bg-white rounded-lg shadow-xl border border-slate-200 w-full max-w-lg overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-3.5 border-b border-slate-200 bg-slate-50 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Pencil className="w-4 h-4 text-rose-600" />
                <h3 className="text-sm font-bold text-slate-900">
                  Edit Candidate: {editingCandidate.first_name} {editingCandidate.last_name || ""}
                </h3>
              </div>
              <button
                type="button"
                disabled={editSaving}
                onClick={() => setEditingCandidate(null)}
                className="p-1 text-slate-400 hover:text-slate-700 rounded cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleSaveCandidateEdit} className="p-5 space-y-3.5 text-xs">
              {editError && (
                <div className="p-2.5 bg-rose-50 border border-rose-200 text-rose-700 rounded flex items-center gap-2">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{editError}</span>
                </div>
              )}

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                    First Name *
                  </label>
                  <input
                    type="text"
                    required
                    value={editForm.first_name}
                    onChange={(e) => setEditForm((f) => ({ ...f, first_name: e.target.value }))}
                    className="w-full border border-slate-300 rounded px-2.5 py-1.5 text-slate-800 focus:outline-none focus:border-rose-500"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                    Last Name
                  </label>
                  <input
                    type="text"
                    value={editForm.last_name}
                    onChange={(e) => setEditForm((f) => ({ ...f, last_name: e.target.value }))}
                    className="w-full border border-slate-300 rounded px-2.5 py-1.5 text-slate-800 focus:outline-none focus:border-rose-500"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                    Phone Number
                  </label>
                  <input
                    type="text"
                    placeholder="+919876543210"
                    value={editForm.phone}
                    onChange={(e) => setEditForm((f) => ({ ...f, phone: e.target.value }))}
                    className="w-full border border-slate-300 rounded px-2.5 py-1.5 font-mono text-slate-800 focus:outline-none focus:border-rose-500"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                    Email
                  </label>
                  <input
                    type="email"
                    placeholder="name@example.com"
                    value={editForm.email}
                    onChange={(e) => setEditForm((f) => ({ ...f, email: e.target.value }))}
                    className="w-full border border-slate-300 rounded px-2.5 py-1.5 text-slate-800 focus:outline-none focus:border-rose-500"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                    Location
                  </label>
                  <input
                    type="text"
                    value={editForm.location}
                    onChange={(e) => setEditForm((f) => ({ ...f, location: e.target.value }))}
                    className="w-full border border-slate-300 rounded px-2.5 py-1.5 text-slate-800 focus:outline-none focus:border-rose-500"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                    Date of Birth
                  </label>
                  <input
                    type="date"
                    value={editForm.dob}
                    onChange={(e) => setEditForm((f) => ({ ...f, dob: e.target.value }))}
                    className="w-full border border-slate-300 rounded px-2.5 py-1.5 text-slate-800 focus:outline-none focus:border-rose-500"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                    Qualification
                  </label>
                  <input
                    type="text"
                    value={editForm.last_qualification}
                    onChange={(e) => setEditForm((f) => ({ ...f, last_qualification: e.target.value }))}
                    className="w-full border border-slate-300 rounded px-2.5 py-1.5 text-slate-800 focus:outline-none focus:border-rose-500"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                    Experience (Years)
                  </label>
                  <input
                    type="number"
                    step="0.5"
                    min="0"
                    value={editForm.experience_years}
                    onChange={(e) => setEditForm((f) => ({ ...f, experience_years: e.target.value }))}
                    className="w-full border border-slate-300 rounded px-2.5 py-1.5 text-slate-800 focus:outline-none focus:border-rose-500"
                  />
                </div>
              </div>

              <div className="pt-2 border-t border-slate-100 flex items-center justify-end gap-2">
                <button
                  type="button"
                  disabled={editSaving}
                  onClick={() => setEditingCandidate(null)}
                  className="px-3.5 py-1.5 rounded border border-slate-300 text-slate-700 hover:bg-slate-50 font-medium cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={editSaving}
                  className="px-4 py-1.5 rounded bg-[#dc2626] hover:bg-rose-700 text-white font-semibold disabled:opacity-50 cursor-pointer"
                >
                  {editSaving ? "Saving..." : "Save Changes"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <AiScreeningModal
        isOpen={!!aiScreeningCandidates}
        onClose={() => setAiScreeningCandidates(null)}
        selectedCandidates={aiScreeningCandidates || []}
        token={session?.access_token}
        onSuccess={() => {
          fetchCandidates();
          setSelectedCandidates({});
          if (activeCandidate?.id) {
            fetchScreeningReport(activeCandidate.id);
          }
        }}
      />

      <ScreeningReportModal
        isOpen={showFullReportModal}
        onClose={() => setShowFullReportModal(false)}
        reportData={generatedReport?.report_data || null}
        reportStatus={generatedReport?.report_status || "not_generated"}
        onDownloadPdf={handleDownloadReportPdf}
        downloadingPdf={downloadingReportPdf}
      />

      {/* Synced Resumes Log Modal */}
      {showSyncedFilesModal && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-2xl border border-slate-200 w-full max-w-4xl max-h-[85vh] flex flex-col">
            <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-bold text-slate-900 flex items-center gap-2">
                  <span className="w-2 h-2 rounded-full bg-blue-500" />
                  <span>Synced Resumes Log</span>
                </h3>
                <p className="text-[11px] text-slate-500 mt-0.5">
                  Showing which candidates &amp; files were synced and when ({syncedFiles.length} loaded).
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowSyncedFilesModal(false)}
                className="text-slate-400 hover:text-slate-700 text-sm font-semibold px-2 py-1 cursor-pointer"
              >
                ✕
              </button>
            </div>

            <div className="overflow-y-auto flex-1 p-4">
              {loadingSyncedFiles ? (
                <div className="py-12 text-center text-xs text-slate-400">
                  <RefreshCw className="w-5 h-5 animate-spin mx-auto mb-2 text-blue-500" />
                  Loading synced resumes...
                </div>
              ) : syncedFiles.length === 0 ? (
                <div className="py-12 text-center text-xs text-slate-400">
                  No synced resumes recorded yet.
                </div>
              ) : (
                <table className="w-full text-left text-xs border-collapse">
                  <thead className="bg-slate-50 text-slate-600 border-b border-slate-200">
                    <tr>
                      <th className="py-2 px-3 font-semibold">Candidate</th>
                      <th className="py-2 px-3 font-semibold">File &amp; Folder</th>
                      <th className="py-2 px-3 font-semibold">Client / Site / Role</th>
                      <th className="py-2 px-3 font-semibold text-right">Synced At</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {syncedFiles.map((f) => {
                      const ts = f.updated_at || f.created_at;
                      return (
                        <tr key={f.id} className="hover:bg-slate-50/80">
                          <td className="py-2 px-3">
                            <div className="font-semibold text-slate-900">{f.candidate_name}</div>
                            <div className="text-[11px] text-slate-400">
                              {f.phone || f.email || "—"}
                            </div>
                          </td>
                          <td className="py-2 px-3">
                            <div className="font-medium text-slate-800 truncate max-w-[240px]" title={f.file_name || ""}>
                              {f.file_name || "—"}
                            </div>
                            <div className="text-[10px] text-slate-400 truncate max-w-[240px]" title={f.folder_path || ""}>
                              {f.folder_path || "—"}
                            </div>
                          </td>
                          <td className="py-2 px-3 text-[11px] text-slate-600">
                            {[f.client_name, f.site_name, f.role_name].filter(Boolean).join(" • ") || "—"}
                          </td>
                          <td className="py-2 px-3 text-right whitespace-nowrap tabular-nums text-[11px]">
                            {ts ? (
                              <span className="text-slate-700">
                                {new Date(ts).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
                              </span>
                            ) : (
                              "—"
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Global Duplicate Audit Modal */}
      {showDuplicateAuditModal && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-2xl border border-slate-200 w-full max-w-4xl max-h-[85vh] flex flex-col">
            <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-bold text-slate-900 flex items-center gap-2">
                  <AlertCircle className="w-4 h-4 text-amber-600" />
                  <span>Duplicate Detection Audit Log</span>
                </h3>
                <p className="text-[11px] text-slate-500 mt-0.5">
                  File-level explanation of every duplicate detected across Google Drive File ID, Content Hash, and Candidate Identity.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowDuplicateAuditModal(false)}
                className="text-slate-400 hover:text-slate-700 text-sm font-semibold px-2 py-1 cursor-pointer"
              >
                ✕
              </button>
            </div>

            <div className="px-5 py-2.5 border-b border-slate-100 flex items-center gap-2 flex-wrap bg-slate-50/70">
              {[
                { key: "all", label: "All" },
                { key: "identity_match", label: "Duplicate – Identity Match" },
                { key: "file_hash_match", label: "Duplicate – Content Match" },
                { key: "drive_file_id_match", label: "Duplicate – File ID Match" },
              ].map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setDuplicateTypeFilter(tab.key)}
                  className={`px-2.5 py-1 rounded-full text-[11px] font-medium border transition-colors cursor-pointer ${
                    duplicateTypeFilter === tab.key
                      ? "bg-amber-100 text-amber-950 border-amber-300"
                      : "bg-white text-slate-600 border-slate-200 hover:bg-slate-100"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div className="p-5 overflow-y-auto space-y-3 flex-1">
              {loadingDuplicateAudit ? (
                <p className="text-xs text-slate-500 text-center py-8">Loading duplicate audit events...</p>
              ) : (
                (() => {
                  const filtered = duplicateAuditEvents.filter(
                    (ev) => duplicateTypeFilter === "all" || ev.detection_type === duplicateTypeFilter
                  );
                  if (filtered.length === 0) {
                    return (
                      <p className="text-xs text-slate-500 text-center py-8">
                        No duplicate audit events recorded for this filter yet.
                      </p>
                    );
                  }
                  return filtered.map((ev) => {
                    const matchedSet = new Set(ev.matched_fields || []);
                    return (
                      <div key={ev.id} className="border border-slate-200 rounded-lg p-3.5 bg-slate-50/50 space-y-2 text-xs">
                        <div className="flex items-center justify-between gap-2 flex-wrap">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="font-semibold text-slate-900">{ev.candidate_name || "Candidate"}</span>
                            <span className="px-2 py-0.5 rounded text-[10px] font-semibold bg-amber-100 text-amber-900 border border-amber-300">
                              {DETECTION_LABELS[ev.detection_type] || ev.detection_type}
                            </span>
                            <span className="px-2 py-0.5 rounded text-[10px] font-medium bg-emerald-50 text-emerald-800 border border-emerald-200">
                              {ACTION_LABELS[ev.action_taken] || ev.action_taken}
                            </span>
                            {ev.application_created && (
                              <span className="px-2 py-0.5 rounded text-[10px] font-medium bg-blue-50 text-blue-800 border border-blue-200">
                                Application Created
                              </span>
                            )}
                          </div>
                          <span className="text-[10px] text-slate-400">
                            {new Date(ev.created_at).toLocaleString()}
                          </span>
                        </div>

                        <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-[11px] bg-white p-2.5 rounded border border-slate-200">
                          <div>
                            <span className="text-slate-500">Uploaded File: </span>
                            <span className="font-mono text-slate-900">{ev.uploaded_file_name || ev.uploaded_file_id}</span>
                          </div>
                          <div>
                            <span className="text-slate-500">Existing Resume: </span>
                            <span className="font-mono text-slate-900">{ev.matched_file_name || ev.matched_file_id || "—"}</span>
                          </div>
                          <div>
                            <span className="text-slate-500">Uploaded Path: </span>
                            <span className="font-mono text-slate-700 break-all">{ev.uploaded_folder_path || "—"}</span>
                          </div>
                          <div>
                            <span className="text-slate-500">Existing Path: </span>
                            <span className="font-mono text-slate-700 break-all">{ev.matched_folder_path || "—"}</span>
                          </div>
                          {ev.detection_type === "identity_match" && (
                            <div className="md:col-span-2 flex items-center gap-4 flex-wrap pt-1 border-t border-slate-100">
                              <span>
                                Mobile Match: <strong className={matchedSet.has("mobile") ? "text-emerald-700" : "text-slate-500"}>{matchedSet.has("mobile") ? "Yes" : "No"}</strong>
                              </span>
                              <span>
                                Email Match: <strong className={matchedSet.has("email") ? "text-emerald-700" : "text-slate-500"}>{matchedSet.has("email") ? "Yes" : "No"}</strong>
                              </span>
                              <span>
                                Name Match: <strong className={matchedSet.has("name") ? "text-emerald-700" : "text-slate-500"}>{matchedSet.has("name") ? "Yes" : "No"}</strong>
                              </span>
                              <span>
                                Score: <strong>{ev.matching_score != null ? `${ev.matching_score}/10` : "—"}</strong>
                              </span>
                            </div>
                          )}
                        </div>
                      </div>
                    );
                  });
                })()
              )}
            </div>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={noticeDialog.open}
        title={noticeDialog.title}
        message={noticeDialog.message}
        confirmLabel="OK"
        variant={noticeDialog.variant}
        alertOnly
        onConfirm={() => setNoticeDialog((prev) => ({ ...prev, open: false }))}
        onCancel={() => setNoticeDialog((prev) => ({ ...prev, open: false }))}
      />
    </div>
  );
}
