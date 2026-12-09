"use client";

import React, { createContext, useContext, useEffect, useState } from "react";
import { supabase } from "@/src/lib/supabase";
import { User, Session } from "@supabase/supabase-js";

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  phone?: string;
  tenant_id?: string;
  tenant_name?: string;
  tenant_logo_url?: string | null;
  account_tier: "developer" | "tenant_super_admin" | "tenant_admin" | "tenant_user";
  primary_role_id?: string | null;
  role_name?: string;
  designation?: string;
  must_change_password: boolean;
  assigned_client_ids: string[];
  assigned_site_ids: string[];
  assigned_modules: string[];
  permissions?: string[];
}

interface AuthContextType {
  user: User | null;
  session: Session | null;
  profile: UserProfile | null;
  loading: boolean;
  isPasswordRecovery: boolean;
  clearPasswordRecovery: () => void;
  isDeveloper: boolean;
  isSuperAdmin: boolean;
  isAdmin: boolean;
  canAccessClient: (clientId: string) => boolean;
  canAccessModule: (moduleId: string) => boolean;
  hasPermission: (permissionId: string) => boolean;
  login: (email: string, password: string) => Promise<{ error?: string; mustChangePassword?: boolean; profile?: UserProfile | null }>;
  logout: () => Promise<void>;
  changePassword: (newPassword: string) => Promise<{ error?: string }>;
  refreshProfile: () => Promise<void>;
  switchDeveloperTenant: (tenantId: string) => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [isPasswordRecovery, setIsPasswordRecovery] = useState(false);

  const fetchUserProfile = async (token: string, userId: string, userEmail: string): Promise<UserProfile | null> => {
    try {
      const headers: Record<string, string> = {
        Authorization: `Bearer ${token}`,
      };
      if (typeof window !== "undefined") {
        try {
          const devTenantId = localStorage.getItem("atbiz_dev_tenant_id");
          if (devTenantId) {
            headers["X-Tenant-Id"] = devTenantId;
          }
        } catch {}
      }

      // Call backend /api/users/me with Bearer token
      const res = await fetch("/api/users/me", { headers });

      if (res.ok) {
        const data = await res.json();
        const prof = data.user as UserProfile;
        if (prof && typeof window !== "undefined") {
          try {
            localStorage.setItem("atbiz_cached_profile", JSON.stringify(prof));
            if (prof.account_tier === "developer" && prof.tenant_id && !localStorage.getItem("atbiz_dev_tenant_id")) {
              localStorage.setItem("atbiz_dev_tenant_id", prof.tenant_id);
            }
          } catch {}
        }
        return prof;
      }
    } catch (e) {
      console.warn("Failed to fetch user profile from API, falling back to database query:", e);
    }

    // Direct Supabase fallback if API is unreachable
    try {
      const { data: prof } = await supabase
        .from("profiles")
        .select("*")
        .eq("id", userId)
        .single();

      if (prof) {
        let resolvedTenantId = prof.tenant_id;
        let resolvedTenantName: string | undefined;
        if (prof.account_tier === "developer" && !resolvedTenantId) {
          let storedDevTenant: string | null = null;
          if (typeof window !== "undefined") {
            try {
              storedDevTenant = localStorage.getItem("atbiz_dev_tenant_id");
            } catch {}
          }
          if (storedDevTenant) {
            resolvedTenantId = storedDevTenant;
          } else {
            const { data: firstTenants } = await supabase
              .from("tenants")
              .select("id, name")
              .order("created_at")
              .limit(1);
            if (firstTenants && firstTenants.length > 0) {
              resolvedTenantId = firstTenants[0].id;
              resolvedTenantName = firstTenants[0].name;
              if (typeof window !== "undefined" && resolvedTenantId) {
                try {
                  localStorage.setItem("atbiz_dev_tenant_id", resolvedTenantId);
                } catch {}
              }
            }
          }
        }

        // Query assigned clients, modules & role permissions
        const [cRes, mRes, rpRes] = await Promise.all([
          supabase.from("user_client_assignments").select("client_id").eq("user_id", userId).eq("status", "active"),
          supabase.from("user_module_assignments").select("module_ids, module_id").eq("user_id", userId),
          prof.primary_role_id && resolvedTenantId
            ? supabase
                .from("role_permissions")
                .select("permission_id")
                .eq("tenant_id", resolvedTenantId)
                .eq("role_id", prof.primary_role_id)
            : Promise.resolve({ data: [] as any[] }),
        ]);

        const fullProf: UserProfile = {
          id: userId,
          email: userEmail,
          full_name: prof.full_name || userEmail.split("@")[0],
          phone: prof.phone,
          tenant_id: resolvedTenantId,
          tenant_name: resolvedTenantName,
          account_tier: prof.account_tier || "tenant_user",
          primary_role_id: prof.primary_role_id || null,
          role_name: prof.designation || undefined,
          designation: prof.designation || undefined,
          must_change_password: prof.must_change_password || false,
          assigned_client_ids: (cRes.data || []).map((r: any) => r.client_id),
          assigned_site_ids: [],
          assigned_modules: Array.from(
            new Set(
              (mRes.data || []).flatMap((r: any) =>
                Array.isArray(r.module_ids) && r.module_ids.length > 0
                  ? r.module_ids
                  : r.module_id
                    ? [r.module_id]
                    : []
              )
            )
          ),
          permissions: (rpRes.data || []).map((r: any) => r.permission_id),
        };
        if (typeof window !== "undefined") {
          try {
            localStorage.setItem("atbiz_cached_profile", JSON.stringify(fullProf));
          } catch {}
        }
        return fullProf;
      }
    } catch (err) {
      console.error("Error reading profile directly from Supabase:", err);
    }

    // Default fallback profile
    return {
      id: userId,
      email: userEmail,
      full_name: userEmail.split("@")[0],
      account_tier: "tenant_user",
      must_change_password: false,
      assigned_client_ids: [],
      assigned_site_ids: [],
      assigned_modules: ["resume_desk", "pipeline"],
    };
  };

  const refreshProfile = async () => {
    if (!session || !user) return;
    const p = await fetchUserProfile(session.access_token, user.id, user.email || "");
    if (p) setProfile(p);
  };

  useEffect(() => {
    // Read cached profile on client mount
    try {
      const cached = localStorage.getItem("atbiz_cached_profile");
      if (cached) setProfile(JSON.parse(cached));
    } catch {}

    // 1. Handle recovery token_hash in URL (from Resend password reset link), then check session
    const initAuth = async () => {
      if (typeof window !== "undefined") {
        const params = new URLSearchParams(window.location.search);
        const tokenHash = params.get("token_hash");
        const linkType = params.get("type");
        if (tokenHash && linkType === "recovery") {
          const { data, error } = await supabase.auth.verifyOtp({
            token_hash: tokenHash,
            type: "recovery",
          });
          if (!error && data?.session) {
            setIsPasswordRecovery(true);
          }
          window.history.replaceState({}, document.title, window.location.pathname);
        }
      }

      const { data: { session } } = await supabase.auth.getSession();
      setSession(session);
      setUser(session?.user ?? null);
      if (session?.user) {
        // If we already have a cached profile, release loading immediately for instantaneous UX
        const hasCachedProfile = !!localStorage.getItem("atbiz_cached_profile");
        if (hasCachedProfile) {
          setLoading(false);
        }
        const p = await fetchUserProfile(session.access_token, session.user.id, session.user.email || "");
        if (p) setProfile(p);
      }
      setLoading(false);
    };
    initAuth();

    // 2. Listen for auth changes
    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange(async (event, session) => {
      if (event === "PASSWORD_RECOVERY") {
        setIsPasswordRecovery(true);
      }
      setSession(session);
      setUser(session?.user ?? null);
      if (session?.user) {
        const p = await fetchUserProfile(session.access_token, session.user.id, session.user.email || "");
        if (p) setProfile(p);
      } else {
        setProfile(null);
        try {
          localStorage.removeItem("atbiz_cached_profile");
        } catch {}
      }
      setLoading(false);
    });

    return () => subscription.unsubscribe();
  }, []);

  const login = async (email: string, password: string) => {
    try {
      const { data, error } = await supabase.auth.signInWithPassword({
        email,
        password,
      });

      if (error) {
        return { error: error.message };
      }

      if (data.session && data.user) {
        setSession(data.session);
        setUser(data.user);
        const p = await fetchUserProfile(data.session.access_token, data.user.id, data.user.email || "");
        setProfile(p);
        return { mustChangePassword: p?.must_change_password ?? false, profile: p };
      }

      return {};
    } catch (err: any) {
      return { error: err.message || "An unexpected error occurred during sign in." };
    }
  };

  const logout = async () => {
    await supabase.auth.signOut();
    if (typeof window !== "undefined") {
      try {
        localStorage.removeItem("atbiz_dev_tenant_id");
        localStorage.removeItem("atbiz_cached_profile");
      } catch {}
    }
    setSession(null);
    setUser(null);
    setProfile(null);
  };

  const switchDeveloperTenant = async (tenantId: string) => {
    if (typeof window !== "undefined") {
      try {
        localStorage.setItem("atbiz_dev_tenant_id", tenantId);
        sessionStorage.removeItem("atbiz_cached_tree");
        sessionStorage.removeItem("atbiz_cached_candidates");
        sessionStorage.removeItem("atbiz_cached_total_count");
        sessionStorage.removeItem("atbiz_cached_candidates_count");
      } catch {}
    }
    if (session && user) {
      const p = await fetchUserProfile(session.access_token, user.id, user.email || "");
      setProfile(p);
    }
    if (typeof window !== "undefined") {
      window.location.reload();
    }
  };

  const changePassword = async (newPassword: string) => {
    if (!session) return { error: "No active session." };
    try {
      // 1. Update in backend to clear must_change_password
      const res = await fetch("/api/users/change-password", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${session.access_token}`,
        },
        body: JSON.stringify({ new_password: newPassword }),
      });

      if (!res.ok) {
        const data = await res.json();
        return { error: data.detail || "Failed to update password." };
      }

      // 2. Also sync with client-side Supabase Auth
      await supabase.auth.updateUser({ password: newPassword });

      // 3. Update local state
      if (profile) {
        setProfile({ ...profile, must_change_password: false });
      }
      setIsPasswordRecovery(false);

      return {};
    } catch (err: any) {
      return { error: err.message || "Failed to change password." };
    }
  };

  const isDeveloper = profile?.account_tier === "developer";
  const isSuperAdmin = isDeveloper || profile?.account_tier === "tenant_super_admin";
  const isAdmin = isSuperAdmin || profile?.account_tier === "tenant_admin";

  const canAccessClient = (clientId: string) => {
    if (isAdmin) return true;
    return profile?.assigned_client_ids.includes(clientId) ?? false;
  };

  const canAccessModule = (moduleId: string) => {
    if (isAdmin) return true;
    // Normalize module key
    const cleanId = moduleId.toLowerCase().replace(/\s+/g, "_");
    const assigned = profile?.assigned_modules || [];
    if (assigned.includes(cleanId)) return true;
    // Aliases between frontend names and database module keys
    if (cleanId === "resume_desk" && assigned.includes("screening")) return true;
    if (cleanId === "screening" && assigned.includes("resume_desk")) return true;
    if (cleanId === "pipeline" && assigned.includes("recruitment")) return true;
    if (cleanId === "recruitment" && assigned.includes("pipeline")) return true;
    return false;
  };

  const hasPermission = (permissionId: string) => {
    if (isSuperAdmin) return true;
    return (profile?.permissions || []).includes(permissionId);
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        session,
        profile,
        loading,
        isPasswordRecovery,
        clearPasswordRecovery: () => setIsPasswordRecovery(false),
        isDeveloper,
        isSuperAdmin,
        isAdmin,
        canAccessClient,
        canAccessModule,
        hasPermission,
        login,
        logout,
        changePassword,
        refreshProfile,
        switchDeveloperTenant,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}
