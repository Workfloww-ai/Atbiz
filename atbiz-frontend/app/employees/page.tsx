"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import { invalidatePageCache } from "@/src/lib/pageCache";
import AppHeader from "@/src/components/AppHeader";
import AppFooter from "@/src/components/AppFooter";
import {
  Users,
  Building2,
  MapPin,
  Search,
  RefreshCw,
  Calendar,
  BadgeCheck,
  AlertCircle,
  Download,
  Upload,
  Pencil,
  Check,
  X,
  RotateCcw,
  CheckCircle2,
  ArrowRightLeft,
  UserMinus,
  ArrowRight,
} from "lucide-react";

interface EmployeeItem {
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

interface SiteHeadcountItem {
  client_id?: string | null;
  client_name: string;
  site_id?: string | null;
  attendance_site_id?: string | null;
  site_name: string;
  site_address: string;
  active_count: number;
  total_count: number;
}

interface HeadcountStats {
  total_headcount: number;
  active_headcount: number;
  sites_covered: number;
  joined_this_month: number;
}

const STATUS_STYLES: Record<string, string> = {
  active: "bg-emerald-50 text-emerald-700 border-emerald-200",
  suspended: "bg-amber-50 text-amber-700 border-amber-200",
  terminated: "bg-rose-50 text-rose-700 border-rose-200",
  resigned: "bg-slate-100 text-slate-600 border-slate-200",
};

export default function EmployeesHeadcountPage() {
  const router = useRouter();
  const { user, session, profile, loading: authLoading, isAdmin, canAccessModule, hasPermission } = useAuth();

  const [employees, setEmployees] = useState<EmployeeItem[]>([]);
  const [siteHeadcount, setSiteHeadcount] = useState<SiteHeadcountItem[]>([]);
  const [stats, setStats] = useState<HeadcountStats>({
    total_headcount: 0,
    active_headcount: 0,
    sites_covered: 0,
    joined_this_month: 0,
  });

  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [clientFilter, setClientFilter] = useState("");
  const [siteFilter, setSiteFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [monthFilter, setMonthFilter] = useState("");
  const [updatingId, setUpdatingId] = useState<string | null>(null);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [bannerSuccess, setBannerSuccess] = useState<string | null>(null);

  // Inline client_employee_code editing
  const [editingCodeId, setEditingCodeId] = useState<string | null>(null);
  const [editingCodeValue, setEditingCodeValue] = useState("");

  // Bulk CSV import modal
  const [importModalOpen, setImportModalOpen] = useState(false);
  const [importClientId, setImportClientId] = useState("");
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importLoading, setImportLoading] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);
  const [importPreview, setImportPreview] = useState<{
    dry_run: boolean;
    total_rows: number;
    ready_count: number;
    updated_count: number;
    unchanged_count: number;
    conflict_count: number;
    unmatched_count: number;
    skipped_count: number;
    rows: Array<{
      row: number;
      atbiz_code: string;
      full_name: string;
      client_employee_code: string;
      status: string;
      message: string;
    }>;
  } | null>(null);

  // Rollback confirmation modal
  const [rollbackTarget, setRollbackTarget] = useState<EmployeeItem | null>(null);
  const [rollbackLoading, setRollbackLoading] = useState(false);
  const [rollbackError, setRollbackError] = useState<string | null>(null);

  // Exit tracking modal for terminated / resigned
  const [exitModalTarget, setExitModalTarget] = useState<EmployeeItem | null>(null);
  const [exitModalStatus, setExitModalStatus] = useState<
    "active" | "suspended" | "terminated" | "resigned"
  >("resigned");
  const [exitDateInput, setExitDateInput] = useState("");
  const [exitReasonInput, setExitReasonInput] = useState("");
  const [exitModalError, setExitModalError] = useState<string | null>(null);

  // Non-destructive site transfer modal & history
  const [transferTarget, setTransferTarget] = useState<EmployeeItem | null>(null);
  const [transferSites, setTransferSites] = useState<Array<{ id: string; client_id: string; name: string; client_name?: string; address?: string }>>([]);
  const [transferSiteId, setTransferSiteId] = useState("");
  const [transferDate, setTransferDate] = useState("");
  const [transferReason, setTransferReason] = useState("");
  const [transferLoading, setTransferLoading] = useState(false);
  const [transferError, setTransferError] = useState<string | null>(null);
  const [transferHistory, setTransferHistory] = useState<Array<{
    id: string;
    attendance_site_id?: string | null;
    client_name?: string;
    site_name?: string;
    attendance_site_name?: string;
    start_date?: string | null;
    end_date?: string | null;
    status?: string | null;
    transfer_reason?: string | null;
  }>>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);

  const hasAccess = isAdmin || canAccessModule("employees");
  const canManage = isAdmin || hasPermission("employees:manage") || canAccessModule("employees");

  useEffect(() => {
    if (!authLoading && !user) {
      router.push("/login");
    }
  }, [authLoading, user, router]);

  const authHeaders = (): Record<string, string> => {
    return session?.access_token ? { Authorization: `Bearer ${session.access_token}` } : {};
  };

  const fetchEmployees = async (showSpinner = false) => {
    if (showSpinner) setLoading(true);
    setBannerError(null);
    try {
      const res = await fetch("/api/employees", { headers: authHeaders() });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setBannerError(data?.detail || `Failed to load employees (HTTP ${res.status}).`);
        return;
      }
      setEmployees(data?.employees || []);
      setSiteHeadcount(data?.site_headcount || []);
      if (data?.stats) setStats(data.stats);
      if (typeof window !== "undefined") {
        try {
          sessionStorage.setItem(
            `atbiz_employees_cache_${profile?.tenant_id || "default"}`,
            JSON.stringify({
              employees: data?.employees || [],
              site_headcount: data?.site_headcount || [],
              stats: data?.stats || null,
            })
          );
        } catch {}
      }
    } catch (e) {
      console.error("Failed to load employees:", e);
      setBannerError("Failed to load employees headcount.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!authLoading && user && hasAccess && session?.access_token) {
      let hasCached = false;
      if (typeof window !== "undefined") {
        try {
          const raw = sessionStorage.getItem(`atbiz_employees_cache_${profile?.tenant_id || "default"}`);
          if (raw) {
            const parsed = JSON.parse(raw);
            if (Array.isArray(parsed.employees)) {
              setEmployees(parsed.employees);
              setSiteHeadcount(parsed.site_headcount || []);
              if (parsed.stats) setStats(parsed.stats);
              hasCached = true;
            }
          }
        } catch {}
      }
      fetchEmployees(!hasCached);
    }
  }, [authLoading, user, hasAccess, session?.access_token, profile?.tenant_id]);

  const clientOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const e of employees) {
      if (e.client_id) map.set(e.client_id, e.client_name);
    }
    return Array.from(map.entries()).map(([id, name]) => ({ id, name }));
  }, [employees]);

  const exitedCount = useMemo(
    () =>
      employees.filter((e) => e.status === "terminated" || e.status === "resigned").length,
    [employees]
  );

  const filteredEmployees = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    let monthStart = "";
    let monthEnd = "";
    if (monthFilter) {
      const [yStr, mStr] = monthFilter.split("-");
      const y = Number(yStr);
      const m = Number(mStr);
      if (y && m) {
        const lastDay = new Date(y, m, 0).getDate();
        monthStart = `${monthFilter}-01`;
        monthEnd = `${monthFilter}-${String(lastDay).padStart(2, "0")}`;
      }
    }
    return employees.filter((e) => {
      // Exited employees (resigned / terminated) are managed on the /exits page
      if (e.status === "terminated" || e.status === "resigned") return false;
      if (clientFilter && e.client_id !== clientFilter) return false;
      if (siteFilter && e.site_id !== siteFilter) return false;
      if (statusFilter !== "all" && e.status !== statusFilter) return false;
      if (monthFilter && monthStart && monthEnd) {
        if (e.date_of_joining && e.date_of_joining > monthEnd) return false;
        if (e.exit_date && e.exit_date < monthStart) return false;
      }
      if (q) {
        const hay = `${e.employee_code} ${e.client_employee_code || ""} ${e.full_name} ${e.email} ${e.phone} ${e.designation} ${e.client_name} ${e.site_name} ${e.site_address}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [employees, clientFilter, siteFilter, statusFilter, monthFilter, searchQuery]);

  const applyStatusUpdate = async (
    employeeId: string,
    nextStatus: string,
    exitDate?: string,
    exitReason?: string
  ) => {
    setUpdatingId(employeeId);
    setBannerError(null);
    setExitModalError(null);
    try {
      const payload: Record<string, unknown> = { status: nextStatus };
      if (nextStatus === "terminated" || nextStatus === "resigned") {
        if (exitDate) payload.exit_date = exitDate;
        if (exitReason && exitReason.trim()) payload.exit_reason = exitReason.trim();
      }
      const res = await fetch(`/api/employees/${employeeId}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          ...authHeaders(),
        },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        const msg = data?.detail || "Failed to update employee status.";
        if (exitModalTarget) setExitModalError(msg);
        else setBannerError(msg);
        return false;
      }
      await fetchEmployees(false);
      invalidatePageCache("exits_list");
      if (nextStatus === "terminated" || nextStatus === "resigned") {
        const targetEmp = employees.find((e) => e.id === employeeId);
        const empLabel = targetEmp ? `${targetEmp.full_name} (${targetEmp.employee_code})` : "Employee";
        setBannerSuccess(
          `${empLabel} marked as ${nextStatus} (Last Working Day: ${exitDate || "today"}) and moved to Exits without data loss.`
        );
      }
      return true;
    } catch (e) {
      console.error("Failed to update employee status:", e);
      const msg = "Failed to update employee status.";
      if (exitModalTarget) setExitModalError(msg);
      else setBannerError(msg);
      return false;
    } finally {
      setUpdatingId(null);
    }
  };

  const openExitModal = (
    emp: EmployeeItem,
    defaultStatus: "active" | "suspended" | "resigned" | "terminated" = "resigned"
  ) => {
    setExitModalTarget(emp);
    setExitModalStatus(defaultStatus);
    setExitDateInput(emp.exit_date || new Date().toISOString().slice(0, 10));
    setExitReasonInput(emp.exit_reason || "");
    setExitModalError(null);
  };

  const handleStatusChange = async (emp: EmployeeItem, nextStatus: string) => {
    if (nextStatus === "terminated" || nextStatus === "resigned") {
      openExitModal(emp, nextStatus);
      return;
    }
    await applyStatusUpdate(emp.id, nextStatus);
  };

  const handleSaveClientCode = async (employeeId: string) => {
    setUpdatingId(employeeId);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const res = await fetch(`/api/employees/${employeeId}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          ...authHeaders(),
        },
        body: JSON.stringify({ client_employee_code: editingCodeValue.trim() }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setBannerError(data?.detail || "Failed to save client employee code.");
        return;
      }
      setEditingCodeId(null);
      setBannerSuccess("Client employee code updated.");
      await fetchEmployees(false);
    } catch (e) {
      console.error("Failed to save client employee code:", e);
      setBannerError("Failed to save client employee code.");
    } finally {
      setUpdatingId(null);
    }
  };

  const handleExportTemplate = () => {
    const csvEscape = (val: string) => {
      const s = val ?? "";
      return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const header = [
      "ATBiZ Code",
      "Full Name",
      "Email",
      "Phone",
      "Client",
      "Client Employee Code",
    ];
    const lines = [
      header.join(","),
      ...filteredEmployees.map((e) =>
        [
          csvEscape(e.employee_code),
          csvEscape(e.full_name),
          csvEscape(e.email),
          csvEscape(e.phone),
          csvEscape(e.client_name),
          csvEscape(e.client_employee_code || ""),
        ].join(",")
      ),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "employee_client_codes_template.csv";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const runClientCodeImport = async (file: File, dryRun: boolean, targetClientId: string) => {
    setImportLoading(true);
    setImportError(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("dry_run", dryRun ? "true" : "false");
      if (targetClientId) fd.append("client_id", targetClientId);

      const res = await fetch("/api/employees/import-client-codes", {
        method: "POST",
        headers: authHeaders(),
        body: fd,
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setImportError(data?.detail || `Import failed (HTTP ${res.status}).`);
        return;
      }
      setImportPreview(data);
      if (!dryRun) {
        setBannerSuccess(
          `Imported client employee codes: ${data.updated_count} updated, ${data.unchanged_count} unchanged.`
        );
        setImportModalOpen(false);
        setImportFile(null);
        setImportPreview(null);
        await fetchEmployees(false);
      }
    } catch (e) {
      console.error("Failed to import client employee codes:", e);
      setImportError("Failed to process CSV import.");
    } finally {
      setImportLoading(false);
    }
  };

  const handleConfirmRollback = async () => {
    if (!rollbackTarget) return;
    setRollbackLoading(true);
    setRollbackError(null);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const res = await fetch(`/api/employees/${rollbackTarget.id}/rollback`, {
        method: "POST",
        headers: authHeaders(),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setRollbackError(data?.detail || `Rollback failed (HTTP ${res.status}).`);
        return;
      }
      setBannerSuccess(
        `Rolled back ${rollbackTarget.full_name} (${data?.rolled_back_employee_code || rollbackTarget.employee_code}).` +
          (data?.reverted_case_status
            ? ` Onboarding case reverted to '${data.reverted_case_status}'.`
            : "")
      );
      setRollbackTarget(null);
      await fetchEmployees(false);
    } catch (e) {
      console.error("Rollback failed:", e);
      setRollbackError("Failed to rollback employee provisioning.");
    } finally {
      setRollbackLoading(false);
    }
  };

  if (authLoading) {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center">
        <div className="text-xs font-medium text-slate-500">Loading employees headcount...</div>
      </div>
    );
  }

  if (!user) return null;

  const openTransferModal = async (emp: EmployeeItem) => {
    setTransferTarget(emp);
    setTransferSiteId("");
    setTransferDate(new Date().toISOString().slice(0, 10));
    setTransferReason("");
    setTransferError(null);
    setTransferHistory([]);
    setLoadingHistory(true);
    try {
      const requests: Promise<Response>[] = [
        fetch(`/api/employees/${emp.id}/transfers`, { headers: authHeaders() }),
      ];
      if (transferSites.length === 0) {
        requests.push(fetch("/api/sites", { headers: authHeaders() }));
      }
      const [histRes, sitesRes] = await Promise.all(requests);
      if (histRes && histRes.ok) {
        const hData = await histRes.json();
        setTransferHistory(hData.transfers || []);
      }
      if (sitesRes && sitesRes.ok) {
        const sData = await sitesRes.json();
        const list = (sData.sites || []).map((as: { id: string; client_id: string; name: string; client_name?: string; address?: string }) => ({
          ...as,
          client_name: as.client_name || "",
        }));
        setTransferSites(list);
      }
    } catch {
      // ignore initial history load error
    } finally {
      setLoadingHistory(false);
    }
  };

  const handleConfirmTransfer = async () => {
    if (!transferTarget || !transferSiteId) return;
    setTransferLoading(true);
    setTransferError(null);
    try {
      const res = await fetch(`/api/employees/${transferTarget.id}/transfer`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...authHeaders(),
        },
        body: JSON.stringify({
          attendance_site_id: transferSiteId,
          effective_date: transferDate || undefined,
          reason: transferReason.trim() || undefined,
        }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setTransferError(data?.detail || `Transfer failed (HTTP ${res.status}).`);
        return;
      }
      invalidatePageCache("attendance:");
      invalidatePageCache("mis:");
      setBannerSuccess(`Transferred ${transferTarget.full_name} to new site without losing past records.`);
      setTransferTarget(null);
      await fetchEmployees(false);
    } catch (e) {
      console.error("Transfer failed:", e);
      setTransferError("Failed to transfer employee.");
    } finally {
      setTransferLoading(false);
    }
  };

  if (!hasAccess) {
    return (
      <div className="min-h-screen bg-slate-50 flex flex-col">
        <AppHeader activeNav="employees" />
        <main className="flex-1 max-w-4xl mx-auto px-6 py-16 text-center">
          <h1 className="text-lg font-semibold text-slate-900">Access Restricted</h1>
          <p className="text-xs text-slate-500 mt-1">
            You do not have permission to view the Employees Headcount module.
          </p>
        </main>
        {/* Exit Date & Reason Modal */}
      {exitModalTarget && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xl max-w-md w-full">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900 flex items-center gap-1.5">
                <UserMinus className="w-4 h-4 text-rose-600" />
                Record Employee Exit
              </h3>
              <button
                type="button"
                onClick={() => setExitModalTarget(null)}
                className="p-1 text-slate-400 hover:text-slate-700 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3 text-xs text-slate-600">
              <p>
                Moving <span className="font-semibold text-slate-900">{exitModalTarget.full_name}</span> (
                <span className="font-mono font-semibold text-slate-900">
                  {exitModalTarget.employee_code}
                </span>
                ) to the <span className="font-semibold text-slate-900">Exits</span> page. All attendance,
                salary, site history, documents, and profile records are{" "}
                <span className="font-semibold text-slate-900">preserved intact</span>.
              </p>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700 mb-1.5">
                  Status <span className="text-rose-500">*</span>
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
                    const selected = exitModalStatus === opt.value;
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
                        onClick={() => setExitModalStatus(opt.value)}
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
              {(exitModalStatus === "resigned" || exitModalStatus === "terminated") && (
                <>
                  <div>
                    <label className="block text-[11px] font-semibold text-slate-700 mb-1">
                      Last Working Day <span className="text-rose-500">*</span>
                    </label>
                    <input
                      type="date"
                      value={exitDateInput}
                      onChange={(e) => setExitDateInput(e.target.value)}
                      className="w-full px-3 py-2 border border-slate-200 rounded-lg text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold text-slate-700 mb-1">
                      Exit Reason (optional)
                    </label>
                    <input
                      type="text"
                      value={exitReasonInput}
                      onChange={(e) => setExitReasonInput(e.target.value)}
                      placeholder="e.g. Better opportunity, absconding, client ramp-down"
                      className="w-full px-3 py-2 border border-slate-200 rounded-lg text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900"
                    />
                  </div>
                </>
              )}
              {exitModalError && (
                <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-rose-50 border border-rose-200 text-rose-800">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{exitModalError}</span>
                </div>
              )}
            </div>
            <div className="px-5 py-3 border-t border-slate-200 flex items-center justify-end gap-2 bg-slate-50 rounded-b-xl">
              <button
                type="button"
                onClick={() => setExitModalTarget(null)}
                disabled={updatingId === exitModalTarget.id}
                className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={async () => {
                  const ok = await applyStatusUpdate(
                    exitModalTarget.id,
                    exitModalStatus,
                    exitDateInput,
                    exitReasonInput
                  );
                  if (ok) setExitModalTarget(null);
                }}
                disabled={
                  updatingId === exitModalTarget.id ||
                  ((exitModalStatus === "resigned" || exitModalStatus === "terminated") &&
                    !exitDateInput)
                }
                className="px-3 py-1.5 text-xs font-medium text-white bg-slate-900 rounded-lg hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
              >
                {updatingId === exitModalTarget.id
                  ? "Saving..."
                  : exitModalStatus === "resigned" || exitModalStatus === "terminated"
                  ? "Save Exit"
                  : "Update Status"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Site Transfer Modal */}
      {transferTarget && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xl max-w-lg w-full max-h-[90vh] flex flex-col">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-bold text-slate-900 flex items-center gap-1.5">
                  <ArrowRightLeft className="w-4 h-4 text-indigo-600" />
                  Transfer Employee Site
                </h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  {transferTarget.full_name} ({transferTarget.employee_code}) — Current:{" "}
                  <span className="font-medium text-slate-700">
                    {transferTarget.client_name || "—"} / {transferTarget.site_name || "—"}
                  </span>
                </p>
              </div>
              <button
                type="button"
                onClick={() => setTransferTarget(null)}
                className="p-1 text-slate-400 hover:text-slate-600 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3 overflow-y-auto">
              <div className="p-2.5 bg-indigo-50 border border-indigo-100 rounded-lg text-[11px] text-indigo-800">
                Past attendance, monthly grid, salary, and MIS records at the previous site will be preserved.
              </div>
              {transferError && (
                <div className="p-2.5 bg-rose-50 border border-rose-200 rounded-lg text-xs text-rose-700">
                  {transferError}
                </div>
              )}
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">
                  New Site <span className="text-rose-500">*</span>
                </label>
                <select
                  value={transferSiteId}
                  onChange={(e) => setTransferSiteId(e.target.value)}
                  className="w-full px-3 py-2 text-xs text-slate-900 border border-slate-300 rounded-lg bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
                >
                  <option value="">Select destination site...</option>
                  {transferSites
                    .filter((s) => {
                      const activeAsId =
                        transferTarget.attendance_site_id ||
                        transferHistory.find((h) => h.status === "active")?.attendance_site_id ||
                        null;
                      return !activeAsId || s.id !== activeAsId;
                    })
                    .map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.client_name ? `${s.client_name} — ` : ""}{s.name}
                      </option>
                    ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">
                  Effective Date
                </label>
                <input
                  type="date"
                  value={transferDate}
                  onChange={(e) => setTransferDate(e.target.value)}
                  className="w-full px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">
                  Reason / Remarks (optional)
                </label>
                <input
                  type="text"
                  value={transferReason}
                  onChange={(e) => setTransferReason(e.target.value)}
                  placeholder="e.g. Client requirement at Noida site"
                  className="w-full px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
                />
              </div>

              <div className="pt-2 border-t border-slate-100">
                <div className="text-[11px] font-semibold text-slate-700 mb-1.5">
                  Site Transfer History
                </div>
                {loadingHistory ? (
                  <p className="text-[11px] text-slate-400">Loading history...</p>
                ) : transferHistory.length === 0 ? (
                  <p className="text-[11px] text-slate-400">No previous assignments found.</p>
                ) : (
                  <div className="space-y-1.5 max-h-36 overflow-y-auto">
                    {transferHistory.map((h) => (
                      <div
                        key={h.id}
                        className="px-2.5 py-1.5 rounded border border-slate-200 bg-slate-50 text-[11px] flex items-center justify-between gap-2"
                      >
                        <div className="min-w-0">
                          <span className="font-medium text-slate-800">
                            {h.client_name ? `${h.client_name} / ` : ""}{h.attendance_site_name || h.site_name || "Site"}
                          </span>
                          {h.transfer_reason && (
                            <span className="text-slate-500 ml-1.5">— {h.transfer_reason}</span>
                          )}
                        </div>
                        <div className="shrink-0 text-[10px] text-slate-500">
                          {h.start_date || "?"} → {h.end_date || "Present"}{" "}
                          <span className={`ml-1 px-1 py-0.2 rounded font-medium ${h.status === "active" ? "bg-emerald-100 text-emerald-700" : "bg-slate-200 text-slate-700"}`}>
                            {h.status}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
            <div className="px-5 py-3 border-t border-slate-200 flex items-center justify-end gap-2 bg-slate-50 rounded-b-xl">
              <button
                type="button"
                onClick={() => setTransferTarget(null)}
                disabled={transferLoading}
                className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmTransfer}
                disabled={transferLoading || !transferSiteId}
                className="px-3 py-1.5 text-xs font-medium text-white bg-indigo-600 rounded-lg hover:bg-indigo-700 disabled:opacity-50 cursor-pointer"
              >
                {transferLoading ? "Transferring..." : "Confirm Transfer"}
              </button>
            </div>
          </div>
        </div>
      )}

      <AppFooter />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col">
      <AppHeader activeNav="employees" />

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6 space-y-6">
        {/* Page Header */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <h1 className="text-xl font-bold text-slate-900 tracking-tight">
              Employees &amp; Headcount
            </h1>
            <p className="text-xs text-slate-500 mt-0.5">
              Active workforce moved from approved onboarding with unique ATBiZ codes and offer-letter site addresses.
            </p>
          </div>
          <div className="flex items-center gap-2 flex-nowrap self-start sm:self-auto shrink-0">
            <Link
              href="/exits"
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold text-rose-700 bg-rose-50 border border-rose-200 rounded-lg hover:bg-rose-100 transition"
            >
              <UserMinus className="w-3.5 h-3.5" />
              <span>Exits ({exitedCount})</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </Link>
            {canManage && (
              <>
                <div className="relative group">
                  <button
                    type="button"
                    onClick={handleExportTemplate}
                    disabled={filteredEmployees.length === 0}
                    aria-label="Export Client Code CSV Template"
                    title="Export Client Code CSV Template"
                    className="p-2 text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 transition cursor-pointer disabled:opacity-50"
                  >
                    <Download className="w-4 h-4" />
                  </button>
                  <span className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity absolute right-0 top-full mt-1.5 whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-[11px] font-medium text-white shadow-md z-20">
                    Export Template
                  </span>
                </div>

                <div className="relative group">
                  <button
                    type="button"
                    onClick={() => {
                      setImportClientId(clientFilter);
                      setImportFile(null);
                      setImportPreview(null);
                      setImportError(null);
                      setImportModalOpen(true);
                    }}
                    aria-label="Import Client Codes CSV"
                    title="Import Client Codes CSV"
                    className="p-2 text-white bg-slate-900 rounded-lg hover:bg-slate-800 transition cursor-pointer"
                  >
                    <Upload className="w-4 h-4" />
                  </button>
                  <span className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity absolute right-0 top-full mt-1.5 whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-[11px] font-medium text-white shadow-md z-20">
                    Import Client Codes
                  </span>
                </div>
              </>
            )}
            <div className="relative group">
              <button
                type="button"
                onClick={() => fetchEmployees(true)}
                disabled={loading}
                aria-label="Refresh Employees"
                title="Refresh Employees"
                className="p-2 text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 transition cursor-pointer disabled:opacity-50"
              >
                <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
              </button>
              <span className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity absolute right-0 top-full mt-1.5 whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-[11px] font-medium text-white shadow-md z-20">
                Refresh
              </span>
            </div>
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
              {bannerSuccess.includes("moved to Exits") && (
                <Link
                  href="/exits"
                  className="inline-flex items-center gap-1 font-semibold underline underline-offset-2 hover:text-emerald-950"
                >
                  View Exits <ArrowRight className="w-3 h-3" />
                </Link>
              )}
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
              <span>Active Headcount</span>
              <Users className="w-4 h-4 text-emerald-600" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{stats.active_headcount}</div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Total Employees</span>
              <BadgeCheck className="w-4 h-4 text-indigo-600" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{stats.total_headcount}</div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Sites Covered</span>
              <MapPin className="w-4 h-4 text-sky-600" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{stats.sites_covered}</div>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Joined This Month</span>
              <Calendar className="w-4 h-4 text-amber-600" />
            </div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{stats.joined_this_month}</div>
          </div>
        </div>

        {/* Site-wise Headcount Breakdown */}
        {siteHeadcount.length > 0 && (
          <div className="bg-white border border-slate-200 rounded-xl p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Headcount by Site &amp; Address
              </h2>
              {siteFilter && (
                <button
                  type="button"
                  onClick={() => setSiteFilter("")}
                  className="text-xs text-indigo-600 hover:underline cursor-pointer"
                >
                  Clear site filter
                </button>
              )}
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2.5">
              {siteHeadcount.map((item, idx) => {
                const isSelected = Boolean(item.site_id && siteFilter === item.site_id);
                return (
                  <button
                    key={`${item.site_id || idx}-${item.site_address}`}
                    type="button"
                    onClick={() =>
                      setSiteFilter(isSelected ? "" : item.site_id || "")
                    }
                    className={`text-left p-3 rounded-lg border transition cursor-pointer ${
                      isSelected
                        ? "border-slate-900 bg-slate-50 ring-1 ring-slate-900"
                        : "border-slate-200 hover:border-slate-300 bg-white"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-900 truncate">
                          <Building2 className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                          <span className="truncate">{item.client_name}</span>
                        </div>
                        <div className="text-xs font-medium text-slate-700 mt-0.5 truncate">
                          {item.site_name}
                        </div>
                      </div>
                      <span className="px-2 py-0.5 text-[11px] font-semibold rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 shrink-0">
                        {item.active_count} active
                      </span>
                    </div>
                    <div className="flex items-start gap-1 text-[11px] text-slate-500 mt-2">
                      <MapPin className="w-3 h-3 text-slate-400 shrink-0 mt-0.5" />
                      <span className="line-clamp-2">{item.site_address}</span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* Filters & Directory */}
        <div className="bg-white border border-slate-200 rounded-xl overflow-hidden">
          <div className="p-4 border-b border-slate-200 flex flex-col sm:flex-row gap-3 items-stretch sm:items-center justify-between">
            <div className="relative flex-1 max-w-md">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search by ATBiZ code, name, email, phone, or site address..."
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
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg bg-white text-slate-700"
              >
                <option value="all">All Active &amp; Suspended</option>
                <option value="active">Active</option>
                <option value="suspended">Suspended</option>
              </select>

              <div className="inline-flex items-center gap-1 px-2.5 py-1 text-xs border border-slate-200 rounded-lg bg-white text-slate-700">
                <input
                  type="month"
                  value={monthFilter}
                  onChange={(e) => setMonthFilter(e.target.value)}
                  title="Filter employees active/exited in selected month"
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
              Loading employee headcount...
            </div>
          ) : filteredEmployees.length === 0 ? (
            <div className="p-10 text-center text-xs text-slate-500">
              No employees found. Approved onboarding cases will automatically appear here with an ATBiZ code.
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
                    <th className="py-2.5 px-4">Assigned Site Address</th>
                    <th className="py-2.5 px-4">Joining Date</th>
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
                        {editingCodeId === emp.id ? (
                          <div className="flex items-center gap-1">
                            <input
                              type="text"
                              value={editingCodeValue}
                              onChange={(e) => setEditingCodeValue(e.target.value)}
                              placeholder="Client code"
                              className="w-28 px-2 py-1 text-[11px] font-mono border border-slate-300 rounded focus:outline-none focus:ring-1 focus:ring-slate-900"
                              autoFocus
                              onKeyDown={(e) => {
                                if (e.key === "Enter") handleSaveClientCode(emp.id);
                                if (e.key === "Escape") setEditingCodeId(null);
                              }}
                            />
                            <button
                              type="button"
                              disabled={updatingId === emp.id}
                              onClick={() => handleSaveClientCode(emp.id)}
                              className="p-1 text-emerald-700 hover:bg-emerald-50 rounded cursor-pointer"
                              title="Save client code"
                            >
                              <Check className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => setEditingCodeId(null)}
                              className="p-1 text-slate-500 hover:bg-slate-100 rounded cursor-pointer"
                              title="Cancel"
                            >
                              <X className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        ) : (
                          <div className="flex items-center gap-1.5">
                            {emp.client_employee_code ? (
                              <span className="inline-flex items-center px-2 py-0.5 rounded-md font-mono text-[11px] font-medium bg-indigo-50 text-indigo-700 border border-indigo-200">
                                {emp.client_employee_code}
                              </span>
                            ) : (
                              <span className="text-[11px] text-slate-400">—</span>
                            )}
                            {canManage && (
                              <button
                                type="button"
                                onClick={() => {
                                  setEditingCodeId(emp.id);
                                  setEditingCodeValue(emp.client_employee_code || "");
                                }}
                                className="p-1 text-slate-400 hover:text-slate-700 hover:bg-slate-100 rounded cursor-pointer"
                                title="Edit client employee code"
                              >
                                <Pencil className="w-3 h-3" />
                              </button>
                            )}
                          </div>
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
                      <td className="py-3 px-4">
                        <div className="font-medium text-slate-800">{emp.client_name}</div>
                        <div className="text-[11px] text-slate-500">{emp.site_name}</div>
                      </td>
                      <td className="py-3 px-4 max-w-xs">
                        {emp.site_address ? (
                          <div className="flex items-start gap-1 text-slate-600">
                            <MapPin className="w-3.5 h-3.5 text-slate-400 shrink-0 mt-0.5" />
                            <span>{emp.site_address}</span>
                          </div>
                        ) : (
                          <span className="text-slate-400">Not specified</span>
                        )}
                      </td>
                      <td className="py-3 px-4 text-slate-600 whitespace-nowrap">
                        {emp.date_of_joining || "—"}
                      </td>
                      {canManage && (
                        <td className="py-3 px-4 whitespace-nowrap text-right">
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => openExitModal(emp, "resigned")}
                              className="inline-flex items-center justify-center p-1.5 text-rose-700 bg-rose-50 hover:bg-rose-100 border border-rose-200 rounded-md transition cursor-pointer"
                              title="Record last working day and move employee to Exits (preserves all data)"
                              aria-label="Record employee exit"
                            >
                              <UserMinus className="w-3.5 h-3.5" />
                            </button>
                            {emp.status === "active" && (
                              <button
                                type="button"
                                onClick={() => openTransferModal(emp)}
                                className="inline-flex items-center justify-center p-1.5 text-indigo-700 bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 rounded-md transition cursor-pointer"
                                title="Transfer employee to another site (preserves all past attendance & records)"
                                aria-label="Transfer employee"
                              >
                                <ArrowRightLeft className="w-3.5 h-3.5" />
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => {
                                setRollbackError(null);
                                setRollbackTarget(emp);
                              }}
                              className="inline-flex items-center justify-center p-1.5 text-slate-700 bg-slate-100 hover:bg-slate-200 border border-slate-200 rounded-md transition cursor-pointer"
                              title="Rollback accidental employee provisioning"
                              aria-label="Rollback employee"
                            >
                              <RotateCcw className="w-3.5 h-3.5" />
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

      {/* Bulk Import Client Codes Modal */}
      {importModalOpen && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xl max-w-2xl w-full max-h-[85vh] flex flex-col">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-bold text-slate-900">Import Client Employee Codes</h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  Upload a CSV with <span className="font-mono">ATBiZ Code</span> (or Email/Phone) and{" "}
                  <span className="font-mono">Client Employee Code</span>.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setImportModalOpen(false)}
                className="p-1 text-slate-400 hover:text-slate-700 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-5 space-y-4 overflow-y-auto">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">
                    Scope to Client (optional)
                  </label>
                  <select
                    value={importClientId}
                    onChange={(e) => {
                      const nextCid = e.target.value;
                      setImportClientId(nextCid);
                      if (importFile) {
                        runClientCodeImport(importFile, true, nextCid);
                      }
                    }}
                    className="w-full px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg bg-white text-slate-700"
                  >
                    <option value="">All Clients</option>
                    {clientOptions.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">
                    CSV File
                  </label>
                  <input
                    type="file"
                    accept=".csv,text/csv"
                    onChange={(e) => {
                      const f = e.target.files?.[0] || null;
                      setImportFile(f);
                      setImportPreview(null);
                      if (f) {
                        runClientCodeImport(f, true, importClientId);
                      }
                    }}
                    className="w-full text-xs text-slate-600 file:mr-2 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-medium file:bg-slate-100 file:text-slate-700 hover:file:bg-slate-200 cursor-pointer"
                  />
                </div>
              </div>

              {importError && (
                <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{importError}</span>
                </div>
              )}

              {importLoading && (
                <div className="text-xs text-slate-500 py-4 text-center">
                  Validating CSV rows...
                </div>
              )}

              {importPreview && !importLoading && (
                <div className="space-y-3">
                  <div className="flex flex-wrap gap-2 text-[11px] font-medium">
                    <span className="px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">
                      Ready: {importPreview.ready_count}
                    </span>
                    <span className="px-2.5 py-1 rounded-full bg-slate-100 text-slate-700 border border-slate-200">
                      Unchanged: {importPreview.unchanged_count}
                    </span>
                    <span className="px-2.5 py-1 rounded-full bg-rose-50 text-rose-700 border border-rose-200">
                      Conflicts: {importPreview.conflict_count}
                    </span>
                    <span className="px-2.5 py-1 rounded-full bg-amber-50 text-amber-700 border border-amber-200">
                      Unmatched: {importPreview.unmatched_count}
                    </span>
                    <span className="px-2.5 py-1 rounded-full bg-slate-50 text-slate-500 border border-slate-200">
                      Skipped: {importPreview.skipped_count}
                    </span>
                  </div>

                  <div className="border border-slate-200 rounded-lg overflow-hidden max-h-64 overflow-y-auto">
                    <table className="w-full text-left border-collapse text-xs">
                      <thead className="bg-slate-50 border-b border-slate-200 text-[11px] text-slate-500">
                        <tr>
                          <th className="py-2 px-3">Row</th>
                          <th className="py-2 px-3">ATBiZ Code</th>
                          <th className="py-2 px-3">Employee</th>
                          <th className="py-2 px-3">Client Code</th>
                          <th className="py-2 px-3">Result</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {importPreview.rows.map((r) => (
                          <tr key={`${r.row}-${r.atbiz_code}`}>
                            <td className="py-1.5 px-3 text-slate-500">{r.row}</td>
                            <td className="py-1.5 px-3 font-mono">{r.atbiz_code || "—"}</td>
                            <td className="py-1.5 px-3">{r.full_name || "—"}</td>
                            <td className="py-1.5 px-3 font-mono">{r.client_employee_code || "—"}</td>
                            <td className="py-1.5 px-3">
                              <span
                                className={`font-medium ${
                                  r.status === "ready"
                                    ? "text-emerald-700"
                                    : r.status === "conflict"
                                    ? "text-rose-700"
                                    : r.status === "unmatched"
                                    ? "text-amber-700"
                                    : "text-slate-500"
                                }`}
                              >
                                {r.status}: {r.message}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>

            <div className="px-5 py-3 border-t border-slate-200 flex items-center justify-end gap-2 bg-slate-50 rounded-b-xl">
              <button
                type="button"
                onClick={() => setImportModalOpen(false)}
                className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={
                  importLoading || !importFile || !importPreview || importPreview.ready_count === 0
                }
                onClick={() => {
                  if (importFile) runClientCodeImport(importFile, false, importClientId);
                }}
                className="px-3 py-1.5 text-xs font-medium text-white bg-slate-900 rounded-lg hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
              >
                Confirm &amp; Apply ({importPreview?.ready_count || 0})
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Rollback Confirmation Modal */}
      {rollbackTarget && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xl max-w-md w-full">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900">Rollback Employee Provisioning</h3>
              <button
                type="button"
                onClick={() => setRollbackTarget(null)}
                className="p-1 text-slate-400 hover:text-slate-700 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3 text-xs text-slate-600">
              <p>
                Are you sure you want to rollback{" "}
                <span className="font-semibold text-slate-900">{rollbackTarget.full_name}</span> (
                <span className="font-mono font-semibold text-slate-900">
                  {rollbackTarget.employee_code}
                </span>
                )?
              </p>
              <ul className="list-disc pl-4 space-y-1 text-slate-600">
                <li>Deletes this employee record and its site assignment.</li>
                <li>Reverts the linked onboarding case back to <span className="font-semibold">verified</span>.</li>
                <li>Reverts the application stage from <span className="font-semibold">joined</span> back to <span className="font-semibold">onboarding</span>.</li>
                <li>Blocked automatically if any attendance records already exist.</li>
              </ul>
              {rollbackError && (
                <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-rose-50 border border-rose-200 text-rose-800">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{rollbackError}</span>
                </div>
              )}
            </div>
            <div className="px-5 py-3 border-t border-slate-200 flex items-center justify-end gap-2 bg-slate-50 rounded-b-xl">
              <button
                type="button"
                onClick={() => setRollbackTarget(null)}
                disabled={rollbackLoading}
                className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmRollback}
                disabled={rollbackLoading}
                className="px-3 py-1.5 text-xs font-medium text-white bg-rose-600 rounded-lg hover:bg-rose-700 disabled:opacity-50 cursor-pointer"
              >
                {rollbackLoading ? "Rolling back..." : "Confirm Rollback"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Exit Date & Reason Modal */}
      {exitModalTarget && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xl max-w-md w-full">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900 flex items-center gap-1.5">
                <UserMinus className="w-4 h-4 text-rose-600" />
                Record Employee Exit
              </h3>
              <button
                type="button"
                onClick={() => setExitModalTarget(null)}
                className="p-1 text-slate-400 hover:text-slate-700 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3 text-xs text-slate-600">
              <p>
                Moving <span className="font-semibold text-slate-900">{exitModalTarget.full_name}</span> (
                <span className="font-mono font-semibold text-slate-900">
                  {exitModalTarget.employee_code}
                </span>
                ) to the <span className="font-semibold text-slate-900">Exits</span> page. All attendance,
                salary, site history, documents, and profile records are{" "}
                <span className="font-semibold text-slate-900">preserved intact</span>.
              </p>
              <div>
                <label className="block text-[11px] font-semibold text-slate-700 mb-1.5">
                  Status <span className="text-rose-500">*</span>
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
                    const selected = exitModalStatus === opt.value;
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
                        onClick={() => setExitModalStatus(opt.value)}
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
              {(exitModalStatus === "resigned" || exitModalStatus === "terminated") && (
                <>
                  <div>
                    <label className="block text-[11px] font-semibold text-slate-700 mb-1">
                      Last Working Day <span className="text-rose-500">*</span>
                    </label>
                    <input
                      type="date"
                      value={exitDateInput}
                      onChange={(e) => setExitDateInput(e.target.value)}
                      className="w-full px-3 py-2 border border-slate-200 rounded-lg text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold text-slate-700 mb-1">
                      Exit Reason (optional)
                    </label>
                    <input
                      type="text"
                      value={exitReasonInput}
                      onChange={(e) => setExitReasonInput(e.target.value)}
                      placeholder="e.g. Better opportunity, absconding, client ramp-down"
                      className="w-full px-3 py-2 border border-slate-200 rounded-lg text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900"
                    />
                  </div>
                </>
              )}
              {exitModalError && (
                <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-rose-50 border border-rose-200 text-rose-800">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{exitModalError}</span>
                </div>
              )}
            </div>
            <div className="px-5 py-3 border-t border-slate-200 flex items-center justify-end gap-2 bg-slate-50 rounded-b-xl">
              <button
                type="button"
                onClick={() => setExitModalTarget(null)}
                disabled={updatingId === exitModalTarget.id}
                className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={async () => {
                  const ok = await applyStatusUpdate(
                    exitModalTarget.id,
                    exitModalStatus,
                    exitDateInput,
                    exitReasonInput
                  );
                  if (ok) setExitModalTarget(null);
                }}
                disabled={
                  updatingId === exitModalTarget.id ||
                  ((exitModalStatus === "resigned" || exitModalStatus === "terminated") &&
                    !exitDateInput)
                }
                className="px-3 py-1.5 text-xs font-medium text-white bg-slate-900 rounded-lg hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
              >
                {updatingId === exitModalTarget.id
                  ? "Saving..."
                  : exitModalStatus === "resigned" || exitModalStatus === "terminated"
                  ? "Save Exit"
                  : "Update Status"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Site Transfer Modal */}
      {transferTarget && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xl max-w-lg w-full max-h-[90vh] flex flex-col">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-bold text-slate-900 flex items-center gap-1.5">
                  <ArrowRightLeft className="w-4 h-4 text-indigo-600" />
                  Transfer Employee Site
                </h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  {transferTarget.full_name} ({transferTarget.employee_code}) — Current:{" "}
                  <span className="font-medium text-slate-700">
                    {transferTarget.client_name || "—"} / {transferTarget.site_name || "—"}
                  </span>
                </p>
              </div>
              <button
                type="button"
                onClick={() => setTransferTarget(null)}
                className="p-1 text-slate-400 hover:text-slate-600 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3 overflow-y-auto">
              <div className="p-2.5 bg-indigo-50 border border-indigo-100 rounded-lg text-[11px] text-indigo-800">
                Past attendance, monthly grid, salary, and MIS records at the previous site will be preserved.
              </div>
              {transferError && (
                <div className="p-2.5 bg-rose-50 border border-rose-200 rounded-lg text-xs text-rose-700">
                  {transferError}
                </div>
              )}
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">
                  New Site <span className="text-rose-500">*</span>
                </label>
                <select
                  value={transferSiteId}
                  onChange={(e) => setTransferSiteId(e.target.value)}
                  className="w-full px-3 py-2 text-xs text-slate-900 border border-slate-300 rounded-lg bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
                >
                  <option value="">Select destination site...</option>
                  {transferSites
                    .filter((s) => {
                      const activeAsId =
                        transferTarget.attendance_site_id ||
                        transferHistory.find((h) => h.status === "active")?.attendance_site_id ||
                        null;
                      return !activeAsId || s.id !== activeAsId;
                    })
                    .map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.client_name ? `${s.client_name} — ` : ""}{s.name}
                      </option>
                    ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">
                  Effective Date
                </label>
                <input
                  type="date"
                  value={transferDate}
                  onChange={(e) => setTransferDate(e.target.value)}
                  className="w-full px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">
                  Reason / Remarks (optional)
                </label>
                <input
                  type="text"
                  value={transferReason}
                  onChange={(e) => setTransferReason(e.target.value)}
                  placeholder="e.g. Client requirement at Noida site"
                  className="w-full px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
                />
              </div>

              <div className="pt-2 border-t border-slate-100">
                <div className="text-[11px] font-semibold text-slate-700 mb-1.5">
                  Site Transfer History
                </div>
                {loadingHistory ? (
                  <p className="text-[11px] text-slate-400">Loading history...</p>
                ) : transferHistory.length === 0 ? (
                  <p className="text-[11px] text-slate-400">No previous assignments found.</p>
                ) : (
                  <div className="space-y-1.5 max-h-36 overflow-y-auto">
                    {transferHistory.map((h) => (
                      <div
                        key={h.id}
                        className="px-2.5 py-1.5 rounded border border-slate-200 bg-slate-50 text-[11px] flex items-center justify-between gap-2"
                      >
                        <div className="min-w-0">
                          <span className="font-medium text-slate-800">
                            {h.client_name ? `${h.client_name} / ` : ""}{h.attendance_site_name || h.site_name || "Site"}
                          </span>
                          {h.transfer_reason && (
                            <span className="text-slate-500 ml-1.5">— {h.transfer_reason}</span>
                          )}
                        </div>
                        <div className="shrink-0 text-[10px] text-slate-500">
                          {h.start_date || "?"} → {h.end_date || "Present"}{" "}
                          <span className={`ml-1 px-1 py-0.2 rounded font-medium ${h.status === "active" ? "bg-emerald-100 text-emerald-700" : "bg-slate-200 text-slate-700"}`}>
                            {h.status}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
            <div className="px-5 py-3 border-t border-slate-200 flex items-center justify-end gap-2 bg-slate-50 rounded-b-xl">
              <button
                type="button"
                onClick={() => setTransferTarget(null)}
                disabled={transferLoading}
                className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmTransfer}
                disabled={transferLoading || !transferSiteId}
                className="px-3 py-1.5 text-xs font-medium text-white bg-indigo-600 rounded-lg hover:bg-indigo-700 disabled:opacity-50 cursor-pointer"
              >
                {transferLoading ? "Transferring..." : "Confirm Transfer"}
              </button>
            </div>
          </div>
        </div>
      )}

      <AppFooter />
    </div>
  );
}
