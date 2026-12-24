"use client";

import React, { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import { getPageCache, setPageCache, invalidatePageCache } from "@/src/lib/pageCache";
import AppHeader from "@/src/components/AppHeader";
import AppFooter from "@/src/components/AppFooter";
import {
  MapPin,
  Plus,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  SlidersHorizontal,
  Database,
  X,
} from "lucide-react";

interface SiteMasterItem {
  id: string;
  client_id: string;
  client_name: string;
  client_code: string;
  state_site_id: string;
  state_site_name: string;
  state: string;
  code: string;
  name: string;
  address: string;
  lat?: number | null;
  lng?: number | null;
  alt?: number | null;
  radius_m: number;
  geofence_mode: "OFF" | "FLAG" | "BLOCK";
  supervisor_id?: string | null;
  supervisor_name?: string;
  status: "DRAFT" | "ACTIVE";
  punch_go_live_date?: string | null;
  assigned_employee_count: number;
  positions?: Array<{
    position_id: string;
    headcount_required: number;
    positions?: { id: string; code: string; name: string };
  }>;
}

interface MetaPosition {
  id: string;
  client_id?: string | null;
  code: string;
  name: string;
}

interface MetaClient {
  id: string;
  code: string;
  name: string;
}

interface MetaState {
  id: string;
  client_id: string;
  site_name: string;
  state: string;
}

interface MetaSupervisor {
  id: string;
  full_name: string;
  email: string;
}

interface BackfillDryRunResult {
  dry_run: boolean;
  summary: {
    matched_count: number;
    new_draft_sites_count: number;
    review_queue_count: number;
  };
  matched: Array<{ source_type: string; raw_address: string; matched_site_name: string; similarity: number }>;
  new_drafts: Array<{ client_name: string; state: string; code: string; name: string; address: string }>;
  review_queue: Array<{ source_type: string; raw_address: string; suggested_site_name: string; similarity: number }>;
}

interface ReviewQueueItem {
  id: string;
  source_type: string;
  raw_address: string;
  suggested_attendance_site_id?: string | null;
  similarity_score?: number | null;
  status: string;
}

export default function SiteMasterPage() {
  const router = useRouter();
  const { user, session, loading: authLoading, isAdmin, canAccessModule } = useAuth();

  const [sites, setSites] = useState<SiteMasterItem[]>([]);
  const [clients, setClients] = useState<MetaClient[]>([]);
  const [states, setStates] = useState<MetaState[]>([]);
  const [supervisors, setSupervisors] = useState<MetaSupervisor[]>([]);
  const [positions, setPositions] = useState<MetaPosition[]>([]);
  const [loading, setLoading] = useState(false);

  const [clientFilter, setClientFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [search, setSearch] = useState("");

  const [bannerError, setBannerError] = useState<string | null>(null);
  const [bannerSuccess, setBannerSuccess] = useState<string | null>(null);

  // Create / Setup Modal
  const [setupSite, setSetupSite] = useState<SiteMasterItem | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [form, setForm] = useState({
    client_id: "",
    state_site_id: "",
    name: "",
    address: "",
    lat: "",
    lng: "",
    alt: "",
    radius_m: "100",
    geofence_mode: "FLAG" as "OFF" | "FLAG" | "BLOCK",
    supervisor_id: "",
    status: "DRAFT" as "DRAFT" | "ACTIVE",
    punch_go_live_date: "",
  });
  const [sitePositions, setSitePositions] = useState<Array<{ position_id: string; headcount_required: number }>>([]);
  const [newPositionName, setNewPositionName] = useState("");
  const [creatingPosition, setCreatingPosition] = useState(false);

  // Backfill dry-run & review queue
  const [backfillOpen, setBackfillOpen] = useState(false);
  const [backfillResult, setBackfillResult] = useState<BackfillDryRunResult | null>(null);
  const [reviewItems, setReviewItems] = useState<ReviewQueueItem[]>([]);
  const [runningBackfill, setRunningBackfill] = useState(false);

  // Merge sites modal
  const [mergeOpen, setMergeOpen] = useState(false);
  const [mergeSourceId, setMergeSourceId] = useState("");
  const [mergeTargetId, setMergeTargetId] = useState("");
  const [mergeReason, setMergeReason] = useState("");
  const [merging, setMerging] = useState(false);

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
    } else if (!authLoading && user && !isAdmin && !canAccessModule("sites")) {
      router.replace("/resume-desk");
    }
  }, [authLoading, user, isAdmin, canAccessModule, router]);

  const loadData = useCallback(async (forceRefresh = false) => {
    if (!session?.access_token) return;
    const params = new URLSearchParams();
    if (clientFilter) params.set("client_id", clientFilter);
    if (statusFilter !== "all") params.set("status_filter", statusFilter);
    if (search.trim()) params.set("search", search.trim());

    const cacheKey = `sites:${user?.id || "anon"}:${params.toString()}`;
    const cached = !forceRefresh
      ? getPageCache<{
          sites: SiteMasterItem[];
          clients: MetaClient[];
          states: MetaState[];
          supervisors: MetaSupervisor[];
          positions: MetaPosition[];
        }>(cacheKey)
      : null;

    if (cached) {
      setSites(cached.data.sites);
      setClients(cached.data.clients);
      setStates(cached.data.states);
      setSupervisors(cached.data.supervisors);
      setPositions(cached.data.positions);
      setLoading(false);
      if (cached.isFresh) return;
    } else {
      setLoading(true);
    }

    try {
      const [sitesRes, metaRes] = await Promise.all([
        fetch(`/api/sites?${params.toString()}`, { headers: authHeaders() }),
        fetch("/api/sites/meta", { headers: authHeaders() }),
      ]);
      let nextSites = cached?.data.sites || [];
      let nextClients = cached?.data.clients || [];
      let nextStates = cached?.data.states || [];
      let nextSupervisors = cached?.data.supervisors || [];
      let nextPositions = cached?.data.positions || [];

      if (sitesRes.ok) {
        const d = await sitesRes.json();
        nextSites = d.sites || [];
        setSites(nextSites);
      }
      if (metaRes.ok) {
        const m = await metaRes.json();
        nextClients = m.clients || [];
        nextStates = m.states || [];
        nextSupervisors = m.supervisors || [];
        nextPositions = m.positions || [];
        setClients(nextClients);
        setStates(nextStates);
        setSupervisors(nextSupervisors);
        setPositions(nextPositions);
      }
      if (sitesRes.ok || metaRes.ok) {
        setPageCache(cacheKey, {
          sites: nextSites,
          clients: nextClients,
          states: nextStates,
          supervisors: nextSupervisors,
          positions: nextPositions,
        });
      }
    } finally {
      setLoading(false);
    }
  }, [session?.access_token, user?.id, authHeaders, clientFilter, statusFilter, search]);

  useEffect(() => {
    if (session?.access_token) {
      loadData();
    }
  }, [session?.access_token, loadData]);

  const openSetup = (s: SiteMasterItem) => {
    setSetupSite(s);
    setCreateOpen(false);
    setForm({
      client_id: s.client_id,
      state_site_id: s.state_site_id,
      name: s.name,
      address: s.address,
      lat: s.lat != null ? String(s.lat) : "",
      lng: s.lng != null ? String(s.lng) : "",
      alt: s.alt != null ? String(s.alt) : "",
      radius_m: String(s.radius_m ?? 100),
      geofence_mode: s.geofence_mode || "FLAG",
      supervisor_id: s.supervisor_id || "",
      status: s.status,
      punch_go_live_date: s.punch_go_live_date || "",
    });
    setSitePositions(
      (s.positions || []).map((p) => ({
        position_id: p.position_id,
        headcount_required: Number(p.headcount_required ?? 1),
      }))
    );
    setNewPositionName("");
  };

  const openCreate = () => {
    const firstClient = clients[0]?.id || "";
    const firstState = states.find((st) => st.client_id === firstClient)?.id || "";
    setSetupSite(null);
    setCreateOpen(true);
    setForm({
      client_id: firstClient,
      state_site_id: firstState,
      name: "",
      address: "",
      lat: "",
      lng: "",
      alt: "",
      radius_m: "100",
      geofence_mode: "FLAG",
      supervisor_id: "",
      status: "DRAFT",
      punch_go_live_date: "",
    });
    setSitePositions([]);
    setNewPositionName("");
  };

  const handleCreateInlinePosition = async () => {
    const trimmed = newPositionName.trim();
    if (trimmed.length < 2) {
      setBannerError("Position name must be at least 2 characters.");
      return;
    }
    setCreatingPosition(true);
    setBannerError(null);
    try {
      const code = trimmed.replace(/[^a-zA-Z0-9]+/g, "_").toUpperCase().slice(0, 24) || "POS";
      const res = await fetch("/api/sites/positions", {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          client_id: form.client_id || null,
          code,
          name: trimmed,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(typeof data.detail === "string" ? data.detail : "Failed to create position");
      }
      if (data.position) {
        setPositions((prev) => [...prev, data.position]);
        setSitePositions((prev) => [...prev, { position_id: data.position.id, headcount_required: 1 }]);
        setNewPositionName("");
      }
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Failed to create position");
    } finally {
      setCreatingPosition(false);
    }
  };

  const handleSaveSite = async (e: React.FormEvent, activate = false) => {
    e.preventDefault();
    setBannerError(null);
    setBannerSuccess(null);
    const targetStatus = activate ? "ACTIVE" : form.status;
    if (!form.client_id) {
      setBannerError("Please select a Client.");
      return;
    }
    if (!form.state_site_id) {
      setBannerError("Please select a State.");
      return;
    }
    if (form.name.trim().length < 2) {
      setBannerError("Site Name must be at least 2 characters.");
      return;
    }
    if (form.address.trim().length < 3) {
      setBannerError("Address must be at least 3 characters.");
      return;
    }
    try {
      const payload = {
        client_id: form.client_id,
        state_site_id: form.state_site_id,
        name: form.name.trim(),
        address: form.address.trim(),
        lat: form.lat !== "" ? Number(form.lat) : null,
        lng: form.lng !== "" ? Number(form.lng) : null,
        alt: form.alt !== "" ? Number(form.alt) : null,
        radius_m: Number(form.radius_m || 100),
        geofence_mode: form.geofence_mode,
        supervisor_id: form.supervisor_id || null,
        status: targetStatus,
        punch_go_live_date: form.punch_go_live_date || null,
        ignore_warnings: true,
      };
      const url = setupSite ? `/api/sites/${setupSite.id}` : "/api/sites";
      const method = setupSite ? "PATCH" : "POST";
      const res = await fetch(url, {
        method,
        headers: authHeaders(),
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const msg = Array.isArray(data.detail)
          ? data.detail
              .map((d: { loc?: Array<string | number>; msg?: string }) =>
                `${(d.loc || []).slice(-1)[0] || "field"}: ${d.msg || "invalid"}`
              )
              .join(", ")
          : typeof data.detail === "string"
          ? data.detail
          : data.detail?.message || "Failed to save site";
        throw new Error(msg);
      }
      const savedSiteId = setupSite?.id || data.site?.id;
      const cleanPositions = sitePositions.filter((p) => p.position_id && p.headcount_required >= 0);
      if (savedSiteId && (cleanPositions.length > 0 || setupSite)) {
        const posRes = await fetch(`/api/sites/${savedSiteId}/positions`, {
          method: "PUT",
          headers: authHeaders(),
          body: JSON.stringify({ positions: cleanPositions }),
        });
        if (!posRes.ok) {
          const posData = await posRes.json().catch(() => ({}));
          throw new Error(
            typeof posData.detail === "string" ? posData.detail : "Site saved, but failed to save position vacancies"
          );
        }
      }
      setSetupSite(null);
      setCreateOpen(false);
      setBannerSuccess(activate ? "Site activated." : "Site saved.");
      loadData();
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Failed to save site");
    }
  };

  const runBackfill = async (dryRun: boolean) => {
    setRunningBackfill(true);
    setBannerError(null);
    try {
      const res = await fetch("/api/sites/backfill", {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({ dry_run: dryRun }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Backfill failed");
      setBackfillResult(data);
      if (!dryRun) {
        setBannerSuccess("Backfill applied successfully.");
        loadData();
      }
      const revRes = await fetch("/api/sites/backfill-review", { headers: authHeaders() });
      if (revRes.ok) {
        const revData = await revRes.json();
        setReviewItems(revData.items || []);
      }
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Backfill error");
    } finally {
      setRunningBackfill(false);
    }
  };

  const handleMergeSites = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!mergeSourceId || !mergeTargetId || mergeSourceId === mergeTargetId) {
      setBannerError("Select two different sites to merge.");
      return;
    }
    setMerging(true);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const res = await fetch("/api/sites/merge", {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          source_site_id: mergeSourceId,
          target_site_id: mergeTargetId,
          reason: mergeReason.trim() || "Manual duplicate site merge",
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Merge failed");
      setMergeOpen(false);
      setMergeSourceId("");
      setMergeTargetId("");
      setMergeReason("");
      setBannerSuccess(
        `Merged site: moved ${data.moved_offers} offers, ${data.moved_assignments} assignments, ${data.moved_attendance} attendance records.`
      );
      loadData();
    } catch (err: unknown) {
      setBannerError(err instanceof Error ? err.message : "Merge failed");
    } finally {
      setMerging(false);
    }
  };

  if (authLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 text-sm text-slate-500">
        Loading site master...
      </div>
    );
  }

  return (
    <div className="min-h-screen flex flex-col bg-slate-50 text-slate-900">
      <AppHeader activeNav="sites" />

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6 space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div>
            <h1 className="text-xl font-bold tracking-tight">Site Master & Setup</h1>
            
          </div>
          {isAdmin && (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setMergeOpen(true)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-slate-200 bg-white text-xs font-medium hover:bg-slate-50 cursor-pointer"
              >
                Merge Sites
              </button>
              <button
                type="button"
                onClick={() => {
                  setBackfillOpen(true);
                  runBackfill(true);
                }}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-slate-200 bg-white text-xs font-medium hover:bg-slate-50 cursor-pointer"
              >
                <Database className="w-3.5 h-3.5" />
                Backfill Offers (Dry Run)
              </button>
              <button
                type="button"
                onClick={openCreate}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-slate-900 text-white text-xs font-medium hover:bg-slate-800 cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" />
                Add Site
              </button>
            </div>
          )}
        </div>

        {bannerError && (
          <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs flex justify-between">
            <span>{bannerError}</span>
            <button type="button" onClick={() => setBannerError(null)}>
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}
        {bannerSuccess && (
          <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-700 text-xs flex justify-between">
            <span>{bannerSuccess}</span>
            <button type="button" onClick={() => setBannerSuccess(null)}>
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        <div className="bg-white border border-slate-200 rounded-lg p-3 flex flex-wrap items-center gap-2.5 text-xs">
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search site name, code, address..."
            className="flex-1 min-w-[200px] px-3 py-1.5 border border-slate-200 rounded-md"
          />
          <select
            value={clientFilter}
            onChange={(e) => setClientFilter(e.target.value)}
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
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
          >
            <option value="all">All Statuses</option>
            <option value="DRAFT">DRAFT (Setup pending)</option>
            <option value="ACTIVE">ACTIVE</option>
          </select>
          <div className="relative group">
            <button
              type="button"
              onClick={() => loadData(true)}
              aria-label="Refresh Sites"
              title="Refresh Sites"
              className="p-2 rounded-md border border-slate-200 hover:bg-slate-50 cursor-pointer"
            >
              <RefreshCw className="w-3.5 h-3.5" />
            </button>
            <span className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity absolute right-0 top-full mt-1.5 whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-[11px] font-medium text-white shadow-md z-20">
              Refresh
            </span>
          </div>
        </div>

        <div className="bg-white border border-slate-200 rounded-lg overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="bg-slate-50 border-b border-slate-200 text-[11px] font-semibold text-slate-500 uppercase">
                  <th className="py-2.5 px-3">Site</th>
                  <th className="py-2.5 px-3">Client / State</th>
                  <th className="py-2.5 px-3">Address</th>
                  <th className="py-2.5 px-3">Pin / Radius / Mode</th>
                  <th className="py-2.5 px-3">Supervisor</th>
                  <th className="py-2.5 px-3">Employees</th>
                  <th className="py-2.5 px-3">Status</th>
                  <th className="py-2.5 px-3 text-right">Setup</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {loading ? (
                  <tr>
                    <td colSpan={8} className="py-8 text-center text-slate-400">
                      Loading sites...
                    </td>
                  </tr>
                ) : sites.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="py-8 text-center text-slate-400">
                      No sites found. Create one or run Backfill from existing offer letters.
                    </td>
                  </tr>
                ) : (
                  sites.map((s) => (
                    <tr key={s.id} className="hover:bg-slate-50/70">
                      <td className="py-2.5 px-3">
                        <div className="font-semibold text-slate-900">{s.name}</div>
                        <div className="text-[11px] text-slate-500">{s.code}</div>
                      </td>
                      <td className="py-2.5 px-3">
                        <div>{s.client_name}</div>
                        <div className="text-[11px] text-slate-500">{s.state}</div>
                      </td>
                      <td className="py-2.5 px-3 max-w-xs truncate text-slate-600">{s.address}</td>
                      <td className="py-2.5 px-3 whitespace-nowrap">
                        <div>
                          {s.lat != null && s.lng != null ? `${s.lat}, ${s.lng}` : "No pin"}
                          {s.alt != null ? ` · ${s.alt}m` : ""}
                        </div>
                        <div className="text-[11px] text-slate-500">
                          {s.radius_m}m · {s.geofence_mode}
                        </div>
                      </td>
                      <td className="py-2.5 px-3 text-slate-600">{s.supervisor_name || "Unassigned"}</td>
                      <td className="py-2.5 px-3 font-medium">{s.assigned_employee_count}</td>
                      <td className="py-2.5 px-3">
                        {s.status === "ACTIVE" ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200 text-[11px] font-medium">
                            <CheckCircle2 className="w-3 h-3" />
                            ACTIVE
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-amber-50 text-amber-700 border border-amber-200 text-[11px] font-medium">
                            <AlertTriangle className="w-3 h-3" />
                            Setup pending
                          </span>
                        )}
                      </td>
                      <td className="py-2.5 px-3 text-right">
                        {isAdmin && (
                          <button
                            type="button"
                            onClick={() => openSetup(s)}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-slate-200 bg-white hover:bg-slate-50 text-[11px] font-medium cursor-pointer"
                          >
                            <SlidersHorizontal className="w-3 h-3" />
                            Setup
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
      </main>

      {/* Site Setup / Create Modal with Radius Circle Preview */}
      {(setupSite || createOpen) && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4">
          <form
            onSubmit={(e) => handleSaveSite(e, false)}
            className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-lg max-h-[90vh] overflow-y-auto p-5 space-y-4 text-xs"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">
                {setupSite ? `Site Setup · ${setupSite.name}` : "Add New Attendance Site"}
              </h3>
              <button
                type="button"
                onClick={() => {
                  setSetupSite(null);
                  setCreateOpen(false);
                }}
              >
                <X className="w-4 h-4 text-slate-400" />
              </button>
            </div>
            <div className="grid grid-cols-2 gap-3">
              {!setupSite && (
                <>
                  <div>
                    <label className="block text-slate-600 mb-1">
                      Client <span className="text-rose-600">*</span>
                    </label>
                    <select
                      required
                      value={form.client_id}
                      onChange={(e) => {
                        const cid = e.target.value;
                        const st = states.find((x) => x.client_id === cid)?.id || "";
                        setForm({ ...form, client_id: cid, state_site_id: st });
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
                    <label className="block text-slate-600 mb-1">
                      State <span className="text-rose-600">*</span>
                    </label>
                    <select
                      required
                      value={form.state_site_id}
                      onChange={(e) => setForm({ ...form, state_site_id: e.target.value })}
                      className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                    >
                      <option value="">Select State...</option>
                      {states
                        .filter((st) => st.client_id === form.client_id)
                        .map((st) => (
                          <option key={st.id} value={st.id}>
                            {st.site_name}
                          </option>
                        ))}
                    </select>
                  </div>
                </>
              )}
              <div className="col-span-2">
                <label className="block text-slate-600 mb-1">
                  Site Name <span className="text-rose-600">*</span>
                </label>
                <input
                  required
                  type="text"
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div className="col-span-2">
                <label className="block text-slate-600 mb-1">
                  Address <span className="text-rose-600">*</span>
                </label>
                <input
                  required
                  type="text"
                  value={form.address}
                  onChange={(e) => setForm({ ...form, address: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Latitude</label>
                <input
                  type="number"
                  step="any"
                  value={form.lat}
                  onChange={(e) => setForm({ ...form, lat: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Longitude</label>
                <input
                  type="number"
                  step="any"
                  value={form.lng}
                  onChange={(e) => setForm({ ...form, lng: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Altitude (m)</label>
                <input
                  type="number"
                  step="any"
                  value={form.alt}
                  onChange={(e) => setForm({ ...form, alt: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Radius (m)</label>
                <input
                  type="number"
                  value={form.radius_m}
                  onChange={(e) => setForm({ ...form, radius_m: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Geofence Mode</label>
                <select
                  value={form.geofence_mode}
                  onChange={(e) =>
                    setForm({ ...form, geofence_mode: e.target.value as "OFF" | "FLAG" | "BLOCK" })
                  }
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="FLAG">FLAG (Default)</option>
                  <option value="OFF">OFF</option>
                  <option value="BLOCK">BLOCK</option>
                </select>
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Supervisor</label>
                <select
                  value={form.supervisor_id}
                  onChange={(e) => setForm({ ...form, supervisor_id: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="">Unassigned</option>
                  {supervisors.map((sup) => (
                    <option key={sup.id} value={sup.id}>
                      {sup.full_name || sup.email}
                    </option>
                  ))}
                </select>
              </div>
              <div className="col-span-2">
                <label className="block text-slate-600 mb-1">
                  Punch Go-Live Date (Auto-Absent &amp; Streaks start from)
                </label>
                <input
                  type="date"
                  value={form.punch_go_live_date}
                  onChange={(e) => setForm({ ...form, punch_go_live_date: e.target.value })}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
            </div>

            {/* Position Vacancies (Required Headcount) */}
            <div className="p-3 rounded-lg bg-slate-50 border border-slate-200 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-800">Position Vacancies (Required Headcount)</span>
                <button
                  type="button"
                  onClick={() => {
                    const available = positions.filter(
                      (p) =>
                        (!p.client_id || p.client_id === form.client_id) &&
                        !sitePositions.some((sp) => sp.position_id === p.id)
                    );
                    const nextPosId = available[0]?.id || "";
                    setSitePositions((prev) => [...prev, { position_id: nextPosId, headcount_required: 1 }]);
                  }}
                  className="inline-flex items-center gap-1 px-2 py-1 rounded bg-white border border-slate-200 hover:bg-slate-100 text-slate-700 font-medium cursor-pointer"
                >
                  <Plus className="w-3 h-3" /> Add Position
                </button>
              </div>

              {sitePositions.length > 0 ? (
                <div className="space-y-2">
                  {sitePositions.map((sp, idx) => (
                    <div key={`${sp.position_id}-${idx}`} className="flex items-center gap-2">
                      <select
                        value={sp.position_id}
                        onChange={(e) => {
                          const val = e.target.value;
                          setSitePositions((prev) =>
                            prev.map((row, i) => (i === idx ? { ...row, position_id: val } : row))
                          );
                        }}
                        className="flex-1 px-2.5 py-1.5 border border-slate-200 rounded-md bg-white text-slate-800"
                      >
                        <option value="">Select Position...</option>
                        {positions
                          .filter((p) => !p.client_id || p.client_id === form.client_id)
                          .map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.name}
                            </option>
                          ))}
                      </select>
                      <input
                        type="number"
                        min={0}
                        value={sp.headcount_required}
                        onChange={(e) => {
                          const cnt = Math.max(0, Number(e.target.value || 0));
                          setSitePositions((prev) =>
                            prev.map((row, i) => (i === idx ? { ...row, headcount_required: cnt } : row))
                          );
                        }}
                        title="Required headcount"
                        className="w-20 px-2.5 py-1.5 border border-slate-200 rounded-md bg-white text-right text-slate-800"
                      />
                      <button
                        type="button"
                        onClick={() => setSitePositions((prev) => prev.filter((_, i) => i !== idx))}
                        className="p-1.5 text-slate-400 hover:text-rose-600 cursor-pointer"
                        title="Remove position"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="text-[11px] text-slate-500">
                  No position vacancies added yet. Click &quot;+ Add Position&quot; to set required headcount.
                </div>
              )}

              <div className="flex items-center gap-2 pt-1 border-t border-slate-200/70">
                <input
                  type="text"
                  value={newPositionName}
                  onChange={(e) => setNewPositionName(e.target.value)}
                  placeholder="New position name (e.g. Supervisor)"
                  className="flex-1 px-2.5 py-1 border border-slate-200 rounded-md bg-white text-[11px]"
                />
                <button
                  type="button"
                  disabled={creatingPosition || !newPositionName.trim()}
                  onClick={handleCreateInlinePosition}
                  className="px-2.5 py-1 rounded-md bg-slate-800 text-white text-[11px] font-medium disabled:opacity-50 cursor-pointer"
                >
                  {creatingPosition ? "Adding..." : "+ Create Position"}
                </button>
              </div>
            </div>

            {/* Visual Geofence Radius Circle Preview */}
            <div className="p-3 rounded-lg bg-slate-50 border border-slate-200 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <MapPin className="w-4 h-4 text-slate-700" />
                <div>
                  <div className="font-medium text-slate-800">
                    Pin: {form.lat && form.lng ? `${form.lat}, ${form.lng}` : "Not pinned"}
                  </div>
                  <div className="text-[11px] text-slate-500">
                    Radius circle: {form.radius_m || 100}m · Mode: {form.geofence_mode}
                  </div>
                </div>
              </div>
              <div className="w-12 h-12 rounded-full border-2 border-dashed border-emerald-500 bg-emerald-50/60 flex items-center justify-center">
                <div className="w-2.5 h-2.5 rounded-full bg-emerald-600" />
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => {
                  setSetupSite(null);
                  setCreateOpen(false);
                }}
                className="px-3 py-1.5 rounded-md border border-slate-200 font-medium"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-3 py-1.5 rounded-md border border-slate-300 bg-white font-medium cursor-pointer"
              >
                Save as {form.status}
              </button>
              <button
                type="button"
                onClick={(e) => handleSaveSite(e, true)}
                className="px-3.5 py-1.5 rounded-md bg-emerald-700 text-white font-medium cursor-pointer"
              >
                Save & Activate
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Backfill Dry Run & Review Queue Modal */}
      {backfillOpen && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-2xl p-5 space-y-4 text-xs max-h-[85vh] overflow-y-auto">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">Offer Address Backfill (Dry Run Preview)</h3>
              <button type="button" onClick={() => setBackfillOpen(false)}>
                <X className="w-4 h-4 text-slate-400" />
              </button>
            </div>
            {runningBackfill ? (
              <div className="py-6 text-center text-slate-400">Scanning offers & assignments...</div>
            ) : backfillResult ? (
              <div className="space-y-3">
                <div className="grid grid-cols-3 gap-2">
                  <div className="p-2.5 rounded bg-emerald-50 border border-emerald-200">
                    <div className="text-[11px] text-emerald-700">Exact Matches</div>
                    <div className="text-lg font-bold text-emerald-900">
                      {backfillResult.summary.matched_count}
                    </div>
                  </div>
                  <div className="p-2.5 rounded bg-sky-50 border border-sky-200">
                    <div className="text-[11px] text-sky-700">New DRAFT Sites</div>
                    <div className="text-lg font-bold text-sky-900">
                      {backfillResult.summary.new_draft_sites_count}
                    </div>
                  </div>
                  <div className="p-2.5 rounded bg-amber-50 border border-amber-200">
                    <div className="text-[11px] text-amber-700">Unclear (Review Queue)</div>
                    <div className="text-lg font-bold text-amber-900">
                      {backfillResult.summary.review_queue_count}
                    </div>
                  </div>
                </div>
                {backfillResult.new_drafts.length > 0 && (
                  <div className="border border-slate-200 rounded p-2.5 space-y-1">
                    <div className="font-semibold text-slate-700">New DRAFT Sites to Create:</div>
                    {backfillResult.new_drafts.map((d, idx) => (
                      <div key={idx} className="text-slate-600 truncate">
                        • {d.client_name} ({d.state}): {d.address}
                      </div>
                    ))}
                  </div>
                )}
                {reviewItems.length > 0 && (
                  <div className="border border-amber-200 rounded p-2.5 space-y-1">
                    <div className="font-semibold text-amber-800">
                      Pending Review Queue ({reviewItems.length}):
                    </div>
                    {reviewItems.map((ri) => (
                      <div key={ri.id} className="text-slate-600 truncate">
                        • [{ri.source_type}] {ri.raw_address}
                      </div>
                    ))}
                  </div>
                )}
                <div className="flex justify-end gap-2 pt-2">
                  <button
                    type="button"
                    onClick={() => setBackfillOpen(false)}
                    className="px-3 py-1.5 rounded-md border border-slate-200 font-medium"
                  >
                    Close
                  </button>
                  {backfillResult.dry_run && (
                    <button
                      type="button"
                      onClick={() => runBackfill(false)}
                      className="px-3.5 py-1.5 rounded-md bg-slate-900 text-white font-medium cursor-pointer"
                    >
                      Apply Backfill Now
                    </button>
                  )}
                </div>
              </div>
            ) : null}
          </div>
        </div>
      )}

      {/* Merge Sites Modal */}
      {mergeOpen && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4">
          <form
            onSubmit={handleMergeSites}
            className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-md p-5 space-y-4 text-xs"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">Merge Duplicate Sites</h3>
              <button type="button" onClick={() => setMergeOpen(false)}>
                <X className="w-4 h-4 text-slate-400" />
              </button>
            </div>
            <p className="text-slate-500">
              Moves all offers, employee assignments, and attendance records from the duplicate site to the target site and records an audit entry.
            </p>
            <div className="space-y-3">
              <div>
                <label className="block text-slate-600 mb-1">Duplicate Site (From) *</label>
                <select
                  required
                  value={mergeSourceId}
                  onChange={(e) => setMergeSourceId(e.target.value)}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="">Select duplicate site...</option>
                  {sites.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} ({s.client_name}) — {s.address}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Keep Site (To) *</label>
                <select
                  required
                  value={mergeTargetId}
                  onChange={(e) => setMergeTargetId(e.target.value)}
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                >
                  <option value="">Select target site...</option>
                  {sites
                    .filter((s) => s.id !== mergeSourceId)
                    .map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name} ({s.client_name}) — {s.address}
                      </option>
                    ))}
                </select>
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Reason</label>
                <input
                  type="text"
                  value={mergeReason}
                  onChange={(e) => setMergeReason(e.target.value)}
                  placeholder="e.g. Duplicate address (altf vs altf coworking)"
                  className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setMergeOpen(false)}
                className="px-3 py-1.5 rounded-md border border-slate-200 font-medium"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={merging}
                className="px-3.5 py-1.5 rounded-md bg-slate-900 text-white font-medium cursor-pointer"
              >
                {merging ? "Merging..." : "Merge Sites"}
              </button>
            </div>
          </form>
        </div>
      )}

      <AppFooter />
    </div>
  );
}
