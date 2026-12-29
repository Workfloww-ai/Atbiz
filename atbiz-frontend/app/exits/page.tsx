"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import { getPageCache, setPageCache, invalidatePageCache } from "@/src/lib/pageCache";
import AppHeader from "@/src/components/AppHeader";
import AppFooter from "@/src/components/AppFooter";
import {
  UserMinus,
  Search,
  RefreshCw,
  Calendar,
  MapPin,
  Download,
  AlertCircle,
  CheckCircle2,
  Pencil,
  RotateCcw,
  X,
  ArrowLeft,
  Users,
} from "lucide-react";

interface ExitedEmployeeItem {
  id: string;
  tenant_id: string;
  candidate_id?: string | null;
  onboarding_case_id?: string | null;
  employee_code: string;
  client_employee_code: string;
  first_name: string;
  last_name?: string;
  full_name: string;
  email: string;
  phone: string;
  date_of_joining?: string | null;
  exit_date?: string | null;
  exit_reason?: string | null;
  exit_recorded_at?: string | null;
  status: "active" | "suspended" | "terminated" | "resigned";
  client_id?: string | null;
  client_name: string;
  site_id?: string | null;
  attendance_site_id?: string | null;
  site_name: string;
  site_address: string;
  designation: string;
  gross_salary_monthly?: number | null;
  ctc_annual?: number | null;
  assignment_start_date?: string | null;
  created_at?: string | null;
}

const EXIT_STATUS_STYLES: Record<string, string> = {
  terminated: "bg-rose-50 text-rose-700 border-rose-200",
  resigned: "bg-slate-100 text-slate-700 border-slate-300",
};

export default function ExitsPage() {
  const router = useRouter();
  const { user, session, profile, loading: authLoading, isAdmin, canAccessModule, hasPermission } =
    useAuth();

  const [employees, setEmployees] = useState<ExitedEmployeeItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [clientFilter, setClientFilter] = useState("");
  const [exitTypeFilter, setExitTypeFilter] = useState<"all" | "resigned" | "terminated">("all");
  const [monthFilter, setMonthFilter] = useState("");
  const [updatingId, setUpdatingId] = useState<string | null>(null);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [bannerSuccess, setBannerSuccess] = useState<string | null>(null);

  // Edit Exit Modal
  const [editTarget, setEditTarget] = useState<ExitedEmployeeItem | null>(null);
  const [editStatus, setEditStatus] = useState<string>("resigned");
  const [editExitDate, setEditExitDate] = useState<string>("");
  const [editExitReason, setEditExitReason] = useState<string>("");
  const [editError, setEditError] = useState<string | null>(null);

  const hasAccess = isAdmin || canAccessModule("employees");
  const canManage = isAdmin || hasPermission("employees:manage") || canAccessModule("employees");

  useEffect(() => {
    if (!authLoading && !user) {
      router.push("/login");
    } else if (!authLoading && user && !hasAccess) {
      router.push("/resume-desk");
    }
  }, [authLoading, user, hasAccess, router]);

  const authHeaders = useCallback((): Record<string, string> => {
    const h: Record<string, string> = {};
    if (session?.access_token) h.Authorization = `Bearer ${session.access_token}`;
    if (typeof window !== "undefined") {
      try {
        const devTenantId = localStorage.getItem("atbiz_dev_tenant_id");
        if (devTenantId) h["X-Tenant-Id"] = devTenantId;
      } catch {}
    }
    return h;
  }, [session]);

  const cacheKey = `exits_list_${profile?.tenant_id || "default"}`;

  const fetchExitedEmployees = useCallback(async (showSpinner = true) => {
    if (!session?.access_token) return;
    if (showSpinner) setLoading(true);
    setBannerError(null);
    try {
      const res = await fetch("/api/employees", { headers: authHeaders() });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setBannerError(data?.detail || `Failed to load exited employees (HTTP ${res.status}).`);
        return;
      }
      const all: ExitedEmployeeItem[] = data.employees || [];
      const exited = all
        .filter((e) => e.status === "resigned" || e.status === "terminated")
        .sort((a, b) => (b.exit_date || "").localeCompare(a.exit_date || ""));
      setEmployees(exited);
      setPageCache(cacheKey, exited);
    } catch (e) {
      console.error("Failed to fetch exited employees:", e);
      setBannerError("Failed to fetch exited employees.");
    } finally {
      if (showSpinner) setLoading(false);
    }
  }, [session, authHeaders, cacheKey]);

  useEffect(() => {
    if (!authLoading && user && hasAccess && session?.access_token) {
      const cached = getPageCache<ExitedEmployeeItem[]>(cacheKey);
      if (cached) {
        const timer = setTimeout(() => {
          setEmployees(cached.data);
          if (!cached.isFresh) {
            void fetchExitedEmployees(false);
          }
        }, 0);
        return () => clearTimeout(timer);
      }

      // Fallback to Employees sessionStorage cache if already loaded there
      if (typeof window !== "undefined") {
        try {
          const raw = sessionStorage.getItem(`atbiz_employees_cache_${profile?.tenant_id || "default"}`);
          if (raw) {
            const parsed = JSON.parse(raw);
            if (Array.isArray(parsed.employees)) {
              const exited = (parsed.employees as ExitedEmployeeItem[])
                .filter((e) => e.status === "resigned" || e.status === "terminated")
                .sort((a, b) => (b.exit_date || "").localeCompare(a.exit_date || ""));
              const timer = setTimeout(() => {
                setEmployees(exited);
                setPageCache(cacheKey, exited);
              }, 0);
              return () => clearTimeout(timer);
            }
          }
        } catch {}
      }

      const timer = setTimeout(() => {
        void fetchExitedEmployees(true);
      }, 0);
      return () => clearTimeout(timer);
    }
  }, [authLoading, user, hasAccess, session, profile?.tenant_id, cacheKey, fetchExitedEmployees]);

  const clientOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const e of employees) {
      if (e.client_id) map.set(e.client_id, e.client_name);
    }
    return Array.from(map.entries()).map(([id, name]) => ({ id, name }));
  }, [employees]);

  const filteredEmployees = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return employees.filter((e) => {
      if (clientFilter && e.client_id !== clientFilter) return false;
      if (exitTypeFilter !== "all" && e.status !== exitTypeFilter) return false;
      if (monthFilter && !(e.exit_date || "").startsWith(monthFilter)) return false;
      if (q) {
        const hay = `${e.employee_code} ${e.client_employee_code || ""} ${e.full_name} ${e.email} ${e.phone} ${e.designation} ${e.client_name} ${e.site_name} ${e.site_address} ${e.exit_reason || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [employees, clientFilter, exitTypeFilter, monthFilter, searchQuery]);

  const [currentMonth, setCurrentMonth] = useState("");

  useEffect(() => {
    const timer = setTimeout(() => {
      setCurrentMonth(new Date().toISOString().slice(0, 7));
    }, 0);
    return () => clearTimeout(timer);
  }, []);

  const kpiStats = useMemo(() => {
    let resigned = 0;
    let terminated = 0;
    let thisMonth = 0;
    for (const e of employees) {
      if (e.status === "resigned") resigned += 1;
      if (e.status === "terminated") terminated += 1;
      if (currentMonth && (e.exit_date || "").startsWith(currentMonth)) thisMonth += 1;
    }
    return { total: employees.length, resigned, terminated, thisMonth };
  }, [employees, currentMonth]);

  const handleSaveEditExit = async () => {
    if (!editTarget || !editExitDate) return;
    setUpdatingId(editTarget.id);
    setEditError(null);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const res = await fetch(`/api/employees/${editTarget.id}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          ...authHeaders(),
        },
        body: JSON.stringify({
          status: editStatus,
          exit_date: editExitDate,
          exit_reason: editExitReason.trim() || null,
        }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setEditError(data?.detail || "Failed to update exit details.");
        return;
      }
      invalidatePageCache("employees_list");
      invalidatePageCache("exits_list");
      if (typeof window !== "undefined") {
        try {
          sessionStorage.removeItem(`atbiz_employees_cache_${profile?.tenant_id || "default"}`);
        } catch {}
      }
      setBannerSuccess(`Updated exit details for ${editTarget.full_name}.`);
      setEditTarget(null);
      await fetchExitedEmployees(false);
    } catch (e) {
      console.error("Failed to update exit details:", e);
      setEditError("Failed to update exit details.");
    } finally {
      setUpdatingId(null);
    }
  };

  const handleRestoreEmployee = async (emp: ExitedEmployeeItem) => {
    setUpdatingId(emp.id);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const res = await fetch(`/api/employees/${emp.id}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          ...authHeaders(),
        },
        body: JSON.stringify({ status: "active" }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setBannerError(data?.detail || "Failed to restore employee to active.");
        return;
      }
      invalidatePageCache("employees_list");
      invalidatePageCache("exits_list");
      if (typeof window !== "undefined") {
        try {
          sessionStorage.removeItem(`atbiz_employees_cache_${profile?.tenant_id || "default"}`);
        } catch {}
      }
      setBannerSuccess(
        `${emp.full_name} (${emp.employee_code}) restored to Active Employees without data loss.`
      );
      await fetchExitedEmployees(false);
    } catch (e) {
      console.error("Failed to restore employee:", e);
      setBannerError("Failed to restore employee.");
    } finally {
      setUpdatingId(null);
    }
  };

  const handleExportCsv = () => {
    const csvEscape = (val: string) => {
      const s = val ?? "";
      return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const header = [
      "ATBiZ Code",
      "Client Employee Code",
      "Full Name",
      "Email",
      "Phone",
      "Designation",
      "Monthly Gross",
      "Annual CTC",
      "Client",
      "Site",
      "Site Address",
      "Joining Date",
      "Exit Type",
      "Last Working Day",
      "Exit Reason",
    ];
    const lines = [
      header.join(","),
      ...filteredEmployees.map((e) =>
        [
          csvEscape(e.employee_code),
          csvEscape(e.client_employee_code || ""),
          csvEscape(e.full_name),
          csvEscape(e.email),
          csvEscape(e.phone),
          csvEscape(e.designation),
          csvEscape(e.gross_salary_monthly != null ? String(e.gross_salary_monthly) : ""),
          csvEscape(e.ctc_annual != null ? String(e.ctc_annual) : ""),
          csvEscape(e.client_name),
          csvEscape(e.site_name),
          csvEscape(e.site_address),
          csvEscape(e.date_of_joining || ""),
          csvEscape(e.status),
          csvEscape(e.exit_date || ""),
          csvEscape(e.exit_reason || ""),
        ].join(",")
      ),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "exited_employees.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  if (authLoading || !user || !hasAccess) {
    return (
      <div className="min-h-screen bg-slate-50 flex flex-col">
        <AppHeader activeNav="exits" />
        <div className="flex-1 flex items-center justify-center text-xs text-slate-500">
          Loading...
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col">
      <AppHeader activeNav="exits" />

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6 space-y-6">
        {/* Page Header */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <h1 className="text-xl font-bold text-slate-900 tracking-tight">
              Exited Employees
            </h1>
            <p className="text-xs text-slate-500 mt-0.5">
              Employees who have exited with their last working day recorded. All attendance, salary,
              site history, and profile data remain preserved.
            </p>
          </div>
          <div className="flex items-center gap-2 flex-nowrap self-start sm:self-auto shrink-0">
            <Link
              href="/employees"
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 transition"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              <span>Active Employees</span>
            </Link>
            <button
              type="button"
              onClick={handleExportCsv}
              disabled={filteredEmployees.length === 0}
              title="Export Exited Employees CSV"
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 transition cursor-pointer disabled:opacity-50"
            >
              <Download className="w-3.5 h-3.5" />
              <span>Export CSV</span>
            </button>
            <button
              type="button"
              onClick={() => fetchExitedEmployees(true)}
              disabled={loading}
              aria-label="Refresh Exits"
              title="Refresh Exits"
              className="p-2 text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 transition cursor-pointer disabled:opacity-50"
            >
              <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
            </button>
          </div>
        </div>

        {bannerError && (
          <div className="flex items-center gap-2 px-3.5 py-2.5 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{bannerError}</span>
          </div>
        )}

        {bannerSuccess && (
          <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              <span>{bannerSuccess}</span>
            </div>
            <button
              type="button"
              onClick={() => setBannerSuccess(null)}
              className="text-emerald-700 hover:text-emerald-900 cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* KPI Cards */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="bg-white border border-slate-200 rounded-xl p-4">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Total Exited</span>
              <UserMinus className="w-4 h-4 text-rose-600" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{kpiStats.total}</div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Resigned</span>
              <Users className="w-4 h-4 text-slate-600" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{kpiStats.resigned}</div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Terminated</span>
              <AlertCircle className="w-4 h-4 text-rose-600" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{kpiStats.terminated}</div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Exited This Month</span>
              <Calendar className="w-4 h-4 text-slate-600" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{kpiStats.thisMonth}</div>
          </div>
        </div>

        {/* Filters & Table */}
        <div className="bg-white border border-slate-200 rounded-xl overflow-hidden">
          <div className="p-4 border-b border-slate-200 flex flex-col sm:flex-row gap-3 items-stretch sm:items-center justify-between">
            <div className="relative flex-1 max-w-md">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search by ATBiZ code, name, email, phone, site, or exit reason..."
                className="w-full pl-8 pr-3 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-slate-900/10"
              />
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <select
                value={clientFilter}
                onChange={(e) => setClientFilter(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg bg-white text-slate-700"
              >
                <option value="">All Clients</option>
                {clientOptions.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>

              <select
                value={exitTypeFilter}
                onChange={(e) =>
                  setExitTypeFilter(e.target.value as "all" | "resigned" | "terminated")
                }
                className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg bg-white text-slate-700"
              >
                <option value="all">All Exit Types</option>
                <option value="resigned">Resigned</option>
                <option value="terminated">Terminated</option>
              </select>

              <div className="inline-flex items-center gap-1 px-2.5 py-1 text-xs border border-slate-200 rounded-lg bg-white text-slate-700">
                <input
                  type="month"
                  value={monthFilter}
                  onChange={(e) => setMonthFilter(e.target.value)}
                  title="Filter by exit month"
                  className="text-xs text-slate-700 bg-transparent focus:outline-none"
                />
                {monthFilter && (
                  <button
                    type="button"
                    onClick={() => setMonthFilter("")}
                    title="Clear month filter"
                    className="text-slate-400 hover:text-slate-700 cursor-pointer"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
            </div>
          </div>

          {loading ? (
            <div className="p-10 text-center text-xs text-slate-500">
              Loading exited employees...
            </div>
          ) : filteredEmployees.length === 0 ? (
            <div className="p-12 text-center">
              <UserMinus className="w-8 h-8 text-slate-300 mx-auto mb-2" />
              <div className="text-sm font-semibold text-slate-700">No exited employees found</div>
              <p className="text-xs text-slate-500 mt-1">
                {employees.length === 0
                  ? "When an employee is marked as exited with a last working day on the Employees page, they appear here with all records intact."
                  : "Try adjusting your search or filters."}
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold text-slate-500 uppercase tracking-wider">
                    <th className="py-2.5 px-4">ATBiZ Code</th>
                    <th className="py-2.5 px-4">Client Code</th>
                    <th className="py-2.5 px-4">Employee</th>
                    <th className="py-2.5 px-4">Designation</th>
                    <th className="py-2.5 px-4">Salary</th>
                    <th className="py-2.5 px-4">Client &amp; Site</th>
                    <th className="py-2.5 px-4">Joining Date</th>
                    <th className="py-2.5 px-4">Last Working Day</th>
                    <th className="py-2.5 px-4">Exit Type</th>
                    <th className="py-2.5 px-4">Exit Reason</th>
                    {canManage && <th className="py-2.5 px-4 text-right">Actions</th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 text-xs">
                  {filteredEmployees.map((emp) => (
                    <tr key={emp.id} className="hover:bg-slate-50/60 transition">
                      <td className="py-3 px-4 whitespace-nowrap">
                        <span className="inline-flex items-center px-2 py-0.5 rounded-md font-mono text-[11px] font-semibold bg-slate-900 text-white">
                          {emp.employee_code}
                        </span>
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap">
                        {emp.client_employee_code ? (
                          <span className="inline-flex items-center px-2 py-0.5 rounded-md font-mono text-[11px] font-medium bg-indigo-50 text-indigo-700 border border-indigo-200">
                            {emp.client_employee_code}
                          </span>
                        ) : (
                          <span className="text-[11px] text-slate-400">—</span>
                        )}
                      </td>
                      <td className="py-3 px-4">
                        <div className="font-semibold text-slate-900">{emp.full_name}</div>
                        <div className="text-[11px] text-slate-500">
                          {emp.email || "No email"} · {emp.phone}
                        </div>
                      </td>
                      <td className="py-3 px-4 text-slate-700 whitespace-nowrap">
                        {emp.designation}
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap">
                        {emp.gross_salary_monthly != null || emp.ctc_annual != null ? (
                          <div>
                            {emp.gross_salary_monthly != null && (
                              <div className="font-semibold text-slate-800">
                                ₹{Number(emp.gross_salary_monthly).toLocaleString("en-IN")}/mo
                              </div>
                            )}
                            {emp.ctc_annual != null && (
                              <div className="text-[11px] text-slate-500">
                                CTC: ₹{Number(emp.ctc_annual).toLocaleString("en-IN")}/yr
                              </div>
                            )}
                          </div>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>
                      <td className="py-3 px-4 max-w-xs">
                        <div className="font-medium text-slate-800">{emp.client_name}</div>
                        <div className="text-[11px] text-slate-500">{emp.site_name}</div>
                        {emp.site_address && (
                          <div className="flex items-start gap-1 text-[11px] text-slate-400 mt-0.5">
                            <MapPin className="w-3 h-3 shrink-0 mt-0.5" />
                            <span className="line-clamp-1">{emp.site_address}</span>
                          </div>
                        )}
                      </td>
                      <td className="py-3 px-4 text-slate-600 whitespace-nowrap">
                        {emp.date_of_joining || "—"}
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap font-semibold text-slate-900">
                        {emp.exit_date || "—"}
                      </td>
                      <td className="py-3 px-4 whitespace-nowrap">
                        <span
                          className={`inline-flex px-2 py-0.5 text-[11px] font-medium rounded-full border ${
                            EXIT_STATUS_STYLES[emp.status] || EXIT_STATUS_STYLES.resigned
                          }`}
                        >
                          {emp.status}
                        </span>
                      </td>
                      <td className="py-3 px-4 text-slate-600 max-w-xs">
                        <span className="line-clamp-2">{emp.exit_reason || "—"}</span>
                      </td>
                      {canManage && (
                        <td className="py-3 px-4 whitespace-nowrap text-right">
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => {
                                setEditTarget(emp);
                                setEditStatus(emp.status);
                                setEditExitDate(
                                  emp.exit_date || new Date().toISOString().slice(0, 10)
                                );
                                setEditExitReason(emp.exit_reason || "");
                                setEditError(null);
                              }}
                              disabled={updatingId === emp.id}
                              className="inline-flex items-center gap-1 px-2 py-1 text-[11px] font-medium text-slate-700 bg-slate-100 hover:bg-slate-200 border border-slate-200 rounded-md transition cursor-pointer"
                              title="Edit last working day or exit reason"
                            >
                              <Pencil className="w-3 h-3" />
                              <span>Edit</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => handleRestoreEmployee(emp)}
                              disabled={updatingId === emp.id}
                              className="inline-flex items-center gap-1 px-2 py-1 text-[11px] font-medium text-emerald-700 bg-emerald-50 hover:bg-emerald-100 border border-emerald-200 rounded-md transition cursor-pointer disabled:opacity-50"
                              title="Restore employee back to Active Employees without losing any data"
                            >
                              <RotateCcw className="w-3 h-3" />
                              <span>Restore</span>
                            </button>
                          </div>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </main>

      {/* Edit Exit Details Modal */}
      {editTarget && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xl max-w-md w-full">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900">Edit Exit Details</h3>
              <button
                type="button"
                onClick={() => setEditTarget(null)}
                className="p-1 text-slate-400 hover:text-slate-700 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3 text-xs text-slate-600">
              <p>
                Updating exit record for{" "}
                <span className="font-semibold text-slate-900">{editTarget.full_name}</span> (
                <span className="font-mono font-semibold text-slate-900">
                  {editTarget.employee_code}
                </span>
                ).
              </p>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700 mb-1.5">
                  Exit Status
                </label>
                <div className="flex flex-wrap gap-2">
                  {(
                    [
                      { value: "active", label: "Active" },
                      { value: "suspended", label: "Suspended" },
                      { value: "resigned", label: "Resigned" },
                      { value: "terminated", label: "Terminated" },
                    ] as const
                  ).map((opt) => {
                    const selected = editStatus === opt.value;
                    const selectedStyle =
                      opt.value === "terminated"
                        ? "bg-rose-600 text-white border-rose-600 shadow-xs"
                        : opt.value === "suspended"
                        ? "bg-amber-600 text-white border-amber-600 shadow-xs"
                        : opt.value === "active"
                        ? "bg-emerald-600 text-white border-emerald-600 shadow-xs"
                        : "bg-slate-900 text-white border-slate-900 shadow-xs";
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        onClick={() => setEditStatus(opt.value)}
                        className={`px-3 py-1.5 rounded-full text-xs font-semibold border transition cursor-pointer ${
                          selected
                            ? selectedStyle
                            : "bg-white text-slate-700 border-slate-200 hover:bg-slate-50"
                        }`}
                      >
                        {opt.label}
                      </button>
                    );
                  })}
                </div>
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700 mb-1">
                  Last Working Day <span className="text-rose-500">*</span>
                </label>
                <input
                  type="date"
                  value={editExitDate}
                  onChange={(e) => setEditExitDate(e.target.value)}
                  className="w-full px-3 py-2 border border-slate-200 rounded-lg text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700 mb-1">
                  Exit Reason (optional)
                </label>
                <input
                  type="text"
                  value={editExitReason}
                  onChange={(e) => setEditExitReason(e.target.value)}
                  placeholder="e.g. Better opportunity, absconding, client ramp-down"
                  className="w-full px-3 py-2 border border-slate-200 rounded-lg text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900"
                />
              </div>
              {editError && (
                <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-rose-50 border border-rose-200 text-rose-800">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{editError}</span>
                </div>
              )}
            </div>
            <div className="px-5 py-3 border-t border-slate-200 flex items-center justify-end gap-2 bg-slate-50 rounded-b-xl">
              <button
                type="button"
                onClick={() => setEditTarget(null)}
                disabled={updatingId === editTarget.id}
                className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleSaveEditExit}
                disabled={updatingId === editTarget.id || !editExitDate}
                className="px-3 py-1.5 text-xs font-medium text-white bg-slate-900 rounded-lg hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
              >
                {updatingId === editTarget.id ? "Saving..." : "Save Changes"}
              </button>
            </div>
          </div>
        </div>
      )}

      <AppFooter />
    </div>
  );
}
