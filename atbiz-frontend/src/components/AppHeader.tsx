"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import { Building2, ChevronDown, LogOut, Check } from "lucide-react";

export type AppNavSection = "resume_desk" | "pipeline" | "offers" | "onboarding" | "employees" | "sites" | "attendance" | "mis" | "team";

interface AppHeaderProps {
  activeNav: AppNavSection;
  onSelectResumeDeskTab?: (tab: "Resume Desk" | "Pipeline") => void;
  fullWidth?: boolean;
}

interface TenantSummary {
  id: string;
  name: string;
  slug?: string;
  logo_url?: string | null;
}

export default function AppHeader({
  activeNav,
  onSelectResumeDeskTab,
  fullWidth = false,
}: AppHeaderProps) {
  const router = useRouter();
  const { user, session, profile, isAdmin, isDeveloper, canAccessModule, logout, switchDeveloperTenant } = useAuth();
  const [userDropdownOpen, setUserDropdownOpen] = useState(false);
  const [tenantDropdownOpen, setTenantDropdownOpen] = useState(false);
  const [tenantsList, setTenantsList] = useState<TenantSummary[]>([]);
  const [loadingTenants, setLoadingTenants] = useState(false);

  const brandName = profile?.tenant_name || "sparq";
  const logoUrl = profile?.tenant_logo_url;

  const openTenantSwitcher = async () => {
    const nextOpen = !tenantDropdownOpen;
    setTenantDropdownOpen(nextOpen);
    if (nextOpen && session?.access_token && tenantsList.length === 0) {
      setLoadingTenants(true);
      try {
        const res = await fetch("/api/users/tenants", {
          headers: { Authorization: `Bearer ${session.access_token}` },
        });
        if (res.ok) {
          const data = await res.json();
          setTenantsList(data.tenants || []);
        }
      } catch (e) {
        console.error("Failed to fetch tenants for switcher:", e);
      } finally {
        setLoadingTenants(false);
      }
    }
  };

  const navItemClass = (isActive: boolean) =>
    isActive
      ? "px-2.5 py-1 text-xs font-semibold text-slate-900 bg-slate-100 rounded-md"
      : "px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900 hover:bg-slate-100 rounded-md transition cursor-pointer";

  return (
    <header className="w-full bg-white border-b border-slate-200 sticky top-0 z-30">
      <div
        className={`${
          fullWidth ? "w-full px-4 sm:px-6" : "max-w-7xl mx-auto px-4 sm:px-6"
        } h-14 flex items-center justify-between gap-4`}
      >
        <div className="flex items-center gap-4 min-w-0">
          {isDeveloper ? (
            <div className="relative shrink-0">
              <button
                type="button"
                onClick={openTenantSwitcher}
                title="Switch Organization Tenant (Developer Mode)"
                className="flex items-center gap-2.5 px-1.5 py-1 -ml-1.5 rounded-lg hover:bg-slate-100 transition cursor-pointer"
              >
                {logoUrl ? (
                  <img
                    src={logoUrl}
                    alt={brandName}
                    className="w-8 h-8 rounded-lg object-contain bg-white border border-slate-200 p-0.5 shadow-2xs"
                  />
                ) : (
                  <div className="w-8 h-8 rounded-lg bg-slate-900 flex items-center justify-center text-white shadow-xs">
                    <Building2 className="w-4 h-4 text-white" />
                  </div>
                )}
                <div className="hidden sm:flex items-center gap-1.5 max-w-[260px]">
                  <span className="font-bold text-sm text-slate-900 tracking-tight truncate">
                    {brandName}
                  </span>
                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 text-[10px] font-semibold bg-slate-100 text-slate-600 border border-slate-200 rounded shrink-0">
                    Switch
                    <ChevronDown
                      className={`w-3 h-3 text-slate-500 transition-transform ${
                        tenantDropdownOpen ? "rotate-180" : ""
                      }`}
                    />
                  </span>
                </div>
              </button>

              {tenantDropdownOpen && (
                <>
                  <div
                    className="fixed inset-0 z-30"
                    onClick={() => setTenantDropdownOpen(false)}
                  />
                  <div className="absolute left-0 mt-1.5 w-72 bg-white border border-slate-200 rounded-lg shadow-lg py-1.5 z-40 text-xs">
                    <div className="px-3 py-1.5 text-[10px] font-semibold text-slate-400 uppercase tracking-wider border-b border-slate-100">
                      Switch Tenant (Developer)
                    </div>
                    <div className="max-h-64 overflow-y-auto py-1">
                      {loadingTenants ? (
                        <div className="px-3 py-2 text-slate-400">Loading tenants...</div>
                      ) : tenantsList.length === 0 ? (
                        <div className="px-3 py-2 text-slate-400">No tenants found</div>
                      ) : (
                        tenantsList.map((t) => {
                          const isCurrent = profile?.tenant_id === t.id;
                          return (
                            <button
                              key={t.id}
                              type="button"
                              onClick={async () => {
                                setTenantDropdownOpen(false);
                                if (!isCurrent) {
                                  await switchDeveloperTenant(t.id);
                                }
                              }}
                              className={`w-full text-left px-3 py-2 flex items-center justify-between gap-2 transition cursor-pointer ${
                                isCurrent
                                  ? "bg-slate-100 text-slate-900 font-semibold"
                                  : "text-slate-700 hover:bg-slate-50"
                              }`}
                            >
                              <div className="flex items-center gap-2 min-w-0">
                                {t.logo_url ? (
                                  <img
                                    src={t.logo_url}
                                    alt={t.name}
                                    className="w-6 h-6 rounded object-contain bg-white border border-slate-200 p-0.5 shrink-0"
                                  />
                                ) : (
                                  <div className="w-6 h-6 rounded bg-slate-100 border border-slate-200 flex items-center justify-center text-slate-500 shrink-0">
                                    <Building2 className="w-3 h-3" />
                                  </div>
                                )}
                                <span className="truncate">{t.name}</span>
                              </div>
                              {isCurrent && <Check className="w-3.5 h-3.5 text-emerald-600 shrink-0" />}
                            </button>
                          );
                        })
                      )}
                    </div>
                  </div>
                </>
              )}
            </div>
          ) : (
            <Link href="/" className="flex items-center gap-2.5 shrink-0">
              {logoUrl ? (
                <img
                  src={logoUrl}
                  alt={brandName}
                  className="w-8 h-8 rounded-lg object-contain bg-white border border-slate-200 p-0.5 shadow-2xs"
                />
              ) : (
                <div className="w-8 h-8 rounded-lg bg-slate-900 flex items-center justify-center text-white shadow-xs">
                  <Building2 className="w-4 h-4 text-white" />
                </div>
              )}
              <div className="hidden sm:block max-w-[180px] truncate">
                <span className="font-bold text-sm text-slate-900 tracking-tight truncate">
                  {brandName}
                </span>
              </div>
            </Link>
          )}

          <span className="text-slate-300 shrink-0">/</span>

          <nav className="flex items-center gap-1 overflow-x-auto">
            {onSelectResumeDeskTab ? (
              <button
                type="button"
                onClick={() => onSelectResumeDeskTab("Resume Desk")}
                className={navItemClass(activeNav === "resume_desk")}
              >
                Resume Desk
              </button>
            ) : (
              <Link href="/resume-desk" className={navItemClass(activeNav === "resume_desk")}>
                Resume Desk
              </Link>
            )}

            {onSelectResumeDeskTab ? (
              <button
                type="button"
                onClick={() => onSelectResumeDeskTab("Pipeline")}
                className={navItemClass(activeNav === "pipeline")}
              >
                Pipeline
              </button>
            ) : (
              <Link
                href="/resume-desk?tab=pipeline"
                className={navItemClass(activeNav === "pipeline")}
              >
                Pipeline
              </Link>
            )}

            <Link href="/offers" className={navItemClass(activeNav === "offers")}>
              Offers
            </Link>

            {(isAdmin || canAccessModule("onboarding")) && (
              <Link href="/onboarding" className={navItemClass(activeNav === "onboarding")}>
                Onboarding
              </Link>
            )}

            {(isAdmin || canAccessModule("employees")) && (
              <Link href="/employees" className={navItemClass(activeNav === "employees")}>
                Employees
              </Link>
            )}

            {(isAdmin || canAccessModule("attendance")) && (
              <Link href="/sites" className={navItemClass(activeNav === "sites")}>
                Sites
              </Link>
            )}

            {(isAdmin || canAccessModule("attendance")) && (
              <Link href="/attendance" className={navItemClass(activeNav === "attendance")}>
                Attendance
              </Link>
            )}

            {(isAdmin || canAccessModule("mis")) && (
              <Link href="/mis" className={navItemClass(activeNav === "mis")}>
                MIS
              </Link>
            )}

            {isAdmin && (
              <Link href="/team" className={navItemClass(activeNav === "team")}>
                Team
              </Link>
            )}
          </nav>
        </div>

        <div className="relative shrink-0">
          <button
            type="button"
            onClick={() => setUserDropdownOpen((prev) => !prev)}
            className="flex items-center gap-2 px-2.5 py-1 rounded-md border border-slate-200 hover:bg-slate-50 transition cursor-pointer"
          >
            <div className="w-5 h-5 rounded-full bg-slate-900 text-white flex items-center justify-center font-medium text-[10px]">
              {profile?.full_name?.charAt(0).toUpperCase() ||
                user?.email?.charAt(0).toUpperCase() ||
                "U"}
            </div>
            <span className="font-medium text-slate-700 text-xs hidden sm:inline max-w-[140px] truncate">
              {profile?.full_name || user?.email?.split("@")[0] || "User"}
            </span>
            <ChevronDown className="w-3 h-3 text-slate-400" />
          </button>

          {userDropdownOpen && (
            <>
              <div
                className="fixed inset-0 z-30"
                onClick={() => setUserDropdownOpen(false)}
              />
              <div className="absolute right-0 mt-1.5 w-52 bg-white border border-slate-200 rounded-md shadow-lg py-1.5 z-40 text-xs">
                <div className="px-3 py-2 border-b border-slate-100">
                  <div className="font-semibold text-slate-900 truncate">
                    {profile?.full_name || "User"}
                  </div>
                  <div className="text-[11px] text-slate-400 truncate">
                    {user?.email || ""}
                  </div>
                </div>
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
            </>
          )}
        </div>
      </div>
    </header>
  );
}
