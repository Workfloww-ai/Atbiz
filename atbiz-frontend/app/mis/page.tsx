"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import AppHeader from "@/src/components/AppHeader";
import AppFooter from "@/src/components/AppFooter";
import {
  AlertCircle,
  BarChart3,
  Building2,
  Calendar,
  Download,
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
  offers_accepted: number;
  onboarding_pending: number;
  opening_headcount: number;
  onboarded_count: number;
  left_count: number;
  resigned_count: number;
  terminated_count: number;
  net_change: number;
  closing_headcount: number;
  attrition_rate_pct: number;
}

interface MisOnboardedRow {
  employee_id: string;
  employee_code: string;
  full_name: string;
  phone: string;
  client_name: string;
  site_name: string;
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
    offers_accepted: number;
    onboarding_pending: number;
    opening_headcount: number;
    onboarded_count: number;
    left_count: number;
    resigned_count: number;
    terminated_count: number;
    net_change: number;
    closing_headcount: number;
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

  const [month, setMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const [clientFilter, setClientFilter] = useState("");
  const [siteFilter, setSiteFilter] = useState("");
  const [activeTab, setActiveTab] = useState<MisTab>("summary");

  const [report, setReport] = useState<MisMonthlyResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const hasAccess = isAdmin || canAccessModule("mis") || hasPermission("mis:view");
  const canExport = isAdmin || hasPermission("mis:export") || canAccessModule("mis");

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

  const fetchMis = useCallback(async () => {
    if (!session?.access_token || !hasAccess) return;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      if (month) params.set("month", month);
      if (clientFilter) params.set("client_id", clientFilter);
      if (siteFilter) params.set("site_id", siteFilter);
      if (profile?.tenant_id) params.set("tenant_id", profile.tenant_id);

      const res = await fetch(`/api/mis/monthly?${params.toString()}`, {
        headers: authHeaders(),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setError(data?.detail || `Failed to load MIS report (HTTP ${res.status}).`);
        return;
      }
      setReport(data);
    } catch (e) {
      console.error("Failed to fetch MIS report:", e);
      setError("Network error while loading MIS report.");
    } finally {
      setLoading(false);
    }
  }, [session?.access_token, hasAccess, month, clientFilter, siteFilter, profile?.tenant_id, authHeaders]);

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
      const params = new URLSearchParams({
        month,
        section: activeTab,
      });
      if (clientFilter) params.set("client_id", clientFilter);
      if (siteFilter) params.set("site_id", siteFilter);
      if (profile?.tenant_id) params.set("tenant_id", profile.tenant_id);

      const res = await fetch(`/api/mis/monthly/export?${params.toString()}`, {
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
      a.download = `mis_${activeTab}_${month}.csv`;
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

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-1.5 bg-white border border-slate-200 rounded-lg px-2.5 py-1.5">
              <Calendar className="w-3.5 h-3.5 text-slate-400" />
              <input
                type="month"
                value={month}
                onChange={(e) => setMonth(e.target.value)}
                className="text-xs font-medium text-slate-800 focus:outline-none bg-transparent"
              />
            </div>

            <select
              value={clientFilter}
              onChange={(e) => {
                setClientFilter(e.target.value);
                setSiteFilter("");
              }}
              className="px-3 py-1.5 bg-white border border-slate-200 rounded-lg text-xs text-slate-700 focus:outline-none"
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
              onChange={(e) => setSiteFilter(e.target.value)}
              className="px-3 py-1.5 bg-white border border-slate-200 rounded-lg text-xs text-slate-700 focus:outline-none"
            >
              <option value="">All Sites</option>
              {filteredSites.map((site) => (
                <option key={site.id} value={site.id}>
                  {site.site_name}
                </option>
              ))}
            </select>

            <button
              type="button"
              onClick={fetchMis}
              disabled={loading}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-white border border-slate-200 rounded-lg text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>

            {canExport && (
              <button
                type="button"
                onClick={handleExportCsv}
                disabled={exporting || !report}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-slate-900 text-white rounded-lg text-xs font-medium hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
              >
                <Download className="w-3.5 h-3.5" />
                {exporting ? "Exporting..." : "Export CSV"}
              </button>
            )}
          </div>
        </div>

        {error && (
          <div className="flex items-center gap-2 px-4 py-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-800">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {/* Top KPI Cards */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Candidates Came In</span>
              <Users className="w-4 h-4 text-slate-400" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">
              {s ? s.candidates_received : "—"}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              Offers issued: <span className="font-semibold text-slate-700">{s?.offers_issued ?? 0}</span> · Accepted:{" "}
              <span className="font-semibold text-emerald-700">{s?.offers_accepted ?? 0}</span>
            </div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Onboarded This Month</span>
              <UserCheck className="w-4 h-4 text-emerald-600" />
            </div>
            <div className="text-2xl font-bold text-emerald-700 mt-1">
              {s ? s.onboarded_count : "—"}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              Onboarding pending:{" "}
              <span className="font-semibold text-amber-700">{s?.onboarding_pending ?? 0}</span>
            </div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>People Who Left</span>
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
              <span>Closing Headcount</span>
              <Building2 className="w-4 h-4 text-slate-400" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">
              {s ? s.closing_headcount : "—"}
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
                { id: "sites", label: `Site-wise (${report?.by_site.length ?? 0})` },
                { id: "onboarded", label: `Onboarded (${report?.onboarded_employees.length ?? 0})` },
                { id: "exits", label: `Left / Exits (${report?.exited_employees.length ?? 0})` },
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
            {(activeTab === "summary" || activeTab === "sites") && (
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-slate-50 text-slate-500 border-b border-slate-200">
                    <th className="py-2.5 px-4 font-semibold">Client</th>
                    {activeTab === "sites" && <th className="py-2.5 px-4 font-semibold">Site</th>}
                    <th className="py-2.5 px-3 font-semibold text-right">Came In</th>
                    <th className="py-2.5 px-3 font-semibold text-right">Offers</th>
                    <th className="py-2.5 px-3 font-semibold text-right">Accepted</th>
                    <th className="py-2.5 px-3 font-semibold text-right">Pending Onb.</th>
                    <th className="py-2.5 px-3 font-semibold text-right">Opening HC</th>
                    <th className="py-2.5 px-3 font-semibold text-right text-emerald-700">Onboarded</th>
                    <th className="py-2.5 px-3 font-semibold text-right text-rose-700">Left</th>
                    <th className="py-2.5 px-3 font-semibold text-right">Closing HC</th>
                    <th className="py-2.5 px-4 font-semibold text-right">Attrition %</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(activeTab === "summary" ? report?.by_client : report?.by_site)?.length ? (
                    (activeTab === "summary" ? report!.by_client : report!.by_site).map((row, idx) => (
                      <tr key={`${row.client_id || "none"}-${row.site_id || idx}`} className="hover:bg-slate-50/70">
                        <td className="py-2.5 px-4 font-medium text-slate-900">{row.client_name}</td>
                        {activeTab === "sites" && (
                          <td className="py-2.5 px-4 text-slate-700">{row.site_name}</td>
                        )}
                        <td className="py-2.5 px-3 text-right text-slate-700">{row.candidates_received}</td>
                        <td className="py-2.5 px-3 text-right text-slate-700">{row.offers_issued}</td>
                        <td className="py-2.5 px-3 text-right text-slate-700">{row.offers_accepted}</td>
                        <td className="py-2.5 px-3 text-right text-amber-700">{row.onboarding_pending}</td>
                        <td className="py-2.5 px-3 text-right text-slate-700">{row.opening_headcount}</td>
                        <td className="py-2.5 px-3 text-right font-semibold text-emerald-700">
                          +{row.onboarded_count}
                        </td>
                        <td className="py-2.5 px-3 text-right font-semibold text-rose-700">
                          -{row.left_count}
                        </td>
                        <td className="py-2.5 px-3 text-right font-semibold text-slate-900">
                          {row.closing_headcount}
                        </td>
                        <td className="py-2.5 px-4 text-right text-slate-700">{row.attrition_rate_pct}%</td>
                      </tr>
                    ))
                  ) : (
                    <tr>
                      <td
                        colSpan={activeTab === "sites" ? 11 : 10}
                        className="py-8 text-center text-slate-400"
                      >
                        {loading ? "Loading report..." : "No data for this month and filter."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            )}

            {activeTab === "onboarded" && (
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-slate-50 text-slate-500 border-b border-slate-200">
                    <th className="py-2.5 px-4 font-semibold">Emp Code</th>
                    <th className="py-2.5 px-4 font-semibold">Name</th>
                    <th className="py-2.5 px-4 font-semibold">Client</th>
                    <th className="py-2.5 px-4 font-semibold">Site</th>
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
                        <td className="py-2.5 px-4 text-slate-700">{emp.site_name}</td>
                        <td className="py-2.5 px-4 text-slate-600">{emp.designation}</td>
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
                      <td colSpan={7} className="py-8 text-center text-slate-400">
                        {loading ? "Loading..." : "No employees onboarded in this month."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            )}

            {activeTab === "exits" && (
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="bg-slate-50 text-slate-500 border-b border-slate-200">
                    <th className="py-2.5 px-4 font-semibold">Emp Code</th>
                    <th className="py-2.5 px-4 font-semibold">Name</th>
                    <th className="py-2.5 px-4 font-semibold">Client</th>
                    <th className="py-2.5 px-4 font-semibold">Site</th>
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
                        <td className="py-2.5 px-4 text-slate-700">{emp.site_name}</td>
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
                      <td colSpan={7} className="py-8 text-center text-slate-400">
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
