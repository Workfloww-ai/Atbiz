"use client";

import React, { useState, useEffect, useMemo } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import {
  Users,
  UserPlus,
  ShieldCheck,
  Building2,
  Search,
  RefreshCw,
  Edit3,
  Copy,
  Check,
  AlertCircle,
  CheckCircle2,
  Lock,
  LogOut,
  KeyRound,
  ArrowLeft,
  ChevronDown,
  Mail,
  Phone,
  Briefcase,
  Layers,
  X,
  Filter,
} from "lucide-react";

interface TeamMember {
  id: string;
  email: string;
  full_name: string;
  phone?: string;
  account_tier: "developer" | "tenant_super_admin" | "tenant_admin" | "tenant_user";
  role_name?: string;
  tenant_name?: string;
  status: string;
  must_change_password: boolean;
  created_at: string;
  assigned_clients?: { id: string; name: string }[];
  assigned_modules?: string[];
}

interface ClientOption {
  id: string;
  name: string;
}

const AVAILABLE_MODULES = [
  { id: "resume_desk", name: "Resume Desk", desc: "Resume intake, search & digital filters" },
  { id: "pipeline", name: "Pipeline", desc: "Recruitment stages & Kanban board" },
  { id: "offers", name: "Offer Management", desc: "Offer templates, PDF generation & dispatch" },
  { id: "attendance", name: "Attendance", desc: "Shift logs, biometrics & site muster" },
  { id: "onboarding", name: "Onboarding", desc: "Offer acceptance & document verification" },
  { id: "employees", name: "Employees", desc: "Active workforce & site allocations" },
  { id: "mis", name: "MIS & Reports", desc: "Analytics & operational reporting" },
];

export default function TeamPage() {
  const router = useRouter();
  const {
    user,
    session,
    profile,
    loading: authLoading,
    isAdmin,
    isSuperAdmin,
    isDeveloper,
    logout,
    refreshProfile,
  } = useAuth();

  // Navigation & UI State
  const [activeTab, setActiveTab] = useState<"roster" | "invite">("roster");
  const [searchQuery, setSearchQuery] = useState("");
  const [tierFilter, setTierFilter] = useState<string>("all");
  const [userDropdownOpen, setUserDropdownOpen] = useState(false);

  // Team Members State
  const [members, setMembers] = useState<TeamMember[]>([]);
  const [loadingMembers, setLoadingMembers] = useState(true);
  const [clients, setClients] = useState<ClientOption[]>([]);
  const [tenants, setTenants] = useState<{ id: string; name: string }[]>([]);

  // Invite Form State
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [accountTier, setAccountTier] = useState<string>("tenant_user");
  const [roleName, setRoleName] = useState("Recruiter");
  const [selectedClients, setSelectedClients] = useState<string[]>([]);
  const [selectedModules, setSelectedModules] = useState<string[]>(["resume_desk", "pipeline"]);
  const [selectedTenantId, setSelectedTenantId] = useState<string>("");
  const [submittingInvite, setSubmittingInvite] = useState(false);
  const [inviteError, setInviteError] = useState<string | null>(null);

  // Success state after inviting
  const [createdResult, setCreatedResult] = useState<{
    email: string;
    temporaryPassword: string;
    modules: string[];
  } | null>(null);
  const [copied, setCopied] = useState(false);

  // Edit Permissions State
  const [editingMember, setEditingMember] = useState<TeamMember | null>(null);
  const [editAccountTier, setEditAccountTier] = useState<string>("tenant_user");
  const [editRoleName, setEditRoleName] = useState<string>("Team Member");
  const [editSelectedClients, setEditSelectedClients] = useState<string[]>([]);
  const [editSelectedModules, setEditSelectedModules] = useState<string[]>([]);
  const [editSubmitting, setEditSubmitting] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [editSuccess, setEditSuccess] = useState<string | null>(null);

  // Route protection
  useEffect(() => {
    if (!authLoading && !user) {
      router.push("/login");
    }
  }, [authLoading, user, router]);

  // Fetch Team Members
  const fetchMembers = async () => {
    if (!session?.access_token) return;
    setLoadingMembers(true);
    try {
      const res = await fetch("/api/users", {
        headers: { Authorization: `Bearer ${session.access_token}` },
      });
      if (res.ok) {
        const data = await res.json();
        setMembers(data.users || []);
      }
    } catch (e) {
      console.error("Failed to fetch team members:", e);
    } finally {
      setLoadingMembers(false);
    }
  };

  // Fetch Client Tree
  const fetchClients = async () => {
    try {
      const headers: Record<string, string> = {};
      if (session?.access_token) {
        headers["Authorization"] = `Bearer ${session.access_token}`;
      }
      const res = await fetch("/api/candidates/meta/tree", { headers });
      if (res.ok) {
        const data = await res.json();
        const tree = data.tree || [];
        setClients(tree.map((c: any) => ({ id: c.id, name: c.name })));
      }
    } catch (e) {
      console.error("Failed to fetch client list:", e);
    }
  };

  // Fetch Tenants (For Developers)
  const fetchTenants = async () => {
    if (!session?.access_token || !isDeveloper) return;
    try {
      const res = await fetch("/api/users/tenants", {
        headers: { Authorization: `Bearer ${session.access_token}` },
      });
      if (res.ok) {
        const data = await res.json();
        setTenants(data.tenants || []);
        if (data.tenants?.length > 0 && !selectedTenantId) {
          setSelectedTenantId(data.tenants[0].id);
        }
      }
    } catch (e) {
      console.error("Failed to fetch tenants:", e);
    }
  };

  useEffect(() => {
    if (session?.access_token) {
      fetchMembers();
      fetchClients();
      if (isDeveloper) fetchTenants();
    }
  }, [session?.access_token, isDeveloper]);

  // Filtered members list
  const filteredMembers = useMemo(() => {
    return members.filter((m) => {
      const q = searchQuery.toLowerCase().trim();
      const matchQuery =
        !q ||
        m.full_name?.toLowerCase().includes(q) ||
        m.email?.toLowerCase().includes(q) ||
        m.role_name?.toLowerCase().includes(q);

      const matchTier =
        tierFilter === "all" ||
        (tierFilter === "admin" && (m.account_tier === "tenant_admin" || m.account_tier === "tenant_super_admin")) ||
        (tierFilter === "user" && m.account_tier === "tenant_user") ||
        (tierFilter === "developer" && m.account_tier === "developer");

      return matchQuery && matchTier;
    });
  }, [members, searchQuery, tierFilter]);

  // Summary Metrics
  const stats = useMemo(() => {
    const total = members.length;
    const admins = members.filter(
      (m) => m.account_tier === "tenant_admin" || m.account_tier === "tenant_super_admin" || m.account_tier === "developer"
    ).length;
    const standardUsers = members.filter((m) => m.account_tier === "tenant_user").length;
    const pendingActivation = members.filter((m) => m.must_change_password).length;
    return { total, admins, standardUsers, pendingActivation };
  }, [members]);

  // Handle Start Edit
  const handleStartEdit = (m: TeamMember) => {
    setEditingMember(m);
    setEditAccountTier(m.account_tier || "tenant_user");
    setEditRoleName(m.role_name || "Team Member");
    setEditSelectedClients((m.assigned_clients || []).map((c) => c.id));
    setEditSelectedModules(m.assigned_modules || []);
    setEditError(null);
    setEditSuccess(null);
  };

  const toggleEditModule = (modId: string) => {
    setEditSelectedModules((prev) =>
      prev.includes(modId) ? prev.filter((id) => id !== modId) : [...prev, modId]
    );
  };

  const toggleEditClient = (cid: string) => {
    setEditSelectedClients((prev) =>
      prev.includes(cid) ? prev.filter((id) => id !== cid) : [...prev, cid]
    );
  };

  const handleSavePermissions = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingMember || !session?.access_token) return;
    setEditSubmitting(true);
    setEditError(null);
    setEditSuccess(null);

    try {
      const res = await fetch(`/api/users/${editingMember.id}/permissions`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${session.access_token}`,
        },
        body: JSON.stringify({
          account_tier: editAccountTier,
          role_name: editRoleName.trim() || "Team Member",
          client_ids: editSelectedClients,
          modules: editSelectedModules,
        }),
      });

      const data = await res.json();
      if (!res.ok) {
        setEditError(data.detail || "Failed to update permissions.");
        setEditSubmitting(false);
        return;
      }

      setEditSuccess("Permissions updated successfully!");
      await fetchMembers();
      refreshProfile();
      setTimeout(() => {
        setEditingMember(null);
        setEditSuccess(null);
      }, 900);
    } catch (err: any) {
      setEditError(err.message || "An unexpected error occurred.");
    } finally {
      setEditSubmitting(false);
    }
  };

  // Toggle helpers for Invite Form
  const toggleInviteModule = (modId: string) => {
    setSelectedModules((prev) =>
      prev.includes(modId) ? prev.filter((id) => id !== modId) : [...prev, modId]
    );
  };

  const toggleInviteClient = (cid: string) => {
    setSelectedClients((prev) =>
      prev.includes(cid) ? prev.filter((id) => id !== cid) : [...prev, cid]
    );
  };

  // Handle Invite Submit
  const handleInviteUser = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session?.access_token) return;
    setInviteError(null);
    setSubmittingInvite(true);

    try {
      const res = await fetch("/api/users/invite", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${session.access_token}`,
        },
        body: JSON.stringify({
          email: email.trim().toLowerCase(),
          full_name: fullName.trim(),
          phone: phone.trim() || null,
          account_tier: accountTier,
          role_name: roleName.trim() || "Team Member",
          client_ids: selectedClients,
          modules: selectedModules,
          target_tenant_id: isDeveloper ? selectedTenantId || null : null,
        }),
      });

      const data = await res.json();

      if (!res.ok) {
        setInviteError(data.detail || "Failed to invite user.");
        setSubmittingInvite(false);
        return;
      }

      setCreatedResult({
        email: data.email,
        temporaryPassword: data.temporary_password,
        modules: data.modules || [],
      });

      // Reset form fields
      setFullName("");
      setEmail("");
      setPhone("");
      setRoleName("Recruiter");
      setSelectedClients([]);
      setSelectedModules(["resume_desk", "pipeline"]);
      fetchMembers();
    } catch (err: any) {
      setInviteError(err.message || "An unexpected error occurred.");
    } finally {
      setSubmittingInvite(false);
    }
  };

  // Format Tier Badge
  const formatTierBadge = (tier: string) => {
    switch (tier) {
      case "developer":
        return (
          <span className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-purple-50 text-purple-700 border border-purple-200">
            Developer
          </span>
        );
      case "tenant_super_admin":
        return (
          <span className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-rose-50 text-rose-700 border border-rose-200">
            Super Admin
          </span>
        );
      case "tenant_admin":
        return (
          <span className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-blue-50 text-blue-700 border border-blue-200">
            Admin (HR Ops)
          </span>
        );
      default:
        return (
          <span className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-medium bg-slate-100 text-slate-700 border border-slate-200">
            Standard User
          </span>
        );
    }
  };

  // Loading Screen
  if (authLoading) {
    return (
      <div className="flex h-screen w-full items-center justify-center bg-[#f8fafc]">
        <div className="flex flex-col items-center gap-3 text-center">
          <RefreshCw className="w-6 h-6 animate-spin text-slate-800" />
          <p className="text-xs font-semibold text-slate-700">Loading Team Workspace...</p>
        </div>
      </div>
    );
  }

  // Not Logged In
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

  // Access Guard: Only Admins / Developers
  if (!isAdmin) {
    return (
      <div className="min-h-screen bg-[#f8fafc] flex flex-col items-center justify-center p-4">
        <div className="max-w-md w-full bg-white border border-slate-200 rounded-xl p-8 text-center shadow-lg">
          <div className="w-12 h-12 rounded-xl bg-amber-50 border border-amber-200 flex items-center justify-center mx-auto mb-4 text-amber-600">
            <ShieldCheck className="w-6 h-6" />
          </div>
          <h2 className="text-base font-bold text-slate-900">Admin Permissions Required</h2>
          <p className="text-xs text-slate-600 mt-2 leading-relaxed">
            Team management and user account provisioning are restricted to Workspace Administrators and HR Operations Managers.
          </p>
          <div className="mt-6">
            <Link
              href="/resume-desk"
              className="inline-flex items-center gap-2 px-4 py-2 bg-slate-900 hover:bg-black text-white text-xs font-semibold rounded-lg transition"
            >
              <ArrowLeft className="w-4 h-4" />
              <span>Back to Workspace</span>
            </Link>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-[#f8fafc] text-slate-800 flex flex-col font-sans selection:bg-slate-900 selection:text-white">
      {/* Top Header */}
      <header className="w-full bg-white border-b border-slate-200 sticky top-0 z-30">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between">
          {/* Brand & Breadcrumbs */}
          <div className="flex items-center gap-4">
            <Link href="/" className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-lg bg-slate-900 flex items-center justify-center text-white shadow-xs">
                <Building2 className="w-4 h-4 text-white" />
              </div>
              <div className="hidden sm:block">
                <span className="font-bold text-sm text-slate-900 tracking-tight">Sparq</span>
              </div>
            </Link>

            <span className="text-slate-300">/</span>

            {/* Quick Links */}
            <nav className="flex items-center gap-1">
              <Link
                href="/resume-desk"
                className="px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900 hover:bg-slate-100 rounded-md transition"
              >
                Resume Desk
              </Link>
              <Link
                href="/offers"
                className="px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900 hover:bg-slate-100 rounded-md transition"
              >
                Offers
              </Link>
              <span className="px-2.5 py-1 text-xs font-semibold text-slate-900 bg-slate-100 rounded-md">
                Team Management
              </span>
            </nav>
          </div>

          {/* User Profile / Menu */}
          <div className="relative">
            <button
              type="button"
              onClick={() => setUserDropdownOpen((prev) => !prev)}
              className="flex items-center gap-2 px-2.5 py-1 rounded-md border border-slate-200 hover:bg-slate-50 transition cursor-pointer"
            >
              <div className="w-5 h-5 rounded-full bg-slate-900 text-white flex items-center justify-center font-medium text-[10px]">
                {profile?.full_name?.charAt(0).toUpperCase() || user.email?.charAt(0).toUpperCase() || "U"}
              </div>
              <span className="font-medium text-slate-700 text-xs hidden sm:inline max-w-[130px] truncate">
                {profile?.full_name || user.email?.split("@")[0]}
              </span>
              <ChevronDown className="w-3 h-3 text-slate-400" />
            </button>

            {userDropdownOpen && (
              <>
                <div className="fixed inset-0 z-30" onClick={() => setUserDropdownOpen(false)} />
                <div className="absolute right-0 mt-1.5 w-56 bg-white border border-slate-200 rounded-md shadow-lg py-1.5 z-40 text-xs animate-in fade-in zoom-in-95">
                  <div className="px-3 py-2 border-b border-slate-100">
                    <div className="font-semibold text-slate-900 truncate">{profile?.full_name || "User"}</div>
                    <div className="text-[11px] text-slate-400 truncate">{user.email}</div>
                    <div className="mt-1">
                      {formatTierBadge(profile?.account_tier || "tenant_user")}
                    </div>
                  </div>
                  <div className="pt-1">
                    <button
                      type="button"
                      onClick={async () => {
                        setUserDropdownOpen(false);
                        await logout();
                        router.push("/login");
                      }}
                      className="w-full text-left px-3 py-1.5 text-rose-600 hover:bg-rose-50 flex items-center gap-2 font-medium transition cursor-pointer"
                    >
                      <LogOut className="w-3.5 h-3.5" />
                      <span>Sign Out</span>
                    </button>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      </header>

      {/* Main Container */}
      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6 space-y-6">
        {/* Page Banner & Action */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 bg-white border border-slate-200 p-5 rounded-xl shadow-xs">
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-lg font-bold text-slate-900">Team & Workspace Access</h1>
              <span className="text-[11px] px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 font-medium border border-slate-200">
                Client: {profile?.tenant_name || "AT BiZ Workforce Solutions"}
              </span>
            </div>
            <p className="text-xs text-slate-500 mt-1">
              Invite team members, assign client portfolios, and manage system module permissions.
            </p>
          </div>

          <div className="flex items-center gap-2.5">
            <button
              onClick={() => {
                setActiveTab(activeTab === "roster" ? "invite" : "roster");
                setCreatedResult(null);
                setInviteError(null);
              }}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold bg-slate-900 hover:bg-black text-white rounded-lg transition shadow-xs cursor-pointer"
            >
              {activeTab === "roster" ? (
                <>
                  <UserPlus className="w-3.5 h-3.5" />
                  <span>Invite New Member</span>
                </>
              ) : (
                <>
                  <Users className="w-3.5 h-3.5" />
                  <span>View Team Roster</span>
                </>
              )}
            </button>
          </div>
        </div>

        {/* Stats Cards */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 sm:gap-4">
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">Total Members</div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{stats.total}</div>
            <div className="text-[10px] text-slate-400 mt-0.5">Active accounts in tenant</div>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">Admins / Ops</div>
            <div className="text-2xl font-bold text-blue-700 mt-1">{stats.admins}</div>
            <div className="text-[10px] text-slate-400 mt-0.5">Full or workspace admin</div>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">Standard Users</div>
            <div className="text-2xl font-bold text-slate-700 mt-1">{stats.standardUsers}</div>
            <div className="text-[10px] text-slate-400 mt-0.5">Scoped recruiters & staff</div>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">Pending Setup</div>
            <div className="text-2xl font-bold text-amber-600 mt-1">{stats.pendingActivation}</div>
            <div className="text-[10px] text-slate-400 mt-0.5">Awaiting 1st password change</div>
          </div>
        </div>

        {/* TAB 1: MEMBERS ROSTER */}
        {activeTab === "roster" && (
          <div className="bg-white border border-slate-200 rounded-xl shadow-xs overflow-hidden">
            {/* Table Filters & Toolbar */}
            <div className="p-4 border-b border-slate-200 flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 bg-slate-50/50">
              <div className="flex items-center gap-2 flex-1 max-w-md">
                <div className="relative flex-1">
                  <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search by name, email, or role..."
                    className="w-full pl-9 pr-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-slate-400"
                  />
                  {searchQuery && (
                    <button
                      onClick={() => setSearchQuery("")}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  )}
                </div>

                <select
                  value={tierFilter}
                  onChange={(e) => setTierFilter(e.target.value)}
                  className="px-2.5 py-1.5 text-xs bg-white border border-slate-200 rounded-lg text-slate-700 font-medium focus:outline-none"
                >
                  <option value="all">All Tiers</option>
                  <option value="admin">Admins Only</option>
                  <option value="user">Standard Users</option>
                  {isDeveloper && <option value="developer">Developers</option>}
                </select>
              </div>

              <div className="flex items-center justify-between sm:justify-end gap-2 text-xs">
                <span className="text-slate-500 font-medium">
                  Showing <strong>{filteredMembers.length}</strong> of {members.length} members
                </span>
                <button
                  onClick={fetchMembers}
                  className="p-1.5 text-slate-500 hover:text-slate-800 hover:bg-slate-200/60 rounded-md transition cursor-pointer"
                  title="Refresh Roster"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loadingMembers ? "animate-spin text-slate-900" : ""}`} />
                </button>
              </div>
            </div>

            {/* Table */}
            {loadingMembers ? (
              <div className="py-16 text-center text-xs text-slate-400">
                <RefreshCw className="w-5 h-5 animate-spin mx-auto text-slate-400 mb-2" />
                <span>Loading team roster...</span>
              </div>
            ) : filteredMembers.length === 0 ? (
              <div className="py-16 text-center text-xs text-slate-500">
                <p className="font-semibold text-slate-700 text-sm">No team members found</p>
                <p className="text-slate-400 mt-1">Try adjusting your search criteria or invite a new member.</p>
                <button
                  onClick={() => setActiveTab("invite")}
                  className="mt-4 px-3.5 py-1.5 text-xs font-semibold bg-slate-900 text-white rounded-lg hover:bg-black transition cursor-pointer"
                >
                  + Add Member
                </button>
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-[#f8fafc] border-b border-slate-200 text-slate-500 text-[11px] font-semibold uppercase tracking-wider">
                    <tr>
                      <th className="px-4 py-3">Member</th>
                      <th className="px-4 py-3">Role & Tier</th>
                      {isDeveloper && <th className="px-4 py-3">Tenant</th>}
                      <th className="px-4 py-3">Clients Scope</th>
                      <th className="px-4 py-3">Assigned Modules</th>
                      <th className="px-4 py-3">Status</th>
                      <th className="px-4 py-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {filteredMembers.map((m) => (
                      <tr key={m.id} className="hover:bg-slate-50/60 transition-colors">
                        {/* Member */}
                        <td className="px-4 py-3">
                          <div className="flex items-center gap-2.5">
                            <div className="w-7 h-7 rounded-full bg-slate-900 text-white flex items-center justify-center font-bold text-xs shrink-0">
                              {m.full_name?.charAt(0).toUpperCase() || m.email?.charAt(0).toUpperCase()}
                            </div>
                            <div>
                              <div className="font-semibold text-slate-900">{m.full_name}</div>
                              <div className="text-[11px] text-slate-400 flex items-center gap-1">
                                <Mail className="w-2.5 h-2.5 text-slate-400" />
                                <span>{m.email}</span>
                                {m.phone && (
                                  <>
                                    <span>•</span>
                                    <span>{m.phone}</span>
                                  </>
                                )}
                              </div>
                            </div>
                          </div>
                        </td>

                        {/* Role & Tier */}
                        <td className="px-4 py-3">
                          <div className="font-medium text-slate-800 text-xs">
                            {m.role_name || (m.account_tier === "developer" ? "System Developer" : "Team Member")}
                          </div>
                          <div className="mt-0.5">{formatTierBadge(m.account_tier)}</div>
                        </td>

                        {/* Tenant (Developer) */}
                        {isDeveloper && (
                          <td className="px-4 py-3">
                            <span className="text-[11px] text-slate-600 font-medium">
                              {m.tenant_name || (m.account_tier === "developer" ? "Global" : "Standard")}
                            </span>
                          </td>
                        )}

                        {/* Clients */}
                        <td className="px-4 py-3">
                          {m.account_tier === "tenant_super_admin" || m.account_tier === "developer" ? (
                            <span className="text-[11px] text-slate-600 font-medium">All Clients</span>
                          ) : m.assigned_clients && m.assigned_clients.length > 0 ? (
                            <div className="flex flex-wrap gap-1 max-w-[200px]">
                              {m.assigned_clients.map((c) => (
                                <span
                                  key={c.id}
                                  className="bg-slate-100 text-slate-700 border border-slate-200/70 px-1.5 py-0.5 rounded text-[10px]"
                                >
                                  {c.name}
                                </span>
                              ))}
                            </div>
                          ) : (
                            <span className="text-[11px] text-slate-400 italic">None assigned</span>
                          )}
                        </td>

                        {/* Modules */}
                        <td className="px-4 py-3">
                          {m.assigned_modules && m.assigned_modules.length > 0 ? (
                            <div className="flex flex-wrap gap-1 max-w-[180px]">
                              {m.assigned_modules.map((mod) => (
                                <span
                                  key={mod}
                                  className="bg-slate-100 text-slate-700 border border-slate-200/70 px-1.5 py-0.5 rounded text-[10px] capitalize"
                                >
                                  {mod.replace("_", " ")}
                                </span>
                              ))}
                            </div>
                          ) : (
                            <span className="text-[11px] text-slate-500 font-medium">All Modules</span>
                          )}
                        </td>

                        {/* Status */}
                        <td className="px-4 py-3">
                          {m.must_change_password ? (
                            <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-50 text-amber-700 border border-amber-200">
                              <span className="w-1.5 h-1.5 rounded-full bg-amber-500 animate-pulse"></span>
                              Pending 1st Login
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
                              <span className="w-1.5 h-1.5 rounded-full bg-emerald-500"></span>
                              Active
                            </span>
                          )}
                        </td>

                        {/* Actions */}
                        <td className="px-4 py-3 text-right">
                          <button
                            type="button"
                            onClick={() => handleStartEdit(m)}
                            className="inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-medium text-slate-700 bg-white hover:bg-slate-50 border border-slate-200 rounded-md transition shadow-2xs cursor-pointer"
                          >
                            <Edit3 className="w-3 h-3 text-slate-500" />
                            <span>Edit Scope</span>
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {/* TAB 2: INVITE MEMBER FORM */}
        {activeTab === "invite" && (
          <div className="bg-white border border-slate-200 rounded-xl shadow-xs p-6 max-w-3xl mx-auto">
            <div className="border-b border-slate-100 pb-4 mb-6">
              <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
                <UserPlus className="w-4 h-4 text-slate-800" />
                <span>Invite New Workspace User</span>
              </h2>
              <p className="text-xs text-slate-500 mt-1">
                Creates an authenticated Supabase user account, establishes permissions, and dispatches a welcome email with temporary credentials via Resend.
              </p>
            </div>

            {/* Created Success Banner */}
            {createdResult ? (
              <div className="bg-emerald-50 border border-emerald-200 rounded-xl p-5 mb-6 animate-in fade-in">
                <div className="flex items-start gap-3">
                  <CheckCircle2 className="w-5 h-5 text-emerald-600 mt-0.5 shrink-0" />
                  <div className="flex-1">
                    <h3 className="text-sm font-bold text-emerald-900">User Successfully Provisioned & Email Sent!</h3>
                    <p className="text-xs text-emerald-700 mt-1">
                      Welcome credentials have been dispatched to <strong>{createdResult.email}</strong> via Resend.
                    </p>

                    <div className="mt-4 p-3 bg-white border border-emerald-200 rounded-lg flex items-center justify-between">
                      <div>
                        <div className="text-[10px] text-slate-400 uppercase font-semibold">Temporary Password</div>
                        <code className="text-xs font-mono font-bold text-slate-800">{createdResult.temporaryPassword}</code>
                      </div>
                      <button
                        onClick={() => {
                          navigator.clipboard.writeText(createdResult.temporaryPassword);
                          setCopied(true);
                          setTimeout(() => setCopied(false), 2000);
                        }}
                        className="px-2.5 py-1 text-xs font-semibold border border-slate-200 rounded-md bg-slate-50 hover:bg-slate-100 transition flex items-center gap-1.5 cursor-pointer"
                      >
                        {copied ? (
                          <>
                            <Check className="w-3.5 h-3.5 text-emerald-600" />
                            <span className="text-emerald-700">Copied</span>
                          </>
                        ) : (
                          <>
                            <Copy className="w-3.5 h-3.5 text-slate-500" />
                            <span>Copy Password</span>
                          </>
                        )}
                      </button>
                    </div>

                    <div className="mt-4 flex gap-2">
                      <button
                        onClick={() => setCreatedResult(null)}
                        className="px-3.5 py-1.5 text-xs font-semibold bg-slate-900 text-white rounded-lg hover:bg-black transition cursor-pointer"
                      >
                        Invite Another Member
                      </button>
                      <button
                        onClick={() => setActiveTab("roster")}
                        className="px-3.5 py-1.5 text-xs font-semibold border border-slate-200 bg-white text-slate-700 rounded-lg hover:bg-slate-50 transition cursor-pointer"
                      >
                        Back to Team Roster
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            ) : (
              <form onSubmit={handleInviteUser} className="space-y-5">
                {inviteError && (
                  <div className="p-3 bg-rose-50 border border-rose-200 text-rose-700 rounded-lg text-xs flex items-center gap-2">
                    <AlertCircle className="w-4 h-4 shrink-0 text-rose-600" />
                    <span>{inviteError}</span>
                  </div>
                )}

                {/* Developer Tenant Picker */}
                {isDeveloper && tenants.length > 0 && (
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">
                      Organization Tenant (Developer Mode)
                    </label>
                    <select
                      value={selectedTenantId}
                      onChange={(e) => setSelectedTenantId(e.target.value)}
                      className="w-full px-3 py-2 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 focus:outline-none focus:ring-1 focus:ring-slate-400"
                    >
                      {tenants.map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.name} ({t.id.slice(0, 8)}...)
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                {/* Personal Information */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">
                      Full Name <span className="text-rose-500">*</span>
                    </label>
                    <input
                      type="text"
                      required
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      placeholder="e.g. Ramesh Kumar"
                      className="w-full px-3 py-2 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-slate-400"
                    />
                  </div>

                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">
                      Work Email <span className="text-rose-500">*</span>
                    </label>
                    <input
                      type="email"
                      required
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="e.g. ramesh@atbiz.in"
                      className="w-full px-3 py-2 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-slate-400"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">
                      Mobile Number (Optional)
                    </label>
                    <input
                      type="tel"
                      value={phone}
                      onChange={(e) => setPhone(e.target.value)}
                      placeholder="+91 9876543210"
                      className="w-full px-3 py-2 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-slate-400"
                    />
                  </div>

                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">Account Tier</label>
                    <select
                      value={accountTier}
                      onChange={(e) => setAccountTier(e.target.value)}
                      className="w-full px-3 py-2 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 focus:outline-none focus:ring-1 focus:ring-slate-400"
                    >
                      <option value="tenant_user">Standard User (Recruiter/Staff)</option>
                      <option value="tenant_admin">Admin (HR Operations Manager)</option>
                      {isSuperAdmin && <option value="tenant_super_admin">Super Admin</option>}
                      {isDeveloper && <option value="developer">Developer</option>}
                    </select>
                  </div>

                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">Role Title</label>
                    <input
                      type="text"
                      value={roleName}
                      onChange={(e) => setRoleName(e.target.value)}
                      placeholder="e.g. Senior Recruiter"
                      className="w-full px-3 py-2 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-slate-400"
                    />
                  </div>
                </div>

                {/* Module Scopes */}
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                    Assigned Workspace Modules
                  </label>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {AVAILABLE_MODULES.map((mod) => {
                      const isChecked = selectedModules.includes(mod.id);
                      return (
                        <div
                          key={mod.id}
                          onClick={() => toggleInviteModule(mod.id)}
                          className={`p-2.5 rounded-lg border text-xs cursor-pointer transition flex items-start gap-2.5 ${isChecked
                              ? "bg-slate-50 border-slate-900 text-slate-900"
                              : "border-slate-200 text-slate-600 hover:bg-slate-50/50"
                            }`}
                        >
                          <input
                            type="checkbox"
                            checked={isChecked}
                            onChange={() => { }}
                            className="mt-0.5 rounded border-slate-300 text-slate-900 focus:ring-slate-400"
                          />
                          <div>
                            <div className="font-semibold">{mod.name}</div>
                            <div className="text-[11px] text-slate-400">{mod.desc}</div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>

                {/* Client Portfolio Scopes */}
                <div>
                  <div className="flex items-center justify-between mb-1.5">
                    <label className="text-xs font-semibold text-slate-700">Client Portfolio Scopes</label>
                    <span className="text-[11px] text-slate-400">
                      {selectedClients.length} selected (Admins have access to all)
                    </span>
                  </div>
                  {clients.length === 0 ? (
                    <div className="p-3 bg-slate-50 border border-slate-200 rounded-lg text-xs text-slate-400 text-center">
                      No client records available.
                    </div>
                  ) : (
                    <div className="max-h-40 overflow-y-auto border border-slate-200 rounded-lg p-2 space-y-1">
                      {clients.map((c) => {
                        const isChecked = selectedClients.includes(c.id);
                        return (
                          <label
                            key={c.id}
                            className={`flex items-center gap-2 px-2.5 py-1.5 rounded-md text-xs cursor-pointer transition ${isChecked ? "bg-slate-100 font-semibold text-slate-900" : "text-slate-700 hover:bg-slate-50"
                              }`}
                          >
                            <input
                              type="checkbox"
                              checked={isChecked}
                              onChange={() => toggleInviteClient(c.id)}
                              className="rounded border-slate-300 text-slate-900 focus:ring-slate-400"
                            />
                            <span>{c.name}</span>
                          </label>
                        );
                      })}
                    </div>
                  )}
                </div>

                {/* Submit Button */}
                <div className="pt-2 flex items-center justify-end gap-3 border-t border-slate-100">
                  <button
                    type="button"
                    onClick={() => setActiveTab("roster")}
                    className="px-4 py-2 text-xs font-semibold text-slate-600 hover:text-slate-900 hover:bg-slate-100 rounded-lg transition cursor-pointer"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={submittingInvite}
                    className="px-5 py-2 text-xs font-semibold bg-slate-900 hover:bg-black text-white rounded-lg transition shadow-xs flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                  >
                    {submittingInvite ? (
                      <>
                        <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                        <span>Sending Invitation...</span>
                      </>
                    ) : (
                      <>
                        <UserPlus className="w-3.5 h-3.5" />
                        <span>Invite Member & Send Credentials</span>
                      </>
                    )}
                  </button>
                </div>
              </form>
            )}
          </div>
        )}
      </main>

      {/* EDIT PERMISSIONS MODAL */}
      {editingMember && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/40 backdrop-blur-2xs">
          <div className="bg-white rounded-xl shadow-2xl border border-slate-200 w-full max-w-xl overflow-hidden flex flex-col max-h-[85vh] animate-in fade-in zoom-in-95">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between bg-slate-50/70">
              <div>
                <h3 className="text-sm font-bold text-slate-900 flex items-center gap-2">
                  <ShieldCheck className="w-4 h-4 text-slate-800" />
                  <span>Edit Permissions: {editingMember.full_name}</span>
                </h3>
                <p className="text-[11px] text-slate-500 mt-0.5">{editingMember.email}</p>
              </div>
              <button
                type="button"
                onClick={() => setEditingMember(null)}
                className="p-1 text-slate-400 hover:text-slate-600 rounded-md transition cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleSavePermissions} className="p-5 overflow-y-auto space-y-4 flex-1">
              {editError && (
                <div className="p-3 bg-rose-50 border border-rose-200 text-rose-700 rounded-lg text-xs flex items-center gap-2">
                  <AlertCircle className="w-4 h-4 shrink-0 text-rose-600" />
                  <span>{editError}</span>
                </div>
              )}
              {editSuccess && (
                <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-700 rounded-lg text-xs flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-600" />
                  <span>{editSuccess}</span>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">Account Tier</label>
                  <select
                    value={editAccountTier}
                    onChange={(e) => setEditAccountTier(e.target.value)}
                    className="w-full px-3 py-2 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 focus:outline-none"
                  >
                    <option value="tenant_user">Standard User</option>
                    <option value="tenant_admin">Admin (HR Operations)</option>
                    {isSuperAdmin && <option value="tenant_super_admin">Super Admin</option>}
                    {isDeveloper && <option value="developer">Developer</option>}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">Role Title</label>
                  <input
                    type="text"
                    value={editRoleName}
                    onChange={(e) => setEditRoleName(e.target.value)}
                    className="w-full px-3 py-2 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 focus:outline-none"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">Module Access</label>
                <div className="grid grid-cols-2 gap-2">
                  {AVAILABLE_MODULES.map((mod) => {
                    const isChecked = editSelectedModules.includes(mod.id);
                    return (
                      <label
                        key={mod.id}
                        className={`flex items-center gap-2 px-3 py-2 rounded-lg border text-xs cursor-pointer transition ${isChecked ? "bg-slate-50 border-slate-900 font-semibold text-slate-900" : "border-slate-200 text-slate-600"
                          }`}
                      >
                        <input
                          type="checkbox"
                          checked={isChecked}
                          onChange={() => toggleEditModule(mod.id)}
                          className="rounded border-slate-300 text-slate-900"
                        />
                        <span>{mod.name}</span>
                      </label>
                    );
                  })}
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">Client Scope</label>
                <div className="max-h-36 overflow-y-auto border border-slate-200 rounded-lg p-2 space-y-1">
                  {clients.map((c) => {
                    const isChecked = editSelectedClients.includes(c.id);
                    return (
                      <label
                        key={c.id}
                        className={`flex items-center gap-2 px-2 py-1 rounded text-xs cursor-pointer ${isChecked ? "bg-slate-100 font-semibold text-slate-900" : "text-slate-700 hover:bg-slate-50"
                          }`}
                      >
                        <input
                          type="checkbox"
                          checked={isChecked}
                          onChange={() => toggleEditClient(c.id)}
                          className="rounded border-slate-300 text-slate-900"
                        />
                        <span>{c.name}</span>
                      </label>
                    );
                  })}
                </div>
              </div>

              <div className="pt-3 border-t border-slate-200 flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setEditingMember(null)}
                  className="px-3.5 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 rounded-lg transition cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={editSubmitting}
                  className="px-4 py-1.5 text-xs font-semibold bg-slate-900 hover:bg-black text-white rounded-lg transition shadow-xs flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                >
                  {editSubmitting ? (
                    <>
                      <RefreshCw className="w-3 h-3 animate-spin" />
                      <span>Saving...</span>
                    </>
                  ) : (
                    <span>Save Changes</span>
                  )}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
