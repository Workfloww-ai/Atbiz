"use client";

import React, { useState, useEffect, useMemo } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import AppHeader from "@/src/components/AppHeader";
import OfferEmailSettingsModal from "@/src/components/OfferEmailSettingsModal";
import {
  AVAILABLE_MODULES,
  getAllowedSubModulesForModule,
  getDefaultSubModuleIdsForRole,
  getSubModuleIdsForModules,
  toggleModuleWithSubs,
  toggleSubModuleWithParent,
} from "@/src/lib/modules";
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
  Upload,
  Plus,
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
  assigned_permissions?: string[] | null;
}

interface ClientOption {
  id: string;
  name: string;
}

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
  const [activeTab, setActiveTab] = useState<"roster" | "invite" | "tenants" | "role_permissions" | "email_settings">("roster");
  const [searchQuery, setSearchQuery] = useState("");
  const [tierFilter, setTierFilter] = useState<string>("all");
  const [userDropdownOpen, setUserDropdownOpen] = useState(false);

  // Team Members State
  const [members, setMembers] = useState<TeamMember[]>([]);
  const [loadingMembers, setLoadingMembers] = useState(true);
  const [clients, setClients] = useState<ClientOption[]>([]);
  const [tenants, setTenants] = useState<{ id: string; name: string; slug?: string; billing_tier?: string; status?: string; logo_url?: string | null }[]>([]);

  // Developer: Tenant Creation & Logo Management State
  const [newTenantName, setNewTenantName] = useState("");
  const [newTenantSlug, setNewTenantSlug] = useState("");
  const [newTenantTier, setNewTenantTier] = useState("standard");
  const [newTenantLogoFile, setNewTenantLogoFile] = useState<File | null>(null);
  const [creatingTenant, setCreatingTenant] = useState(false);
  const [uploadingLogoTenantId, setUploadingLogoTenantId] = useState<string | null>(null);
  const [showInlineNewTenant, setShowInlineNewTenant] = useState(false);
  const [tenantBannerMsg, setTenantBannerMsg] = useState<{ type: "success" | "error"; text: string } | null>(null);

  // Invite Form State
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [accountTier, setAccountTier] = useState<string>("tenant_user");
  const [roleName, setRoleName] = useState("Recruiter");
  const [selectedClients, setSelectedClients] = useState<string[]>([]);
  const [selectedModules, setSelectedModules] = useState<string[]>(["resume_desk", "pipeline"]);
  const [selectedPermissions, setSelectedPermissions] = useState<string[]>(() =>
    getSubModuleIdsForModules(["resume_desk", "pipeline"])
  );
  const [selectedTenantId, setSelectedTenantId] = useState<string>("");
  const [roleDefaults, setRoleDefaults] = useState<Record<string, string[]>>({});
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

  // Role Permissions Matrix State (Developer Only)
  const [rolePermsTenantId, setRolePermsTenantId] = useState<string>("");
  const [rolePermsRoles, setRolePermsRoles] = useState<
    { id: string; name: string; description?: string; permission_ids: string[] }[]
  >([]);
  const [allPermissions, setAllPermissions] = useState<
    { id: string; module_id: string; action: string; description?: string }[]
  >([]);
  const [allModules, setAllModules] = useState<{ id: string; name: string; sort_order: number }[]>([]);
  const [loadingRolePerms, setLoadingRolePerms] = useState(false);
  const [savingRoleId, setSavingRoleId] = useState<string | null>(null);
  const [rolePermsBanner, setRolePermsBanner] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [editAccountTier, setEditAccountTier] = useState<string>("tenant_user");
  const [editRoleName, setEditRoleName] = useState<string>("Team Member");
  const [editSelectedClients, setEditSelectedClients] = useState<string[]>([]);
  const [editSelectedModules, setEditSelectedModules] = useState<string[]>([]);
  const [editSelectedPermissions, setEditSelectedPermissions] = useState<string[]>([]);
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

  // Fetch role permission defaults for Add User sub-module filtering
  const fetchRoleDefaults = async (explicitTenantId?: string) => {
    if (!session?.access_token) return;
    try {
      const targetTenant = explicitTenantId || selectedTenantId || "";
      const qs = isDeveloper && targetTenant ? `?tenant_id=${encodeURIComponent(targetTenant)}` : "";
      const res = await fetch(`/api/users/roles/defaults${qs}`, {
        headers: { Authorization: `Bearer ${session.access_token}` },
      });
      if (res.ok) {
        const data = await res.json();
        const map = data.role_permissions || {};
        setRoleDefaults(map);
        setSelectedPermissions(getDefaultSubModuleIdsForRole(selectedModules, accountTier, map));
      }
    } catch (e) {
      console.warn("Failed to fetch role permission defaults:", e);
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
        if (data.tenants?.length > 0 && !rolePermsTenantId) {
          setRolePermsTenantId(profile?.tenant_id || data.tenants[0].id);
        }
      }
    } catch (e) {
      console.error("Failed to fetch tenants:", e);
    }
  };

  const fetchRolePermissions = async (explicitTenantId?: string) => {
    if (!session?.access_token || !isDeveloper) return;
    const targetTenant = explicitTenantId || rolePermsTenantId || profile?.tenant_id || tenants[0]?.id || "";
    if (targetTenant && targetTenant !== rolePermsTenantId) {
      setRolePermsTenantId(targetTenant);
    }
    setLoadingRolePerms(true);
    setRolePermsBanner(null);
    try {
      const headers: Record<string, string> = {
        Authorization: `Bearer ${session.access_token}`,
      };
      const qs = targetTenant ? `?tenant_id=${encodeURIComponent(targetTenant)}` : "";
      const res = await fetch(`/api/users/roles/permissions${qs}`, { headers });
      const data = await res.json();
      if (!res.ok) {
        setRolePermsBanner({ type: "error", text: data.detail || "Failed to load role permissions." });
      } else {
        if (data.tenant_id) setRolePermsTenantId(data.tenant_id);
        setRolePermsRoles(data.roles || []);
        setAllPermissions(data.permissions || []);
        setAllModules(data.modules || []);
      }
    } catch (e: any) {
      setRolePermsBanner({ type: "error", text: e.message || "Error loading role permissions." });
    } finally {
      setLoadingRolePerms(false);
    }
  };

  const toggleRolePermission = (roleId: string, permissionId: string) => {
    setRolePermsRoles((prev) =>
      prev.map((r) => {
        if (r.id !== roleId || r.name === "Tenant Super Admin") return r;
        const exists = r.permission_ids.includes(permissionId);
        return {
          ...r,
          permission_ids: exists
            ? r.permission_ids.filter((id) => id !== permissionId)
            : [...r.permission_ids, permissionId],
        };
      })
    );
  };

  const handleSaveRolePermissions = async (roleId: string, permissionIds: string[]) => {
    if (!session?.access_token || !isDeveloper) return;
    const targetTenant = rolePermsTenantId || profile?.tenant_id || tenants[0]?.id || "";
    setSavingRoleId(roleId);
    setRolePermsBanner(null);
    try {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        Authorization: `Bearer ${session.access_token}`,
      };
      const res = await fetch(`/api/users/roles/${roleId}/permissions`, {
        method: "PUT",
        headers,
        body: JSON.stringify({
          permission_ids: permissionIds,
          tenant_id: targetTenant || undefined,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setRolePermsBanner({ type: "error", text: data.detail || "Failed to save role permissions." });
      } else {
        setRolePermsBanner({ type: "success", text: data.message || "Role permissions updated." });
        await refreshProfile();
      }
    } catch (e: any) {
      setRolePermsBanner({ type: "error", text: e.message || "Error saving role permissions." });
    } finally {
      setSavingRoleId(null);
    }
  };

  const handleUploadTenantLogo = async (tenantId: string, file: File) => {
    if (!session?.access_token || !isDeveloper) return;
    setUploadingLogoTenantId(tenantId);
    setTenantBannerMsg(null);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch(`/api/users/tenants/${tenantId}/logo`, {
        method: "POST",
        headers: { Authorization: `Bearer ${session.access_token}` },
        body: formData,
      });
      const data = await res.json();
      if (!res.ok) {
        setTenantBannerMsg({ type: "error", text: data.detail || "Failed to upload logo." });
      } else {
        setTenantBannerMsg({ type: "success", text: "Tenant logo saved and updated in header." });
        await fetchTenants();
        await refreshProfile();
      }
    } catch (err: any) {
      setTenantBannerMsg({ type: "error", text: err.message || "Error uploading logo." });
    } finally {
      setUploadingLogoTenantId(null);
    }
  };

  const handleCreateTenant = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session?.access_token || !isDeveloper) return;
    const cleanName = newTenantName.trim();
    const cleanSlug = (newTenantSlug.trim() || cleanName)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "");
    if (!cleanName || !cleanSlug) {
      setTenantBannerMsg({ type: "error", text: "Tenant name and slug are required." });
      return;
    }

    setCreatingTenant(true);
    setTenantBannerMsg(null);
    try {
      const res = await fetch("/api/users/tenants", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${session.access_token}`,
        },
        body: JSON.stringify({
          name: cleanName,
          slug: cleanSlug,
          billing_tier: newTenantTier,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setTenantBannerMsg({ type: "error", text: data.detail || "Failed to create tenant." });
        setCreatingTenant(false);
        return;
      }

      const createdTenantId = data.tenant?.id;
      if (createdTenantId && newTenantLogoFile) {
        await handleUploadTenantLogo(createdTenantId, newTenantLogoFile);
      } else {
        setTenantBannerMsg({ type: "success", text: `Tenant "${cleanName}" created and saved.` });
        await fetchTenants();
      }
      if (createdTenantId) {
        setSelectedTenantId(createdTenantId);
      }

      setNewTenantName("");
      setNewTenantSlug("");
      setNewTenantTier("standard");
      setNewTenantLogoFile(null);
      setShowInlineNewTenant(false);
    } catch (err: any) {
      setTenantBannerMsg({ type: "error", text: err.message || "Network error creating tenant." });
    } finally {
      setCreatingTenant(false);
    }
  };

  useEffect(() => {
    if (session?.access_token) {
      fetchMembers();
      fetchClients();
      fetchRoleDefaults();
      if (isDeveloper) fetchTenants();
    }
  }, [session?.access_token, isDeveloper]);

  useEffect(() => {
    if (session?.access_token && isDeveloper && selectedTenantId) {
      fetchRoleDefaults(selectedTenantId);
    }
  }, [selectedTenantId]);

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
    const mods = m.assigned_modules || [];
    setEditSelectedModules(mods);
    setEditSelectedPermissions(
      Array.isArray(m.assigned_permissions)
        ? m.assigned_permissions
        : getSubModuleIdsForModules(mods)
    );
    setEditError(null);
    setEditSuccess(null);
  };

  const toggleEditModule = (modId: string) => {
    const next = toggleModuleWithSubs(modId, editSelectedModules, editSelectedPermissions);
    setEditSelectedModules(next.modules);
    setEditSelectedPermissions(next.permissions);
  };

  const toggleEditSubModule = (modId: string, subId: string) => {
    const next = toggleSubModuleWithParent(modId, subId, editSelectedModules, editSelectedPermissions);
    setEditSelectedModules(next.modules);
    setEditSelectedPermissions(next.permissions);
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
          permissions: editSelectedPermissions,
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
    const next = toggleModuleWithSubs(modId, selectedModules, selectedPermissions, accountTier, roleDefaults);
    setSelectedModules(next.modules);
    setSelectedPermissions(next.permissions);
  };

  const toggleInviteSubModule = (modId: string, subId: string) => {
    const next = toggleSubModuleWithParent(modId, subId, selectedModules, selectedPermissions);
    setSelectedModules(next.modules);
    setSelectedPermissions(next.permissions);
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
          permissions: selectedPermissions,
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
      <AppHeader activeNav="team" />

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

          <div className="flex items-center gap-2.5 flex-wrap">
            {isDeveloper && (
              <button
                type="button"
                onClick={() => {
                  const next = activeTab === "role_permissions" ? "roster" : "role_permissions";
                  setActiveTab(next);
                  if (next === "role_permissions") {
                    fetchRolePermissions();
                  }
                }}
                className={`inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg transition shadow-xs cursor-pointer border ${
                  activeTab === "role_permissions"
                    ? "bg-rose-600 text-white border-rose-600"
                    : "bg-white hover:bg-slate-50 text-slate-700 border-slate-200"
                }`}
              >
                <ShieldCheck className="w-3.5 h-3.5" />
                <span>Role Permissions</span>
              </button>
            )}
            {isDeveloper && (
              <button
                type="button"
                onClick={() => {
                  setActiveTab(activeTab === "email_settings" ? "roster" : "email_settings");
                }}
                className={`inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg transition shadow-xs cursor-pointer border ${
                  activeTab === "email_settings"
                    ? "bg-rose-600 text-white border-rose-600"
                    : "bg-white hover:bg-slate-50 text-slate-700 border-slate-200"
                }`}
              >
                <Mail className="w-3.5 h-3.5" />
                <span>Tenant Emails</span>
              </button>
            )}
            {isDeveloper && (
              <button
                type="button"
                onClick={() => {
                  setActiveTab(activeTab === "tenants" ? "roster" : "tenants");
                  setTenantBannerMsg(null);
                }}
                className={`inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg transition shadow-xs cursor-pointer border ${
                  activeTab === "tenants"
                    ? "bg-rose-600 text-white border-rose-600"
                    : "bg-white hover:bg-slate-50 text-slate-700 border-slate-200"
                }`}
              >
                <Building2 className="w-3.5 h-3.5" />
                <span>Tenants & Logos</span>
              </button>
            )}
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
          <div className="bg-white border border-slate-200 rounded-xl shadow-xs p-6 w-full">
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

                {/* Developer Tenant Picker + Inline Logo Edit & Add New Tenant */}
                {isDeveloper && (() => {
                  const activeTenant = tenants.find((t) => t.id === selectedTenantId) || tenants[0];
                  return (
                    <div className="p-4 rounded-xl border border-slate-200 bg-slate-50/70 space-y-3">
                      <div className="flex items-center justify-between gap-2 flex-wrap">
                        <label className="block text-xs font-semibold text-slate-700">
                          Organization Tenant (Developer Mode)
                        </label>
                        <button
                          type="button"
                          onClick={() => {
                            setShowInlineNewTenant((prev) => !prev);
                            setTenantBannerMsg(null);
                          }}
                          className="inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-semibold bg-white hover:bg-slate-100 text-slate-800 border border-slate-200 rounded-md transition cursor-pointer shadow-2xs"
                        >
                          {showInlineNewTenant ? (
                            <>
                              <X className="w-3 h-3" />
                              <span>Close New Tenant</span>
                            </>
                          ) : (
                            <>
                              <Plus className="w-3 h-3 text-rose-600" />
                              <span>Add New Tenant</span>
                            </>
                          )}
                        </button>
                      </div>

                      <div className="flex items-center gap-3 flex-wrap">
                        {/* Selected Tenant Logo Preview */}
                        {activeTenant?.logo_url ? (
                          <img
                            src={activeTenant.logo_url}
                            alt={activeTenant.name}
                            className="w-9 h-9 rounded-lg object-contain bg-white border border-slate-200 p-0.5 shrink-0"
                          />
                        ) : (
                          <div className="w-9 h-9 rounded-lg bg-white border border-slate-200 flex items-center justify-center text-slate-400 shrink-0">
                            <Building2 className="w-4 h-4" />
                          </div>
                        )}

                        <select
                          value={selectedTenantId}
                          onChange={(e) => setSelectedTenantId(e.target.value)}
                          className="flex-1 min-w-[220px] px-3 py-2 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 focus:outline-none focus:ring-1 focus:ring-slate-400"
                        >
                          {tenants.map((t) => (
                            <option key={t.id} value={t.id}>
                              {t.name} ({t.id.slice(0, 8)}...)
                            </option>
                          ))}
                        </select>

                        {activeTenant && (
                          <label className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium border border-slate-200 rounded-lg bg-white hover:bg-slate-100 text-slate-700 cursor-pointer transition shadow-2xs shrink-0">
                            {uploadingLogoTenantId === activeTenant.id ? (
                              <>
                                <RefreshCw className="w-3.5 h-3.5 animate-spin text-rose-500" />
                                <span>Uploading...</span>
                              </>
                            ) : (
                              <>
                                <Upload className="w-3.5 h-3.5 text-slate-500" />
                                <span>{activeTenant.logo_url ? "Change Tenant Logo" : "Upload Tenant Logo"}</span>
                              </>
                            )}
                            <input
                              type="file"
                              accept="image/png,image/jpeg,image/webp,image/svg+xml"
                              className="hidden"
                              disabled={uploadingLogoTenantId === activeTenant.id}
                              onChange={(e) => {
                                const file = e.target.files?.[0];
                                if (file) handleUploadTenantLogo(activeTenant.id, file);
                                e.target.value = "";
                              }}
                            />
                          </label>
                        )}
                      </div>

                      {tenantBannerMsg && (
                        <div
                          className={`p-2.5 rounded-lg text-xs flex items-center justify-between gap-2 border ${
                            tenantBannerMsg.type === "success"
                              ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                              : "bg-rose-50 border-rose-200 text-rose-800"
                          }`}
                        >
                          <span>{tenantBannerMsg.text}</span>
                          <button
                            type="button"
                            onClick={() => setTenantBannerMsg(null)}
                            className="opacity-70 hover:opacity-100 cursor-pointer"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      )}

                      {showInlineNewTenant && (
                        <div className="pt-3 mt-1 border-t border-slate-200 grid grid-cols-1 sm:grid-cols-4 gap-3 items-end">
                          <div>
                            <label className="block text-[11px] font-medium text-slate-700 mb-1">
                              New Tenant Name *
                            </label>
                            <input
                              type="text"
                              value={newTenantName}
                              onChange={(e) => {
                                const val = e.target.value;
                                setNewTenantName(val);
                                setNewTenantSlug(
                                  val
                                    .toLowerCase()
                                    .replace(/[^a-z0-9]+/g, "-")
                                    .replace(/^-+|-+$/g, "")
                                );
                              }}
                              placeholder="e.g. Acme Staffing"
                              className="w-full px-2.5 py-1.5 text-xs bg-white border border-slate-200 rounded-lg focus:outline-none focus:border-slate-400"
                            />
                          </div>
                          <div>
                            <label className="block text-[11px] font-medium text-slate-700 mb-1">
                              Slug *
                            </label>
                            <input
                              type="text"
                              value={newTenantSlug}
                              onChange={(e) => setNewTenantSlug(e.target.value)}
                              placeholder="acme-staffing"
                              className="w-full px-2.5 py-1.5 text-xs bg-white border border-slate-200 rounded-lg font-mono focus:outline-none focus:border-slate-400"
                            />
                          </div>
                          <div>
                            <label className="block text-[11px] font-medium text-slate-700 mb-1">
                              Logo (Optional)
                            </label>
                            <label className="flex items-center gap-1.5 px-2.5 py-1.5 text-xs bg-white border border-dashed border-slate-300 rounded-lg hover:bg-slate-50 cursor-pointer text-slate-600 truncate">
                              <Upload className="w-3.5 h-3.5 shrink-0" />
                              <span className="truncate">
                                {newTenantLogoFile ? newTenantLogoFile.name : "Choose Logo"}
                              </span>
                              <input
                                type="file"
                                accept="image/png,image/jpeg,image/webp,image/svg+xml"
                                className="hidden"
                                onChange={(e) => setNewTenantLogoFile(e.target.files?.[0] || null)}
                              />
                            </label>
                          </div>
                          <button
                            type="button"
                            disabled={creatingTenant}
                            onClick={(e) => handleCreateTenant(e as unknown as React.FormEvent)}
                            className="px-3 py-1.5 text-xs font-semibold bg-slate-900 hover:bg-black text-white rounded-lg transition shadow-xs flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50"
                          >
                            {creatingTenant ? (
                              <>
                                <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                                <span>Saving...</span>
                              </>
                            ) : (
                              <>
                                <Plus className="w-3.5 h-3.5" />
                                <span>Save Tenant</span>
                              </>
                            )}
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })()}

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
                      onChange={(e) => {
                        const tier = e.target.value;
                        setAccountTier(tier);
                        if (tier === "developer" || tier === "tenant_super_admin") {
                          const allModIds = AVAILABLE_MODULES.map((m) => m.id);
                          setSelectedModules(allModIds);
                          setSelectedPermissions(getDefaultSubModuleIdsForRole(allModIds, tier, roleDefaults));
                          setSelectedClients(clients.map((c) => c.id));
                        } else {
                          setSelectedPermissions(getDefaultSubModuleIdsForRole(selectedModules, tier, roleDefaults));
                        }
                      }}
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

                {/* Module & Sub-Module Scopes */}
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                    Assigned Workspace Modules &amp; Sub-Modules
                  </label>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    {AVAILABLE_MODULES.map((mod) => {
                      const isChecked = selectedModules.includes(mod.id);
                      return (
                        <div
                          key={mod.id}
                          className={`p-2.5 rounded-lg border text-xs transition ${isChecked
                              ? "bg-slate-50 border-slate-900 text-slate-900"
                              : "border-slate-200 text-slate-600 hover:bg-slate-50/50"
                            }`}
                        >
                          <div
                            onClick={() => toggleInviteModule(mod.id)}
                            className="flex items-start gap-2.5 cursor-pointer"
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
                          {isChecked && (() => {
                            const allowedSubs = getAllowedSubModulesForModule(mod, accountTier, roleDefaults);
                            if (allowedSubs.length === 0) return null;
                            return (
                              <div className="mt-2 pt-2 border-t border-slate-200/80 pl-6 flex flex-wrap gap-1.5">
                                {allowedSubs.map((sub) => {
                                  const subChecked = selectedPermissions.includes(sub.id);
                                  return (
                                    <label
                                      key={sub.id}
                                      className={`inline-flex items-center gap-1.5 px-2 py-1 rounded border text-[11px] cursor-pointer transition ${subChecked
                                          ? "bg-white border-slate-800 text-slate-900 font-medium"
                                          : "bg-white/60 border-slate-200 text-slate-500 hover:border-slate-300"
                                        }`}
                                    >
                                      <input
                                        type="checkbox"
                                        checked={subChecked}
                                        onChange={() => toggleInviteSubModule(mod.id, sub.id)}
                                        className="rounded border-slate-300 text-slate-900"
                                      />
                                      <span>{sub.label}</span>
                                    </label>
                                  );
                                })}
                              </div>
                            );
                          })()}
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

        {/* TAB 3: DEVELOPER TENANTS & BRANDING */}
        {activeTab === "tenants" && isDeveloper && (
          <div className="space-y-5">
            {tenantBannerMsg && (
              <div
                className={`p-3 rounded-xl text-xs flex items-center justify-between gap-2 border ${
                  tenantBannerMsg.type === "success"
                    ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                    : "bg-rose-50 border-rose-200 text-rose-800"
                }`}
              >
                <div className="flex items-center gap-2">
                  {tenantBannerMsg.type === "success" ? (
                    <CheckCircle2 className="w-4 h-4 shrink-0" />
                  ) : (
                    <AlertCircle className="w-4 h-4 shrink-0" />
                  )}
                  <span>{tenantBannerMsg.text}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setTenantBannerMsg(null)}
                  className="text-current opacity-70 hover:opacity-100 cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            )}

            <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
              {/* Create New Tenant Form */}
              <div className="bg-white border border-slate-200 rounded-xl shadow-xs p-5">
                <h2 className="text-sm font-bold text-slate-900 flex items-center gap-2 pb-3 border-b border-slate-100">
                  <Plus className="w-4 h-4 text-rose-600" />
                  <span>Add New Tenant</span>
                </h2>
                <form onSubmit={handleCreateTenant} className="mt-4 space-y-3.5 text-xs">
                  <div>
                    <label className="block font-medium text-slate-700 mb-1">
                      Tenant Organization Name *
                    </label>
                    <input
                      type="text"
                      required
                      value={newTenantName}
                      onChange={(e) => {
                        const val = e.target.value;
                        setNewTenantName(val);
                        setNewTenantSlug(
                          val
                            .toLowerCase()
                            .replace(/[^a-z0-9]+/g, "-")
                            .replace(/^-+|-+$/g, "")
                        );
                      }}
                      placeholder="e.g. Acme Staffing Pvt Ltd"
                      className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:border-slate-400"
                    />
                  </div>

                  <div>
                    <label className="block font-medium text-slate-700 mb-1">
                      Slug *
                    </label>
                    <input
                      type="text"
                      required
                      value={newTenantSlug}
                      onChange={(e) => setNewTenantSlug(e.target.value)}
                      placeholder="e.g. acme-staffing"
                      className="w-full px-3 py-2 border border-slate-200 rounded-lg font-mono text-[11px] focus:outline-none focus:border-slate-400"
                    />
                  </div>

                  <div>
                    <label className="block font-medium text-slate-700 mb-1">
                      Billing Tier
                    </label>
                    <select
                      value={newTenantTier}
                      onChange={(e) => setNewTenantTier(e.target.value)}
                      className="w-full px-3 py-2 border border-slate-200 rounded-lg bg-white focus:outline-none focus:border-slate-400"
                    >
                      <option value="standard">Standard</option>
                      <option value="enterprise">Enterprise</option>
                    </select>
                  </div>

                  <div>
                    <label className="block font-medium text-slate-700 mb-1">
                      Tenant Logo (Optional)
                    </label>
                    <label className="flex items-center justify-center gap-2 px-3 py-2.5 border border-dashed border-slate-300 rounded-lg hover:bg-slate-50 cursor-pointer text-slate-600">
                      <Upload className="w-3.5 h-3.5" />
                      <span className="truncate">
                        {newTenantLogoFile ? newTenantLogoFile.name : "Choose PNG / JPG / SVG (max 1MB)"}
                      </span>
                      <input
                        type="file"
                        accept="image/png,image/jpeg,image/webp,image/svg+xml"
                        className="hidden"
                        onChange={(e) => setNewTenantLogoFile(e.target.files?.[0] || null)}
                      />
                    </label>
                  </div>

                  <button
                    type="submit"
                    disabled={creatingTenant}
                    className="w-full py-2.5 bg-slate-900 hover:bg-black text-white font-semibold rounded-lg transition shadow-xs flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50"
                  >
                    {creatingTenant ? (
                      <>
                        <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                        <span>Creating Tenant...</span>
                      </>
                    ) : (
                      <>
                        <Building2 className="w-3.5 h-3.5" />
                        <span>Save New Tenant</span>
                      </>
                    )}
                  </button>
                </form>
              </div>

              {/* Existing Tenants & Logo Upload */}
              <div className="lg:col-span-2 bg-white border border-slate-200 rounded-xl shadow-xs p-5">
                <div className="flex items-center justify-between pb-3 border-b border-slate-100">
                  <div>
                    <h2 className="text-sm font-bold text-slate-900">
                      Registered Tenants ({tenants.length})
                    </h2>
                    <p className="text-[11px] text-slate-400 mt-0.5">
                      Upload or update a tenant&apos;s logo to display it in the top navigation header.
                    </p>
                  </div>
                </div>

                <div className="mt-4 divide-y divide-slate-100">
                  {tenants.map((t) => (
                    <div
                      key={t.id}
                      className="py-3.5 flex items-center justify-between gap-4 flex-wrap"
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        {t.logo_url ? (
                          <img
                            src={t.logo_url}
                            alt={t.name}
                            className="w-10 h-10 rounded-lg object-contain bg-white border border-slate-200 p-1 shrink-0"
                          />
                        ) : (
                          <div className="w-10 h-10 rounded-lg bg-slate-100 border border-slate-200 flex items-center justify-center text-slate-500 shrink-0">
                            <Building2 className="w-4 h-4" />
                          </div>
                        )}
                        <div className="min-w-0">
                          <div className="font-semibold text-xs text-slate-900 truncate">
                            {t.name}
                          </div>
                          <div className="text-[11px] text-slate-400 flex items-center gap-2 mt-0.5">
                            <span className="font-mono">{t.slug || t.id.slice(0, 8)}</span>
                            <span>•</span>
                            <span className="capitalize">{t.billing_tier || "standard"}</span>
                          </div>
                        </div>
                      </div>

                      <label className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium border border-slate-200 rounded-lg bg-white hover:bg-slate-50 text-slate-700 cursor-pointer transition shadow-2xs shrink-0">
                        {uploadingLogoTenantId === t.id ? (
                          <>
                            <RefreshCw className="w-3.5 h-3.5 animate-spin text-rose-500" />
                            <span>Uploading...</span>
                          </>
                        ) : (
                          <>
                            <Upload className="w-3.5 h-3.5 text-slate-500" />
                            <span>{t.logo_url ? "Change Logo" : "Upload Logo"}</span>
                          </>
                        )}
                        <input
                          type="file"
                          accept="image/png,image/jpeg,image/webp,image/svg+xml"
                          className="hidden"
                          disabled={uploadingLogoTenantId === t.id}
                          onChange={(e) => {
                            const file = e.target.files?.[0];
                            if (file) handleUploadTenantLogo(t.id, file);
                            e.target.value = "";
                          }}
                        />
                      </label>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* TAB 4: ROLE PERMISSIONS MATRIX */}
        {activeTab === "role_permissions" && isDeveloper && (
          <div className="bg-white border border-slate-200 rounded-xl shadow-xs p-5 space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-slate-100 pb-3">
              <div>
                <h2 className="text-sm font-bold text-slate-900">Role Permissions Rulebook (Developer)</h2>
                <p className="text-xs text-slate-500 mt-0.5">
                  Select a tenant and control which actions (like <code className="text-rose-600">offers:send</code>) each role is allowed to perform.
                </p>
              </div>
              <div className="flex items-center gap-2 flex-wrap">
                <select
                  value={rolePermsTenantId}
                  onChange={(e) => {
                    const nextTenant = e.target.value;
                    setRolePermsTenantId(nextTenant);
                    fetchRolePermissions(nextTenant);
                  }}
                  aria-label="Select Tenant for Role Permissions"
                  className="px-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 font-medium focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                >
                  {tenants.length === 0 ? (
                    <option value={rolePermsTenantId || ""}>
                      {profile?.tenant_name || "Current Tenant"}
                    </option>
                  ) : (
                    tenants.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name}
                      </option>
                    ))
                  )}
                </select>
                <button
                  type="button"
                  onClick={() => fetchRolePermissions(rolePermsTenantId)}
                  disabled={loadingRolePerms}
                  className="px-3 py-1.5 text-xs font-medium border border-slate-200 rounded-lg hover:bg-slate-50 text-slate-700 cursor-pointer disabled:opacity-50"
                >
                  {loadingRolePerms ? "Refreshing..." : "Refresh"}
                </button>
              </div>
            </div>

            {rolePermsBanner && (
              <div
                className={`p-3 rounded-lg text-xs border ${
                  rolePermsBanner.type === "success"
                    ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                    : "bg-rose-50 border-rose-200 text-rose-800"
                }`}
              >
                {rolePermsBanner.text}
              </div>
            )}

            {loadingRolePerms && rolePermsRoles.length === 0 ? (
              <div className="py-10 text-center text-xs text-slate-500">Loading role permissions...</div>
            ) : (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                {rolePermsRoles
                  .filter((r) => r.name !== "Tenant Super Admin")
                  .map((role) => (
                    <div key={role.id} className="border border-slate-200 rounded-xl p-4 space-y-3 bg-slate-50/40">
                      <div className="flex items-center justify-between gap-2">
                        <div>
                          <h3 className="text-sm font-bold text-slate-900">{role.name}</h3>
                          {role.description && (
                            <p className="text-[11px] text-slate-500">{role.description}</p>
                          )}
                        </div>
                        <button
                          type="button"
                          onClick={() => handleSaveRolePermissions(role.id, role.permission_ids)}
                          disabled={savingRoleId === role.id}
                          className="px-3 py-1.5 text-xs font-semibold bg-slate-900 hover:bg-black text-white rounded-lg cursor-pointer disabled:opacity-50 shrink-0"
                        >
                          {savingRoleId === role.id ? "Saving..." : "Save Role"}
                        </button>
                      </div>

                      <div className="space-y-2.5 max-h-96 overflow-y-auto pr-1">
                        {allModules
                          .filter((m) => allPermissions.some((p) => p.module_id === m.id))
                          .map((mod) => {
                            const modPerms = allPermissions.filter((p) => p.module_id === mod.id);
                            return (
                              <div key={mod.id} className="bg-white border border-slate-200 rounded-lg p-2.5">
                                <div className="text-[11px] font-bold text-slate-700 uppercase tracking-wider mb-1.5">
                                  {mod.name}
                                </div>
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                                  {modPerms.map((perm) => {
                                    const checked = role.permission_ids.includes(perm.id);
                                    return (
                                      <label
                                        key={perm.id}
                                        className="flex items-start gap-2 text-xs text-slate-700 cursor-pointer p-1 rounded hover:bg-slate-50"
                                      >
                                        <input
                                          type="checkbox"
                                          checked={checked}
                                          onChange={() => toggleRolePermission(role.id, perm.id)}
                                          className="mt-0.5 rounded border-slate-300 text-rose-600 focus:ring-rose-500"
                                        />
                                        <span>
                                          <span className="font-mono text-[11px] font-semibold text-slate-800">
                                            {perm.id}
                                          </span>
                                          {perm.description && (
                                            <span className="block text-[10px] text-slate-500">
                                              {perm.description}
                                            </span>
                                          )}
                                        </span>
                                      </label>
                                    );
                                  })}
                                </div>
                              </div>
                            );
                          })}
                      </div>
                    </div>
                  ))}
              </div>
            )}
          </div>
        )}

        {/* TAB 5: TENANT EMAIL SETTINGS (DEVELOPER ONLY) */}
        {activeTab === "email_settings" && isDeveloper && (
          <OfferEmailSettingsModal
            inline
            isOpen={true}
            accessToken={session?.access_token}
            defaultTenantId={profile?.tenant_id || undefined}
          />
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
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                  Module &amp; Sub-Module Access
                </label>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {AVAILABLE_MODULES.map((mod) => {
                    const isChecked = editSelectedModules.includes(mod.id);
                    return (
                      <div
                        key={mod.id}
                        className={`px-3 py-2 rounded-lg border text-xs transition ${isChecked ? "bg-slate-50 border-slate-900 text-slate-900" : "border-slate-200 text-slate-600"
                          }`}
                      >
                        <label className="flex items-center gap-2 cursor-pointer font-semibold">
                          <input
                            type="checkbox"
                            checked={isChecked}
                            onChange={() => toggleEditModule(mod.id)}
                            className="rounded border-slate-300 text-slate-900"
                          />
                          <span>{mod.name}</span>
                        </label>
                        {isChecked && mod.subModules.length > 0 && (
                          <div className="mt-2 pt-1.5 border-t border-slate-200/80 pl-5 flex flex-wrap gap-1.5">
                            {mod.subModules.map((sub) => {
                              const subChecked = editSelectedPermissions.includes(sub.id);
                              return (
                                <label
                                  key={sub.id}
                                  className={`inline-flex items-center gap-1 px-2 py-0.5 rounded border text-[11px] cursor-pointer ${subChecked
                                      ? "bg-white border-slate-800 text-slate-900 font-medium"
                                      : "bg-white/60 border-slate-200 text-slate-500"
                                    }`}
                                >
                                  <input
                                    type="checkbox"
                                    checked={subChecked}
                                    onChange={() => toggleEditSubModule(mod.id, sub.id)}
                                    className="rounded border-slate-300 text-slate-900"
                                  />
                                  <span>{sub.label}</span>
                                </label>
                              );
                            })}
                          </div>
                        )}
                      </div>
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
