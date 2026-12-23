export interface SubModuleOption {
  id: string;
  label: string;
}

export interface ModuleOption {
  id: string;
  name: string;
  desc: string;
  subModules: SubModuleOption[];
}

export const AVAILABLE_MODULES: ModuleOption[] = [
  {
    id: "resume_desk",
    name: "Resume Desk",
    desc: "Resume intake, search & digital filters",
    subModules: [
      { id: "candidates:view", label: "Candidate View" },
      { id: "candidates:create", label: "Candidate Create" },
      { id: "candidates:edit", label: "Candidate Edit" },
      { id: "screening:view", label: "Screening View" },
      { id: "screening:evaluate", label: "Screening Evaluate" },
      { id: "voice_recordings:view", label: "Recordings View" },
      { id: "voice_recordings:upload", label: "Recordings Upload" },
    ],
  },
  {
    id: "pipeline",
    name: "Pipeline",
    desc: "Recruitment stages & Kanban board",
    subModules: [
      { id: "vacancies:view", label: "Vacancy View" },
      { id: "vacancies:create", label: "Vacancy Create" },
      { id: "vacancies:edit", label: "Vacancy Edit" },
    ],
  },
  {
    id: "offers",
    name: "Offer Management",
    desc: "Offer templates, PDF generation & dispatch",
    subModules: [
      { id: "offers:view", label: "Offer View" },
      { id: "offers:create", label: "Offer Create" },
      { id: "offers:approve", label: "Offer Approve" },
      { id: "offers:send", label: "Offer Send" },
    ],
  },
  {
    id: "onboarding",
    name: "Onboarding",
    desc: "Offer acceptance & document verification",
    subModules: [
      { id: "onboarding:view", label: "Onboarding View" },
      { id: "onboarding:verify", label: "Document Verify" },
      { id: "onboarding:approve", label: "Onboarding Approve" },
    ],
  },
  {
    id: "employees",
    name: "Employees",
    desc: "Active workforce & site allocations",
    subModules: [
      { id: "employees:view", label: "Employee View" },
      { id: "employees:manage", label: "Employee Manage" },
    ],
  },
  {
    id: "sites",
    name: "Sites",
    desc: "Site master, geo-fencing & position headcounts",
    subModules: [
      { id: "sites:view", label: "Site View" },
      { id: "sites:create", label: "Site Create" },
      { id: "sites:assign", label: "Site Assign" },
    ],
  },
  {
    id: "attendance",
    name: "Attendance",
    desc: "Shift logs, biometrics & site muster",
    subModules: [
      { id: "attendance:view", label: "Attendance View" },
      { id: "attendance:log", label: "Attendance Log" },
      { id: "attendance:edit", label: "Attendance Edit" },
    ],
  },
  {
    id: "mis",
    name: "MIS & Reports",
    desc: "Analytics & operational reporting",
    subModules: [
      { id: "mis:view", label: "MIS View" },
      { id: "mis:export", label: "MIS Export" },
    ],
  },
];

export function getSubModuleIdsForModules(moduleIds: string[]): string[] {
  const set = new Set<string>();
  for (const mod of AVAILABLE_MODULES) {
    if (moduleIds.includes(mod.id)) {
      for (const sub of mod.subModules) {
        set.add(sub.id);
      }
    }
  }
  return Array.from(set);
}

export function getAllowedSubModulesForModule(
  mod: ModuleOption,
  accountTier: string,
  rolePermissionsMap?: Record<string, string[]>
): SubModuleOption[] {
  if (accountTier === "developer" || accountTier === "tenant_super_admin") {
    return mod.subModules;
  }
  const rolePerms = rolePermissionsMap?.[accountTier];
  if (!rolePerms || rolePerms.length === 0) {
    return mod.subModules;
  }
  return mod.subModules.filter((sub) => rolePerms.includes(sub.id));
}

export function getDefaultSubModuleIdsForRole(
  moduleIds: string[],
  accountTier: string,
  rolePermissionsMap?: Record<string, string[]>
): string[] {
  const set = new Set<string>();
  for (const mod of AVAILABLE_MODULES) {
    if (moduleIds.includes(mod.id)) {
      for (const sub of getAllowedSubModulesForModule(mod, accountTier, rolePermissionsMap)) {
        set.add(sub.id);
      }
    }
  }
  return Array.from(set);
}

export function toggleModuleWithSubs(
  modId: string,
  prevModules: string[],
  prevPermissions: string[],
  accountTier = "tenant_super_admin",
  rolePermissionsMap?: Record<string, string[]>
): { modules: string[]; permissions: string[] } {
  const mod = AVAILABLE_MODULES.find((m) => m.id === modId);
  const modSubIds = mod
    ? getAllowedSubModulesForModule(mod, accountTier, rolePermissionsMap).map((s) => s.id)
    : [];
  const allModSubIds = mod ? mod.subModules.map((s) => s.id) : [];

  if (prevModules.includes(modId)) {
    return {
      modules: prevModules.filter((id) => id !== modId),
      permissions: prevPermissions.filter((pid) => !allModSubIds.includes(pid)),
    };
  }
  return {
    modules: [...prevModules, modId],
    permissions: Array.from(new Set([...prevPermissions, ...modSubIds])),
  };
}

export function toggleSubModuleWithParent(
  modId: string,
  subId: string,
  prevModules: string[],
  prevPermissions: string[]
): { modules: string[]; permissions: string[] } {
  const hasSub = prevPermissions.includes(subId);
  const nextPermissions = hasSub
    ? prevPermissions.filter((id) => id !== subId)
    : [...prevPermissions, subId];

  const nextModules =
    !hasSub && !prevModules.includes(modId)
      ? [...prevModules, modId]
      : prevModules;

  return { modules: nextModules, permissions: nextPermissions };
}
