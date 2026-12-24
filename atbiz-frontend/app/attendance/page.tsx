"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import { getPageCache, setPageCache, invalidatePageCache } from "@/src/lib/pageCache";
import AppHeader from "@/src/components/AppHeader";
import AppFooter from "@/src/components/AppFooter";
import {
  Calendar,
  MapPin,
  Layers,
  RefreshCw,
  Search,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Users,
  Plus,
  Pencil,
  Trash2,
  ShieldAlert,
  SlidersHorizontal,
  X,
  Check,
} from "lucide-react";

interface SiteFloor {
  id: string;
  tenant_id: string;
  client_id: string;
  site_id: string;
  floor_name: string;
  floor_number?: number | null;
  address?: string | null;
  latitude: number;
  longitude: number;
  altitude_m?: number | null;
  geofence_radius_m: number;
  altitude_tolerance_m: number;
  status: "active" | "inactive";
}

interface ShiftConfig {
  shift_start_time?: string;
  shift_duration_hours?: number;
  grace_period_minutes?: number;
  half_day_threshold_hours?: number;
  overtime_after_hours?: number;
  timezone?: string;
}

interface ClientOption {
  id: string;
  name: string;
  code?: string;
}

interface AttendanceSiteItem extends SiteFloor {
  client_name: string;
  state_name: string;
  active_employee_count: number;
  geo_configured: boolean;
}

interface OfferSiteAddressItem {
  site_address: string;
  active_count: number;
  is_configured: boolean;
}

interface SiteItem {
  id: string;
  client_id: string;
  client_name: string;
  site_code: string;
  site_name: string;
  state: string;
  city?: string | null;
  address?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  altitude_m?: number | null;
  geofence_radius_m: number;
  altitude_tolerance_m: number;
  shift_config?: ShiftConfig;
  floors: SiteFloor[];
  offer_site_addresses?: OfferSiteAddressItem[];
}

interface AttendanceRecord {
  id: string;
  employee_id: string;
  employee_name: string;
  employee_code: string;
  employee_phone: string;
  client_id: string;
  client_name: string;
  site_id: string;
  site_name: string;
  floor_id?: string | null;
  floor_name?: string;
  attendance_date: string;
  check_in_time?: string | null;
  check_out_time?: string | null;
  hours_worked?: number | null;
  overtime_hours?: number | null;
  late_minutes?: number;
  status: string;
  geo_validation_status: string;
  geo_validation_notes?: string | null;
  distance_from_site_m?: number | null;
  altitude_diff_m?: number | null;
  needs_supervisor_review: boolean;
  external_source?: string | null;
  external_status?: string | null;
}

interface AttendanceStats {
  total: number;
  present: number;
  late: number;
  half_day: number;
  absent: number;
  flagged_for_review: number;
}

interface EmployeeSummary {
  id: string;
  employee_code: string;
  full_name: string;
  phone: string;
  status: string;
  client_id?: string | null;
  client_name: string;
  site_id?: string | null;
  site_name: string;
  floor_id?: string | null;
  floor_name?: string;
  designation: string;
}

interface DevosoftStatus {
  configured: boolean;
  base_url_configured: boolean;
  webhook_secret_configured: boolean;
  auth_mode: string;
  poll_enabled: boolean;
  poll_interval_minutes: number;
  credential_scope: string;
}

interface GridCell {
  status: string;
  is_late?: boolean;
  flags?: string[];
  is_manual?: boolean;
  reason?: string | null;
  editable: boolean;
  is_blank: boolean;
}

interface GridRow {
  employee_id: string;
  employee_code: string;
  employee_name: string;
  assignment_id: string;
  client_id: string;
  client_name: string;
  attendance_site_id: string;
  site_name: string;
  site_address: string;
  site_status: string;
  weekly_off_days: string[];
  start_date: string;
  end_date?: string | null;
  cells: Record<string, GridCell>;
  summary: {
    P: number;
    A: number;
    H: number;
    L: number;
    pct: number | null;
    flags: number;
  };
}

interface GridAuditItem {
  id: string;
  attendance_date: string;
  previous_status?: string | null;
  new_status: string;
  reason: string;
  actor_tier: string;
  created_at: string;
}

interface RosterItem {
  employee_id: string;
  employee_code: string;
  employee_name: string;
  phone: string;
  date_of_joining?: string | null;
  client_id?: string | null;
  client_name: string;
  state_name: string;
  attendance_site_id?: string | null;
  site_name: string;
  site_address: string;
  geo_configured: boolean;
}

interface SyncRun {
  id: string;
  source: string;
  status: string;
  started_at: string;
  completed_at?: string | null;
  records_fetched: number;
  records_synced: number;
  records_flagged: number;
  records_unmatched: number;
  error_message?: string | null;
}

const STATUS_BADGE: Record<string, string> = {
  present: "bg-emerald-50 text-emerald-700 border-emerald-200",
  late: "bg-amber-50 text-amber-700 border-amber-200",
  half_day: "bg-orange-50 text-orange-700 border-orange-200",
  absent: "bg-rose-50 text-rose-700 border-rose-200",
  leave: "bg-sky-50 text-sky-700 border-sky-200",
  holiday: "bg-slate-100 text-slate-600 border-slate-200",
};

const GEO_BADGE: Record<string, string> = {
  valid: "bg-emerald-50 text-emerald-700 border-emerald-200",
  out_of_geofence: "bg-rose-50 text-rose-700 border-rose-200",
  floor_mismatch: "bg-amber-50 text-amber-700 border-amber-200",
  location_unverified: "bg-slate-100 text-slate-600 border-slate-200",
};

const GRID_CELL_STYLE: Record<string, string> = {
  P: "bg-emerald-100 text-emerald-800 border-emerald-200",
  H: "bg-amber-100 text-amber-800 border-amber-200",
  A: "bg-rose-100 text-rose-800 border-rose-200",
  L: "bg-sky-100 text-sky-800 border-sky-200",
  WO: "bg-slate-100 text-slate-500 border-slate-200",
  HOL: "bg-violet-100 text-violet-700 border-violet-200",
  MP: "bg-orange-100 text-orange-800 border-orange-200",
  NV: "bg-purple-100 text-purple-800 border-purple-200",
};

function formatTimeOnly(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export default function AttendancePage() {
  const router = useRouter();
  const { user, session, loading: authLoading, isAdmin, isDeveloper, canAccessModule, hasPermission } = useAuth();

  const [activeTab, setActiveTab] = useState<"grid" | "logs" | "roster" | "shift_rules" | "sites" | "assignments" | "devosoft">("grid");
  const [roster, setRoster] = useState<RosterItem[]>([]);
  const [loadingRoster, setLoadingRoster] = useState(false);

  // Shift Rules state
  const [srScope, setSrScope] = useState<"tenant" | "client" | "client_position" | "site" | "site_position" | "employee">("site");
  const [srClientId, setSrClientId] = useState("");
  const [srSiteId, setSrSiteId] = useState("");
  const [srPositionId, setSrPositionId] = useState("");
  const [srEmployeeId, setSrEmployeeId] = useState("");
  const [srPositions, setSrPositions] = useState<Array<{ id: string; code: string; name: string }>>([]);
  const [srEffective, setSrEffective] = useState<Record<string, unknown>>({});
  const [srSources, setSrSources] = useState<Record<string, { scope: string; version: number; effective_from?: string | null }>>({});
  const [srDerivedWorkingDays, setSrDerivedWorkingDays] = useState<string[]>([]);
  const [srVersions, setSrVersions] = useState<Array<{ id: string; version: number; effective_from: string; config: Record<string, unknown>; created_at: string }>>([]);
  const [srToday, setSrToday] = useState("");
  const [srForm, setSrForm] = useState({
    in_time: "",
    out_time: "",
    overnight: false,
    break_minutes: "60",
    late_grace_minutes: "15",
    early_grace_minutes: "15",
    min_hours_full_day: "8",
    min_hours_half_day: "4",
    weekly_off_days: ["SUN"] as string[],
    second_fourth_sat: false,
    rotational: false,
    rotational_interval_days: "",
    rotational_anchor_date: "",
    geofence_mode: "FLAG",
    regularization_window_days: "7",
    effective_from: "",
  });
  const [savingRule, setSavingRule] = useState(false);

  // Monthly Grid state
  const [gridMonth, setGridMonth] = useState("");
  const [gridClientId, setGridClientId] = useState("");
  const [gridSiteId, setGridSiteId] = useState("");
  const [gridSearch, setGridSearch] = useState("");
  const [gridFlaggedOnly, setGridFlaggedOnly] = useState(false);
  const [gridPage, setGridPage] = useState(1);
  const [gridTotal, setGridTotal] = useState(0);
  const [gridDaysInMonth, setGridDaysInMonth] = useState(31);
  const [gridRows, setGridRows] = useState<GridRow[]>([]);
  const [gridMasterSites, setGridMasterSites] = useState<Array<{ id: string; client_id: string; name: string; address: string; status: string }>>([]);
  const [loadingGrid, setLoadingGrid] = useState(false);
  const [markModal, setMarkModal] = useState<{
    row: GridRow;
    dateIso: string;
    cell: GridCell;
  } | null>(null);
  const [markForm, setMarkForm] = useState({
    status: "P",
    is_late: false,
    reason: "",
  });
  const [savingMark, setSavingMark] = useState(false);
  const [auditModal, setAuditModal] = useState<{
    row: GridRow;
    items: GridAuditItem[];
    loading: boolean;
  } | null>(null);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [bannerSuccess, setBannerSuccess] = useState<string | null>(null);

  // Logs state (initialized in useEffect to avoid Next.js prerender current-time error)
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [siteFilter, setSiteFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [geoFilter, setGeoFilter] = useState("all");
  const [flaggedOnly, setFlaggedOnly] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [records, setRecords] = useState<AttendanceRecord[]>([]);
  const [stats, setStats] = useState<AttendanceStats>({
    total: 0,
    present: 0,
    late: 0,
    half_day: 0,
    absent: 0,
    flagged_for_review: 0,
  });
  const [loadingRecords, setLoadingRecords] = useState(false);

  // Sites & floors state
  const [clients, setClients] = useState<ClientOption[]>([]);
  const [sites, setSites] = useState<SiteItem[]>([]);
  const [attendanceSites, setAttendanceSites] = useState<AttendanceSiteItem[]>([]);
  const [loadingSites, setLoadingSites] = useState(false);

  // Employees assignment state
  const [employees, setEmployees] = useState<EmployeeSummary[]>([]);
  const [loadingEmployees, setLoadingEmployees] = useState(false);
  const [assignDrafts, setAssignDrafts] = useState<Record<string, { site_id: string; floor_id: string }>>({});
  const [savingAssignId, setSavingAssignId] = useState<string | null>(null);

  // Devosoft state
  const [devosoftStatus, setDevosoftStatus] = useState<DevosoftStatus | null>(null);
  const [syncRuns, setSyncRuns] = useState<SyncRun[]>([]);
  const [syncing, setSyncing] = useState(false);

  // Modals
  const [editingSite, setEditingSite] = useState<SiteItem | null>(null);
  const [siteForm, setSiteForm] = useState({
    address: "",
    latitude: "",
    longitude: "",
    altitude_m: "",
    geofence_radius_m: "100",
    altitude_tolerance_m: "5",
    shift_start_time: "09:00",
    shift_duration_hours: "8",
    grace_period_minutes: "15",
    half_day_threshold_hours: "4",
    overtime_after_hours: "8",
  });

  const [floorModalSite, setFloorModalSite] = useState<SiteItem | null>(null);
  const [editingFloor, setEditingFloor] = useState<SiteFloor | null>(null);
  const [selectedClientIdForNewSite, setSelectedClientIdForNewSite] = useState("");
  const [selectedStateIdForNewSite, setSelectedStateIdForNewSite] = useState("");
  const [floorForm, setFloorForm] = useState({
    floor_name: "",
    floor_number: "",
    address: "",
    latitude: "",
    longitude: "",
    altitude_m: "",
    geofence_radius_m: "100",
    altitude_tolerance_m: "5",
  });

  const [reviewRecord, setReviewRecord] = useState<AttendanceRecord | null>(null);
  const [reviewForm, setReviewForm] = useState({
    status: "present",
    geo_validation_status: "valid",
    needs_supervisor_review: false,
    reason: "",
  });

  const [manualModalOpen, setManualModalOpen] = useState(false);
  const [manualForm, setManualForm] = useState({
    employee_id: "",
    attendance_date: "",
    check_in_time: "",
    check_out_time: "",
    status: "present",
    notes: "",
  });

  const canEdit = isAdmin || hasPermission("attendance:edit");
  const canLog = canEdit || hasPermission("attendance:log");

  const authHeaders = useCallback(
    () => ({
      Authorization: `Bearer ${session?.access_token || ""}`,
      "Content-Type": "application/json",
    }),
    [session?.access_token]
  );

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace("/login");
    } else if (!authLoading && user && !isAdmin && !canAccessModule("attendance")) {
      router.replace("/resume-desk");
    }
  }, [authLoading, user, isAdmin, canAccessModule, router]);

  const fetchSites = useCallback(async (forceRefresh = false) => {
    if (!session?.access_token) return;
    const cacheKey = `attendance:sites:${user?.id || "anon"}`;
    const cached = !forceRefresh
      ? getPageCache<{ clients: ClientOption[]; sites: SiteItem[]; attendanceSites: AttendanceSiteItem[] }>(cacheKey)
      : null;
    if (cached) {
      setClients(cached.data.clients);
      setSites(cached.data.sites);
      setAttendanceSites(cached.data.attendanceSites);
      setLoadingSites(false);
      if (cached.isFresh) return;
    } else {
      setLoadingSites(true);
    }
    try {
      const res = await fetch("/api/attendance/sites", { headers: authHeaders() });
      if (!res.ok) throw new Error("Failed to load sites");
      const data = await res.json();
      const nextClients = data.clients || [];
      const nextSites = data.states || data.sites || [];
      const nextAttendanceSites = data.attendance_sites || [];
      setClients(nextClients);
      setSites(nextSites);
      setAttendanceSites(nextAttendanceSites);
      setPageCache(cacheKey, { clients: nextClients, sites: nextSites, attendanceSites: nextAttendanceSites });
    } catch (e: unknown) {
      if (!cached) setBannerError(e instanceof Error ? e.message : "Failed to load sites");
    } finally {
      setLoadingSites(false);
    }
  }, [session?.access_token, user?.id, authHeaders]);

  const fetchRecords = useCallback(async (forceRefresh = false) => {
    if (!session?.access_token || !dateFrom || !dateTo) return;
    const params = new URLSearchParams({
      date_from: dateFrom,
      date_to: dateTo,
    });
    if (siteFilter) params.set("site_id", siteFilter);
    if (statusFilter !== "all") params.set("status", statusFilter);
    if (geoFilter !== "all") params.set("geo_status", geoFilter);
    if (flaggedOnly) params.set("needs_review", "true");
    if (searchQuery.trim()) params.set("search", searchQuery.trim());

    const cacheKey = `attendance:records:${user?.id || "anon"}:${params.toString()}`;
    const cached = !forceRefresh
      ? getPageCache<{ records: AttendanceRecord[]; stats: AttendanceStats }>(cacheKey)
      : null;
    if (cached) {
      setRecords(cached.data.records);
      setStats(cached.data.stats);
      setLoadingRecords(false);
      if (cached.isFresh) return;
    } else {
      setLoadingRecords(true);
    }
    try {
      const res = await fetch(`/api/attendance/records?${params.toString()}`, {
        headers: authHeaders(),
      });
      if (!res.ok) throw new Error("Failed to load attendance records");
      const data = await res.json();
      const nextRecords = data.records || [];
      const nextStats = data.stats || {
        total: 0,
        present: 0,
        late: 0,
        half_day: 0,
        absent: 0,
        flagged_for_review: 0,
      };
      setRecords(nextRecords);
      setStats(nextStats);
      setPageCache(cacheKey, { records: nextRecords, stats: nextStats });
    } catch (e: unknown) {
      if (!cached) setBannerError(e instanceof Error ? e.message : "Failed to load attendance records");
    } finally {
      setLoadingRecords(false);
    }
  }, [
    session?.access_token,
    user?.id,
    authHeaders,
    dateFrom,
    dateTo,
    siteFilter,
    statusFilter,
    geoFilter,
    flaggedOnly,
    searchQuery,
  ]);

  const fetchEmployees = useCallback(async (forceRefresh = false) => {
    if (!session?.access_token) return;
    const cacheKey = `attendance:employees:${user?.id || "anon"}`;
    const cached = !forceRefresh ? getPageCache<EmployeeSummary[]>(cacheKey) : null;
    if (cached) {
      setEmployees(cached.data);
      setLoadingEmployees(false);
      if (cached.isFresh) return;
    } else {
      setLoadingEmployees(true);
    }
    try {
      const res = await fetch("/api/employees", { headers: authHeaders() });
      if (!res.ok) throw new Error("Failed to load employees");
      const data = await res.json();
      const list: EmployeeSummary[] = data.employees || [];
      setEmployees(list);
      const drafts: Record<string, { site_id: string; floor_id: string }> = {};
      for (const emp of list) {
        drafts[emp.id] = {
          site_id: emp.site_id || "",
          floor_id: emp.floor_id || "",
        };
      }
      setAssignDrafts(drafts);
      setPageCache(cacheKey, list);
    } catch (e: unknown) {
      if (!cached) setBannerError(e instanceof Error ? e.message : "Failed to load employees");
    } finally {
      setLoadingEmployees(false);
    }
  }, [session?.access_token, user?.id, authHeaders]);

  const fetchGrid = useCallback(async (forceRefresh = false) => {
    if (!session?.access_token || !gridMonth) return;
    const params = new URLSearchParams({
      month: gridMonth,
      page: String(gridPage),
      page_size: "25",
    });
    if (gridClientId) params.set("client_id", gridClientId);
    if (gridSiteId) params.set("attendance_site_id", gridSiteId);
    if (gridSearch.trim()) params.set("search", gridSearch.trim());
    if (gridFlaggedOnly) params.set("flagged_only", "true");

    const cacheKey = `attendance:grid:${user?.id || "anon"}:${params.toString()}`;
    const cached = !forceRefresh
      ? getPageCache<{ rows: GridRow[]; total: number; daysInMonth: number; masterSites: Array<{ id: string; client_id: string; name: string; address: string; status: string }> }>(cacheKey)
      : null;
    if (cached) {
      setGridRows(cached.data.rows);
      setGridTotal(cached.data.total);
      setGridDaysInMonth(cached.data.daysInMonth);
      setGridMasterSites(cached.data.masterSites);
      setLoadingGrid(false);
      if (cached.isFresh) return;
    } else {
      setLoadingGrid(true);
    }
    try {
      const [gRes, sRes] = await Promise.all([
        fetch(`/api/attendance/grid?${params.toString()}`, { headers: authHeaders() }),
        fetch("/api/sites", { headers: authHeaders() }),
      ]);
      let nextRows = cached?.data.rows || [];
      let nextTotal = cached?.data.total || 0;
      let nextDays = cached?.data.daysInMonth || 31;
      let nextMasterSites = cached?.data.masterSites || [];
      if (gRes.ok) {
        const gData = await gRes.json();
        nextRows = gData.rows || [];
        nextTotal = gData.total || 0;
        nextDays = gData.days_in_month || 31;
        setGridRows(nextRows);
        setGridTotal(nextTotal);
        setGridDaysInMonth(nextDays);
      }
      if (sRes.ok) {
        const sData = await sRes.json();
        nextMasterSites = sData.sites || [];
        setGridMasterSites(nextMasterSites);
      }
      if (gRes.ok || sRes.ok) {
        setPageCache(cacheKey, { rows: nextRows, total: nextTotal, daysInMonth: nextDays, masterSites: nextMasterSites });
      }
    } finally {
      setLoadingGrid(false);
    }
  }, [session?.access_token, user?.id, authHeaders, gridMonth, gridPage, gridClientId, gridSiteId, gridSearch, gridFlaggedOnly]);

  const fetchRoster = useCallback(async (forceRefresh = false) => {
    if (!session?.access_token) return;
    const cacheKey = `attendance:roster:${user?.id || "anon"}`;
    const cached = !forceRefresh ? getPageCache<RosterItem[]>(cacheKey) : null;
    if (cached) {
      setRoster(cached.data);
      setLoadingRoster(false);
      if (cached.isFresh) return;
    } else {
      setLoadingRoster(true);
    }
    try {
      const res = await fetch("/api/attendance/roster", { headers: authHeaders() });
      if (!res.ok) return;
      const data = await res.json();
      const nextRoster = data.roster || [];
      setRoster(nextRoster);
      setPageCache(cacheKey, nextRoster);
    } finally {
      setLoadingRoster(false);
    }
  }, [session?.access_token, user?.id, authHeaders]);

  const fetchShiftRules = useCallback(async () => {
    if (!session?.access_token) return;
    try {
      const params = new URLSearchParams();
      if (srClientId) params.set("client_id", srClientId);
      if (srSiteId) params.set("attendance_site_id", srSiteId);
      if (srPositionId) params.set("position_id", srPositionId);
      if (srEmployeeId) params.set("employee_id", srEmployeeId);

      const verParams = new URLSearchParams({ scope: srScope });
      if (srClientId) verParams.set("client_id", srClientId);
      if (srSiteId) verParams.set("attendance_site_id", srSiteId);
      if (srPositionId) verParams.set("position_id", srPositionId);
      if (srEmployeeId) verParams.set("employee_id", srEmployeeId);

      const [resRes, posRes, verRes] = await Promise.all([
        fetch(`/api/attendance/shift-rules/resolve?${params.toString()}`, { headers: authHeaders() }),
        fetch("/api/sites/positions", { headers: authHeaders() }),
        fetch(`/api/attendance/shift-rules/versions?${verParams.toString()}`, { headers: authHeaders() }).catch(() => null),
      ]);
      if (posRes.ok) {
        const pd = await posRes.json();
        setSrPositions(pd.positions || []);
      }
      if (resRes.ok) {
        const rd = await resRes.json();
        const eff = rd.effective || {};
        setSrEffective(eff);
        setSrSources(rd.sources || {});
        setSrDerivedWorkingDays(rd.derived_working_days || []);
        const wo = eff.weekly_off_pattern || {};
        setSrForm((prev) => ({
          ...prev,
          in_time: eff.in_time || "",
          out_time: eff.out_time || "",
          overnight: Boolean(eff.overnight),
          break_minutes: String(eff.break_minutes ?? 60),
          late_grace_minutes: String(eff.late_grace_minutes ?? 15),
          early_grace_minutes: String(eff.early_grace_minutes ?? 15),
          min_hours_full_day: String(eff.min_hours_full_day ?? 8),
          min_hours_half_day: String(eff.min_hours_half_day ?? 4),
          weekly_off_days: Array.isArray(wo.days) ? wo.days : ["SUN"],
          second_fourth_sat: Boolean(wo.second_fourth_sat),
          rotational: Boolean(wo.rotational),
          rotational_interval_days: wo.rotational_interval_days != null ? String(wo.rotational_interval_days) : "",
          rotational_anchor_date: wo.rotational_anchor_date || "",
          geofence_mode: eff.geofence_mode || "FLAG",
          regularization_window_days: String(eff.regularization_window_days ?? 7),
        }));
      }
      if (verRes && verRes.ok) {
        const vd = await verRes.json();
        setSrVersions(vd.versions || []);
      } else {
        setSrVersions([]);
      }
    } catch {
      // non-fatal
    }
  }, [session?.access_token, authHeaders, srScope, srClientId, srSiteId, srPositionId, srEmployeeId]);

  const fetchDevosoftStatus = useCallback(async () => {
    if (!session?.access_token) return;
    try {
      const res = await fetch("/api/attendance/devosoft/status", { headers: authHeaders() });
      if (!res.ok) return;
      const data = await res.json();
      setDevosoftStatus(data.integration || null);
      setSyncRuns(data.recent_runs || []);
    } catch {
      // non-fatal
    }
  }, [session?.access_token, authHeaders]);

  useEffect(() => {
    const today = new Date().toISOString().slice(0, 10);
    setDateFrom((prev) => prev || today);
    setDateTo((prev) => prev || today);
    setGridMonth((prev) => prev || today.slice(0, 7));
    setSrToday(today);
    setSrForm((prev) => (prev.effective_from ? prev : { ...prev, effective_from: today }));
    setManualForm((prev) =>
      prev.attendance_date ? prev : { ...prev, attendance_date: today }
    );
  }, []);

  useEffect(() => {
    if (session?.access_token) {
      fetchSites();
      fetchRecords();
      fetchGrid();
      fetchRoster();
      fetchEmployees();
      fetchDevosoftStatus();
      fetchShiftRules();
    }
  }, [session?.access_token, fetchSites, fetchRecords, fetchGrid, fetchRoster, fetchEmployees, fetchDevosoftStatus, fetchShiftRules]);

  const handleSaveShiftRule = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingRule(true);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const payload = {
        scope: srScope,
        client_id: srClientId || null,
        attendance_site_id: srSiteId || null,
        position_id: srPositionId || null,
        employee_id: srEmployeeId || null,
        effective_from: srForm.effective_from || srToday,
        config: {
          in_time: srForm.in_time.trim() || null,
          out_time: srForm.out_time.trim() || null,
          overnight: srForm.overnight,
          break_minutes: Number(srForm.break_minutes || 60),
          late_grace_minutes: Number(srForm.late_grace_minutes || 15),
          early_grace_minutes: Number(srForm.early_grace_minutes || 15),
          min_hours_full_day: Number(srForm.min_hours_full_day || 8),
          min_hours_half_day: Number(srForm.min_hours_half_day || 4),
          weekly_off_pattern: {
            days: srForm.weekly_off_days,
            second_fourth_sat: srForm.second_fourth_sat,
            rotational: srForm.rotational,
            rotational_interval_days: srForm.rotational && srForm.rotational_interval_days
              ? Number(srForm.rotational_interval_days)
              : null,
            rotational_anchor_date: srForm.rotational && srForm.rotational_anchor_date
              ? srForm.rotational_anchor_date
              : null,
          },
          geofence_mode: srForm.geofence_mode,
          regularization_window_days: Number(srForm.regularization_window_days || 7),
        },
      };
      const res = await fetch("/api/attendance/shift-rules", {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to save shift rule");
      setBannerSuccess(`Saved shift rule v${data.rule?.version || 1} effective from ${srForm.effective_from}.`);
      fetchShiftRules();
      fetchGrid();
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Failed to save shift rule");
    } finally {
      setSavingRule(false);
    }
  };

  const handleMarkGridCell = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!markModal) return;
    setSavingMark(true);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const res = await fetch("/api/attendance/grid/mark", {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          employee_id: markModal.row.employee_id,
          attendance_site_id: markModal.row.attendance_site_id,
          attendance_date: markModal.dateIso,
          status: markForm.status,
          is_late: markForm.is_late,
          reason: markForm.reason.trim(),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || "Failed to mark attendance");
      }
      setMarkModal(null);
      setBannerSuccess(`Marked ${markModal.row.employee_name} as ${markForm.status} on ${markModal.dateIso}.`);
      fetchGrid();
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Failed to mark attendance");
    } finally {
      setSavingMark(false);
    }
  };

  const openRowAudit = async (row: GridRow) => {
    setAuditModal({ row, items: [], loading: true });
    try {
      const res = await fetch(
        `/api/attendance/grid/audit?employee_id=${encodeURIComponent(row.employee_id)}&attendance_site_id=${encodeURIComponent(row.attendance_site_id)}`,
        { headers: authHeaders() }
      );
      const data = res.ok ? await res.json() : { audit: [] };
      setAuditModal({ row, items: data.audit || [], loading: false });
    } catch {
      setAuditModal({ row, items: [], loading: false });
    }
  };

  const openEditSiteModal = (site: SiteItem) => {
    setEditingSite(site);
    const sc = site.shift_config || {};
    setSiteForm({
      address: site.address || "",
      latitude: site.latitude != null ? String(site.latitude) : "",
      longitude: site.longitude != null ? String(site.longitude) : "",
      altitude_m: site.altitude_m != null ? String(site.altitude_m) : "",
      geofence_radius_m: String(site.geofence_radius_m ?? 100),
      altitude_tolerance_m: String(site.altitude_tolerance_m ?? 5),
      shift_start_time: sc.shift_start_time || "09:00",
      shift_duration_hours: String(sc.shift_duration_hours ?? 8),
      grace_period_minutes: String(sc.grace_period_minutes ?? 15),
      half_day_threshold_hours: String(sc.half_day_threshold_hours ?? 4),
      overtime_after_hours: String(sc.overtime_after_hours ?? 8),
    });
  };

  const handleSaveSiteGeo = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingSite) return;
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const body = {
        address: siteForm.address || null,
        latitude: siteForm.latitude ? Number(siteForm.latitude) : null,
        longitude: siteForm.longitude ? Number(siteForm.longitude) : null,
        altitude_m: siteForm.altitude_m ? Number(siteForm.altitude_m) : null,
        geofence_radius_m: Number(siteForm.geofence_radius_m || 100),
        altitude_tolerance_m: Number(siteForm.altitude_tolerance_m || 5),
        shift_config: {
          shift_start_time: siteForm.shift_start_time,
          shift_duration_hours: Number(siteForm.shift_duration_hours || 8),
          grace_period_minutes: Number(siteForm.grace_period_minutes || 15),
          half_day_threshold_hours: Number(siteForm.half_day_threshold_hours || 4),
          overtime_after_hours: Number(siteForm.overtime_after_hours || 8),
        },
      };
      const res = await fetch(`/api/attendance/sites/${editingSite.id}/geo`, {
        method: "PATCH",
        headers: authHeaders(),
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to update site configuration");
      }
      setEditingSite(null);
      setBannerSuccess("Site geo-fence & shift configuration saved.");
      fetchSites();
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Failed to save site");
    }
  };

  const openAddSiteModal = () => {
    const firstClient = clients[0]?.id || "";
    const firstState = sites.find((s) => s.client_id === firstClient)?.id || sites[0]?.id || "";
    setSelectedClientIdForNewSite(firstClient);
    setSelectedStateIdForNewSite(firstState);
    setFloorModalSite(sites.find((s) => s.id === firstState) || null);
    setEditingFloor(null);
    setFloorForm({
      floor_name: "",
      floor_number: "",
      address: "",
      latitude: "",
      longitude: "",
      altitude_m: "",
      geofence_radius_m: "100",
      altitude_tolerance_m: "5",
    });
  };

  const openFloorModal = (site: SiteItem, floor?: SiteFloor, prefillAddress?: string) => {
    setSelectedClientIdForNewSite(site.client_id);
    setSelectedStateIdForNewSite(site.id);
    setFloorModalSite(site);
    setEditingFloor(floor || null);
    setFloorForm({
      floor_name: floor?.floor_name || (prefillAddress ? prefillAddress.slice(0, 80) : ""),
      floor_number: floor?.floor_number != null ? String(floor.floor_number) : "",
      address: floor?.address || prefillAddress || site.address || "",
      latitude: floor && floor.latitude != null ? String(floor.latitude) : site.latitude != null ? String(site.latitude) : "",
      longitude: floor && floor.longitude != null ? String(floor.longitude) : site.longitude != null ? String(site.longitude) : "",
      altitude_m: floor?.altitude_m != null ? String(floor.altitude_m) : "",
      geofence_radius_m: String(floor?.geofence_radius_m ?? site.geofence_radius_m ?? 100),
      altitude_tolerance_m: String(floor?.altitude_tolerance_m ?? site.altitude_tolerance_m ?? 5),
    });
  };

  const handleSaveFloor = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetSiteId = editingFloor?.site_id || selectedStateIdForNewSite || floorModalSite?.id;
    if (!targetSiteId) {
      setBannerError("Please select a Client and State.");
      return;
    }
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const payload = {
        floor_name: floorForm.floor_name.trim(),
        floor_number: floorForm.floor_number !== "" ? Number(floorForm.floor_number) : null,
        address: floorForm.address.trim() || null,
        latitude: floorForm.latitude !== "" ? Number(floorForm.latitude) : null,
        longitude: floorForm.longitude !== "" ? Number(floorForm.longitude) : null,
        altitude_m: floorForm.altitude_m !== "" ? Number(floorForm.altitude_m) : null,
        geofence_radius_m: Number(floorForm.geofence_radius_m || 100),
        altitude_tolerance_m: Number(floorForm.altitude_tolerance_m || 5),
      };
      const url = editingFloor
        ? `/api/attendance/floors/${editingFloor.id}`
        : `/api/attendance/sites/${targetSiteId}/floors`;
      const method = editingFloor ? "PATCH" : "POST";
      const res = await fetch(url, {
        method,
        headers: authHeaders(),
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to save site");
      }
      setFloorModalSite(null);
      setEditingFloor(null);
      setBannerSuccess(editingFloor ? "Site updated." : "Attendance site added.");
      fetchSites();
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Failed to save site");
    }
  };

  const handleDeleteFloor = async (floorId: string) => {
    setBannerError(null);
    try {
      const res = await fetch(`/api/attendance/floors/${floorId}`, {
        method: "DELETE",
        headers: authHeaders(),
      });
      if (!res.ok) throw new Error("Failed to delete floor");
      setBannerSuccess("Floor deleted.");
      fetchSites();
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Failed to delete floor");
    }
  };

  const handleSaveAssignment = async (empId: string) => {
    const draft = assignDrafts[empId];
    if (!draft?.site_id) {
      setBannerError("Please select a site first.");
      return;
    }
    setSavingAssignId(empId);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const res = await fetch(`/api/attendance/employees/${empId}/assignment`, {
        method: "PATCH",
        headers: authHeaders(),
        body: JSON.stringify({
          site_id: draft.site_id,
          floor_id: draft.floor_id || null,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to update assignment");
      }
      setBannerSuccess("Employee site & floor assignment updated.");
      fetchEmployees();
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Failed to update assignment");
    } finally {
      setSavingAssignId(null);
    }
  };

  const handleSubmitReview = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reviewRecord) return;
    setBannerError(null);
    try {
      const res = await fetch(`/api/attendance/records/${reviewRecord.id}`, {
        method: "PATCH",
        headers: authHeaders(),
        body: JSON.stringify(reviewForm),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to update record");
      }
      setReviewRecord(null);
      setBannerSuccess("Attendance record updated and logged.");
      fetchRecords();
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Failed to update record");
    }
  };

  const handleCreateManualRecord = async (e: React.FormEvent) => {
    e.preventDefault();
    setBannerError(null);
    try {
      const checkInIso = manualForm.check_in_time
        ? `${manualForm.attendance_date}T${manualForm.check_in_time}:00+05:30`
        : null;
      const checkOutIso = manualForm.check_out_time
        ? `${manualForm.attendance_date}T${manualForm.check_out_time}:00+05:30`
        : null;
      const res = await fetch("/api/attendance/records", {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          employee_id: manualForm.employee_id,
          attendance_date: manualForm.attendance_date,
          check_in_time: checkInIso,
          check_out_time: checkOutIso,
          status: manualForm.status,
          notes: manualForm.notes || null,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to log attendance");
      }
      setManualModalOpen(false);
      setBannerSuccess("Manual attendance entry saved.");
      fetchRecords();
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Failed to save attendance");
    }
  };

  const handleTriggerSync = async () => {
    setSyncing(true);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const res = await fetch("/api/attendance/devosoft/sync", {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({ from_date: dateFrom, to_date: dateTo }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Sync failed");
      if (data.status === "skipped_unconfigured") {
        setBannerError(data.message || "Devosoft credentials are not configured yet.");
      } else {
        setBannerSuccess(
          `Synced ${data.records_synced || 0} records (${data.records_flagged || 0} flagged for review).`
        );
      }
      fetchDevosoftStatus();
      fetchRecords();
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Sync failed");
    } finally {
      setSyncing(false);
    }
  };

  if (authLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 text-slate-500 text-sm">
        Loading attendance workspace...
      </div>
    );
  }

  return (
    <div className="min-h-screen flex flex-col bg-slate-50 text-slate-900">
      <AppHeader activeNav="attendance" />

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6 space-y-6">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <h1 className="text-xl font-bold text-slate-900 tracking-tight">
              Attendance & Site Geo-Fencing
            </h1>
            <p className="text-xs text-slate-500 mt-0.5">
              Multi-site floor geo-configuration, employee floor assignments, Devosoft sync & daily muster.
            </p>
          </div>
          <div className="flex items-center gap-2">
            {canLog && (
              <button
                type="button"
                onClick={() => setManualModalOpen(true)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-slate-900 text-white text-xs font-medium hover:bg-slate-800 transition cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" />
                Log Attendance
              </button>
            )}
            <div className="relative group">
              <button
                type="button"
                onClick={() => {
                  fetchRecords();
                  fetchSites();
                  fetchDevosoftStatus();
                }}
                aria-label="Refresh Attendance"
                title="Refresh Attendance"
                className="p-2 rounded-md bg-white border border-slate-200 text-slate-700 hover:bg-slate-50 transition cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </button>
              <span className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity absolute right-0 top-full mt-1.5 whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-[11px] font-medium text-white shadow-md z-20">
                Refresh
              </span>
            </div>
          </div>
        </div>

        {bannerError && (
          <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs flex items-center justify-between">
            <span>{bannerError}</span>
            <button type="button" onClick={() => setBannerError(null)}>
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}
        {bannerSuccess && (
          <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-700 text-xs flex items-center justify-between">
            <span>{bannerSuccess}</span>
            <button type="button" onClick={() => setBannerSuccess(null)}>
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* Navigation Tabs */}
        <div className="flex items-center gap-1 border-b border-slate-200 overflow-x-auto">
          {[
            { id: "grid", label: "Monthly Grid", icon: Calendar },
            { id: "logs", label: "Daily Logs", icon: Clock },
            { id: "roster", label: `Attendance Roster (${roster.length})`, icon: Users },
            { id: "shift_rules", label: "Shift Rules", icon: SlidersHorizontal },
            { id: "sites", label: "Sites & Floors Geo-Config", icon: MapPin },
            { id: "assignments", label: "Employee Site/Floor Assignment", icon: Users },
            { id: "devosoft", label: "Devosoft Sync & Status", icon: RefreshCw },
          ].map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id as typeof activeTab)}
                className={`inline-flex items-center gap-1.5 px-3.5 py-2.5 text-xs font-medium border-b-2 transition whitespace-nowrap cursor-pointer ${
                  active
                    ? "border-slate-900 text-slate-900"
                    : "border-transparent text-slate-500 hover:text-slate-800"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                {tab.label}
              </button>
            );
          })}
        </div>

        {/* TAB 0: MONTHLY ATTENDANCE GRID */}
        {activeTab === "grid" && (
          <div className="space-y-4">
            <div className="bg-white border border-slate-200 rounded-lg p-3.5 flex flex-wrap items-center gap-2.5 text-xs">
              <div className="relative flex-1 min-w-[200px]">
                <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={gridSearch}
                  onChange={(e) => {
                    setGridSearch(e.target.value);
                    setGridPage(1);
                  }}
                  placeholder="Search employee or site address..."
                  className="w-full pl-8 pr-3 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <input
                type="month"
                value={gridMonth}
                onChange={(e) => {
                  setGridMonth(e.target.value);
                  setGridPage(1);
                }}
                className="px-2.5 py-1.5 border border-slate-200 rounded-md"
              />
              <select
                value={gridClientId}
                onChange={(e) => {
                  setGridClientId(e.target.value);
                  setGridSiteId("");
                  setGridPage(1);
                }}
                className="px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
              >
                <option value="">All Clients</option>
                {clients.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
              <select
                value={gridSiteId}
                onChange={(e) => {
                  setGridSiteId(e.target.value);
                  setGridPage(1);
                }}
                className="px-2.5 py-1.5 border border-slate-200 rounded-md bg-white max-w-[240px]"
              >
                <option value="">All Sites</option>
                {gridMasterSites
                  .filter((s) => !gridClientId || s.client_id === gridClientId)
                  .map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.address || s.name}
                    </option>
                  ))}
              </select>
              <label className="inline-flex items-center gap-1.5 text-xs text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={gridFlaggedOnly}
                  onChange={(e) => {
                    setGridFlaggedOnly(e.target.checked);
                    setGridPage(1);
                  }}
                />
                Flagged / NV only
              </label>
              <button
                type="button"
                onClick={() => fetchGrid(true)}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md border border-slate-200 hover:bg-slate-50 cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                Refresh
              </button>
            </div>

            <div className="bg-white border border-slate-200 rounded-lg overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-[11px]">
                  <thead>
                    <tr className="bg-slate-50 border-b border-slate-200 text-slate-500 font-semibold">
                      <th className="py-2.5 px-3 sticky left-0 z-10 bg-slate-50 border-r border-slate-200 min-w-[230px]">
                        Employee
                      </th>
                      {Array.from({ length: gridDaysInMonth }, (_, i) => i + 1).map((d) => (
                        <th key={d} className="py-2 px-1.5 text-center min-w-[32px]">
                          {d}
                        </th>
                      ))}
                      <th className="py-2 px-2 text-center border-l border-slate-200 text-emerald-700">P</th>
                      <th className="py-2 px-2 text-center text-rose-700">A</th>
                      <th className="py-2 px-2 text-center text-amber-700">H</th>
                      <th className="py-2 px-2 text-center text-sky-700">L</th>
                      <th className="py-2 px-2 text-center font-bold text-slate-800">%</th>
                      <th className="py-2 px-2 text-center">Flags</th>
                      <th className="py-2 px-2 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {loadingGrid ? (
                      <tr>
                        <td colSpan={gridDaysInMonth + 8} className="py-8 text-center text-slate-400 text-xs">
                          Loading monthly attendance grid...
                        </td>
                      </tr>
                    ) : gridRows.length === 0 ? (
                      <tr>
                        <td colSpan={gridDaysInMonth + 8} className="py-8 text-center text-slate-400 text-xs">
                          No assigned employees found for {gridMonth || "this month"}.
                        </td>
                      </tr>
                    ) : (
                      gridRows.map((row) => (
                        <tr key={`${row.employee_id}-${row.attendance_site_id}`} className="hover:bg-slate-50/50">
                          <td className="py-2 px-3 sticky left-0 z-10 bg-white border-r border-slate-200">
                            <div className="font-semibold text-slate-900 truncate max-w-[215px]">
                              {row.employee_name}
                            </div>
                            <div className="text-[10px] text-slate-500 truncate max-w-[215px]" title={`${row.client_name} · ${row.site_address}`}>
                              {row.client_name} · {row.site_address || row.site_name}
                            </div>
                          </td>
                          {Array.from({ length: gridDaysInMonth }, (_, i) => i + 1).map((dayNum) => {
                            const dIso = `${gridMonth}-${String(dayNum).padStart(2, "0")}`;
                            const cell = row.cells[dIso];
                            if (!cell || cell.is_blank) {
                              return (
                                <td key={dIso} className="py-1.5 px-1 text-center text-slate-300">
                                  —
                                </td>
                              );
                            }
                            const st = cell.status || "";
                            const badgeCls =
                              GRID_CELL_STYLE[st] ||
                              "bg-white text-slate-400 border-slate-200 hover:border-slate-400";
                            return (
                              <td key={dIso} className="py-1 px-0.5 text-center">
                                <button
                                  type="button"
                                  onClick={() => {
                                    setMarkModal({ row, dateIso: dIso, cell });
                                    setMarkForm({
                                      status: st || "P",
                                      is_late: Boolean(cell.is_late),
                                      reason: cell.reason || "",
                                    });
                                  }}
                                  title={
                                    cell.reason
                                      ? `${st || "Unmarked"}: ${cell.reason}`
                                      : `${dIso} (${st || "Click to mark"})`
                                  }
                                  className={`w-7 h-6 rounded border text-[10px] font-semibold relative cursor-pointer transition ${badgeCls}`}
                                >
                                  {st || "·"}
                                  {cell.is_late && (
                                    <span className="absolute -top-1 -right-1 w-2 h-2 rounded-full bg-amber-500" />
                                  )}
                                </button>
                              </td>
                            );
                          })}
                          <td className="py-2 px-2 text-center font-semibold text-emerald-700 border-l border-slate-200">
                            {row.summary.P}
                          </td>
                          <td className="py-2 px-2 text-center font-semibold text-rose-700">
                            {row.summary.A}
                          </td>
                          <td className="py-2 px-2 text-center font-semibold text-amber-700">
                            {row.summary.H}
                          </td>
                          <td className="py-2 px-2 text-center font-semibold text-sky-700">
                            {row.summary.L}
                          </td>
                          <td className="py-2 px-2 text-center font-bold text-slate-900 whitespace-nowrap">
                            {row.summary.pct != null ? `${row.summary.pct.toFixed(1)}%` : "—"}
                          </td>
                          <td className="py-2 px-2 text-center">
                            {row.summary.flags > 0 ? (
                              <span className="px-1.5 py-0.5 rounded bg-amber-50 text-amber-700 border border-amber-200 font-medium">
                                {row.summary.flags}
                              </span>
                            ) : (
                              <span className="text-slate-400">0</span>
                            )}
                          </td>
                          <td className="py-2 px-2 text-right whitespace-nowrap">
                            <button
                              type="button"
                              onClick={() => openRowAudit(row)}
                              className="px-2 py-1 rounded border border-slate-200 bg-white hover:bg-slate-50 text-[10px] font-medium cursor-pointer"
                            >
                              Audit
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
              {gridTotal > 25 && (
                <div className="px-4 py-2.5 border-t border-slate-100 flex items-center justify-between text-xs text-slate-600">
                  <span>
                    Showing page {gridPage} of {Math.ceil(gridTotal / 25)} ({gridTotal} rows)
                  </span>
                  <div className="flex gap-1.5">
                    <button
                      type="button"
                      disabled={gridPage <= 1}
                      onClick={() => setGridPage((p) => Math.max(1, p - 1))}
                      className="px-2.5 py-1 rounded border border-slate-200 disabled:opacity-40 cursor-pointer"
                    >
                      Prev
                    </button>
                    <button
                      type="button"
                      disabled={gridPage * 25 >= gridTotal}
                      onClick={() => setGridPage((p) => p + 1)}
                      className="px-2.5 py-1 rounded border border-slate-200 disabled:opacity-40 cursor-pointer"
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}

        {/* TAB 1: DAILY LOGS */}
        {activeTab === "logs" && (
          <div className="space-y-4">
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
              {[
                { label: "Total Records", value: stats.total, tone: "text-slate-900" },
                { label: "Present", value: stats.present, tone: "text-emerald-700" },
                { label: "Late", value: stats.late, tone: "text-amber-700" },
                { label: "Half Day", value: stats.half_day, tone: "text-orange-700" },
                { label: "Flagged for Review", value: stats.flagged_for_review, tone: "text-rose-700" },
              ].map((card) => (
                <div key={card.label} className="bg-white border border-slate-200 rounded-lg p-3.5">
                  <div className="text-[11px] font-medium text-slate-500">{card.label}</div>
                  <div className={`text-xl font-bold mt-1 ${card.tone}`}>{card.value}</div>
                </div>
              ))}
            </div>

            <div className="bg-white border border-slate-200 rounded-lg p-3.5 flex flex-wrap items-center gap-2.5">
              <div className="relative flex-1 min-w-[200px]">
                <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search employee, code, phone..."
                  className="w-full pl-8 pr-3 py-1.5 text-xs border border-slate-200 rounded-md focus:outline-none focus:ring-1 focus:ring-slate-400"
                />
              </div>
              <input
                type="date"
                value={dateFrom}
                onChange={(e) => setDateFrom(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-md"
              />
              <input
                type="date"
                value={dateTo}
                onChange={(e) => setDateTo(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-md"
              />
              <select
                value={siteFilter}
                onChange={(e) => setSiteFilter(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-md bg-white"
              >
                <option value="">All Sites</option>
                {sites.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.site_name}
                  </option>
                ))}
              </select>
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-md bg-white"
              >
                <option value="all">All Statuses</option>
                <option value="present">Present</option>
                <option value="late">Late</option>
                <option value="half_day">Half Day</option>
                <option value="absent">Absent</option>
                <option value="leave">Leave</option>
              </select>
              <select
                value={geoFilter}
                onChange={(e) => setGeoFilter(e.target.value)}
                className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-md bg-white"
              >
                <option value="all">All Geo States</option>
                <option value="valid">Valid</option>
                <option value="out_of_geofence">Out of Geofence</option>
                <option value="floor_mismatch">Floor Mismatch</option>
                <option value="location_unverified">Location Unverified</option>
              </select>
              <label className="inline-flex items-center gap-1.5 text-xs text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={flaggedOnly}
                  onChange={(e) => setFlaggedOnly(e.target.checked)}
                  className="rounded border-slate-300"
                />
                Flagged only
              </label>
            </div>

            <div className="bg-white border border-slate-200 rounded-lg overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold text-slate-500 uppercase">
                      <th className="py-2.5 px-3">Date</th>
                      <th className="py-2.5 px-3">Employee</th>
                      <th className="py-2.5 px-3">Site / Floor</th>
                      <th className="py-2.5 px-3">In / Out</th>
                      <th className="py-2.5 px-3">Hours / OT</th>
                      <th className="py-2.5 px-3">Status</th>
                      <th className="py-2.5 px-3">Geo Validation</th>
                      <th className="py-2.5 px-3 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {loadingRecords ? (
                      <tr>
                        <td colSpan={8} className="py-8 text-center text-slate-400">
                          Loading attendance records...
                        </td>
                      </tr>
                    ) : records.length === 0 ? (
                      <tr>
                        <td colSpan={8} className="py-8 text-center text-slate-400">
                          No attendance records found for the selected filters.
                        </td>
                      </tr>
                    ) : (
                      records.map((r) => (
                        <tr key={r.id} className="hover:bg-slate-50/70">
                          <td className="py-2.5 px-3 whitespace-nowrap font-medium">
                            {r.attendance_date}
                          </td>
                          <td className="py-2.5 px-3">
                            <div className="font-medium text-slate-900">{r.employee_name}</div>
                            <div className="text-[11px] text-slate-500">
                              {r.employee_code} · {r.employee_phone}
                            </div>
                          </td>
                          <td className="py-2.5 px-3">
                            <div className="text-slate-900">{r.site_name}</div>
                            {r.floor_name && (
                              <div className="text-[11px] text-slate-500">{r.floor_name}</div>
                            )}
                          </td>
                          <td className="py-2.5 px-3 whitespace-nowrap">
                            <div>In: {formatTimeOnly(r.check_in_time)}</div>
                            <div className="text-[11px] text-slate-500">
                              Out: {formatTimeOnly(r.check_out_time)}
                            </div>
                          </td>
                          <td className="py-2.5 px-3 whitespace-nowrap">
                            <div>{r.hours_worked != null ? `${r.hours_worked}h` : "—"}</div>
                            {(r.overtime_hours || 0) > 0 && (
                              <div className="text-[11px] text-emerald-700">
                                +{r.overtime_hours}h OT
                              </div>
                            )}
                          </td>
                          <td className="py-2.5 px-3 whitespace-nowrap">
                            <span
                              className={`inline-flex px-2 py-0.5 rounded border text-[11px] font-medium ${
                                STATUS_BADGE[r.status] || "bg-slate-100 text-slate-700 border-slate-200"
                              }`}
                            >
                              {r.status}
                            </span>
                            {(r.late_minutes || 0) > 0 && (
                              <div className="text-[10px] text-amber-700 mt-0.5">
                                {r.late_minutes}m late
                              </div>
                            )}
                          </td>
                          <td className="py-2.5 px-3">
                            <span
                              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded border text-[11px] font-medium ${
                                GEO_BADGE[r.geo_validation_status] ||
                                "bg-slate-100 text-slate-700 border-slate-200"
                              }`}
                            >
                              {r.needs_supervisor_review && (
                                <AlertTriangle className="w-3 h-3 shrink-0" />
                              )}
                              {r.geo_validation_status}
                            </span>
                            {r.distance_from_site_m != null && (
                              <div className="text-[10px] text-slate-500 mt-0.5">
                                {r.distance_from_site_m}m away
                                {r.altitude_diff_m != null ? ` · Δ${r.altitude_diff_m}m alt` : ""}
                              </div>
                            )}
                          </td>
                          <td className="py-2.5 px-3 text-right">
                            {canEdit && (
                              <button
                                type="button"
                                onClick={() => {
                                  setReviewRecord(r);
                                  setReviewForm({
                                    status: r.status,
                                    geo_validation_status: r.geo_validation_status,
                                    needs_supervisor_review: r.needs_supervisor_review,
                                    reason: "",
                                  });
                                }}
                                className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 text-[11px] font-medium cursor-pointer"
                              >
                                <Pencil className="w-3 h-3" />
                                Review
                              </button>
                            )}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {/* TAB: ENROLLED ROSTER (CLIENT -> SITE ADDRESS) */}
        {activeTab === "roster" && (
          <div className="bg-white border border-slate-200 rounded-lg overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-100 flex items-center justify-between">
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  Enrolled Employees ({roster.length})
                </h2>
                <p className="text-xs text-slate-500">
                  Automatically populated from approved onboarding under Client → Site Address (works with or without lat/long).
                </p>
              </div>
              <button
                type="button"
                onClick={() => fetchRoster(true)}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-slate-200 text-xs hover:bg-slate-50 cursor-pointer"
              >
                <RefreshCw className="w-3 h-3" />
                Refresh
              </button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold text-slate-500 uppercase">
                    <th className="py-2.5 px-3">Employee</th>
                    <th className="py-2.5 px-3">Client</th>
                    <th className="py-2.5 px-3">State</th>
                    <th className="py-2.5 px-3">Site Address</th>
                    <th className="py-2.5 px-3">Joining Date</th>
                    <th className="py-2.5 px-3">Geo Setup</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {loadingRoster ? (
                    <tr>
                      <td colSpan={6} className="py-8 text-center text-slate-400">
                        Loading roster...
                      </td>
                    </tr>
                  ) : roster.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-8 text-center text-slate-400">
                        No active employees enrolled yet.
                      </td>
                    </tr>
                  ) : (
                    roster.map((item) => (
                      <tr key={item.employee_id} className="hover:bg-slate-50/70">
                        <td className="py-2.5 px-3">
                          <div className="font-medium text-slate-900">{item.employee_name}</div>
                          <div className="text-[11px] text-slate-500">
                            {item.employee_code} · {item.phone}
                          </div>
                        </td>
                        <td className="py-2.5 px-3 font-medium text-slate-800">{item.client_name}</td>
                        <td className="py-2.5 px-3 text-slate-600">{item.state_name || "—"}</td>
                        <td className="py-2.5 px-3 text-slate-700 max-w-xs truncate">
                          {item.site_address || "—"}
                        </td>
                        <td className="py-2.5 px-3 whitespace-nowrap text-slate-600">
                          {item.date_of_joining || "—"}
                        </td>
                        <td className="py-2.5 px-3">
                          {item.geo_configured ? (
                            <span className="px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200 text-[11px]">
                              Pinned
                            </span>
                          ) : (
                            <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-600 border border-slate-200 text-[11px]">
                              Optional (not set)
                            </span>
                          )}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* TAB: SHIFT RULES */}
        {activeTab === "shift_rules" && (
          <div className="space-y-4">
            <div className="bg-white border border-slate-200 rounded-lg p-4 grid grid-cols-1 sm:grid-cols-5 gap-3 text-xs">
              <div>
                <label className="block text-slate-600 mb-1">Scope to Edit</label>
                <select
                  value={srScope}
                  onChange={(e) => setSrScope(e.target.value as typeof srScope)}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="tenant">Tenant Default</option>
                  <option value="client">Client</option>
                  <option value="client_position">Client + Position</option>
                  <option value="site">Site</option>
                  <option value="site_position">Site + Position</option>
                  <option value="employee">Employee</option>
                </select>
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Client</label>
                <select
                  value={srClientId}
                  onChange={(e) => {
                    setSrClientId(e.target.value);
                    setSrSiteId("");
                  }}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="">All / Tenant</option>
                  {clients.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Site</label>
                <select
                  value={srSiteId}
                  onChange={(e) => setSrSiteId(e.target.value)}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="">None / Inherit</option>
                  {gridMasterSites
                    .filter((s) => !srClientId || s.client_id === srClientId)
                    .map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.address || s.name}
                      </option>
                    ))}
                </select>
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Position</label>
                <select
                  value={srPositionId}
                  onChange={(e) => setSrPositionId(e.target.value)}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="">None / All Positions</option>
                  {srPositions.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Employee (optional)</label>
                <select
                  value={srEmployeeId}
                  onChange={(e) => setSrEmployeeId(e.target.value)}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="">None</option>
                  {employees.map((emp) => (
                    <option key={emp.id} value={emp.id}>
                      {emp.full_name} ({emp.employee_code})
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <form
              onSubmit={handleSaveShiftRule}
              className="bg-white border border-slate-200 rounded-lg p-4 space-y-4 text-xs"
            >
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 border-b border-slate-100 pb-3">
                <div>
                  <h3 className="text-sm font-bold text-slate-900">
                    Effective Shift Rule & Inheritance
                  </h3>
                  <p className="text-slate-500">
                    Each field shows where it is inherited from (employee → site+position → site → client+position → client → tenant).
                    Working days (derived): <strong>{srDerivedWorkingDays.join(", ") || "None"}</strong>
                  </p>
                </div>
                {!isAdmin && (
                  <span className="px-2.5 py-1 rounded bg-slate-100 text-slate-600 font-medium">
                    Read-only (Admin required to edit)
                  </span>
                )}
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {[
                  { key: "in_time", label: "In Time", type: "time", val: srForm.in_time, onChange: (v: string) => setSrForm({ ...srForm, in_time: v }) },
                  { key: "out_time", label: "Out Time", type: "time", val: srForm.out_time, onChange: (v: string) => setSrForm({ ...srForm, out_time: v }) },
                  { key: "break_minutes", label: "Break (mins)", type: "number", val: srForm.break_minutes, onChange: (v: string) => setSrForm({ ...srForm, break_minutes: v }) },
                  { key: "late_grace_minutes", label: "Late Grace (mins)", type: "number", val: srForm.late_grace_minutes, onChange: (v: string) => setSrForm({ ...srForm, late_grace_minutes: v }) },
                  { key: "early_grace_minutes", label: "Early Grace (mins)", type: "number", val: srForm.early_grace_minutes, onChange: (v: string) => setSrForm({ ...srForm, early_grace_minutes: v }) },
                  { key: "min_hours_full_day", label: "Min Full Day (hrs)", type: "number", val: srForm.min_hours_full_day, onChange: (v: string) => setSrForm({ ...srForm, min_hours_full_day: v }) },
                  { key: "min_hours_half_day", label: "Min Half Day (hrs)", type: "number", val: srForm.min_hours_half_day, onChange: (v: string) => setSrForm({ ...srForm, min_hours_half_day: v }) },
                  { key: "regularization_window_days", label: "Regularization (days)", type: "number", val: srForm.regularization_window_days, onChange: (v: string) => setSrForm({ ...srForm, regularization_window_days: v }) },
                ].map((f) => {
                  const src = srSources[f.key];
                  return (
                    <div key={f.key}>
                      <div className="flex items-center justify-between mb-1">
                        <label className="text-slate-700 font-medium">{f.label}</label>
                        {src && (
                          <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-500 text-[10px]">
                            {src.scope}
                          </span>
                        )}
                      </div>
                      <input
                        disabled={!isAdmin}
                        type={f.type}
                        step={f.type === "number" ? "any" : undefined}
                        value={f.val}
                        onChange={(e) => f.onChange(e.target.value)}
                        className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md disabled:bg-slate-50"
                      />
                    </div>
                  );
                })}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 border-t border-slate-100 pt-3">
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="text-slate-700 font-medium">Weekly Off Days</label>
                    {srSources["weekly_off_pattern"] && (
                      <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-500 text-[10px]">
                        {srSources["weekly_off_pattern"].scope}
                      </span>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"].map((d) => {
                      const active = srForm.weekly_off_days.includes(d);
                      return (
                        <button
                          key={d}
                          type="button"
                          disabled={!isAdmin}
                          onClick={() =>
                            setSrForm((prev) => ({
                              ...prev,
                              weekly_off_days: active
                                ? prev.weekly_off_days.filter((x) => x !== d)
                                : [...prev.weekly_off_days, d],
                            }))
                          }
                          className={`px-2 py-1 rounded border text-[11px] font-medium cursor-pointer ${
                            active
                              ? "bg-slate-900 text-white border-slate-900"
                              : "bg-white text-slate-600 border-slate-200"
                          }`}
                        >
                          {d}
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className="space-y-2">
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input
                      disabled={!isAdmin}
                      type="checkbox"
                      checked={srForm.overnight}
                      onChange={(e) => setSrForm({ ...srForm, overnight: e.target.checked })}
                    />
                    Overnight shift
                  </label>
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input
                      disabled={!isAdmin}
                      type="checkbox"
                      checked={srForm.second_fourth_sat}
                      onChange={(e) => setSrForm({ ...srForm, second_fourth_sat: e.target.checked })}
                    />
                    2nd &amp; 4th Saturday off
                  </label>
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input
                      disabled={!isAdmin}
                      type="checkbox"
                      checked={srForm.rotational}
                      onChange={(e) => setSrForm({ ...srForm, rotational: e.target.checked })}
                    />
                    Rotational weekly off
                  </label>
                  {srForm.rotational && (
                    <div className="grid grid-cols-2 gap-2">
                      <input
                        disabled={!isAdmin}
                        type="number"
                        placeholder="Every N days"
                        value={srForm.rotational_interval_days}
                        onChange={(e) => setSrForm({ ...srForm, rotational_interval_days: e.target.value })}
                        className="px-2 py-1 border border-slate-200 rounded"
                      />
                      <input
                        disabled={!isAdmin}
                        type="date"
                        title="Anchor date"
                        value={srForm.rotational_anchor_date}
                        onChange={(e) => setSrForm({ ...srForm, rotational_anchor_date: e.target.value })}
                        className="px-2 py-1 border border-slate-200 rounded"
                      />
                    </div>
                  )}
                </div>

                <div className="space-y-2">
                  <div>
                    <label className="block text-slate-700 font-medium mb-1">Geofence Mode</label>
                    <select
                      disabled={!isAdmin}
                      value={srForm.geofence_mode}
                      onChange={(e) => setSrForm({ ...srForm, geofence_mode: e.target.value })}
                      className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                    >
                      <option value="FLAG">FLAG</option>
                      <option value="OFF">OFF</option>
                      <option value="BLOCK">BLOCK</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-slate-700 font-medium mb-1">
                      Effective From (Today or Future) *
                    </label>
                    <input
                      disabled={!isAdmin}
                      required
                      type="date"
                      min={srToday}
                      value={srForm.effective_from}
                      onChange={(e) => setSrForm({ ...srForm, effective_from: e.target.value })}
                      className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                    />
                  </div>
                </div>
              </div>

              {isAdmin && (
                <div className="flex justify-end pt-2">
                  <button
                    type="submit"
                    disabled={savingRule}
                    className="px-4 py-2 rounded-md bg-slate-900 text-white font-medium hover:bg-slate-800 cursor-pointer"
                  >
                    {savingRule ? "Saving Version..." : "Save New Rule Version"}
                  </button>
                </div>
              )}
            </form>

            {srVersions.length > 0 && (
              <div className="bg-white border border-slate-200 rounded-lg overflow-hidden text-xs">
                <div className="px-4 py-2.5 border-b border-slate-100 font-semibold text-slate-700">
                  Version History ({srScope})
                </div>
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="bg-slate-50 border-b border-slate-200 text-[11px] text-slate-500">
                      <th className="py-2 px-3">Version</th>
                      <th className="py-2 px-3">Effective From</th>
                      <th className="py-2 px-3">Created</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {srVersions.map((v) => (
                      <tr key={v.id}>
                        <td className="py-2 px-3 font-semibold">v{v.version}</td>
                        <td className="py-2 px-3">{v.effective_from}</td>
                        <td className="py-2 px-3 text-slate-500">{new Date(v.created_at).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {/* TAB 2: ATTENDANCE SITES & GEO-CONFIG */}
        {activeTab === "sites" && (
          <div className="space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  Attendance Sites ({attendanceSites.length})
                </h2>
                <p className="text-xs text-slate-500">
                  Physical sites from offer letters and manual additions. States are used for grouping only.
                </p>
              </div>
              {isDeveloper && (
                <button
                  type="button"
                  onClick={openAddSiteModal}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-slate-900 text-white text-xs font-medium hover:bg-slate-800 cursor-pointer shrink-0"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Add Site
                </button>
              )}
            </div>

            {!isDeveloper && (
              <div className="p-3 rounded-lg bg-slate-100 border border-slate-200 text-slate-600 text-xs flex items-center gap-2">
                <ShieldAlert className="w-4 h-4 text-slate-500 shrink-0" />
                <span>
                  Read-only view: only <strong>Developer</strong> accounts can add or configure site coordinates, altitude, radius, and shift rules.
                </span>
              </div>
            )}

            <div className="bg-white border border-slate-200 rounded-lg overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold text-slate-500 uppercase">
                      <th className="py-2.5 px-3">Site / Floor Name</th>
                      <th className="py-2.5 px-3">Client / State</th>
                      <th className="py-2.5 px-3">Address</th>
                      <th className="py-2.5 px-3">Lat / Lng</th>
                      <th className="py-2.5 px-3">Altitude</th>
                      <th className="py-2.5 px-3">Radius / Tol</th>
                      <th className="py-2.5 px-3">Employees</th>
                      <th className="py-2.5 px-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {loadingSites ? (
                      <tr>
                        <td colSpan={8} className="py-8 text-center text-slate-400">
                          Loading attendance sites...
                        </td>
                      </tr>
                    ) : attendanceSites.length === 0 ? (
                      <tr>
                        <td colSpan={8} className="py-8 text-center text-slate-400">
                          No attendance sites yet. Sites are added automatically when offer letters are created, or click &quot;Add Site&quot;.
                        </td>
                      </tr>
                    ) : (
                      attendanceSites.map((asite) => {
                        const parentState = sites.find((s) => s.id === asite.site_id);
                        return (
                          <tr key={asite.id} className="hover:bg-slate-50/70">
                            <td className="py-2.5 px-3">
                              <div className="font-medium text-slate-900">
                                {asite.floor_name}
                                {asite.floor_number != null ? ` (#${asite.floor_number})` : ""}
                              </div>
                              {!asite.geo_configured && (
                                <span className="inline-flex mt-0.5 px-1.5 py-0.5 rounded bg-amber-50 text-amber-700 border border-amber-200 text-[10px] font-medium">
                                  Needs Lat/Long
                                </span>
                              )}
                            </td>
                            <td className="py-2.5 px-3">
                              <div className="text-slate-900">{asite.client_name}</div>
                              <div className="text-[11px] text-slate-500">{asite.state_name}</div>
                            </td>
                            <td className="py-2.5 px-3 text-slate-600 max-w-xs truncate">
                              {asite.address || "—"}
                            </td>
                            <td className="py-2.5 px-3 whitespace-nowrap text-slate-600">
                              {asite.latitude != null && asite.longitude != null
                                ? `${asite.latitude}, ${asite.longitude}`
                                : "Not set"}
                            </td>
                            <td className="py-2.5 px-3 whitespace-nowrap text-slate-600">
                              {asite.altitude_m != null ? `${asite.altitude_m} m` : "—"}
                            </td>
                            <td className="py-2.5 px-3 whitespace-nowrap text-slate-600">
                              {asite.geofence_radius_m}m / ±{asite.altitude_tolerance_m}m
                            </td>
                            <td className="py-2.5 px-3 whitespace-nowrap font-medium text-slate-700">
                              {asite.active_employee_count}
                            </td>
                            <td className="py-2.5 px-3 text-right whitespace-nowrap">
                              {isDeveloper && parentState && (
                                <div className="inline-flex items-center gap-1.5">
                                  <button
                                    type="button"
                                    onClick={() => openFloorModal(parentState, asite)}
                                    className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 text-[11px] font-medium cursor-pointer"
                                    title="Configure Geo"
                                  >
                                    <Pencil className="w-3 h-3" />
                                    Configure
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handleDeleteFloor(asite.id)}
                                    className="p-1 rounded hover:bg-rose-50 text-rose-600 cursor-pointer"
                                    title="Delete site"
                                  >
                                    <Trash2 className="w-3.5 h-3.5" />
                                  </button>
                                </div>
                              )}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {/* TAB 3: EMPLOYEE SITE & FLOOR ASSIGNMENT */}
        {activeTab === "assignments" && (
          <div className="bg-white border border-slate-200 rounded-lg overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold text-slate-500 uppercase">
                    <th className="py-2.5 px-3">Employee</th>
                    <th className="py-2.5 px-3">Phone</th>
                    <th className="py-2.5 px-3">Assigned Site</th>
                    <th className="py-2.5 px-3">Assigned Floor</th>
                    <th className="py-2.5 px-3 text-right">Save</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {loadingEmployees ? (
                    <tr>
                      <td colSpan={5} className="py-8 text-center text-slate-400">
                        Loading employees...
                      </td>
                    </tr>
                  ) : employees.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="py-8 text-center text-slate-400">
                        No employees found.
                      </td>
                    </tr>
                  ) : (
                    employees.map((emp) => {
                      const draft = assignDrafts[emp.id] || {
                        site_id: emp.site_id || "",
                        floor_id: emp.floor_id || "",
                      };
                      const selectedSite = sites.find((s) => s.id === draft.site_id);
                      const availableFloors = selectedSite?.floors || [];
                      return (
                        <tr key={emp.id} className="hover:bg-slate-50/60">
                          <td className="py-2.5 px-3">
                            <div className="font-medium text-slate-900">{emp.full_name}</div>
                            <div className="text-[11px] text-slate-500">{emp.employee_code}</div>
                          </td>
                          <td className="py-2.5 px-3 text-slate-600">{emp.phone}</td>
                          <td className="py-2.5 px-3">
                            <select
                              disabled={!isDeveloper}
                              value={draft.site_id}
                              onChange={(e) =>
                                setAssignDrafts((prev) => ({
                                  ...prev,
                                  [emp.id]: { site_id: e.target.value, floor_id: "" },
                                }))
                              }
                              className="px-2 py-1 border border-slate-200 rounded bg-white text-xs w-52"
                            >
                              <option value="">Select Site...</option>
                              {sites.map((s) => (
                                <option key={s.id} value={s.id}>
                                  {s.site_name} ({s.client_name})
                                </option>
                              ))}
                            </select>
                          </td>
                          <td className="py-2.5 px-3">
                            <select
                              disabled={!isDeveloper || availableFloors.length === 0}
                              value={draft.floor_id}
                              onChange={(e) =>
                                setAssignDrafts((prev) => ({
                                  ...prev,
                                  [emp.id]: { ...draft, floor_id: e.target.value },
                                }))
                              }
                              className="px-2 py-1 border border-slate-200 rounded bg-white text-xs w-44"
                            >
                              <option value="">
                                {availableFloors.length === 0 ? "Site-level (no floor)" : "Any / Site-level"}
                              </option>
                              {availableFloors.map((f) => (
                                <option key={f.id} value={f.id}>
                                  {f.floor_name}
                                </option>
                              ))}
                            </select>
                          </td>
                          <td className="py-2.5 px-3 text-right">
                            {isDeveloper && (
                              <button
                                type="button"
                                disabled={savingAssignId === emp.id}
                                onClick={() => handleSaveAssignment(emp.id)}
                                className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-slate-900 text-white text-[11px] font-medium hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
                              >
                                <Check className="w-3 h-3" />
                                {savingAssignId === emp.id ? "Saving..." : "Save"}
                              </button>
                            )}
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* TAB 4: DEVOSOFT SYNC & STATUS */}
        {activeTab === "devosoft" && (
          <div className="space-y-4">
            <div className="bg-white border border-slate-200 rounded-lg p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <h3 className="text-sm font-bold text-slate-900">Devosoft Integration Status</h3>
                  {devosoftStatus?.configured ? (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200 text-[11px] font-medium">
                      <CheckCircle2 className="w-3 h-3" />
                      Configured
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-amber-50 text-amber-700 border border-amber-200 text-[11px] font-medium">
                      <ShieldAlert className="w-3 h-3" />
                      Pending Credentials
                    </span>
                  )}
                </div>
                <p className="text-xs text-slate-500">
                  Credentials are stored securely on the backend (global across tenants) and never exposed to the frontend.
                  Webhook endpoint: <code className="bg-slate-100 px-1.5 py-0.5 rounded">/api/attendance/devosoft/webhook</code>
                </p>
              </div>
              {canEdit && (
                <button
                  type="button"
                  disabled={syncing}
                  onClick={handleTriggerSync}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-md bg-slate-900 text-white text-xs font-medium hover:bg-slate-800 disabled:opacity-50 cursor-pointer shrink-0"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${syncing ? "animate-spin" : ""}`} />
                  {syncing ? "Syncing..." : "Trigger Sync Now"}
                </button>
              )}
            </div>

            <div className="bg-white border border-slate-200 rounded-lg overflow-hidden">
              <div className="px-4 py-2.5 border-b border-slate-100 text-xs font-semibold text-slate-700">
                Recent Sync & Webhook Runs
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="bg-slate-50 border-b border-slate-200 text-[11px] text-slate-500 uppercase">
                      <th className="py-2 px-3">Started</th>
                      <th className="py-2 px-3">Source</th>
                      <th className="py-2 px-3">Status</th>
                      <th className="py-2 px-3">Fetched</th>
                      <th className="py-2 px-3">Synced</th>
                      <th className="py-2 px-3">Flagged</th>
                      <th className="py-2 px-3">Unmatched</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {syncRuns.length === 0 ? (
                      <tr>
                        <td colSpan={7} className="py-6 text-center text-slate-400">
                          No sync runs recorded yet.
                        </td>
                      </tr>
                    ) : (
                      syncRuns.map((run) => (
                        <tr key={run.id}>
                          <td className="py-2 px-3 whitespace-nowrap">
                            {new Date(run.started_at).toLocaleString()}
                          </td>
                          <td className="py-2 px-3">{run.source}</td>
                          <td className="py-2 px-3 font-medium">{run.status}</td>
                          <td className="py-2 px-3">{run.records_fetched}</td>
                          <td className="py-2 px-3">{run.records_synced}</td>
                          <td className="py-2 px-3">{run.records_flagged}</td>
                          <td className="py-2 px-3">{run.records_unmatched}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}
      </main>

      {/* Site Geo & Shift Modal */}
      {editingSite && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4">
          <form
            onSubmit={handleSaveSiteGeo}
            className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-lg p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">Configure Site: {editingSite.site_name}</h3>
              <button type="button" onClick={() => setEditingSite(null)}>
                <X className="w-4 h-4 text-slate-400" />
              </button>
            </div>
            <div className="grid grid-cols-2 gap-3 text-xs">
              <div className="col-span-2">
                <label className="block text-slate-600 mb-1">Address</label>
                <input
                  type="text"
                  value={siteForm.address}
                  onChange={(e) => setSiteForm({ ...siteForm, address: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Latitude</label>
                <input
                  type="number"
                  step="any"
                  value={siteForm.latitude}
                  onChange={(e) => setSiteForm({ ...siteForm, latitude: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Longitude</label>
                <input
                  type="number"
                  step="any"
                  value={siteForm.longitude}
                  onChange={(e) => setSiteForm({ ...siteForm, longitude: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Altitude (m)</label>
                <input
                  type="number"
                  step="any"
                  value={siteForm.altitude_m}
                  onChange={(e) => setSiteForm({ ...siteForm, altitude_m: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Geofence Radius (m)</label>
                <input
                  type="number"
                  value={siteForm.geofence_radius_m}
                  onChange={(e) => setSiteForm({ ...siteForm, geofence_radius_m: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Altitude Tolerance (±m)</label>
                <input
                  type="number"
                  step="any"
                  value={siteForm.altitude_tolerance_m}
                  onChange={(e) => setSiteForm({ ...siteForm, altitude_tolerance_m: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Shift Start (HH:MM)</label>
                <input
                  type="time"
                  value={siteForm.shift_start_time}
                  onChange={(e) => setSiteForm({ ...siteForm, shift_start_time: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Grace Period (mins)</label>
                <input
                  type="number"
                  value={siteForm.grace_period_minutes}
                  onChange={(e) => setSiteForm({ ...siteForm, grace_period_minutes: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Half-Day Threshold (hrs)</label>
                <input
                  type="number"
                  step="any"
                  value={siteForm.half_day_threshold_hours}
                  onChange={(e) =>
                    setSiteForm({ ...siteForm, half_day_threshold_hours: e.target.value })
                  }
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Overtime After (hrs)</label>
                <input
                  type="number"
                  step="any"
                  value={siteForm.overtime_after_hours}
                  onChange={(e) => setSiteForm({ ...siteForm, overtime_after_hours: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setEditingSite(null)}
                className="px-3 py-1.5 rounded-md border border-slate-200 text-xs font-medium"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-3.5 py-1.5 rounded-md bg-slate-900 text-white text-xs font-medium cursor-pointer"
              >
                Save Site Config
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Add/Edit Attendance Site Modal */}
      {floorModalSite && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4">
          <form
            onSubmit={handleSaveFloor}
            className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-md p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">
                {editingFloor ? "Configure Attendance Site" : "Add Attendance Site"}
              </h3>
              <button type="button" onClick={() => setFloorModalSite(null)}>
                <X className="w-4 h-4 text-slate-400" />
              </button>
            </div>
            <div className="grid grid-cols-2 gap-3 text-xs">
              {!editingFloor && (
                <>
                  <div>
                    <label className="block text-slate-600 mb-1">Client *</label>
                    <select
                      required
                      value={selectedClientIdForNewSite}
                      onChange={(e) => {
                        const cid = e.target.value;
                        setSelectedClientIdForNewSite(cid);
                        const firstSt = sites.find((s) => s.client_id === cid)?.id || "";
                        setSelectedStateIdForNewSite(firstSt);
                      }}
                      className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                    >
                      <option value="">Select Client...</option>
                      {clients.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-slate-600 mb-1">State *</label>
                    <select
                      required
                      value={selectedStateIdForNewSite}
                      onChange={(e) => setSelectedStateIdForNewSite(e.target.value)}
                      className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                    >
                      <option value="">Select State...</option>
                      {sites
                        .filter((s) => !selectedClientIdForNewSite || s.client_id === selectedClientIdForNewSite)
                        .map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.site_name}
                          </option>
                        ))}
                    </select>
                  </div>
                </>
              )}
              <div>
                <label className="block text-slate-600 mb-1">Site / Floor Name *</label>
                <input
                  required
                  type="text"
                  placeholder="e.g. Andheri Hub - 3rd Floor"
                  value={floorForm.floor_name}
                  onChange={(e) => setFloorForm({ ...floorForm, floor_name: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Floor Number</label>
                <input
                  type="number"
                  value={floorForm.floor_number}
                  onChange={(e) => setFloorForm({ ...floorForm, floor_number: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div className="col-span-2">
                <label className="block text-slate-600 mb-1">Site Address *</label>
                <input
                  required
                  type="text"
                  value={floorForm.address}
                  onChange={(e) => setFloorForm({ ...floorForm, address: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Latitude *</label>
                <input
                  required
                  type="number"
                  step="any"
                  value={floorForm.latitude}
                  onChange={(e) => setFloorForm({ ...floorForm, latitude: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Longitude *</label>
                <input
                  required
                  type="number"
                  step="any"
                  value={floorForm.longitude}
                  onChange={(e) => setFloorForm({ ...floorForm, longitude: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Altitude (m)</label>
                <input
                  type="number"
                  step="any"
                  value={floorForm.altitude_m}
                  onChange={(e) => setFloorForm({ ...floorForm, altitude_m: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Radius (m)</label>
                <input
                  type="number"
                  value={floorForm.geofence_radius_m}
                  onChange={(e) => setFloorForm({ ...floorForm, geofence_radius_m: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div className="col-span-2">
                <label className="block text-slate-600 mb-1">Altitude Tolerance (±m)</label>
                <input
                  type="number"
                  step="any"
                  value={floorForm.altitude_tolerance_m}
                  onChange={(e) =>
                    setFloorForm({ ...floorForm, altitude_tolerance_m: e.target.value })
                  }
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setFloorModalSite(null)}
                className="px-3 py-1.5 rounded-md border border-slate-200 text-xs font-medium"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-3.5 py-1.5 rounded-md bg-slate-900 text-white text-xs font-medium cursor-pointer"
              >
                {editingFloor ? "Save Site" : "Create Site"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Supervisor Review / Correction Modal */}
      {reviewRecord && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4">
          <form
            onSubmit={handleSubmitReview}
            className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-md p-5 space-y-4 text-xs"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">
                Review Attendance · {reviewRecord.employee_name}
              </h3>
              <button type="button" onClick={() => setReviewRecord(null)}>
                <X className="w-4 h-4 text-slate-400" />
              </button>
            </div>
            {reviewRecord.geo_validation_notes && (
              <div className="p-2.5 rounded bg-slate-50 border border-slate-200 text-slate-600">
                {reviewRecord.geo_validation_notes}
              </div>
            )}
            <div className="space-y-3">
              <div>
                <label className="block text-slate-600 mb-1">Attendance Status</label>
                <select
                  value={reviewForm.status}
                  onChange={(e) => setReviewForm({ ...reviewForm, status: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="present">Present</option>
                  <option value="late">Late</option>
                  <option value="half_day">Half Day</option>
                  <option value="absent">Absent</option>
                  <option value="leave">Leave</option>
                  <option value="holiday">Holiday</option>
                </select>
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Geo Validation Status</label>
                <select
                  value={reviewForm.geo_validation_status}
                  onChange={(e) =>
                    setReviewForm({ ...reviewForm, geo_validation_status: e.target.value })
                  }
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="valid">Valid</option>
                  <option value="out_of_geofence">Out of Geofence</option>
                  <option value="floor_mismatch">Floor Mismatch</option>
                  <option value="location_unverified">Location Unverified</option>
                </select>
              </div>
              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={reviewForm.needs_supervisor_review}
                  onChange={(e) =>
                    setReviewForm({ ...reviewForm, needs_supervisor_review: e.target.checked })
                  }
                />
                Keep flagged for supervisor review
              </label>
              <div>
                <label className="block text-slate-600 mb-1">Correction / Review Reason *</label>
                <textarea
                  required
                  rows={2}
                  value={reviewForm.reason}
                  onChange={(e) => setReviewForm({ ...reviewForm, reason: e.target.value })}
                  placeholder="Reason for approval or manual correction..."
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setReviewRecord(null)}
                className="px-3 py-1.5 rounded-md border border-slate-200 font-medium"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-3.5 py-1.5 rounded-md bg-slate-900 text-white font-medium cursor-pointer"
              >
                Save Correction
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Manual Log Modal */}
      {manualModalOpen && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateManualRecord}
            className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-md p-5 space-y-4 text-xs"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">Log Manual Attendance</h3>
              <button type="button" onClick={() => setManualModalOpen(false)}>
                <X className="w-4 h-4 text-slate-400" />
              </button>
            </div>
            <div className="space-y-3">
              <div>
                <label className="block text-slate-600 mb-1">Employee *</label>
                <select
                  required
                  value={manualForm.employee_id}
                  onChange={(e) => setManualForm({ ...manualForm, employee_id: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="">Select employee...</option>
                  {employees.map((emp) => (
                    <option key={emp.id} value={emp.id}>
                      {emp.full_name} ({emp.employee_code})
                    </option>
                  ))}
                </select>
              </div>
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label className="block text-slate-600 mb-1">Date *</label>
                  <input
                    required
                    type="date"
                    value={manualForm.attendance_date}
                    onChange={(e) =>
                      setManualForm({ ...manualForm, attendance_date: e.target.value })
                    }
                    className="w-full px-2 py-1.5 border border-slate-200 rounded-md"
                  />
                </div>
                <div>
                  <label className="block text-slate-600 mb-1">Check In</label>
                  <input
                    type="time"
                    value={manualForm.check_in_time}
                    onChange={(e) =>
                      setManualForm({ ...manualForm, check_in_time: e.target.value })
                    }
                    className="w-full px-2 py-1.5 border border-slate-200 rounded-md"
                  />
                </div>
                <div>
                  <label className="block text-slate-600 mb-1">Check Out</label>
                  <input
                    type="time"
                    value={manualForm.check_out_time}
                    onChange={(e) =>
                      setManualForm({ ...manualForm, check_out_time: e.target.value })
                    }
                    className="w-full px-2 py-1.5 border border-slate-200 rounded-md"
                  />
                </div>
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Status</label>
                <select
                  value={manualForm.status}
                  onChange={(e) => setManualForm({ ...manualForm, status: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="present">Present</option>
                  <option value="late">Late</option>
                  <option value="half_day">Half Day</option>
                  <option value="absent">Absent</option>
                  <option value="leave">Leave</option>
                  <option value="holiday">Holiday</option>
                </select>
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Notes</label>
                <input
                  type="text"
                  value={manualForm.notes}
                  onChange={(e) => setManualForm({ ...manualForm, notes: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setManualModalOpen(false)}
                className="px-3 py-1.5 rounded-md border border-slate-200 font-medium"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-3.5 py-1.5 rounded-md bg-slate-900 text-white font-medium cursor-pointer"
              >
                Save Entry
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Manual Grid Cell Mark Modal */}
      {markModal && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4">
          <form
            onSubmit={handleMarkGridCell}
            className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-sm p-5 space-y-4 text-xs"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">
                Mark Attendance · {markModal.dateIso}
              </h3>
              <button type="button" onClick={() => setMarkModal(null)}>
                <X className="w-4 h-4 text-slate-400" />
              </button>
            </div>
            <div className="text-slate-600">
              <div className="font-semibold text-slate-900">{markModal.row.employee_name}</div>
              <div className="text-[11px] truncate">
                {markModal.row.client_name} · {markModal.row.site_address}
              </div>
            </div>
            <div className="space-y-3">
              <div>
                <label className="block text-slate-600 mb-1">Status *</label>
                <select
                  value={markForm.status}
                  onChange={(e) => setMarkForm({ ...markForm, status: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="P">P — Present</option>
                  <option value="H">H — Half Day</option>
                  <option value="A">A — Absent</option>
                  <option value="L">L — Approved Leave</option>
                  <option value="WO">WO — Weekly Off</option>
                  <option value="HOL">HOL — Holiday</option>
                  <option value="MP">MP — Missed Punch</option>
                  <option value="NV">NV — Not Verified</option>
                </select>
              </div>
              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={markForm.is_late}
                  onChange={(e) => setMarkForm({ ...markForm, is_late: e.target.checked })}
                />
                Flag as Late (adds LATE flag, does not change status)
              </label>
              <div>
                <label className="block text-slate-600 mb-1">Reason *</label>
                <textarea
                  required
                  minLength={2}
                  rows={2}
                  value={markForm.reason}
                  onChange={(e) => setMarkForm({ ...markForm, reason: e.target.value })}
                  placeholder="Required reason for audit log..."
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setMarkModal(null)}
                className="px-3 py-1.5 rounded-md border border-slate-200 font-medium"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={savingMark}
                className="px-3.5 py-1.5 rounded-md bg-slate-900 text-white font-medium cursor-pointer"
              >
                {savingMark ? "Saving..." : "Save Mark"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Row Audit History Modal */}
      {auditModal && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-lg p-5 space-y-3 text-xs max-h-[80vh] overflow-y-auto">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">
                Attendance Audit · {auditModal.row.employee_name}
              </h3>
              <button type="button" onClick={() => setAuditModal(null)}>
                <X className="w-4 h-4 text-slate-400" />
              </button>
            </div>
            {auditModal.loading ? (
              <div className="py-6 text-center text-slate-400">Loading audit log...</div>
            ) : auditModal.items.length === 0 ? (
              <div className="py-6 text-center text-slate-400">No manual marks recorded yet.</div>
            ) : (
              <div className="divide-y divide-slate-100">
                {auditModal.items.map((a) => (
                  <div key={a.id} className="py-2 space-y-0.5">
                    <div className="flex items-center justify-between font-medium text-slate-900">
                      <span>
                        {a.attendance_date}: {a.previous_status || "—"} → {a.new_status}
                      </span>
                      <span className="text-[10px] text-slate-400">{a.actor_tier}</span>
                    </div>
                    <div className="text-slate-600">{a.reason}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      <AppFooter />
    </div>
  );
}
