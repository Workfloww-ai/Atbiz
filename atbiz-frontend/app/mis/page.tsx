"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import { getPageCache, setPageCache } from "@/src/lib/pageCache";
import AppHeader from "@/src/components/AppHeader";
import AppFooter from "@/src/components/AppFooter";
import {
  AlertCircle,
  BarChart3,
  Building2,
  Download,
  Info,
  RefreshCw,
  UserCheck,
  UserMinus,
  Users,
} from "lucide-react";

interface MisBucket {
  client_id?: string | null;
  client_name: string;
  site_id?: string | null;
  site_name: string;
  candidates_received: number;
  offers_issued: number;
  offers_sent: number;
  offers_accepted: number;
  onboarding_pending: number;
  opening_headcount: number;
  onboarded_count: number;
  joined_count: number;
  left_count: number;
  resigned_count: number;
  terminated_count: number;
  net_change: number;
  closing_headcount: number;
  current_headcount: number;
  attrition_rate_pct: number;
}

interface MisOnboardedRow {
  employee_id: string;
  employee_code: string;
  full_name: string;
  phone: string;
  client_name: string;
  site_name: string;
  state_name?: string;
  site_address?: string;
  designation: string;
  date_of_joining: string;
  status: string;
}

interface MisExitedRow {
  employee_id: string;
  employee_code: string;
  full_name: string;
  phone: string;
  client_name: string;
  site_name: string;
  state_name?: string;
  site_address?: string;
  designation: string;
  date_of_joining?: string | null;
  exit_date: string;
  exit_reason: string;
  status: string;
}

interface MisMonthlyResponse {
  month: string;
  month_start: string;
  month_end: string;
  summary: {
    candidates_received: number;
    screened_count: number;
    offers_issued: number;
    offers_sent: number;
    offers_accepted: number;
    onboarding_pending: number;
    opening_headcount: number;
    onboarded_count: number;
    joined_count: number;
    left_count: number;
    resigned_count: number;
    terminated_count: number;
    net_change: number;
    closing_headcount: number;
    current_headcount: number;
    attrition_rate_pct: number;
    attendance_present_days: number;
    attendance_absent_days: number;
    attendance_leave_days: number;
    attendance_half_days: number;
  };
  by_client: MisBucket[];
  by_site: MisBucket[];
  onboarded_employees: MisOnboardedRow[];
  exited_employees: MisExitedRow[];
  filters: {
    clients: Array<{ id: string; name: string }>;
    sites: Array<{ id: string; client_id?: string | null; site_name: string }>;
  };
}

interface HeadcountGapPosition {
  position_id: string;
  position_code: string;
  position_name: string;
  required: number;
  actual: number;
  gap: number;
}

interface HeadcountGapSite {
  attendance_site_id: string;
  site_code: string;
  site_name: string;
  site_address?: string;
  site_status: string;
  required: number;
  actual: number;
  gap: number;
  positions: HeadcountGapPosition[];
}

interface HeadcountGapState {
  state_site_id: string;
  state_name: string;
  client_id: string;
  client_name: string;
  total_sites: number;
  required: number;
  actual: number;
  gap: number;
  positions: HeadcountGapPosition[];
  sites: HeadcountGapSite[];
}

interface HeadcountGapResponse {
  summary: {
    total_states: number;
    total_sites: number;
    total_required: number;
    total_actual: number;
    total_gap: number;
    unmapped_actual: number;
  };
  states: HeadcountGapState[];
  by_position: HeadcountGapPosition[];
  positions?: Array<{ id: string; name: string }>;
  sites?: Array<{ id: string; name: string; state_site_id?: string }>;
}

type MisTab = "summary" | "sites" | "onboarded" | "exits";

export default function MisPage() {
  const router = useRouter();
  const {
    user,
    session,
    profile,
    loading: authLoading,
    isAdmin,
    canAccessModule,
    hasPermission,
  } = useAuth();

  const [month, setMonth] = useState("");
  const [clientFilter, setClientFilter] = useState("");
  const [siteFilter, setSiteFilter] = useState("");
  const [attendanceSiteFilter, setAttendanceSiteFilter] = useState("");
  const [positionFilter, setPositionFilter] = useState("");
  const [activeTab, setActiveTab] = useState<MisTab>("summary");

  const [report, setReport] = useState<MisMonthlyResponse | null>(null);
  const [gapReport, setGapReport] = useState<HeadcountGapResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showColumnGuide, setShowColumnGuide] = useState(false);

  const hasAccess = isAdmin || canAccessModule("mis") || hasPermission("mis:view");
  const canExport = isAdmin || hasPermission("mis:export") || canAccessModule("mis");

  useEffect(() => {
    setMonth((prev) => prev || new Date().toISOString().slice(0, 7));
  }, []);

  useEffect(() => {
    if (!authLoading && !user) {
      router.push("/login");
    }
  }, [authLoading, user, router]);

  const authHeaders = useCallback((): Record<string, string> => {
    const h: Record<string, string> = {};
    if (session?.access_token) {
      h["Authorization"] = `Bearer ${session.access_token}`;
    }
    return h;
  }, [session?.access_token]);

  const fetchMis = useCallback(async (forceRefresh = false) => {
    if (!session?.access_token || !hasAccess || !month) return;
    const params = new URLSearchParams();
    if (month) params.set("month", month);
    if (clientFilter) params.set("client_id", clientFilter);
    if (siteFilter) params.set("site_id", siteFilter);
    if (profile?.tenant_id) params.set("tenant_id", profile.tenant_id);

    const gapParams = new URLSearchParams();
    if (clientFilter) gapParams.set("client_id", clientFilter);
    if (siteFilter) gapParams.set("state_site_id", siteFilter);
    if (attendanceSiteFilter) gapParams.set("attendance_site_id", attendanceSiteFilter);
    if (positionFilter) gapParams.set("position_name", positionFilter);

    const cacheKey = `mis:${user?.id || "anon"}:${params.toString()}:${gapParams.toString()}`;
    const cached = !forceRefresh
      ? getPageCache<{ report: MisMonthlyResponse; gapReport: HeadcountGapResponse | null }>(cacheKey)
      : null;

    if (cached) {
      setReport(cached.data.report);
      if (cached.data.gapReport) setGapReport(cached.data.gapReport);
      setLoading(false);
      if (cached.isFresh) return;
    } else {
      setLoading(true);
    }

    setError(null);
    try {
      const res = await fetch(`/api/mis/monthly?${params.toString()}`, {
        headers: authHeaders(),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        if (!cached) {
          setError(data?.detail || `Failed to load MIS report (HTTP ${res.status}).`);
        }
        return;
      }
      setReport(data);

      let nextGap: HeadcountGapResponse | null = cached?.data.gapReport ?? null;
      const gapRes = await fetch(`/api/mis/headcount-gap?${gapParams.toString()}`, {
        headers: authHeaders(),
      });
      if (gapRes.ok) {
        const gapData = await gapRes.json().catch(() => null);
        if (gapData) {
          nextGap = gapData;
          setGapReport(gapData);
        }
      }
      setPageCache(cacheKey, { report: data, gapReport: nextGap });
    } catch (e) {
      console.error("Failed to fetch MIS report:", e);
      if (!cached) setError("Network error while loading MIS report.");
    } finally {
      setLoading(false);
    }
  }, [session?.access_token, user?.id, hasAccess, month, clientFilter, siteFilter, attendanceSiteFilter, positionFilter, profile?.tenant_id, authHeaders]);

  useEffect(() => {
    if (user && session?.access_token && hasAccess) {
      fetchMis();
    }
  }, [user, session?.access_token, hasAccess, fetchMis]);

  const filteredSites = useMemo(() => {
    const allSites = report?.filters.sites || [];
    if (!clientFilter) return allSites;
    return allSites.filter((s) => s.client_id === clientFilter);
  }, [report?.filters.sites, clientFilter]);

  const handleExportCsv = async () => {
    if (!session?.access_token || !canExport) return;
    setExporting(true);
    setError(null);
    try {
      let exportUrl = "";
      let downloadName = `mis_${activeTab}_${month}.csv`;
      if (activeTab === "sites") {
        const gapParams = new URLSearchParams();
        if (clientFilter) gapParams.set("client_id", clientFilter);
        if (siteFilter) gapParams.set("state_site_id", siteFilter);
        if (attendanceSiteFilter) gapParams.set("attendance_site_id", attendanceSiteFilter);
        if (positionFilter) gapParams.set("position_name", positionFilter);
        exportUrl = `/api/mis/headcount-gap/export?${gapParams.toString()}`;
        downloadName = "mis_site_wise_headcount_gap.csv";
      } else {
        const params = new URLSearchParams({
          month,
          section: activeTab,
        });
        if (clientFilter) params.set("client_id", clientFilter);
        if (siteFilter) params.set("site_id", siteFilter);
        if (profile?.tenant_id) params.set("tenant_id", profile.tenant_id);
        exportUrl = `/api/mis/monthly/export?${params.toString()}`;
      }

      const res = await fetch(exportUrl, {
        headers: authHeaders(),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => null);
        setError(data?.detail || `Export failed (HTTP ${res.status}).`);
        return;
      }
      const blob = await res.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = downloadName;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (e) {
      console.error("Failed to export MIS CSV:", e);
      setError("Failed to export CSV.");
    } finally {
      setExporting(false);
    }
  };

  if (authLoading) {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center text-sm text-slate-500">
        Loading...
      </div>
    );
  }

  if (!hasAccess) {
    return (
      <div className="min-h-screen bg-slate-50 flex flex-col">
        <AppHeader activeNav="mis" />
        <main className="flex-1 max-w-4xl mx-auto w-full p-6">
          <div className="bg-white border border-slate-200 rounded-xl p-8 text-center">
            <AlertCircle className="w-8 h-8 text-rose-500 mx-auto mb-2" />
            <h1 className="text-base font-bold text-slate-900">Access Restricted</h1>
            <p className="text-xs text-slate-500 mt-1">
              You do not have permission to view MIS &amp; Reports.
            </p>
          </div>
        </main>
        <AppFooter />
      </div>
    );
  }

  const s = report?.summary;
  const hasAttendanceData =
    !!s &&
    s.attendance_present_days +
      s.attendance_absent_days +
      s.attendance_leave_days +
      s.attendance_half_days >
      0;

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col">
      <AppHeader activeNav="mis" />

      <main className="flex-1 max-w-7xl mx-auto w-full px-4 sm:px-6 py-6 space-y-6">
        {/* Title & Filter Bar */}
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
          <div>
            <h1 className="text-xl font-bold text-slate-900 tracking-tight flex items-center gap-2">
              <BarChart3 className="w-5 h-5 text-slate-700" />
              Monthly MIS Reports
            </h1>
            <p className="text-xs text-slate-500 mt-0.5">
              Client-wise monthly candidate intake, onboarding, headcount movement, and exits.
            </p>
          </div>

          <div className="flex items-center gap-2 flex-nowrap shrink-0">
            <input
              type="month"
              value={month}
              onChange={(e) => setMonth(e.target.value)}
              title="Select month"
              className="px-2.5 py-1.5 bg-white border border-slate-200 rounded-lg text-xs font-medium text-slate-800 focus:outline-none"
            />

            <select
              value={clientFilter}
              onChange={(e) => {
                setClientFilter(e.target.value);
                setSiteFilter("");
                setAttendanceSiteFilter("");
              }}
              className="px-2.5 py-1.5 max-w-[150px] bg-white border border-slate-200 rounded-lg text-xs text-slate-700 focus:outline-none truncate"
            >
              <option value="">All Clients</option>
              {(report?.filters.clients || []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>

            <select
              value={siteFilter}
              onChange={(e) => {
                setSiteFilter(e.target.value);
                setAttendanceSiteFilter("");
              }}
              className="px-2.5 py-1.5 max-w-[150px] bg-white border border-slate-200 rounded-lg text-xs text-slate-700 focus:outline-none truncate"
            >
              <option value="">All States</option>
              {filteredSites.map((site) => (
                <option key={site.id} value={site.id}>
                  {site.site_name}
                </option>
              ))}
            </select>

            <select
              value={attendanceSiteFilter}
              onChange={(e) => setAttendanceSiteFilter(e.target.value)}
              className="px-2.5 py-1.5 max-w-[150px] bg-white border border-slate-200 rounded-lg text-xs text-slate-700 focus:outline-none truncate"
            >
              <option value="">All Sites</option>
              {(gapReport?.sites || []).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>

            <select
              value={positionFilter}
              onChange={(e) => setPositionFilter(e.target.value)}
              className="px-2.5 py-1.5 max-w-[150px] bg-white border border-slate-200 rounded-lg text-xs text-slate-700 focus:outline-none truncate"
            >
              <option value="">All Positions</option>
              {(gapReport?.positions || []).map((pos) => (
                <option key={pos.id} value={pos.id}>
                  {pos.name}
                </option>
              ))}
            </select>

            <div className="relative group">
              <button
                type="button"
                onClick={() => setShowColumnGuide((v) => !v)}
                aria-label="Column Guide: Explain what each MIS column means"
                title="Column Guide: Explain what each MIS column means"
                className={`p-2 border rounded-lg cursor-pointer transition ${
                  showColumnGuide
                    ? "bg-slate-900 text-white border-slate-900"
                    : "bg-white text-slate-700 border-slate-200 hover:bg-slate-50"
                }`}
              >
                <Info className="w-4 h-4" />
              </button>
              <span className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity absolute right-0 top-full mt-1.5 whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-[11px] font-medium text-white shadow-md z-20">
                Column Guide (what columns mean)
              </span>
            </div>

            <div className="relative group">
              <button
                type="button"
                onClick={() => fetchMis(true)}
                disabled={loading}
                aria-label="Refresh MIS report"
                title="Refresh MIS report"
                className="p-2 bg-white border border-slate-200 rounded-lg text-slate-700 hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
              >
                <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
              </button>
              <span className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity absolute right-0 top-full mt-1.5 whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-[11px] font-medium text-white shadow-md z-20">
                Refresh report
              </span>
            </div>

            {canExport && (
              <div className="relative group">
                <button
                  type="button"
                  onClick={handleExportCsv}
                  disabled={exporting || !report}
                  aria-label="Export current tab as CSV"
                  title="Export current tab as CSV"
                  className="p-2 bg-slate-900 text-white rounded-lg hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
                >
                  <Download className={`w-4 h-4 ${exporting ? "animate-pulse" : ""}`} />
                </button>
                <span className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity absolute right-0 top-full mt-1.5 whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-[11px] font-medium text-white shadow-md z-20">
                  {exporting ? "Exporting CSV..." : "Export CSV"}
                </span>
              </div>
            )}
          </div>
        </div>

        {error && (
          <div className="flex items-center gap-2 px-4 py-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-800">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {/* Column Guide (i) */}
        {showColumnGuide && (
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs text-xs">
            <div className="flex items-center justify-between mb-2">
              <span className="font-bold text-slate-900 flex items-center gap-1.5">
                <Info className="w-4 h-4 text-slate-600" />
                What each MIS column means
              </span>
              <button
                type="button"
                onClick={() => setShowColumnGuide(false)}
                className="text-[11px] text-slate-500 hover:text-slate-800 cursor-pointer"
              >
                Hide
              </button>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-[11px] text-slate-600">
              <div>
                <span className="font-semibold text-slate-900">Applied:</span> Candidates/applications received for that client/site during the selected month.
              </div>
              <div>
                <span className="font-semibold text-slate-900">Offer Sent:</span> Formal offer letters sent to candidates in the selected month (excludes drafts/cancelled).
              </div>
              <div>
                <span className="font-semibold text-slate-900">Accepted:</span> Offers accepted by candidates in the selected month.
              </div>
              <div>
                <span className="font-semibold text-slate-900">Onboarded:</span> Onboarding cases verified &amp; approved (employee provisioned) in the selected month.
              </div>
              <div>
                <span className="font-semibold text-slate-900">Joined:</span> Employees whose actual Date of Joining falls in the selected month.
              </div>
              <div>
                <span className="font-semibold text-slate-900">Left:</span> Employees who resigned or were terminated with an exit date in the selected month.
              </div>
              <div>
                <span className="font-semibold text-slate-900">Current Headcount:</span> Total active deployed employees at the end of the selected month.
              </div>
              <div>
                <span className="font-semibold text-slate-900">AT BiZ Total:</span> Combined monthly total across all clients &amp; sites for AT BiZ.
              </div>
            </div>
          </div>
        )}

        {/* Top KPI Cards (AT BiZ Monthly Summary) */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Applied (AT BiZ Total)</span>
              <Users className="w-4 h-4 text-slate-400" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">
              {s ? s.candidates_received : "—"}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              Offer Sent: <span className="font-semibold text-slate-700">{s?.offers_sent ?? 0}</span> · Accepted:{" "}
              <span className="font-semibold text-emerald-700">{s?.offers_accepted ?? 0}</span>
            </div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Onboarded &amp; Joined</span>
              <UserCheck className="w-4 h-4 text-emerald-600" />
            </div>
            <div className="text-2xl font-bold text-emerald-700 mt-1">
              {s ? s.joined_count : "—"}{" "}
              <span className="text-xs font-medium text-slate-500">joined</span>
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              Onboarded: <span className="font-semibold text-slate-700">{s?.onboarded_count ?? 0}</span> · Pending:{" "}
              <span className="font-semibold text-amber-700">{s?.onboarding_pending ?? 0}</span>
            </div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Left</span>
              <UserMinus className="w-4 h-4 text-rose-600" />
            </div>
            <div className="text-2xl font-bold text-rose-700 mt-1">
              {s ? s.left_count : "—"}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              Resigned: <span className="font-semibold text-slate-700">{s?.resigned_count ?? 0}</span> · Terminated:{" "}
              <span className="font-semibold text-slate-700">{s?.terminated_count ?? 0}</span>
            </div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Current Headcount</span>
              <Building2 className="w-4 h-4 text-slate-400" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">
              {s ? s.current_headcount : "—"}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              Opening: <span className="font-semibold text-slate-700">{s?.opening_headcount ?? 0}</span> · Attrition:{" "}
              <span className="font-semibold text-slate-900">{s?.attrition_rate_pct ?? 0}%</span>
            </div>
          </div>
        </div>

        {/* Attendance Snapshot (if attendance_days exists for this month) */}
        {hasAttendanceData && s && (
          <div className="bg-white border border-slate-200 rounded-xl px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-xs">
            <span className="font-semibold text-slate-700">Monthly Attendance Man-Days ({report?.month}):</span>
            <div className="flex flex-wrap items-center gap-4">
              <span className="text-emerald-700 font-medium">Present: {s.attendance_present_days}</span>
              <span className="text-rose-700 font-medium">Absent: {s.attendance_absent_days}</span>
              <span className="text-amber-700 font-medium">Half-Day: {s.attendance_half_days}</span>
              <span className="text-slate-600 font-medium">Leave: {s.attendance_leave_days}</span>
            </div>
          </div>
        )}

        {/* Tabbed Breakdowns */}
        <div className="bg-white border border-slate-200 rounded-xl shadow-2xs overflow-hidden">
          <div className="px-4 pt-3 border-b border-slate-200 flex items-center gap-2 overflow-x-auto">
            {(
              [
                { id: "summary", label: `Client-wise (${report?.by_client.length ?? 0})` },
                { id: "sites", label: `Site-wise (${gapReport?.summary.total_sites ?? 0})` },
                { id: "onboarded", label: `Joined (${report?.onboarded_employees.length ?? 0})` },
                { id: "exits", label: `Left (${report?.exited_employees.length ?? 0})` },
              ] as Array<{ id: MisTab; label: string }>
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`px-3 py-2 text-xs font-semibold border-b-2 transition whitespace-nowrap cursor-pointer ${
                  activeTab === tab.id
                    ? "border-slate-900 text-slate-900"
                    : "border-transparent text-slate-500 hover:text-slate-800"
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>

          <div className="overflow-x-auto">
            {activeTab === "summary" && (
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-slate-50 text-slate-500 border-b border-slate-200">
                    <th className="py-2.5 px-4 font-semibold">Client</th>
                    <th
                      className="py-2.5 px-3 font-semibold text-right"
                      title="Applications received in the selected month"
                    >
                      Applied
                    </th>
                    <th
                      className="py-2.5 px-3 font-semibold text-right"
                      title="Offers sent to candidates in the selected month"
                    >
                      Offer Sent
                    </th>
                    <th
                      className="py-2.5 px-3 font-semibold text-right"
                      title="Offers accepted in the selected month"
                    >
                      Accepted
                    </th>
                    <th
                      className="py-2.5 px-3 font-semibold text-right"
                      title="Onboarding cases approved in the selected month"
                    >
                      Onboarded
                    </th>
                    <th
                      className="py-2.5 px-3 font-semibold text-right text-emerald-700"
                      title="Employees whose Date of Joining is in the selected month"
                    >
                      Joined
                    </th>
                    <th
                      className="py-2.5 px-3 font-semibold text-right text-rose-700"
                      title="Employees who resigned or were terminated in the selected month"
                    >
                      Left
                    </th>
                    <th
                      className="py-2.5 px-4 font-semibold text-right"
                      title="Active deployed headcount at the end of the selected month"
                    >
                      Current Headcount
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {report?.by_client?.length ? (
                    report.by_client.map((row, idx) => (
                      <tr key={`${row.client_id || "none"}-${row.site_id || idx}`} className="hover:bg-slate-50/70">
                        <td className="py-2.5 px-4 font-medium text-slate-900">{row.client_name}</td>
                        <td className="py-2.5 px-3 text-right text-slate-700">{row.candidates_received}</td>
                        <td className="py-2.5 px-3 text-right text-slate-700">{row.offers_sent}</td>
                        <td className="py-2.5 px-3 text-right text-slate-700">{row.offers_accepted}</td>
                        <td className="py-2.5 px-3 text-right text-slate-700">{row.onboarded_count}</td>
                        <td className="py-2.5 px-3 text-right font-semibold text-emerald-700">
                          +{row.joined_count}
                        </td>
                        <td className="py-2.5 px-3 text-right font-semibold text-rose-700">
                          -{row.left_count}
                        </td>
                        <td className="py-2.5 px-4 text-right font-semibold text-slate-900">
                          {row.current_headcount}
                        </td>
                      </tr>
                    ))
                  ) : (
                    <tr>
                      <td
                        colSpan={8}
                        className="py-8 text-center text-slate-400"
                      >
                        {loading ? "Loading report..." : "No data for this month and filter."}
                      </td>
                    </tr>
                  )}
                </tbody>
                {s && (
                  <tfoot>
                    <tr className="bg-slate-100/90 border-t-2 border-slate-300 font-bold text-slate-900">
                      <td className="py-3 px-4">Total (AT BiZ — {report?.month})</td>
                      <td className="py-3 px-3 text-right">{s.candidates_received}</td>
                      <td className="py-3 px-3 text-right">{s.offers_sent}</td>
                      <td className="py-3 px-3 text-right">{s.offers_accepted}</td>
                      <td className="py-3 px-3 text-right">{s.onboarded_count}</td>
                      <td className="py-3 px-3 text-right text-emerald-700">+{s.joined_count}</td>
                      <td className="py-3 px-3 text-right text-rose-700">-{s.left_count}</td>
                      <td className="py-3 px-4 text-right">{s.current_headcount}</td>
                    </tr>
                  </tfoot>
                )}
              </table>
            )}

            {activeTab === "onboarded" && (
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-slate-50 text-slate-600 border-b border-slate-200">
                    <th className="py-2.5 px-4 font-semibold">Emp Code</th>
                    <th className="py-2.5 px-4 font-semibold">Name</th>
                    <th className="py-2.5 px-4 font-semibold">Client</th>
                    <th className="py-2.5 px-4 font-semibold">State</th>
                    <th className="py-2.5 px-4 font-semibold">Site &amp; Address</th>
                    <th className="py-2.5 px-4 font-semibold">Designation</th>
                    <th className="py-2.5 px-4 font-semibold">Joining Date</th>
                    <th className="py-2.5 px-4 font-semibold">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {report?.onboarded_employees.length ? (
                    report.onboarded_employees.map((emp) => (
                      <tr key={emp.employee_id} className="hover:bg-slate-50/70">
                        <td className="py-2.5 px-4 font-mono text-slate-800">{emp.employee_code}</td>
                        <td className="py-2.5 px-4 font-medium text-slate-900">{emp.full_name}</td>
                        <td className="py-2.5 px-4 text-slate-700">{emp.client_name}</td>
                        <td className="py-2.5 px-4 text-slate-700">{emp.state_name || emp.site_name}</td>
                        <td className="py-2.5 px-4 text-slate-700">{emp.site_address || emp.site_name}</td>
                        <td className="py-2.5 px-4 text-slate-700">{emp.designation}</td>
                        <td className="py-2.5 px-4 text-slate-700">{emp.date_of_joining}</td>
                        <td className="py-2.5 px-4">
                          <span className="inline-flex px-2 py-0.5 text-[11px] font-medium rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">
                            {emp.status}
                          </span>
                        </td>
                      </tr>
                    ))
                  ) : (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-slate-400">
                        {loading ? "Loading..." : "No employees onboarded in this month."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            )}

            {activeTab === "sites" && (
              <div>
                {gapReport && (
                  <div className="px-4 py-3 bg-slate-50 border-b border-slate-200 space-y-2.5 text-xs text-slate-700">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex flex-wrap items-center gap-4">
                        <span className="text-slate-700">
                          States: <strong className="text-slate-900">{gapReport.summary.total_states}</strong>
                        </span>
                        <span className="text-slate-700">
                          Sites: <strong className="text-slate-900">{gapReport.summary.total_sites}</strong>
                        </span>
                        <span className="text-slate-700">
                          Required: <strong className="text-slate-900">{gapReport.summary.total_required}</strong>
                        </span>
                        <span className="text-slate-700">
                          Actual: <strong className="text-emerald-700">{gapReport.summary.total_actual}</strong>
                        </span>
                        <span className="text-slate-700">
                          Total Gap:{" "}
                          <strong
                            className={
                              gapReport.summary.total_gap > 0
                                ? "text-rose-700"
                                : gapReport.summary.total_gap < 0
                                ? "text-blue-700"
                                : "text-emerald-700"
                            }
                          >
                            {gapReport.summary.total_gap > 0
                              ? `+${gapReport.summary.total_gap}`
                              : gapReport.summary.total_gap}
                          </strong>
                        </span>
                      </div>
                      {gapReport.summary.unmapped_actual > 0 && (
                        <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-medium bg-amber-50 text-amber-800 border border-amber-200">
                          {gapReport.summary.unmapped_actual} active employee(s) without site/position mapping
                        </span>
                      )}
                    </div>

                    {gapReport.by_position.length > 0 && (
                      <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-slate-200/70">
                        <span className="font-semibold text-slate-700 mr-1">Positions:</span>
                        {gapReport.by_position.map((pos) => (
                          <span
                            key={pos.position_id}
                            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-white border border-slate-200 text-slate-800 shadow-2xs"
                          >
                            <span className="font-semibold text-slate-900">{pos.position_name}</span>
                            <span className="text-slate-500">Req {pos.required}</span>
                            <span className="text-emerald-700 font-semibold">Act {pos.actual}</span>
                            <span
                              className={`font-semibold ${
                                pos.gap > 0
                                  ? "text-rose-700"
                                  : pos.gap < 0
                                  ? "text-blue-700"
                                  : "text-emerald-700"
                              }`}
                            >
                              Gap {pos.gap > 0 ? `+${pos.gap}` : pos.gap}
                            </span>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-slate-50 text-slate-600 border-b border-slate-200">
                      <th className="py-2.5 px-4 font-semibold">Client</th>
                      <th className="py-2.5 px-4 font-semibold">State</th>
                      <th className="py-2.5 px-4 font-semibold">Site &amp; Address</th>
                      <th className="py-2.5 px-4 font-semibold">Positions (Req / Act / Gap)</th>
                      <th className="py-2.5 px-4 font-semibold text-right">Required</th>
                      <th className="py-2.5 px-4 font-semibold text-right">Actual</th>
                      <th className="py-2.5 px-4 font-semibold text-right">Gap</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 text-slate-800">
                    {gapReport?.states.length ? (
                      <>
                        {gapReport.states.flatMap((st) =>
                          st.sites.map((site) => {
                            const siteAddr =
                              site.site_address && site.site_address !== site.site_name
                                ? `${site.site_name} — ${site.site_address}`
                                : site.site_address || site.site_name;
                            return (
                              <tr
                                key={`${st.state_site_id}-${site.attendance_site_id}`}
                                className="hover:bg-slate-50/70 align-top"
                              >
                                <td className="py-2.5 px-4 font-medium text-slate-900">{st.client_name}</td>
                                <td className="py-2.5 px-4 text-slate-800 font-medium">{st.state_name}</td>
                                <td className="py-2.5 px-4 text-slate-800">{siteAddr}</td>
                                <td className="py-2.5 px-4">
                                  {site.positions.length ? (
                                    <div className="flex flex-wrap gap-1.5">
                                      {site.positions.map((pos) => (
                                        <span
                                          key={`${site.attendance_site_id}-${pos.position_id}`}
                                          className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-slate-100 text-slate-800 border border-slate-200 text-[11px]"
                                        >
                                          <span className="font-medium text-slate-900">{pos.position_name}:</span>
                                          <span className="text-slate-600">{pos.required}</span>
                                          <span className="text-slate-400">/</span>
                                          <span className="text-emerald-700 font-semibold">{pos.actual}</span>
                                          {pos.gap !== 0 && (
                                            <span
                                              className={`ml-0.5 font-semibold ${
                                                pos.gap > 0 ? "text-rose-700" : "text-blue-700"
                                              }`}
                                            >
                                              ({pos.gap > 0 ? `+${pos.gap}` : pos.gap})
                                            </span>
                                          )}
                                        </span>
                                      ))}
                                    </div>
                                  ) : (
                                    <span className="text-slate-500">—</span>
                                  )}
                                </td>
                                <td className="py-2.5 px-4 text-right text-slate-900 font-medium">{site.required}</td>
                                <td className="py-2.5 px-4 text-right text-emerald-700 font-semibold">
                                  {site.actual}
                                </td>
                                <td className="py-2.5 px-4 text-right font-semibold">
                                  <span
                                    className={
                                      site.gap > 0
                                        ? "text-rose-700"
                                        : site.gap < 0
                                        ? "text-blue-700"
                                        : "text-emerald-700"
                                    }
                                  >
                                    {site.gap > 0 ? `+${site.gap}` : site.gap}
                                  </span>
                                </td>
                              </tr>
                            );
                          })
                        )}
                        <tr className="bg-slate-100/90 font-bold text-slate-900 border-t-2 border-slate-300">
                          <td className="py-3 px-4">Total</td>
                          <td className="py-3 px-4 text-slate-700">{gapReport.summary.total_states} State(s)</td>
                          <td className="py-3 px-4 text-slate-700">{gapReport.summary.total_sites} Site(s)</td>
                          <td className="py-3 px-4 text-slate-700">
                            {positionFilter ? positionFilter : "All Positions"}
                          </td>
                          <td className="py-3 px-4 text-right text-slate-900">{gapReport.summary.total_required}</td>
                          <td className="py-3 px-4 text-right text-emerald-700">{gapReport.summary.total_actual}</td>
                          <td className="py-3 px-4 text-right">
                            <span
                              className={
                                gapReport.summary.total_gap > 0
                                  ? "text-rose-700"
                                  : gapReport.summary.total_gap < 0
                                  ? "text-blue-700"
                                  : "text-emerald-700"
                              }
                            >
                              {gapReport.summary.total_gap > 0
                                ? `+${gapReport.summary.total_gap}`
                                : gapReport.summary.total_gap}
                            </span>
                          </td>
                        </tr>
                      </>
                    ) : (
                      <tr>
                        <td colSpan={7} className="py-8 text-center text-slate-500">
                          {loading ? "Loading..." : "No site headcount data found."}
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            )}

            {activeTab === "exits" && (
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-slate-50 text-slate-600 border-b border-slate-200">
                    <th className="py-2.5 px-4 font-semibold">Emp Code</th>
                    <th className="py-2.5 px-4 font-semibold">Name</th>
                    <th className="py-2.5 px-4 font-semibold">Client</th>
                    <th className="py-2.5 px-4 font-semibold">State</th>
                    <th className="py-2.5 px-4 font-semibold">Site &amp; Address</th>
                    <th className="py-2.5 px-4 font-semibold">Exit Date</th>
                    <th className="py-2.5 px-4 font-semibold">Type</th>
                    <th className="py-2.5 px-4 font-semibold">Reason</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {report?.exited_employees.length ? (
                    report.exited_employees.map((emp) => (
                      <tr key={emp.employee_id} className="hover:bg-slate-50/70">
                        <td className="py-2.5 px-4 font-mono text-slate-800">{emp.employee_code}</td>
                        <td className="py-2.5 px-4 font-medium text-slate-900">{emp.full_name}</td>
                        <td className="py-2.5 px-4 text-slate-700">{emp.client_name}</td>
                        <td className="py-2.5 px-4 text-slate-700">{emp.state_name || emp.site_name}</td>
                        <td className="py-2.5 px-4 text-slate-700">{emp.site_address || emp.site_name}</td>
                        <td className="py-2.5 px-4 text-slate-700">{emp.exit_date}</td>
                        <td className="py-2.5 px-4">
                          <span className="inline-flex px-2 py-0.5 text-[11px] font-medium rounded-full bg-rose-50 text-rose-700 border border-rose-200">
                            {emp.status}
                          </span>
                        </td>
                        <td className="py-2.5 px-4 text-slate-600">{emp.exit_reason || "—"}</td>
                      </tr>
                    ))
                  ) : (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-slate-400">
                        {loading ? "Loading..." : "No exits recorded in this month."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </main>

      <AppFooter />
    </div>
  );
}
