"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import { Building2, ChevronDown, LogOut, Check, Shield, User as UserIcon } from "lucide-react";

export type AppNavSection =
  | "resume_desk"
  | "pipeline"
  | "offers"
  | "onboarding"
  | "employees"
  | "exits"
  | "sites"
  | "attendance"
  | "mis"
  | "team";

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

const SECTION_META: Record<AppNavSection, { title: string; subtitle: string }> = {
  resume_desk: {
    title: "Workforce Operations",
    subtitle: "Resume Desk & talent intake",
  },
  pipeline: {
    title: "Workforce Operations",
    subtitle: "Candidate screening & pipeline",
  },
  offers: {
    title: "Offer Management",
    subtitle: "Offer letters & approvals",
  },
  onboarding: {
    title: "Employee Onboarding",
    subtitle: "Document verification & checklists",
  },
  employees: {
    title: "Employee Directory",
    subtitle: "Active workforce & transfers",
  },
  exits: {
    title: "Employee Exits",
    subtitle: "Exited workforce, last working days & preserved records",
  },
  sites: {
    title: "Client Sites",
    subtitle: "Locations, shifts & headcount",
  },
  attendance: {
    title: "Attendance Operations",
    subtitle: "Daily punches & monthly muster",
  },
  mis: {
    title: "MIS & Analytics",
    subtitle: "Operational reports & metrics",
  },
  team: {
    title: "Team & Access",
    subtitle: "Roles, permissions & members",
  },
};

export default function AppHeader({
  activeNav,
  onSelectResumeDeskTab,
  fullWidth = false,
}: AppHeaderProps) {
  const router = useRouter();
  const {
    user,
    session,
    profile,
    isAdmin,
    isDeveloper,
    canAccessModule,
    logout,
    switchDeveloperTenant,
  } = useAuth();

  const [userDropdownOpen, setUserDropdownOpen] = useState(false);
  const [tenantDropdownOpen, setTenantDropdownOpen] = useState(false);
  const [tenantsList, setTenantsList] = useState<TenantSummary[]>([]);
  const [loadingTenants, setLoadingTenants] = useState(false);

  const brandName = profile?.tenant_name || "AT BiZ";
  const logoUrl = profile?.tenant_logo_url;

  const [formattedDate, setFormattedDate] = useState("");

  useEffect(() => {
    const timer = setTimeout(() => {
      setFormattedDate(
        new Intl.DateTimeFormat("en-GB", {
          weekday: "long",
          day: "numeric",
          month: "long",
          year: "numeric",
        }).format(new Date())
      );
    }, 0);
    return () => clearTimeout(timer);
  }, []);

  const roleLabel =
    profile?.designation ||
    profile?.role_name ||
    (isDeveloper ? "Developer" : isAdmin ? "Operations Manager" : "Team Member");

  const sectionMeta = SECTION_META[activeNav] ?? {
    title: "Workforce Operations",
    subtitle: "All client operations",
  };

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

  const containerClass = fullWidth
    ? "w-full px-4 sm:px-6"
    : "max-w-7xl mx-auto px-4 sm:px-6";

  const navItemClass = (isActive: boolean) =>
    isActive
      ? "relative px-3 pt-2 pb-2.5 text-xs sm:text-[13px] font-semibold text-white border-b-2 border-red-600 whitespace-nowrap transition-colors cursor-pointer"
      : "relative px-3 pt-2 pb-2.5 text-xs sm:text-[13px] font-medium text-white/55 hover:text-white border-b-2 border-transparent hover:border-white/25 whitespace-nowrap transition-colors cursor-pointer";

  return (
    <header className="w-full bg-black text-white border-b border-white/15 sticky top-0 z-30 shrink-0">
      {/* Top Utility Bar */}
      <div className="border-b border-white/10">
        <div
          className={`${containerClass} h-14 flex items-center justify-between gap-4`}
        >
          {/* Brand Logo & Subtitle */}
          <Link href="/" className="flex items-center gap-3 min-w-0 shrink-0 group">
            {logoUrl ? (
              <div className="h-9 px-2 rounded-lg bg-white flex items-center justify-center shadow-sm shrink-0">
                <img
                  src={logoUrl}
                  alt={brandName}
                  className="h-7 w-auto max-w-[84px] object-contain"
                />
              </div>
            ) : (
              <div className="h-9 w-9 rounded-lg bg-white text-black flex items-center justify-center shadow-sm shrink-0">
                <Building2 className="w-4 h-4 text-red-600" />
              </div>
            )}

            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <span className="font-bold text-sm text-white tracking-tight truncate max-w-[180px] sm:max-w-[240px]">
                  {brandName}
                </span>
                <span className="w-1.5 h-1.5 rounded-full bg-red-600 shrink-0" />
              </div>
              <p className="text-[10px] font-semibold tracking-[0.14em] uppercase text-red-500 leading-tight hidden sm:block">
                Workforce Intelligence
              </p>
            </div>
          </Link>

          {/* Right Controls: Role Badge & User Profile */}
          <div className="flex items-center gap-2.5 shrink-0">
            <div className="hidden md:flex items-center gap-2 px-3 py-1.5 rounded-lg bg-[#111111] border border-white/15 text-xs font-medium text-white/90">
              <Shield className="w-3.5 h-3.5 text-red-500 shrink-0" />
              <span className="max-w-[160px] truncate">{roleLabel}</span>
            </div>

            <div className="relative">
              <button
                type="button"
                onClick={() => setUserDropdownOpen((prev) => !prev)}
                aria-label="User menu"
                className="flex items-center gap-2 pl-1.5 pr-2.5 py-1 rounded-full bg-[#111111] border border-white/20 hover:border-red-500/70 transition cursor-pointer"
              >
                <div className="w-6 h-6 rounded-full bg-red-600 text-white flex items-center justify-center font-semibold text-[11px]">
                  {profile?.full_name?.charAt(0).toUpperCase() ||
                    user?.email?.charAt(0).toUpperCase() || (
                      <UserIcon className="w-3.5 h-3.5" />
                    )}
                </div>
                <span className="font-medium text-white text-xs hidden sm:inline max-w-[130px] truncate">
                  {profile?.full_name || user?.email?.split("@")[0] || "User"}
                </span>
                <ChevronDown
                  className={`w-3.5 h-3.5 text-white/60 transition-transform ${
                    userDropdownOpen ? "rotate-180" : ""
                  }`}
                />
              </button>

              {userDropdownOpen && (
                <>
                  <div
                    className="fixed inset-0 z-30"
                    onClick={() => setUserDropdownOpen(false)}
                  />
                  <div className="absolute right-0 mt-2 w-56 bg-[#0a0a0a] border border-white/15 rounded-lg shadow-2xl py-1.5 z-40 text-xs">
                    <div className="px-3.5 py-2.5 border-b border-white/10">
                      <div className="font-semibold text-white truncate">
                        {profile?.full_name || "User"}
                      </div>
                      <div className="text-[11px] text-white/50 truncate mt-0.5">
                        {user?.email || ""}
                      </div>
                      <div className="mt-1.5 inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-red-600/15 border border-red-600/30 text-[10px] font-semibold text-red-400">
                        <Shield className="w-2.5 h-2.5" />
                        <span>{roleLabel}</span>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={async () => {
                        setUserDropdownOpen(false);
                        await logout();
                        router.push("/login");
                      }}
                      className="w-full text-left px-3.5 py-2 text-red-500 hover:bg-red-600/15 flex items-center gap-2 font-medium transition cursor-pointer"
                    >
                      <LogOut className="w-3.5 h-3.5" />
                      <span>Sign Out</span>
                    </button>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Main Title + Organization Pill + Navigation Tabs */}
      <div className={containerClass}>
        <div className="pt-4 pb-3 flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-lg sm:text-xl font-bold text-white tracking-tight truncate">
              {sectionMeta.title}
            </h1>
            <p className="text-xs text-white/55 mt-0.5 flex items-center gap-1.5 truncate">
              {formattedDate && (
                <>
                  <span>{formattedDate}</span>
                  <span className="text-red-500">·</span>
                </>
              )}
              <span>{sectionMeta.subtitle}</span>
            </p>
          </div>

          {/* Tenant / Organization Pill */}
          {isDeveloper ? (
            <div className="relative shrink-0">
              <button
                type="button"
                onClick={openTenantSwitcher}
                title="Switch Organization Tenant (Developer Mode)"
                className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-[#111111] hover:bg-[#1a1a1a] border border-white/15 hover:border-red-500/60 text-xs font-medium text-white transition cursor-pointer"
              >
                <Building2 className="w-3.5 h-3.5 text-red-500 shrink-0" />
                <span className="max-w-[180px] truncate">{brandName}</span>
                <ChevronDown
                  className={`w-3.5 h-3.5 text-white/60 transition-transform ${
                    tenantDropdownOpen ? "rotate-180" : ""
                  }`}
                />
              </button>

              {tenantDropdownOpen && (
                <>
                  <div
                    className="fixed inset-0 z-30"
                    onClick={() => setTenantDropdownOpen(false)}
                  />
                  <div className="absolute right-0 mt-2 w-72 bg-[#0a0a0a] border border-white/15 rounded-lg shadow-2xl py-1.5 z-40 text-xs">
                    <div className="px-3 py-1.5 text-[10px] font-semibold text-red-500 uppercase tracking-wider border-b border-white/10">
                      Switch Tenant (Developer)
                    </div>
                    <div className="max-h-64 overflow-y-auto py-1">
                      {loadingTenants ? (
                        <div className="px-3 py-2 text-white/50">Loading tenants...</div>
                      ) : tenantsList.length === 0 ? (
                        <div className="px-3 py-2 text-white/50">No tenants found</div>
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
                                  ? "bg-white/10 text-white font-semibold"
                                  : "text-white/75 hover:bg-white/5 hover:text-white"
                              }`}
                            >
                              <div className="flex items-center gap-2 min-w-0">
                                {t.logo_url ? (
                                  <img
                                    src={t.logo_url}
                                    alt={t.name}
                                    className="w-6 h-6 rounded object-contain bg-white p-0.5 shrink-0"
                                  />
                                ) : (
                                  <div className="w-6 h-6 rounded bg-[#161616] border border-white/15 flex items-center justify-center text-white/60 shrink-0">
                                    <Building2 className="w-3 h-3" />
                                  </div>
                                )}
                                <span className="truncate">{t.name}</span>
                              </div>
                              {isCurrent && (
                                <Check className="w-3.5 h-3.5 text-red-500 shrink-0" />
                              )}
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
            <div className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-[#111111] border border-white/15 text-xs font-medium text-white/90 shrink-0">
              <Building2 className="w-3.5 h-3.5 text-red-500 shrink-0" />
              <span className="max-w-[180px] truncate">{brandName}</span>
            </div>
          )}
        </div>

        {/* Navigation Tabs */}
        <nav className="flex items-center gap-1 sm:gap-2 overflow-x-auto">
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

          {(isAdmin || canAccessModule("employees")) && (
            <Link href="/exits" className={navItemClass(activeNav === "exits")}>
              Exits
            </Link>
          )}

          {(isAdmin || canAccessModule("sites")) && (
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
    </header>
  );
}
