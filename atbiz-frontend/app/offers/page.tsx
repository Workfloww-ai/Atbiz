"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import AppHeader from "@/src/components/AppHeader";
import ConfirmDialog from "@/src/components/ConfirmDialog";
import OfferEmailSettingsModal from "@/src/components/OfferEmailSettingsModal";
import {
  AlertCircle,
  ArrowLeft,
  Building2,
  Calendar,
  CheckCircle2,
  ChevronDown,
  Clock,
  Download,
  Edit3,
  Eye,
  FileCheck,
  FileText,
  History,
  LogOut,
  Mail,
  Plus,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  UserCheck,
  X,
} from "lucide-react";

async function parseJsonSafe(res: Response): Promise<any> {
  const rawText = await res.text();
  if (!rawText) return {};
  try {
    return JSON.parse(rawText);
  } catch {
    return { detail: rawText || `Server error (${res.status} ${res.statusText})` };
  }
}

interface PdfLayoutConfig {
  page_size: "A4" | "LETTER";
  font_family: "Helvetica" | "Times-Roman" | "Courier";
  font_size: number;
  margin_top_mm: number;
  margin_bottom_mm: number;
  margin_left_mm: number;
  margin_right_mm: number;
  primary_color: string;
  accent_color: string;
  text_color: string;
  muted_color: string;
  header_alignment: "left" | "center";
  header_title: string;
  header_subtitle: string;
  show_header_divider: boolean;
  show_subject_line: boolean;
  subject_template: string;
  show_candidate_block: boolean;
  show_salary_table: boolean;
  salary_table_title: string;
  salary_col_label: string;
  monthly_col_label: string;
  annual_col_label: string;
  total_row_label: string;
  show_signature_block: boolean;
  org_signatory_heading: string;
  signatory_name: string;
  signatory_title: string;
  candidate_acceptance_heading: string;
  footer_text: string;
  logo_width_mm: number;
}

const FALLBACK_PDF_LAYOUT: PdfLayoutConfig = {
  page_size: "A4",
  font_family: "Helvetica",
  font_size: 9.5,
  margin_top_mm: 18,
  margin_bottom_mm: 18,
  margin_left_mm: 20,
  margin_right_mm: 20,
  primary_color: "#0f172a",
  accent_color: "#f1f5f9",
  text_color: "#1e293b",
  muted_color: "#64748b",
  header_alignment: "left",
  header_title: "{{organization_name}}",
  header_subtitle: "Offer Reference: {{offer_reference}} | Date: {{offer_date}} | Client: {{client_name}}",
  show_header_divider: true,
  show_subject_line: true,
  subject_template: "Subject: Offer of Employment — {{designation}}",
  show_candidate_block: true,
  show_salary_table: true,
  salary_table_title: "Compensation Summary",
  salary_col_label: "Salary Component",
  monthly_col_label: "Monthly (INR)",
  annual_col_label: "Annual (INR)",
  total_row_label: "Total Gross / Annual CTC",
  show_signature_block: true,
  org_signatory_heading: "For {{organization_name}}",
  signatory_name: "Authorized Signatory",
  signatory_title: "HR Operations",
  candidate_acceptance_heading: "Candidate Acceptance",
  footer_text: "Confidential Employment Offer • {{client_name}}",
  logo_width_mm: 32,
};

interface OfferTemplate {
  id: string;
  tenant_id: string;
  client_id: string | null;
  client_name?: string;
  template_name: string;
  content: string;
  variables_schema?: Record<string, any>;
  pdf_layout?: Partial<PdfLayoutConfig>;
  logo_storage_path?: string | null;
  letterhead_storage_path?: string | null;
  is_active: boolean;
  created_by?: string | null;
  created_by_name?: string | null;
  created_by_email?: string | null;
  created_at: string;
  updated_at: string;
}

interface PlaceholderMeta {
  key: string;
  label: string;
  example: string;
}

interface OfferRecord {
  id: string;
  tenant_id: string;
  application_id: string;
  candidate_id?: string | null;
  candidate_name: string;
  candidate_email?: string | null;
  candidate_phone?: string | null;
  candidate_address?: string | null;
  client_id: string;
  client_name: string;
  site_id: string;
  site_name: string;
  attendance_site_id?: string | null;
  address_snapshot?: string | null;
  template_id?: string | null;
  template_name?: string;
  designation: string;
  gross_salary_monthly: number;
  ctc_annual: number;
  salary_breakup: Record<string, any>;
  joining_date: string;
  valid_until: string;
  offer_status: "draft" | "generated" | "sent" | "accepted" | "rejected" | "expired" | "cancelled";
  is_expired?: boolean;
  latest_document?: {
    id: string;
    storage_path: string;
    created_at: string;
  } | null;
  latest_email?: {
    id: string;
    recipient_email: string;
    delivery_status: string;
    created_at: string;
  } | null;
  created_by?: string | null;
  created_by_name?: string | null;
  created_by_email?: string | null;
  created_at: string;
  updated_at: string;
  rendered_preview?: string;
}

interface OfferStatusHistoryItem {
  id: string;
  from_status: string | null;
  to_status: string;
  reason?: string | null;
  changed_by_name?: string;
  changed_by_email?: string | null;
  created_at: string;
}

interface OfferEmailLogItem {
  id: string;
  recipient_email: string;
  subject: string;
  provider: string;
  provider_message_id?: string | null;
  delivery_status: "sent" | "dev_logged" | "failed";
  error_message?: string | null;
  sent_by_name?: string;
  created_at: string;
}

interface OfferDocumentItem {
  id: string;
  file_type: string;
  storage_path: string;
  hash_md5?: string | null;
  created_at: string;
}

interface CandidateOption {
  id: string;
  first_name: string;
  last_name?: string | null;
  email?: string | null;
  phone: string;
  location?: string | null;
  application_id?: string | null;
  client_id?: string | null;
  site_id?: string | null;
  role_name?: string | null;
  display_status?: string;
  contextual_role?: string;
  contextual_site?: string;
  locations_present?: {
    client_id?: string;
    site_id?: string;
    client_name?: string;
    site_name?: string;
    role_name?: string;
  }[];
}

interface ClientOption {
  id: string;
  name: string;
  sites: { id: string; name: string }[];
}

interface SalaryRow {
  label: string;
  amount: string;
}

interface AnnexureAItem {
  srNo: number;
  key: string;
  label: string;
  section: "A" | "B" | "D";
}

const ANNEXURE_A_ITEMS: AnnexureAItem[] = [
  { srNo: 1, key: "basic", label: "Basic", section: "A" },
  { srNo: 2, key: "hra", label: "HRA", section: "A" },
  { srNo: 3, key: "bonus_a", label: "Bonus", section: "A" },
  { srNo: 4, key: "additional_allowance", label: "Additional Allowance", section: "A" },
  { srNo: 5, key: "emp_pf", label: "Employee Contribution to Provident Fund", section: "B" },
  { srNo: 6, key: "emp_esic", label: "Employee Contribution to ESIC", section: "B" },
  { srNo: 7, key: "professional_tax", label: "Professional Tax", section: "B" },
  { srNo: 8, key: "emp_lwf", label: "Employee Contribution to Labour Welfare Fund", section: "B" },
  { srNo: 9, key: "empr_pf", label: "Employer Contribution to Provident Fund", section: "D" },
  { srNo: 10, key: "empr_esic", label: "Employer Contribution to ESIC", section: "D" },
  { srNo: 11, key: "empr_lwf", label: "Employer Contribution Labour Welfare Fund", section: "D" },
  { srNo: 12, key: "empr_medical_insurance", label: "Employer Contribution to Medical Insurance", section: "D" },
  { srNo: 13, key: "empr_term_insurance", label: "Employer Contribution to Term Insurance", section: "D" },
  { srNo: 14, key: "bonus_d", label: "Bonus", section: "D" },
];

type AnnexureValuesMap = Record<string, { monthly: string; annual: string }>;

function createEmptyAnnexureValues(): AnnexureValuesMap {
  const map: AnnexureValuesMap = {};
  for (const item of ANNEXURE_A_ITEMS) {
    map[item.key] = { monthly: "", annual: "" };
  }
  return map;
}

function formatInr(n: number): string {
  return n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

interface AttendanceSiteOption {
  id: string;
  client_id: string;
  state_site_id: string;
  code: string;
  name: string;
  address: string;
  status: string;
}

function computeAnnexureTotals(values: AnnexureValuesMap) {
  const num = (v: string) => {
    const parsed = parseFloat(v);
    return Number.isFinite(parsed) ? parsed : 0;
  };
  const sumSection = (sec: "A" | "B" | "D") => {
    let monthly = 0;
    let annual = 0;
    for (const item of ANNEXURE_A_ITEMS) {
      if (item.section !== sec) continue;
      const row = values[item.key];
      if (row) {
        monthly += num(row.monthly);
        annual += num(row.annual);
      }
    }
    return { monthly, annual };
  };
  const A = sumSection("A");
  const B = sumSection("B");
  const D = sumSection("D");
  const C = { monthly: A.monthly - B.monthly, annual: A.annual - B.annual };
  const E = { monthly: A.monthly + D.monthly, annual: A.annual + D.annual };
  return { A, B, C, D, E };
}

function annexureValuesFromBreakup(salaryBreakup?: Record<string, any> | null): AnnexureValuesMap {
  const map = createEmptyAnnexureValues();
  const rows = salaryBreakup?._annexure_a?.rows;
  if (!rows || typeof rows !== "object") return map;
  for (const item of ANNEXURE_A_ITEMS) {
    const r = rows[item.key];
    if (r && typeof r === "object") {
      const m = Number(r.monthly ?? 0);
      const a = Number(r.annual ?? 0);
      map[item.key] = {
        monthly: Number.isFinite(m) && m !== 0 ? String(m) : "",
        annual: Number.isFinite(a) && a !== 0 ? String(a) : "",
      };
    }
  }
  return map;
}

function buildAnnexurePayload(values: AnnexureValuesMap): Record<string, { monthly: number; annual: number }> {
  const payload: Record<string, { monthly: number; annual: number }> = {};
  for (const item of ANNEXURE_A_ITEMS) {
    const row = values[item.key];
    const m = parseFloat(row?.monthly || "0");
    const a = parseFloat(row?.annual || "0");
    payload[item.key] = {
      monthly: Number.isFinite(m) ? m : 0,
      annual: Number.isFinite(a) ? a : 0,
    };
  }
  return payload;
}

function updateAnnexureMonthly(prev: AnnexureValuesMap, key: string, val: string): AnnexureValuesMap {
  const trimmed = val.trim();
  let annual = "";
  if (trimmed !== "") {
    const parsed = parseFloat(trimmed);
    if (Number.isFinite(parsed) && parsed >= 0) {
      annual = String(Math.round(parsed * 12 * 100) / 100);
    }
  }
  return {
    ...prev,
    [key]: { ...prev[key], monthly: val, annual },
  };
}

function updateAnnexureAnnual(prev: AnnexureValuesMap, key: string, val: string): AnnexureValuesMap {
  return {
    ...prev,
    [key]: { ...prev[key], annual: val },
  };
}

function AnnexureATable({
  values,
  totals,
  onMonthlyChange,
  onAnnualChange,
}: {
  values: AnnexureValuesMap;
  totals: ReturnType<typeof computeAnnexureTotals>;
  onMonthlyChange: (key: string, val: string) => void;
  onAnnualChange: (key: string, val: string) => void;
}) {
  const renderRows = (section: "A" | "B" | "D") =>
    ANNEXURE_A_ITEMS.filter((i) => i.section === section).map((item) => (
      <tr key={item.key} className="border-b border-slate-200 bg-white">
        <td className="py-1 px-2 text-center text-slate-600 border-r border-slate-200">{item.srNo}</td>
        <td className="py-1 px-2.5 text-slate-800 border-r border-slate-200">{item.label}</td>
        <td className="py-1 px-1.5 border-r border-slate-200">
          <input
            type="number"
            min="0"
            step="0.01"
            placeholder="0.00"
            value={values[item.key]?.monthly || ""}
            onChange={(e) => onMonthlyChange(item.key, e.target.value)}
            className="w-full px-2 py-1 text-right border border-slate-200 rounded bg-white"
          />
        </td>
        <td className="py-1 px-1.5">
          <input
            type="number"
            min="0"
            step="0.01"
            placeholder="0.00"
            value={values[item.key]?.annual || ""}
            onChange={(e) => onAnnualChange(item.key, e.target.value)}
            className="w-full px-2 py-1 text-right border border-slate-200 rounded bg-white"
          />
        </td>
      </tr>
    ));

  return (
    <div>
      <div className="flex items-center justify-between mb-1.5">
        <label className="font-semibold text-slate-700">
          Annexure – A : Salary Package (INR)
        </label>
        <span className="text-[11px] text-slate-500">
          Enter Monthly (auto-calculates Annually) or Annually amounts; totals A–E calculate automatically
        </span>
      </div>
      <div className="border border-slate-300 rounded-lg overflow-hidden">
        <table className="w-full text-xs border-collapse">
          <thead>
            <tr className="bg-slate-200 text-slate-900 font-bold border-b border-slate-300">
              <th className="py-1.5 px-2 text-center w-12 border-r border-slate-300">Sr.No.</th>
              <th className="py-1.5 px-2.5 text-left border-r border-slate-300">Particulars</th>
              <th className="py-1.5 px-2 text-right w-32 border-r border-slate-300">Amount (Rs.) - Monthly</th>
              <th className="py-1.5 px-2 text-right w-32">Amount (Rs.) - Annually</th>
            </tr>
          </thead>
          <tbody>
            {renderRows("A")}
            <tr className="bg-slate-200/80 font-bold text-slate-900 border-b border-slate-300">
              <td className="py-1.5 px-2 border-r border-slate-300" />
              <td className="py-1.5 px-2.5 text-right border-r border-slate-300">Total Salary (A)</td>
              <td className="py-1.5 px-2 text-right border-r border-slate-300">{formatInr(totals.A.monthly)}</td>
              <td className="py-1.5 px-2 text-right">{formatInr(totals.A.annual)}</td>
            </tr>
            {renderRows("B")}
            <tr className="bg-slate-200/80 font-bold text-slate-900 border-b border-slate-300">
              <td className="py-1.5 px-2 border-r border-slate-300" />
              <td className="py-1.5 px-2.5 text-right border-r border-slate-300">Employee Statutory Contributions (B)</td>
              <td className="py-1.5 px-2 text-right border-r border-slate-300">{formatInr(totals.B.monthly)}</td>
              <td className="py-1.5 px-2 text-right">{formatInr(totals.B.annual)}</td>
            </tr>
            <tr className="bg-slate-200/80 font-bold text-slate-900 border-b border-slate-300">
              <td className="py-1.5 px-2 border-r border-slate-300" />
              <td className="py-1.5 px-2.5 text-right border-r border-slate-300">Net Salary/ In Hand Salary (C = A-B)</td>
              <td className="py-1.5 px-2 text-right border-r border-slate-300">{formatInr(totals.C.monthly)}</td>
              <td className="py-1.5 px-2 text-right">{formatInr(totals.C.annual)}</td>
            </tr>
            {renderRows("D")}
            <tr className="bg-slate-200/80 font-bold text-slate-900 border-b border-slate-300">
              <td className="py-1.5 px-2 border-r border-slate-300" />
              <td className="py-1.5 px-2.5 text-right border-r border-slate-300">Employer Statutory Contributions (D)</td>
              <td className="py-1.5 px-2 text-right border-r border-slate-300">{formatInr(totals.D.monthly)}</td>
              <td className="py-1.5 px-2 text-right">{formatInr(totals.D.annual)}</td>
            </tr>
            <tr className="bg-slate-300/80 font-bold text-slate-950">
              <td className="py-1.5 px-2 border-r border-slate-300" />
              <td className="py-1.5 px-2.5 text-right border-r border-slate-300">Total Compensation (E = A+D)</td>
              <td className="py-1.5 px-2 text-right border-r border-slate-300">{formatInr(totals.E.monthly)}</td>
              <td className="py-1.5 px-2 text-right">{formatInr(totals.E.annual)}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}

const OFFER_STATUS_META: Record<
  string,
  { label: string; bg: string; text: string; border: string; dot: string }
> = {
  draft: {
    label: "Draft",
    bg: "bg-slate-100",
    text: "text-slate-700",
    border: "border-slate-200",
    dot: "bg-slate-400",
  },
  generated: {
    label: "PDF Ready",
    bg: "bg-indigo-50",
    text: "text-indigo-700",
    border: "border-indigo-200",
    dot: "bg-indigo-500",
  },
  sent: {
    label: "Sent",
    bg: "bg-amber-50",
    text: "text-amber-700",
    border: "border-amber-200",
    dot: "bg-amber-500",
  },
  accepted: {
    label: "Accepted",
    bg: "bg-emerald-50",
    text: "text-emerald-700",
    border: "border-emerald-200",
    dot: "bg-emerald-500",
  },
  rejected: {
    label: "Rejected",
    bg: "bg-rose-50",
    text: "text-rose-700",
    border: "border-rose-200",
    dot: "bg-rose-500",
  },
  expired: {
    label: "Expired",
    bg: "bg-orange-50",
    text: "text-orange-700",
    border: "border-orange-200",
    dot: "bg-orange-500",
  },
  cancelled: {
    label: "Cancelled",
    bg: "bg-slate-100",
    text: "text-slate-500",
    border: "border-slate-200",
    dot: "bg-slate-400",
  },
};

export default function OffersPage() {
  const router = useRouter();
  const {
    user,
    session,
    profile,
    loading: authLoading,
    isAdmin,
    isDeveloper,
    canAccessModule,
    hasPermission,
    logout,
  } = useAuth();

  const hasAccess = isAdmin || canAccessModule("offers") || canAccessModule("onboarding");
  const canSendOffers = hasPermission("offers:send");

  // Navigation & Tabs
  const [activeTab, setActiveTab] = useState<"offers" | "templates">("offers");
  const [userDropdownOpen, setUserDropdownOpen] = useState(false);

  // Filters
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [clientFilter, setClientFilter] = useState("");

  // Core Data
  const [offers, setOffers] = useState<OfferRecord[]>([]);
  const [selectedOfferIds, setSelectedOfferIds] = useState<string[]>([]);
  const [loadingOffers, setLoadingOffers] = useState(true);
  const [templates, setTemplates] = useState<OfferTemplate[]>([]);
  const [loadingTemplates, setLoadingTemplates] = useState(false);
  const [placeholders, setPlaceholders] = useState<PlaceholderMeta[]>([]);
  const [defaultTemplateContent, setDefaultTemplateContent] = useState("");
  const [defaultPdfLayout, setDefaultPdfLayout] = useState<PdfLayoutConfig>(FALLBACK_PDF_LAYOUT);
  const [clients, setClients] = useState<ClientOption[]>([]);
  const [candidatesList, setCandidatesList] = useState<CandidateOption[]>([]);

  // Feedback Notice
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [confirmDialog, setConfirmDialog] = useState<{
    open: boolean;
    title: string;
    message: string;
    confirmLabel: string;
    onConfirm: () => Promise<void> | void;
  }>({
    open: false,
    title: "",
    message: "",
    confirmLabel: "Delete",
    onConfirm: () => {},
  });
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [bannerSuccess, setBannerSuccess] = useState<string | null>(null);

  // Create Offer Modal
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [emailSettingsModalOpen, setEmailSettingsModalOpen] = useState(false);
  const [candSearch, setCandSearch] = useState("");
  const [selectedCandidateId, setSelectedCandidateId] = useState("");
  const [formTemplateId, setFormTemplateId] = useState("");
  const [formSalutation, setFormSalutation] = useState<"Mr./Ms." | "Mr." | "Ms.">("Mr./Ms.");
  const [formDesignation, setFormDesignation] = useState("");
  const [formCandidateAddress, setFormCandidateAddress] = useState("");
  const [formCandidateLocation, setFormCandidateLocation] = useState("");
  const [formSiteAddress, setFormSiteAddress] = useState("");
  const [attendanceSitesList, setAttendanceSitesList] = useState<AttendanceSiteOption[]>([]);
  const [positionsList, setPositionsList] = useState<Array<{ id: string; code: string; name: string }>>([]);
  const [selectedAttendanceSiteId, setSelectedAttendanceSiteId] = useState("");
  const [showDraftSiteForm, setShowDraftSiteForm] = useState(false);
  const [draftSiteName, setDraftSiteName] = useState("");
  const [draftSiteWarnings, setDraftSiteWarnings] = useState<
    Array<{ site_id: string; code: string; name: string; address: string; similarity: number }>
  >([]);
  const [creatingDraftSite, setCreatingDraftSite] = useState(false);
  const [formOfferDate, setFormOfferDate] = useState("");
  const [formJoiningDate, setFormJoiningDate] = useState("");
  const [formValidUntil, setFormValidUntil] = useState("");
  const [formGeneratePdf, setFormGeneratePdf] = useState(true);
  const [annexureValues, setAnnexureValues] = useState<AnnexureValuesMap>(() => createEmptyAnnexureValues());
  const [creatingOffer, setCreatingOffer] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const handleAnnexureMonthlyChange = (key: string, val: string) => {
    setAnnexureValues((prev) => updateAnnexureMonthly(prev, key, val));
  };

  const handleAnnexureAnnualChange = (key: string, val: string) => {
    setAnnexureValues((prev) => updateAnnexureAnnual(prev, key, val));
  };

  const annexureTotals = useMemo(() => computeAnnexureTotals(annexureValues), [annexureValues]);

  // Offer Detail Drawer / Modal
  const [activeOfferId, setActiveOfferId] = useState<string | null>(null);
  const activeOfferIdRef = useRef<string | null>(null);
  const copyVerifyAbortRef = useRef<AbortController | null>(null);
  useEffect(() => {
    activeOfferIdRef.current = activeOfferId;
    if (copyVerifyAbortRef.current) {
      copyVerifyAbortRef.current.abort();
      copyVerifyAbortRef.current = null;
    }
    setCcVerifying(false);
    setBccVerifying(false);
  }, [activeOfferId]);
  const [activeOffer, setActiveOffer] = useState<OfferRecord | null>(null);
  const [activeDocs, setActiveDocs] = useState<OfferDocumentItem[]>([]);
  const [activeStatusHistory, setActiveStatusHistory] = useState<OfferStatusHistoryItem[]>([]);
  const [activeEmailLogs, setActiveEmailLogs] = useState<OfferEmailLogItem[]>([]);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);

  // Send Email inside Detail Modal
  const [sendRecipient, setSendRecipient] = useState("");
  const [sendCc, setSendCc] = useState<{ email: string; exists: boolean | null }[]>([]);
  const [sendCcInput, setSendCcInput] = useState("");
  const [ccVerifying, setCcVerifying] = useState(false);
  const [ccError, setCcError] = useState<string | null>(null);
  const [sendBcc, setSendBcc] = useState<{ email: string; exists: boolean | null }[]>([]);
  const [sendBccInput, setSendBccInput] = useState("");
  const [bccVerifying, setBccVerifying] = useState(false);
  const [bccError, setBccError] = useState<string | null>(null);
  const [sendSubject, setSendSubject] = useState("");
  const [sendMessage, setSendMessage] = useState("");
  const [sendEmailBody, setSendEmailBody] = useState("");
  const [sendVerified, setSendVerified] = useState(false);
  const [showEditOfferPdf, setShowEditOfferPdf] = useState(false);
  const [editOfferForm, setEditOfferForm] = useState({
    designation: "",
    gross_salary_monthly: "",
    ctc_annual: "",
    joining_date: "",
    valid_until: "",
    candidate_address: "",
    site_address: "",
    custom_template_content: "",
    revision_reason: "",
  });
  const [editAnnexureValues, setEditAnnexureValues] = useState<AnnexureValuesMap>(() => createEmptyAnnexureValues());
  const editAnnexureTotals = useMemo(() => computeAnnexureTotals(editAnnexureValues), [editAnnexureValues]);
  const [editAttendanceSitesList, setEditAttendanceSitesList] = useState<AttendanceSiteOption[]>([]);
  const [editSelectedAttendanceSiteId, setEditSelectedAttendanceSiteId] = useState("");
  const [statusReason, setStatusReason] = useState("");

  // Template Modal
  const [templateModalOpen, setTemplateModalOpen] = useState(false);
  const [editingTemplate, setEditingTemplate] = useState<OfferTemplate | null>(null);
  const [tplName, setTplName] = useState("");
  const [tplClientId, setTplClientId] = useState("");
  const [tplContent, setTplContent] = useState("");
  const [tplSignatoryName, setTplSignatoryName] = useState("HR Operations Lead");
  const [tplSignatoryTitle, setTplSignatoryTitle] = useState("Talent Acquisition & HR");
  const [tplIsActive, setTplIsActive] = useState(true);
  const [tplPdfLayout, setTplPdfLayout] = useState<PdfLayoutConfig>(FALLBACK_PDF_LAYOUT);
  const [tplLogoPath, setTplLogoPath] = useState<string | null>(null);
  const [uploadingLogo, setUploadingLogo] = useState(false);
  const [tplLetterheadPath, setTplLetterheadPath] = useState<string | null>(null);
  const [tplPendingLetterheadFile, setTplPendingLetterheadFile] = useState<File | null>(null);
  const [tplDragActive, setTplDragActive] = useState(false);
  const [uploadingLetterhead, setUploadingLetterhead] = useState(false);
  const [activePdfPreviewUrl, setActivePdfPreviewUrl] = useState<string | null>(null);
  const [showPdfPreview, setShowPdfPreview] = useState(true);
  const [previewingPdf, setPreviewingPdf] = useState(false);
  const [tplPreviewMode, setTplPreviewMode] = useState(false);
  const [savingTemplate, setSavingTemplate] = useState(false);
  const [tplError, setTplError] = useState<string | null>(null);

  // Auth Guard
  useEffect(() => {
    if (!authLoading && !user) {
      router.push("/login");
    }
  }, [authLoading, user, router]);

  // Read URL query params safely on client mount (?tab=templates, ?action=create&candidate_id=...)
  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const tab = params.get("tab");
    const action = params.get("action");
    const candidateId = params.get("candidate_id");
    if (tab === "templates") {
      setActiveTab("templates");
    }
    if (action === "create") {
      setCreateModalOpen(true);
      if (candidateId) {
        setSelectedCandidateId(candidateId);
      }
    }
  }, []);

  // Set default dates for Create Offer form
  useEffect(() => {
    if (!formOfferDate) {
      setFormOfferDate(new Date().toISOString().slice(0, 10));
    }
    if (!formJoiningDate) {
      const join = new Date();
      join.setDate(join.getDate() + 14);
      setFormJoiningDate(join.toISOString().slice(0, 10));
    }
    if (!formValidUntil) {
      const valid = new Date();
      valid.setDate(valid.getDate() + 7);
      setFormValidUntil(valid.toISOString().slice(0, 10));
    }
  }, [formOfferDate, formJoiningDate, formValidUntil]);

  const offersCacheKey = `atbiz_offers_cache_${profile?.tenant_id || "default"}`;

  // Hydrate immediately from sessionStorage so switching to Offers doesn't flash a loading screen
  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const raw = sessionStorage.getItem(offersCacheKey);
      if (raw) {
        const cached = JSON.parse(raw);
        if (Array.isArray(cached.offers)) {
          setOffers(cached.offers);
          setLoadingOffers(false);
        }
        if (Array.isArray(cached.templates)) setTemplates(cached.templates);
        if (Array.isArray(cached.clients)) setClients(cached.clients);
      }
    } catch {}
  }, [offersCacheKey]);

  const authHeaders = (): Record<string, string> => {
    const h: Record<string, string> = {};
    if (session?.access_token) h["Authorization"] = `Bearer ${session.access_token}`;
    if (isDeveloper && profile?.tenant_id) h["X-Tenant-Id"] = profile.tenant_id;
    return h;
  };

  // Fetch Offers
  const fetchOffers = async (showSpinner = false) => {
    if (showSpinner) setLoadingOffers(true);
    try {
      const params = new URLSearchParams({ limit: "100" });
      if (statusFilter !== "all") params.set("status", statusFilter);
      if (clientFilter) params.set("client_id", clientFilter);
      if (searchQuery.trim()) params.set("search", searchQuery.trim());
      const res = await fetch(`/api/offers?${params.toString()}`, { headers: authHeaders() });
      if (res.ok) {
        const data = await res.json();
        const nextOffers = data.data || [];
        setOffers(nextOffers);
        if (statusFilter === "all" && !clientFilter && !searchQuery.trim()) {
          try {
            const raw = sessionStorage.getItem(offersCacheKey);
            const prev = raw ? JSON.parse(raw) : {};
            sessionStorage.setItem(offersCacheKey, JSON.stringify({ ...prev, offers: nextOffers }));
          } catch {}
        }
      }
    } catch (err) {
      console.error("Failed to fetch offers:", err);
    } finally {
      setLoadingOffers(false);
    }
  };

  // Fetch Templates & Placeholders
  const fetchTemplatesAndMeta = async () => {
    setLoadingTemplates(true);
    try {
      const [tplRes, metaRes] = await Promise.all([
        fetch("/api/offers/templates", { headers: authHeaders() }),
        fetch("/api/offers/meta/placeholders", { headers: authHeaders() }),
      ]);
      if (tplRes.ok) {
        const data = await tplRes.json();
        const nextTemplates = data.templates || [];
        setTemplates(nextTemplates);
        try {
          const raw = sessionStorage.getItem(offersCacheKey);
          const prev = raw ? JSON.parse(raw) : {};
          sessionStorage.setItem(offersCacheKey, JSON.stringify({ ...prev, templates: nextTemplates }));
        } catch {}
      }
      if (metaRes.ok) {
        const meta = await metaRes.json();
        setPlaceholders(meta.placeholders || []);
        setDefaultTemplateContent(meta.default_content || "");
        if (meta.default_pdf_layout) {
          setDefaultPdfLayout({ ...FALLBACK_PDF_LAYOUT, ...meta.default_pdf_layout });
        }
      }
    } catch (err) {
      console.error("Failed to fetch offer templates:", err);
    } finally {
      setLoadingTemplates(false);
    }
  };

  // Fetch Clients & Candidates for creation
  const fetchClientsAndCandidates = async () => {
    try {
      const [treeRes, candRes] = await Promise.all([
        fetch("/api/candidates/meta/tree", { headers: authHeaders() }),
        fetch("/api/candidates?limit=200", { headers: authHeaders() }),
      ]);
      if (treeRes.ok) {
        const treeData = await treeRes.json();
        setClients(
          (treeData.tree || []).map((c: any) => ({
            id: c.id,
            name: c.name,
            sites: (c.sites || []).map((s: any) => ({ id: s.id, name: s.name })),
          }))
        );
      }
      if (candRes.ok) {
        const candData = await candRes.json();
        setCandidatesList(candData.data || []);
      }
    } catch (err) {
      console.error("Failed to load candidates/clients:", err);
    }
  };

  useEffect(() => {
    if (!authLoading && user && hasAccess) {
      fetchOffers(offers.length === 0);
      fetchTemplatesAndMeta();
      fetchClientsAndCandidates();
    }
  }, [authLoading, user, hasAccess, session?.access_token, profile?.tenant_id]);

  useEffect(() => {
    if (!authLoading && user && hasAccess) {
      fetchOffers(false);
    }
  }, [statusFilter, clientFilter, searchQuery]);

  // Prefill designation & client template when selecting a candidate
  const selectedCandidateObj = useMemo(
    () => candidatesList.find((c) => c.id === selectedCandidateId) || null,
    [candidatesList, selectedCandidateId]
  );

  useEffect(() => {
    if (!selectedCandidateObj) return;
    const role =
      selectedCandidateObj.contextual_role ||
      selectedCandidateObj.locations_present?.[0]?.role_name ||
      "";
    if (role && !formDesignation) {
      setFormDesignation(role);
    }
    if (selectedCandidateObj.location && !formCandidateAddress) {
      setFormCandidateAddress(selectedCandidateObj.location);
    }
    if (selectedCandidateObj.location && !formCandidateLocation) {
      setFormCandidateLocation(selectedCandidateObj.location);
    }
    const siteName =
      selectedCandidateObj.locations_present?.[0]?.site_name ||
      selectedCandidateObj.contextual_site ||
      "";
    if (siteName && !formSiteAddress) {
      setFormSiteAddress(siteName);
    }

    const loc0 = selectedCandidateObj.locations_present?.[0];
    const clientId = selectedCandidateObj.client_id || loc0?.client_id;
    const stateSiteId = selectedCandidateObj.site_id || loc0?.site_id;
    if (session?.access_token && stateSiteId) {
      const siteParams = new URLSearchParams();
      if (clientId) siteParams.set("client_id", clientId);
      siteParams.set("state_site_id", stateSiteId);
      fetch(`/api/sites?${siteParams.toString()}`, { headers: authHeaders() })
        .then((r) => (r.ok ? r.json() : { sites: [] }))
        .then((d) => {
          const allSites = d.sites || [];
          setAttendanceSitesList(allSites.filter((s: any) => s.state_site_id === stateSiteId));
        })
        .catch(() => setAttendanceSitesList([]));
      const posUrl = clientId
        ? `/api/sites/positions?client_id=${encodeURIComponent(clientId)}`
        : "/api/sites/positions";
      fetch(posUrl, { headers: authHeaders() })
        .then((r) => (r.ok ? r.json() : { positions: [] }))
        .then((d) => setPositionsList(d.positions || []))
        .catch(() => setPositionsList([]));
    } else {
      setAttendanceSitesList([]);
      setPositionsList([]);
    }
    setSelectedAttendanceSiteId("");
    setShowDraftSiteForm(false);
    setDraftSiteWarnings([]);
  }, [selectedCandidateObj]);

  const handleCreateDraftSiteInline = async (ignoreWarnings = false) => {
    const loc = selectedCandidateObj?.locations_present?.[0];
    const targetClientId = selectedCandidateObj?.client_id || loc?.client_id;
    const targetStateSiteId = selectedCandidateObj?.site_id || loc?.site_id;
    if (!targetClientId || !targetStateSiteId) {
      setCreateError("Candidate must have an application client and state before creating a site.");
      return;
    }
    if (!draftSiteName.trim() || !formSiteAddress.trim()) {
      setCreateError("Enter both Site Name and Site Address to create a Draft Site.");
      return;
    }
    setCreatingDraftSite(true);
    setCreateError(null);
    try {
      const res = await fetch("/api/sites", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({
          client_id: targetClientId,
          state_site_id: targetStateSiteId,
          name: draftSiteName.trim(),
          address: formSiteAddress.trim(),
          status: "DRAFT",
          ignore_warnings: ignoreWarnings,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.status === 409 && data.detail?.warnings) {
        setDraftSiteWarnings(data.detail.warnings);
        return;
      }
      if (!res.ok) {
        setCreateError(typeof data.detail === "string" ? data.detail : "Failed to create draft site.");
        return;
      }
      if (data.site) {
        setAttendanceSitesList((prev) => [data.site, ...prev]);
        setSelectedAttendanceSiteId(data.site.id);
        setFormSiteAddress(data.site.address || formSiteAddress);
        setShowDraftSiteForm(false);
        setDraftSiteName("");
        setDraftSiteWarnings([]);
      }
    } finally {
      setCreatingDraftSite(false);
    }
  };

  // Open Offer Detail
  const loadOfferPdfPreview = async (offerId: string) => {
    try {
      const res = await fetch(`/api/offers/${offerId}/document?t=${Date.now()}`, {
        headers: authHeaders(),
        cache: "no-store",
      });
      if (!res.ok) return;
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      setActivePdfPreviewUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return url;
      });
    } catch {
      // Ignore preview fetch errors
    }
  };

  const openOfferDetail = async (offerId: string) => {
    setActiveOfferId(offerId);
    setLoadingDetail(true);
    setStatusReason("");
    setSendSubject("");
    setSendMessage("");
    setSendEmailBody("");
    setSendVerified(false);
    setShowEditOfferPdf(false);
    setShowPdfPreview(true);
    setActivePdfPreviewUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    try {
      const res = await fetch(`/api/offers/${offerId}`, { headers: authHeaders() });
      if (res.ok) {
        const data = await res.json();
        setActiveOffer(data.offer);
        setActiveDocs(data.documents || []);
        setActiveStatusHistory(data.status_history || []);
        setActiveEmailLogs(data.email_logs || []);
        setSendRecipient(data.offer?.candidate_email || "");
        const o = data.offer || {};
        const orgName = o.organization_name || "AT BiZ Workforce Solutions Ltd.";
        setSendSubject(`Offer of Employment: ${o.designation || ""} (${o.client_name || ""}) - ${orgName}`);
        setSendEmailBody(
          `Dear ${o.candidate_name || "Candidate"},\n\n` +
          `Congratulations! We are pleased to extend an offer for the position of ${o.designation || ""} for ${o.client_name || ""} (${o.site_name || ""}).\n\n` +
          `Offer Summary:\n` +
          `- Role: ${o.designation || ""}\n` +
          `- Client & Site: ${o.client_name || ""} — ${o.site_name || ""}\n` +
          `- Monthly Gross / Annual CTC: INR ${o.gross_salary_monthly ?? ""} / INR ${o.ctc_annual ?? ""}\n` +
          `- Expected Joining Date: ${o.joining_date ? String(o.joining_date).slice(0, 10) : "TBD"}\n` +
          `- Offer Valid Until: ${o.valid_until ? String(o.valid_until).slice(0, 10) : "TBD"}\n\n` +
          `Please find your detailed Offer Letter attached as a PDF document. Kindly review all terms and reply to confirm your acceptance.`
        );
        setEditOfferForm({
          designation: o.designation || "",
          gross_salary_monthly: o.gross_salary_monthly != null ? String(o.gross_salary_monthly) : "",
          ctc_annual: o.ctc_annual != null ? String(o.ctc_annual) : "",
          joining_date: o.joining_date ? String(o.joining_date).slice(0, 10) : "",
          valid_until: o.valid_until ? String(o.valid_until).slice(0, 10) : "",
          candidate_address: o.candidate_address || "",
          site_address: o.site_name || "",
          custom_template_content: o.template_content || "",
          revision_reason: "",
        });
        setEditAnnexureValues(annexureValuesFromBreakup(o.salary_breakup));
        setEditSelectedAttendanceSiteId(o.attendance_site_id || "");
        if (o.client_id && o.site_id) {
          const siteParams = new URLSearchParams({
            client_id: o.client_id,
            state_site_id: o.site_id,
          });
          fetch(`/api/sites?${siteParams.toString()}`, { headers: authHeaders() })
            .then((r) => (r.ok ? r.json() : { sites: [] }))
            .then((d) => {
              const filtered: AttendanceSiteOption[] = (d.sites || []).filter(
                (s: any) => s.state_site_id === o.site_id
              );
              setEditAttendanceSitesList(filtered);
              if (!o.attendance_site_id) {
                const targetAddr = (o.address_snapshot || o.site_name || "").trim().toLowerCase();
                const matched = filtered.find(
                  (s) =>
                    (s.address || "").trim().toLowerCase() === targetAddr ||
                    (s.name || "").trim().toLowerCase() === targetAddr
                );
                if (matched) {
                  setEditSelectedAttendanceSiteId(matched.id);
                }
              }
            })
            .catch(() => setEditAttendanceSitesList([]));
        } else {
          setEditAttendanceSitesList([]);
        }
        setSendCc([]);
        setSendCcInput("");
        setCcError(null);
        setSendBcc([]);
        setSendBccInput("");
        setBccError(null);
        if ((data.documents || []).length > 0) {
          await loadOfferPdfPreview(offerId);
        }
      }
    } catch (err) {
      console.error("Error loading offer detail:", err);
    } finally {
      setLoadingDetail(false);
    }
  };

  // Create Offer Submit
  const handleCreateOffer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedCandidateId) {
      setCreateError("Please select a candidate.");
      return;
    }
    setCreateError(null);
    setCreatingOffer(true);

    const annexureRowsPayload = buildAnnexurePayload(annexureValues);

    try {
      const res = await fetch("/api/offers", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({
          candidate_id: selectedCandidateId,
          application_id: selectedCandidateObj?.application_id || undefined,
          template_id: formTemplateId || undefined,
          salutation: formSalutation,
          designation: formDesignation.trim(),
          candidate_address: formCandidateAddress.trim() || undefined,
          candidate_location: formCandidateLocation.trim() || undefined,
          site_address: formSiteAddress.trim() || undefined,
          attendance_site_id: selectedAttendanceSiteId || undefined,
          address_snapshot: formSiteAddress.trim() || undefined,
          offer_date: formOfferDate || undefined,
          gross_salary_monthly: Math.max(0, annexureTotals.A.monthly),
          ctc_annual: Math.max(0, annexureTotals.E.annual),
          salary_breakup: {
            _annexure_a: {
              rows: annexureRowsPayload,
            },
          },
          joining_date: formJoiningDate,
          valid_until: formValidUntil,
          generate_pdf: formGeneratePdf,
        }),
      });
      const data = await parseJsonSafe(res);
      if (!res.ok) {
        setCreateError(data.detail || `Failed to create offer (${res.status}).`);
        setCreatingOffer(false);
        return;
      }

      setCreateModalOpen(false);
      setSelectedCandidateId("");
      setFormSalutation("Mr./Ms.");
      setFormDesignation("");
      setFormCandidateAddress("");
      setFormCandidateLocation("");
      setFormSiteAddress("");
      setAnnexureValues(createEmptyAnnexureValues());
      setBannerSuccess("Offer created successfully.");
      setTimeout(() => setBannerSuccess(null), 4000);
      await fetchOffers();
      if (data.offer?.id) {
        openOfferDetail(data.offer.id);
      }
    } catch (err: any) {
      setCreateError(err.message || "Unexpected error creating offer.");
    } finally {
      setCreatingOffer(false);
    }
  };

  // Generate / Download PDF
  const handleGeneratePdf = async (offerId: string) => {
    setActionBusy("generate");
    setBannerError(null);
    try {
      const res = await fetch(`/api/offers/${offerId}/generate-pdf`, {
        method: "POST",
        headers: authHeaders(),
      });
      const data = await parseJsonSafe(res);
      if (!res.ok) {
        setBannerError(data.detail || `Failed to generate PDF (${res.status}).`);
        return;
      }
      setBannerSuccess("Offer letter PDF generated and stored.");
      setTimeout(() => setBannerSuccess(null), 4000);
      await fetchOffers();
      if (activeOfferId === offerId) await openOfferDetail(offerId);
    } catch (err: any) {
      setBannerError(err.message || "Error generating PDF.");
    } finally {
      setActionBusy(null);
    }
  };

  const handleDownloadPdf = async (offerId: string) => {
    try {
      const res = await fetch(`/api/offers/${offerId}/document`, { headers: authHeaders() });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        setBannerError(err.detail || "No PDF available yet. Click 'Generate PDF' first.");
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      window.open(url, "_blank", "noopener,noreferrer");
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (err: any) {
      setBannerError(err.message || "Failed to open offer PDF.");
    }
  };

  const executeDeleteOffer = async (offer: OfferRecord) => {
    setActionBusy(`delete-${offer.id}`);
    setBannerError(null);
    try {
      const res = await fetch(`/api/offers/${offer.id}`, {
        method: "DELETE",
        headers: authHeaders(),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setBannerError(data.detail || "Failed to delete offer.");
        return;
      }
      if (activeOfferId === offer.id) {
        setActiveOfferId(null);
        setActiveOffer(null);
      }
      setBannerSuccess(`Offer letter for ${offer.candidate_name} deleted.`);
      setTimeout(() => setBannerSuccess(null), 4000);
      setSelectedOfferIds((prev) => prev.filter((id) => id !== offer.id));
      await fetchOffers();
    } catch (err: any) {
      setBannerError(err.message || "Error deleting offer.");
    } finally {
      setActionBusy(null);
    }
  };

  const handleDeleteOffer = (offer: OfferRecord) => {
    setConfirmDialog({
      open: true,
      title: "Delete Offer Letter",
      message: `Are you sure you want to delete the offer letter for "${offer.candidate_name}" (${offer.designation})?\n\nThis action cannot be undone.`,
      confirmLabel: "Delete Offer",
      onConfirm: () => executeDeleteOffer(offer),
    });
  };

  const toggleSelectOffer = (offerId: string) => {
    setSelectedOfferIds((prev) =>
      prev.includes(offerId) ? prev.filter((id) => id !== offerId) : [...prev, offerId]
    );
  };

  const toggleSelectAllOffers = () => {
    if (offers.length > 0 && selectedOfferIds.length === offers.length) {
      setSelectedOfferIds([]);
    } else {
      setSelectedOfferIds(offers.map((o) => o.id));
    }
  };

  const executeBulkDeleteOffers = async () => {
    if (selectedOfferIds.length === 0) return;
    setActionBusy("bulk-delete");
    setBannerError(null);
    let deletedCount = 0;
    let failedCount = 0;
    for (const id of selectedOfferIds) {
      try {
        const res = await fetch(`/api/offers/${id}`, {
          method: "DELETE",
          headers: authHeaders(),
        });
        if (res.ok) {
          deletedCount += 1;
          if (activeOfferId === id) {
            setActiveOfferId(null);
            setActiveOffer(null);
          }
        } else {
          failedCount += 1;
        }
      } catch {
        failedCount += 1;
      }
    }
    setSelectedOfferIds([]);
    if (deletedCount > 0) {
      setBannerSuccess(`Deleted ${deletedCount} offer letter${deletedCount > 1 ? "s" : ""}.`);
      setTimeout(() => setBannerSuccess(null), 4000);
    }
    if (failedCount > 0) {
      setBannerError(`Failed to delete ${failedCount} offer letter${failedCount > 1 ? "s" : ""}.`);
    }
    await fetchOffers();
    setActionBusy(null);
  };

  const handleBulkDeleteOffers = () => {
    if (selectedOfferIds.length === 0) return;
    const count = selectedOfferIds.length;
    setConfirmDialog({
      open: true,
      title: "Delete Selected Offer Letters",
      message: `Are you sure you want to delete ${count} selected offer letter${count > 1 ? "s" : ""}?\n\nThis action cannot be undone.`,
      confirmLabel: `Delete (${count})`,
      onConfirm: executeBulkDeleteOffers,
    });
  };

  const handleAddCopyEmail = async (type: "cc" | "bcc") => {
    const raw = (type === "cc" ? sendCcInput : sendBccInput).trim().toLowerCase();
    const setError = type === "cc" ? setCcError : setBccError;
    const setVerifying = type === "cc" ? setCcVerifying : setBccVerifying;
    const list = type === "cc" ? sendCc : sendBcc;
    const setList = type === "cc" ? setSendCc : setSendBcc;
    const setInput = type === "cc" ? setSendCcInput : setSendBccInput;

    setError(null);
    if (!raw) return;

    if (raw === sendRecipient.trim().toLowerCase()) {
      setError("This email is already the primary recipient.");
      return;
    }
    if (list.some((item) => item.email === raw)) {
      setError(`Already added to ${type.toUpperCase()}.`);
      return;
    }

    const requestOfferId = activeOfferId;
    if (!requestOfferId) return;

    if (copyVerifyAbortRef.current) {
      copyVerifyAbortRef.current.abort();
    }
    const controller = new AbortController();
    copyVerifyAbortRef.current = controller;

    setVerifying(true);
    try {
      const res = await fetch("/api/offers/verify-email", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ email: raw }),
        signal: controller.signal,
      });
      const data = await res.json();
      if (activeOfferIdRef.current !== requestOfferId) return;
      if (!res.ok) {
        setError(data.detail || "Could not verify email address.");
        return;
      }
      if (!data.valid) {
        setError(data.reason || "Email address does not exist or is invalid.");
        return;
      }
      const verifiedEmail = data.email || raw;
      setList((prev) =>
        prev.some((item) => item.email === verifiedEmail)
          ? prev
          : [...prev, { email: verifiedEmail, exists: data.exists ?? null }]
      );
      setInput("");
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      if (activeOfferIdRef.current !== requestOfferId) return;
      setError("Failed to verify email address. Please try again.");
    } finally {
      if (copyVerifyAbortRef.current === controller) {
        copyVerifyAbortRef.current = null;
      }
      if (activeOfferIdRef.current === requestOfferId) {
        setVerifying(false);
      }
    }
  };

  // Save Offer PDF Edits & Regenerate
  const handleSaveOfferPdfEdits = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeOfferId) return;
    setActionBusy("edit-pdf");
    setBannerError(null);
    const editAnnexureRowsPayload = buildAnnexurePayload(editAnnexureValues);
    const hasEditAnnexureValues = Object.values(editAnnexureRowsPayload).some(
      (r) => r.monthly > 0 || r.annual > 0
    );
    const hadExistingAnnexure = Boolean(
      activeOffer?.salary_breakup?._annexure_a?.rows &&
      Object.keys(activeOffer.salary_breakup._annexure_a.rows).length > 0
    );
    const shouldSendAnnexure = hasEditAnnexureValues || hadExistingAnnexure;
    const computedGross = shouldSendAnnexure
      ? Math.max(0, editAnnexureTotals.A.monthly)
      : (editOfferForm.gross_salary_monthly !== "" ? Number(editOfferForm.gross_salary_monthly) : undefined);
    const computedCtc = shouldSendAnnexure
      ? Math.max(0, editAnnexureTotals.E.annual)
      : (editOfferForm.ctc_annual !== "" ? Number(editOfferForm.ctc_annual) : undefined);

    try {
      const patchRes = await fetch(`/api/offers/${activeOfferId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({
          designation: editOfferForm.designation.trim() || undefined,
          gross_salary_monthly: computedGross,
          ctc_annual: computedCtc,
          salary_breakup: shouldSendAnnexure
            ? {
                ...(activeOffer?.salary_breakup || {}),
                _annexure_a: {
                  rows: editAnnexureRowsPayload,
                },
              }
            : undefined,
          joining_date: editOfferForm.joining_date || undefined,
          valid_until: editOfferForm.valid_until || undefined,
          candidate_address: editOfferForm.candidate_address,
          site_address: editOfferForm.site_address.trim() || undefined,
          attendance_site_id: editSelectedAttendanceSiteId || undefined,
          address_snapshot: editOfferForm.site_address.trim() || undefined,
          revision_reason:
            activeOffer?.offer_status === "sent"
              ? (editOfferForm.revision_reason.trim() || "Offer amended/revised after sending")
              : undefined,
        }),
      });
      const patchData = await patchRes.json().catch(() => ({}));
      if (!patchRes.ok) {
        setBannerError(patchData.detail || "Failed to update offer details.");
        return;
      }
      const genRes = await fetch(`/api/offers/${activeOfferId}/generate-pdf`, {
        method: "POST",
        headers: authHeaders(),
      });
      const genData = await genRes.json().catch(() => ({}));
      if (!genRes.ok) {
        setBannerError(genData.detail || "Offer updated, but PDF regeneration failed.");
        return;
      }
      const wasSent = activeOffer?.offer_status === "sent";
      setShowEditOfferPdf(false);
      setSendVerified(false);
      setBannerSuccess(
        wasSent
          ? "Revised Offer PDF regenerated. Email prefilled as Revised Offer — review & re-send below."
          : "Offer PDF updated and regenerated."
      );
      setTimeout(() => setBannerSuccess(null), 5000);
      await fetchOffers();
      await openOfferDetail(activeOfferId);
      if (wasSent && activeOffer) {
        const orgName = (activeOffer as any).organization_name || "AT BiZ Workforce Solutions Ltd.";
        const newDesig = editOfferForm.designation.trim() || activeOffer.designation;
        const newGross = computedGross != null ? String(computedGross) : String(activeOffer.gross_salary_monthly ?? "");
        const newCtc = computedCtc != null ? String(computedCtc) : String(activeOffer.ctc_annual ?? "");
        const newJoin = editOfferForm.joining_date || (activeOffer.joining_date ? String(activeOffer.joining_date).slice(0, 10) : "TBD");
        const newValid = editOfferForm.valid_until || (activeOffer.valid_until ? String(activeOffer.valid_until).slice(0, 10) : "TBD");
        const newSite = editOfferForm.site_address.trim() || activeOffer.site_name || "";
        setSendSubject(`Revised Offer of Employment: ${newDesig} (${activeOffer.client_name}) - ${orgName}`);
        setSendEmailBody(
          `Dear ${activeOffer.candidate_name || "Candidate"},\n\n` +
          `Please disregard our earlier offer email and find the revised/corrected Offer Letter attached for the position of ${newDesig} for ${activeOffer.client_name || ""} (${newSite}).\n\n` +
          `Revised Offer Summary:\n` +
          `- Role: ${newDesig}\n` +
          `- Client & Site: ${activeOffer.client_name || ""} — ${newSite}\n` +
          `- Monthly Gross / Annual CTC: INR ${newGross} / INR ${newCtc}\n` +
          `- Expected Joining Date: ${newJoin}\n` +
          `- Offer Valid Until: ${newValid}\n\n` +
          `Kindly review the attached revised Offer Letter PDF and confirm your acceptance.`
        );
      }
    } catch (err: any) {
      setBannerError(err.message || "Error updating offer PDF.");
    } finally {
      setActionBusy(null);
    }
  };

  // Send Email
  const handleSendOfferEmail = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeOfferId) return;
    if (sendCcInput.trim() || sendBccInput.trim()) {
      setBannerError("Please click 'Add' (or clear) the pending CC/BCC email before sending.");
      return;
    }
    setActionBusy("send");
    setBannerError(null);
    try {
      const res = await fetch(`/api/offers/${activeOfferId}/send`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({
          recipient_email: sendRecipient.trim() || undefined,
          cc: sendCc.length > 0 ? sendCc.map((c) => c.email) : undefined,
          bcc: sendBcc.length > 0 ? sendBcc.map((b) => b.email) : undefined,
          subject: sendSubject.trim() || undefined,
          message: sendMessage.trim() || undefined,
          email_body: sendEmailBody.trim() || undefined,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setBannerError(data.detail || "Failed to send offer email.");
        return;
      }
      setBannerSuccess(
        data.delivery?.delivery_status === "dev_logged"
          ? "Offer email logged in development mode (RESEND_API_KEY not set)."
          : `Offer letter PDF sent to ${sendRecipient}.`
      );
      setSendCc([]);
      setSendBcc([]);
      setSendCcInput("");
      setSendBccInput("");
      setCcError(null);
      setBccError(null);
      setTimeout(() => setBannerSuccess(null), 5000);
      await fetchOffers();
      await openOfferDetail(activeOfferId);
    } catch (err: any) {
      setBannerError(err.message || "Error sending offer email.");
    } finally {
      setActionBusy(null);
    }
  };

  // Update Offer Status
  const handleUpdateOfferStatus = async (offerId: string, newStatus: string) => {
    setActionBusy(newStatus);
    setBannerError(null);
    try {
      const res = await fetch(`/api/offers/${offerId}/status`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({
          offer_status: newStatus,
          reason: statusReason.trim() || undefined,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        setBannerError(data.detail || "Failed to update offer status.");
        return;
      }
      setStatusReason("");
      setBannerSuccess(`Offer status updated to '${newStatus}'.`);
      setTimeout(() => setBannerSuccess(null), 4000);
      await fetchOffers();
      if (activeOfferId === offerId) await openOfferDetail(offerId);
    } catch (err: any) {
      setBannerError(err.message || "Error updating offer status.");
    } finally {
      setActionBusy(null);
    }
  };

  // Expire Overdue Offers
  const handleExpireOverdue = async () => {
    setActionBusy("expire");
    try {
      const res = await fetch("/api/offers/expire-overdue", {
        method: "POST",
        headers: authHeaders(),
      });
      const data = await res.json();
      if (res.ok) {
        setBannerSuccess(`Marked ${data.expired_count || 0} overdue offer(s) as expired.`);
        setTimeout(() => setBannerSuccess(null), 4000);
        fetchOffers();
      }
    } finally {
      setActionBusy(null);
    }
  };

  // Template Modal Helpers
  const openCreateTemplateModal = () => {
    setEditingTemplate(null);
    setTplName("");
    setTplClientId("");
    setTplContent(defaultTemplateContent);
    setTplSignatoryName(defaultPdfLayout.signatory_name || "HR Operations Lead");
    setTplSignatoryTitle(defaultPdfLayout.signatory_title || "Talent Acquisition & HR");
    setTplPdfLayout({ ...defaultPdfLayout });
    setTplLogoPath(null);
    setTplLetterheadPath(null);
    setTplPendingLetterheadFile(null);
    setTplIsActive(true);
    setTplPreviewMode(false);
    setTplError(null);
    setTemplateModalOpen(true);
  };

  const openEditTemplateModal = (tpl: OfferTemplate) => {
    const mergedLayout: PdfLayoutConfig = {
      ...defaultPdfLayout,
      ...(tpl.pdf_layout || {}),
    };
    setEditingTemplate(tpl);
    setTplName(tpl.template_name);
    setTplClientId(tpl.client_id || "");
    setTplContent(tpl.content);
    setTplSignatoryName(mergedLayout.signatory_name || tpl.variables_schema?.signatory_name || "HR Operations Lead");
    setTplSignatoryTitle(mergedLayout.signatory_title || tpl.variables_schema?.signatory_title || "Talent Acquisition & HR");
    setTplPdfLayout(mergedLayout);
    setTplLogoPath(tpl.logo_storage_path || null);
    setTplLetterheadPath(tpl.letterhead_storage_path || null);
    setTplPendingLetterheadFile(null);
    setTplIsActive(tpl.is_active);
    setTplPreviewMode(false);
    setTplError(null);
    setTemplateModalOpen(true);
  };

  const handleSaveTemplate = async (e: React.FormEvent) => {
    e.preventDefault();
    setTplError(null);
    setSavingTemplate(true);
    try {
      const mergedLayout: PdfLayoutConfig = {
        ...tplPdfLayout,
        signatory_name: tplSignatoryName.trim() || "Authorized Signatory",
        signatory_title: tplSignatoryTitle.trim() || "HR Operations",
      };
      const payload: Record<string, any> = {
        template_name: tplName.trim(),
        client_id: tplClientId || null,
        clear_client: !tplClientId,
        content: tplContent,
        variables_schema: {
          signatory_name: mergedLayout.signatory_name,
          signatory_title: mergedLayout.signatory_title,
        },
        pdf_layout: mergedLayout,
        is_active: tplIsActive,
      };
      const url = editingTemplate
        ? `/api/offers/templates/${editingTemplate.id}`
        : "/api/offers/templates";
      const method = editingTemplate ? "PATCH" : "POST";
      const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        setTplError(data.detail || "Failed to save template.");
        return;
      }
      const savedTemplateId = data.template?.id || editingTemplate?.id;
      if (tplPendingLetterheadFile && savedTemplateId) {
        const lhForm = new FormData();
        lhForm.append("file", tplPendingLetterheadFile);
        const lhRes = await fetch(`/api/offers/templates/${savedTemplateId}/letterhead`, {
          method: "POST",
          headers: authHeaders(),
          body: lhForm,
        });
        if (!lhRes.ok) {
          const lhErr = await lhRes.json().catch(() => ({}));
          setTplError(lhErr.detail || "Template saved, but letterhead PDF upload failed.");
          await fetchTemplatesAndMeta();
          return;
        }
      }
      setTplPendingLetterheadFile(null);
      setTemplateModalOpen(false);
      setBannerSuccess(editingTemplate ? "Offer template & PDF format updated." : "Offer template & PDF format created.");
      setTimeout(() => setBannerSuccess(null), 4000);
      fetchTemplatesAndMeta();
    } catch (err: any) {
      setTplError(err.message || "Unexpected error saving template.");
    } finally {
      setSavingTemplate(false);
    }
  };

  const handleUploadTemplateLogo = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !editingTemplate) return;
    setUploadingLogo(true);
    setTplError(null);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch(`/api/offers/templates/${editingTemplate.id}/logo`, {
        method: "POST",
        headers: authHeaders(),
        body: formData,
      });
      const data = await res.json();
      if (!res.ok) {
        setTplError(data.detail || "Failed to upload client logo.");
        return;
      }
      setTplLogoPath(data.logo_storage_path);
      fetchTemplatesAndMeta();
    } catch (err: any) {
      setTplError(err.message || "Error uploading logo.");
    } finally {
      setUploadingLogo(false);
    }
  };

  const handleRemoveTemplateLogo = async () => {
    if (!editingTemplate) return;
    setUploadingLogo(true);
    try {
      const res = await fetch(`/api/offers/templates/${editingTemplate.id}/logo`, {
        method: "DELETE",
        headers: authHeaders(),
      });
      if (res.ok) {
        setTplLogoPath(null);
        fetchTemplatesAndMeta();
      }
    } finally {
      setUploadingLogo(false);
    }
  };

  const handleUploadTemplateLetterhead = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !editingTemplate) return;
    setUploadingLetterhead(true);
    setTplError(null);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch(`/api/offers/templates/${editingTemplate.id}/letterhead`, {
        method: "POST",
        headers: authHeaders(),
        body: formData,
      });
      const data = await res.json();
      if (!res.ok) {
        setTplError(data.detail || "Failed to upload letterhead PDF.");
        return;
      }
      setTplLetterheadPath(data.letterhead_storage_path);
      fetchTemplatesAndMeta();
    } catch (err: any) {
      setTplError(err.message || "Error uploading letterhead PDF.");
    } finally {
      setUploadingLetterhead(false);
    }
  };

  const handleRemoveTemplateLetterhead = async () => {
    if (!editingTemplate) return;
    setUploadingLetterhead(true);
    try {
      const res = await fetch(`/api/offers/templates/${editingTemplate.id}/letterhead`, {
        method: "DELETE",
        headers: authHeaders(),
      });
      if (res.ok) {
        setTplLetterheadPath(null);
        fetchTemplatesAndMeta();
      }
    } finally {
      setUploadingLetterhead(false);
    }
  };

  const handlePreviewTemplatePdf = async () => {
    setPreviewingPdf(true);
    setTplError(null);
    try {
      const mergedLayout: PdfLayoutConfig = {
        ...tplPdfLayout,
        signatory_name: tplSignatoryName.trim() || "Authorized Signatory",
        signatory_title: tplSignatoryTitle.trim() || "HR Operations",
      };
      const res = await fetch("/api/offers/templates/preview-pdf", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({
          content: tplContent,
          pdf_layout: mergedLayout,
          client_id: tplClientId || undefined,
          template_id: editingTemplate?.id || undefined,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        setTplError(err.detail || "Failed to generate PDF preview.");
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      window.open(url, "_blank", "noopener,noreferrer");
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (err: any) {
      setTplError(err.message || "Failed to preview PDF.");
    } finally {
      setPreviewingPdf(false);
    }
  };

  const executeDeleteTemplate = async (tplId: string) => {
    try {
      const res = await fetch(`/api/offers/templates/${tplId}`, {
        method: "DELETE",
        headers: authHeaders(),
      });
      if (res.ok) {
        setBannerSuccess("Template deleted.");
        setTimeout(() => setBannerSuccess(null), 3000);
        fetchTemplatesAndMeta();
      } else {
        const err = await res.json().catch(() => ({}));
        setBannerError(err.detail || "Failed to delete template.");
      }
    } catch (err: any) {
      setBannerError(err.message || "Error deleting template.");
    }
  };

  const handleDeleteTemplate = (tplId: string) => {
    setConfirmDialog({
      open: true,
      title: "Delete Offer Template",
      message: "Are you sure you want to delete this offer template? This action cannot be undone.",
      confirmLabel: "Delete Template",
      onConfirm: () => executeDeleteTemplate(tplId),
    });
  };

  const insertPlaceholder = (key: string) => {
    setTplContent((prev) => `${prev}${prev.endsWith(" ") || prev.endsWith("\n") ? "" : " "}{{${key}}}`);
  };

  const renderSampleTemplatePreview = useMemo(() => {
    let out = tplContent || "";
    for (const p of placeholders) {
      out = out.replaceAll(`{{${p.key}}}`, p.example);
    }
    return out;
  }, [tplContent, placeholders]);

  const formatTime = (iso?: string | null) => {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleDateString("en-IN", {
        day: "numeric",
        month: "short",
        year: "numeric",
        hour: "numeric",
        minute: "2-digit",
        hour12: true,
      });
    } catch {
      return iso;
    }
  };

  const formatDateOnly = (iso?: string | null) => {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleDateString("en-IN", {
        day: "numeric",
        month: "short",
        year: "numeric",
      });
    } catch {
      return iso;
    }
  };

  const formatMoney = (val?: number | null) =>
    Number(val || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 });

  // KPI Metrics
  const stats = useMemo(() => {
    return {
      total: offers.length,
      draftOrReady: offers.filter((o) => o.offer_status === "draft" || o.offer_status === "generated").length,
      sent: offers.filter((o) => o.offer_status === "sent").length,
      accepted: offers.filter((o) => o.offer_status === "accepted").length,
      rejectedOrExpired: offers.filter((o) => o.offer_status === "rejected" || o.offer_status === "expired").length,
    };
  }, [offers]);

  const offeredCandidateIds = useMemo(() => {
    const ids = new Set<string>();
    for (const o of offers) {
      if (o.candidate_id && (o.offer_status === "sent" || o.offer_status === "accepted")) {
        ids.add(o.candidate_id);
      }
    }
    return ids;
  }, [offers]);

  const filteredCandidates = useMemo(() => {
    const q = candSearch.trim().toLowerCase();
    return candidatesList
      .filter((c) => {
        if (offeredCandidateIds.has(c.id)) return false;
        const st = (c.display_status || "").toLowerCase();
        if (st === "offer sent" || st === "accepted") return false;
        if (!q) return true;
        const name = `${c.first_name} ${c.last_name || ""}`.toLowerCase();
        return name.includes(q) || (c.email || "").toLowerCase().includes(q) || c.phone.includes(q);
      })
      .slice(0, 50);
  }, [candidatesList, candSearch, offeredCandidateIds]);

  if (authLoading) {
    return (
      <div className="flex h-screen w-full items-center justify-center bg-[#f8fafc]">
        <div className="flex flex-col items-center gap-3 text-center">
          <RefreshCw className="w-6 h-6 animate-spin text-slate-800" />
          <p className="text-xs font-semibold text-slate-700">Loading Offer Management...</p>
        </div>
      </div>
    );
  }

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

  if (!hasAccess) {
    return (
      <div className="min-h-screen bg-[#f8fafc] flex flex-col items-center justify-center p-4">
        <div className="max-w-md w-full bg-white border border-slate-200 rounded-xl p-8 text-center shadow-lg">
          <div className="w-12 h-12 rounded-xl bg-amber-50 border border-amber-200 flex items-center justify-center mx-auto mb-4 text-amber-600">
            <ShieldCheck className="w-6 h-6" />
          </div>
          <h2 className="text-base font-bold text-slate-900">Offer Management Permission Required</h2>
          <p className="text-xs text-slate-600 mt-2 leading-relaxed">
            Your account does not currently have access to the Offer Management module. Ask your administrator to enable it in Team Management.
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
      {/* Top Navbar */}
      <AppHeader activeNav="offers" />

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6 space-y-5">
        {/* Notifications */}
        {bannerError && (
          <div className="p-3 bg-rose-50 border border-rose-200 text-rose-800 rounded-xl text-xs flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <AlertCircle className="w-4 h-4 text-rose-600 shrink-0" />
              <span>{bannerError}</span>
            </div>
            <button onClick={() => setBannerError(null)} className="text-rose-500 hover:text-rose-700">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}
        {bannerSuccess && (
          <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-xl text-xs flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
              <span>{bannerSuccess}</span>
            </div>
            <button onClick={() => setBannerSuccess(null)} className="text-emerald-600 hover:text-emerald-800">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* Banner */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 bg-white border border-slate-200 p-5 rounded-xl shadow-xs">
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-lg font-bold text-slate-900">Offer Letter Management</h1>

            </div>
            <p className="text-xs text-slate-500 mt-1">
              Configure client-specific templates, generate PDF offer letters, dispatch via email, and track acceptance history.
            </p>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            {isDeveloper && (
              <button
                type="button"
                onClick={() => setEmailSettingsModalOpen(true)}
                className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 rounded-lg transition cursor-pointer"
              >
                <Mail className="w-3.5 h-3.5 text-slate-500" />
                <span>Email Settings</span>
              </button>
            )}
            <button
              type="button"
              onClick={openCreateTemplateModal}
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 rounded-lg transition cursor-pointer"
            >
              <FileText className="w-3.5 h-3.5 text-slate-500" />
              <span>Upload / New Template</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setCreateError(null);
                setCreateModalOpen(true);
              }}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold bg-slate-900 hover:bg-black text-white rounded-lg transition shadow-xs cursor-pointer"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>Create Offer Letter</span>
            </button>
          </div>
        </div>

        {/* KPI Cards */}
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">Total Offers</div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{stats.total}</div>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">Draft / Ready</div>
            <div className="text-2xl font-bold text-indigo-700 mt-1">{stats.draftOrReady}</div>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">Sent</div>
            <div className="text-2xl font-bold text-amber-600 mt-1">{stats.sent}</div>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">Accepted</div>
            <div className="text-2xl font-bold text-emerald-700 mt-1">{stats.accepted}</div>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs">
            <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">Rejected / Expired</div>
            <div className="text-2xl font-bold text-rose-600 mt-1">{stats.rejectedOrExpired}</div>
          </div>
        </div>

        {/* Sub-Tabs */}
        <div className="flex items-center gap-6 border-b border-slate-200 px-1">
          <button
            type="button"
            onClick={() => setActiveTab("offers")}
            className={`py-2.5 text-xs flex items-center gap-2 border-b-2 transition cursor-pointer ${activeTab === "offers"
                ? "border-slate-900 text-slate-900 font-semibold"
                : "border-transparent text-slate-500 hover:text-slate-800 font-medium"
              }`}
          >
            <FileCheck className="w-3.5 h-3.5" />
            <span>Offer Letters ({offers.length})</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("templates")}
            className={`py-2.5 text-xs flex items-center gap-2 border-b-2 transition cursor-pointer ${activeTab === "templates"
                ? "border-slate-900 text-slate-900 font-semibold"
                : "border-transparent text-slate-500 hover:text-slate-800 font-medium"
              }`}
          >
            <span>Client Offer Templates ({templates.length})</span>
          </button>
        </div>

        {/* TAB 1: OFFERS LIST */}
        {activeTab === "offers" && (
          <div className="bg-white border border-slate-200 rounded-xl shadow-xs overflow-hidden">
            <div className="p-4 border-b border-slate-200 flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 bg-slate-50/50">
              <div className="flex items-center gap-2 flex-1 flex-wrap">
                <div className="relative flex-1 min-w-[200px] max-w-sm">
                  <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search candidate, role, email, client..."
                    className="w-full pl-9 pr-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-slate-400"
                  />
                </div>

                <select
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value)}
                  className="px-2.5 py-1.5 text-xs bg-white border border-slate-200 rounded-lg text-slate-700 font-medium"
                >
                  <option value="all">All Statuses</option>
                  <option value="draft">Draft</option>
                  <option value="generated">PDF Ready</option>
                  <option value="sent">Sent</option>
                  <option value="accepted">Accepted</option>
                  <option value="rejected">Rejected</option>
                  <option value="expired">Expired</option>
                  <option value="cancelled">Cancelled</option>
                </select>

                <select
                  value={clientFilter}
                  onChange={(e) => setClientFilter(e.target.value)}
                  className="px-2.5 py-1.5 text-xs bg-white border border-slate-200 rounded-lg text-slate-700 font-medium"
                >
                  <option value="">All Clients</option>
                  {clients.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={handleExpireOverdue}
                  disabled={actionBusy === "expire"}
                  className="px-2.5 py-1.5 text-[11px] font-medium border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 rounded-lg transition cursor-pointer disabled:opacity-50"
                  title="Mark past-due open offers as Expired"
                >
                  {actionBusy === "expire" ? "Checking..." : "Expire Overdue"}
                </button>
                <button
                  type="button"
                  onClick={() => fetchOffers(true)}
                  className="p-1.5 text-slate-500 hover:text-slate-800 hover:bg-slate-200/60 rounded-md transition cursor-pointer"
                  title="Refresh Offers"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loadingOffers ? "animate-spin text-slate-900" : ""}`} />
                </button>
              </div>
            </div>

            {selectedOfferIds.length > 0 && (
              <div className="px-4 py-2 bg-indigo-50/60 border-b border-indigo-100 flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2 text-xs text-slate-700">
                  <span className="inline-flex items-center justify-center min-w-5 h-5 px-1.5 rounded-md bg-indigo-100 text-indigo-700 font-semibold text-[11px] tabular-nums">
                    {selectedOfferIds.length}
                  </span>
                  <span className="font-medium">
                    selected
                  </span>
                  {selectedOfferIds.length < offers.length && (
                    <button
                      type="button"
                      onClick={() => setSelectedOfferIds(offers.map((o) => o.id))}
                      className="text-[11px] font-medium text-indigo-600 hover:text-indigo-800 hover:underline cursor-pointer"
                    >
                      Select all {offers.length}
                    </button>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setSelectedOfferIds([])}
                    className="px-2.5 py-1 text-[11px] font-medium text-slate-600 hover:text-slate-900 hover:bg-white/80 rounded-md transition cursor-pointer"
                  >
                    Clear
                  </button>
                  <button
                    type="button"
                    disabled={actionBusy === "bulk-delete"}
                    onClick={handleBulkDeleteOffers}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px] font-semibold text-rose-600 bg-white hover:bg-rose-50 border border-rose-200 rounded-md transition shadow-2xs cursor-pointer disabled:opacity-50"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    <span>{actionBusy === "bulk-delete" ? "Deleting..." : `Delete (${selectedOfferIds.length})`}</span>
                  </button>
                </div>
              </div>
            )}

            {loadingOffers && offers.length === 0 ? (
              <div className="py-16 text-center text-xs text-slate-400">
                <RefreshCw className="w-5 h-5 animate-spin mx-auto mb-2" />
                <span>Loading offers...</span>
              </div>
            ) : offers.length === 0 ? (
              <div className="py-16 text-center text-xs text-slate-500">
                <p className="font-semibold text-slate-700 text-sm">No offer letters yet</p>
                <p className="text-slate-400 mt-1">
                  Create an offer letter from a candidate application to generate a PDF and send via email.
                </p>
                <button
                  type="button"
                  onClick={() => setCreateModalOpen(true)}
                  className="mt-4 px-3.5 py-1.5 text-xs font-semibold bg-slate-900 text-white rounded-lg hover:bg-black transition cursor-pointer"
                >
                  + Create Offer Letter
                </button>
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-[#f8fafc] border-b border-slate-200 text-slate-500 text-[11px] font-semibold uppercase tracking-wider">
                    <tr>
                      <th className="pl-4 pr-2 py-3 w-9">
                        <input
                          type="checkbox"
                          checked={offers.length > 0 && selectedOfferIds.length === offers.length}
                          onChange={toggleSelectAllOffers}
                          aria-label="Select all offers"
                          className="w-3.5 h-3.5 rounded border-slate-300 accent-slate-900 cursor-pointer align-middle"
                        />
                      </th>
                      <th className="px-4 py-3 whitespace-nowrap">Candidate</th>
                      <th className="px-4 py-3 whitespace-nowrap">Role &amp; Client Site</th>
                      <th className="px-4 py-3 whitespace-nowrap">Compensation</th>
                      <th className="px-4 py-3 whitespace-nowrap">Joining &amp; Validity</th>
                      <th className="px-4 py-3 whitespace-nowrap">Status</th>
                      <th className="px-4 py-3 whitespace-nowrap">Document &amp; Delivery</th>
                      <th className="px-4 py-3 text-right whitespace-nowrap">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {offers.map((o) => {
                      const meta = OFFER_STATUS_META[o.offer_status] || OFFER_STATUS_META.draft;
                      const isSelected = selectedOfferIds.includes(o.id);
                      return (
                        <tr
                          key={o.id}
                          className={`hover:bg-slate-50/80 transition-colors ${
                            isSelected ? "bg-indigo-50/35" : ""
                          }`}
                        >
                          <td className="pl-4 pr-2 py-3.5 w-9">
                            <input
                              type="checkbox"
                              checked={isSelected}
                              onChange={() => toggleSelectOffer(o.id)}
                              aria-label={["Select offer for", o.candidate_name].join(" ")}
                              className="w-3.5 h-3.5 rounded border-slate-300 accent-slate-900 cursor-pointer align-middle"
                            />
                          </td>
                          <td className="px-4 py-3.5">
                            <div className="font-semibold text-slate-900 whitespace-nowrap">{o.candidate_name}</div>
                            <div className="text-[11px] text-slate-400 truncate max-w-[200px]">
                              {o.candidate_email || o.candidate_phone || "No contact"}
                            </div>
                          </td>
                          <td className="px-4 py-3.5">
                            <div className="font-medium text-slate-800 whitespace-nowrap">{o.designation}</div>
                            <div className="text-[11px] text-slate-500 truncate max-w-[240px]" title={`${o.client_name} • ${o.site_name}`}>
                              {o.client_name} • {o.site_name}
                            </div>
                          </td>
                          <td className="px-4 py-3.5 whitespace-nowrap tabular-nums">
                            <div className="font-semibold text-slate-900">
                              ₹{formatMoney(o.gross_salary_monthly)}/mo
                            </div>
                            <div className="text-[11px] text-slate-400">
                              CTC ₹{formatMoney(o.ctc_annual)}/yr
                            </div>
                          </td>
                          <td className="px-4 py-3.5 whitespace-nowrap tabular-nums">
                            <div className="text-slate-700">Join: {formatDateOnly(o.joining_date)}</div>
                            <div className={`text-[11px] ${o.is_expired ? "text-rose-600 font-semibold" : "text-slate-400"}`}>
                              Valid: {formatDateOnly(o.valid_until)} {o.is_expired ? "(Overdue)" : ""}
                            </div>
                          </td>
                          <td className="px-4 py-3.5 whitespace-nowrap">
                            <span
                              className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold border whitespace-nowrap ${meta.bg} ${meta.text} ${meta.border}`}
                            >
                              <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${meta.dot}`} />
                              {meta.label}
                            </span>
                          </td>
                          <td className="px-4 py-3.5 text-[11px] whitespace-nowrap">
                            <div className="flex flex-col gap-0.5">
                              {o.latest_document ? (
                                <button
                                  type="button"
                                  onClick={() => handleDownloadPdf(o.id)}
                                  className="inline-flex items-center gap-1 text-indigo-600 hover:text-indigo-700 hover:underline font-medium cursor-pointer w-fit"
                                >
                                  <Download className="w-3 h-3 shrink-0" />
                                  <span>PDF Stored</span>
                                </button>
                              ) : (
                                <span className="text-slate-400">No PDF yet</span>
                              )}
                              {o.created_at && (
                                <span className="text-[10px] text-slate-400">
                                  Created {formatTime(o.created_at)}{o.created_by_name ? ` by ${o.created_by_name}` : ""}
                                </span>
                              )}
                              {o.latest_email && (
                                <span
                                  className="text-[10px] text-slate-500 truncate max-w-[260px]"
                                  title={`Email (${o.latest_email.delivery_status}) → ${o.latest_email.recipient_email}${o.latest_email.created_at ? ` at ${formatTime(o.latest_email.created_at)}` : ""}`}
                                >
                                  Email ({o.latest_email.delivery_status}) → {o.latest_email.recipient_email}
                                  {o.latest_email.created_at ? ` • ${formatTime(o.latest_email.created_at)}` : ""}
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="px-4 py-3.5 text-right whitespace-nowrap">
                            <div className="inline-flex items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() => openOfferDetail(o.id)}
                                className="inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-medium text-slate-700 bg-white hover:bg-slate-50 border border-slate-200 rounded-md transition shadow-2xs cursor-pointer"
                              >
                                <span>Manage &amp; Track</span>
                              </button>
                              <button
                                type="button"
                                disabled={actionBusy === `delete-${o.id}`}
                                onClick={() => handleDeleteOffer(o)}
                                title="Delete Offer Letter"
                                className="inline-flex items-center justify-center p-1.5 text-slate-400 hover:text-rose-600 hover:bg-rose-50 border border-slate-200 rounded-md transition cursor-pointer disabled:opacity-50"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {/* TAB 2: CLIENT OFFER TEMPLATES */}
        {activeTab === "templates" && (
          <div className="space-y-4">
            <div className="bg-white border border-slate-200 rounded-xl p-4 flex items-center justify-between">
              <div>
                <h2 className="text-sm font-bold text-slate-900">Client-Specific Offer Templates</h2>
                <p className="text-xs text-slate-500 mt-0.5">
                  Configure reusable templates per client with dynamic placeholders like{" "}
                  <code className="bg-slate-100 px-1 rounded">{"{{candidate_name}}"}</code> and{" "}
                  <code className="bg-slate-100 px-1 rounded">{"{{salary_breakup_table}}"}</code>.
                </p>
              </div>
              <button
                type="button"
                onClick={openCreateTemplateModal}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold bg-slate-900 hover:bg-black text-white rounded-lg transition cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>Add Template</span>
              </button>
            </div>

            {loadingTemplates ? (
              <div className="bg-white border border-slate-200 rounded-xl py-12 text-center text-xs text-slate-400">
                Loading templates...
              </div>
            ) : templates.length === 0 ? (
              <div className="bg-white border border-slate-200 rounded-xl py-12 text-center text-xs text-slate-500">
                <p className="font-semibold text-slate-700">No custom templates configured yet</p>
                <p className="text-slate-400 mt-1">
                  A built-in default template is used automatically, or create client-specific templates for RIL, JLL, etc.
                </p>
                <button
                  type="button"
                  onClick={openCreateTemplateModal}
                  className="mt-4 px-3.5 py-1.5 text-xs font-semibold bg-slate-900 text-white rounded-lg hover:bg-black transition cursor-pointer"
                >
                  Create First Template
                </button>
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {templates.map((tpl) => (
                  <div
                    key={tpl.id}
                    className="bg-white border border-slate-200 rounded-xl p-4 shadow-2xs flex flex-col justify-between gap-3"
                  >
                    <div>
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <h3 className="text-sm font-bold text-slate-900">{tpl.template_name}</h3>
                          <span className="inline-block mt-1 text-[10px] font-semibold px-2 py-0.5 rounded bg-slate-100 text-slate-700 border border-slate-200">
                            {tpl.client_name || "All Clients (Default)"}
                          </span>
                          {tpl.letterhead_storage_path && (
                            <span className="inline-block mt-1 ml-1.5 text-[10px] font-semibold px-2 py-0.5 rounded bg-indigo-50 text-indigo-700 border border-indigo-200">
                              Letterhead PDF
                            </span>
                          )}
                        </div>
                        <span
                          className={`text-[10px] font-semibold px-2 py-0.5 rounded-full border ${tpl.is_active
                              ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                              : "bg-slate-100 text-slate-500 border-slate-200"
                            }`}
                        >
                          {tpl.is_active ? "Active" : "Inactive"}
                        </span>
                      </div>
                      <pre className="mt-3 p-2.5 bg-slate-50 border border-slate-200/80 rounded-lg text-[11px] text-slate-600 font-sans whitespace-pre-wrap line-clamp-4">
                        {tpl.content}
                      </pre>
                    </div>
                    <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-[11px]">
                      <span className="text-slate-400">Updated {formatDateOnly(tpl.updated_at)}</span>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => openEditTemplateModal(tpl)}
                          className="inline-flex items-center gap-1 px-2.5 py-1 text-slate-700 bg-slate-100 hover:bg-slate-200 rounded transition cursor-pointer font-medium"
                        >
                          <Edit3 className="w-3 h-3" />
                          <span>Edit</span>
                        </button>
                        {isAdmin && (
                          <button
                            type="button"
                            onClick={() => handleDeleteTemplate(tpl.id)}
                            className="p-1 text-slate-400 hover:text-rose-600 rounded transition cursor-pointer"
                            title="Delete Template"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </main>

      {/* CREATE OFFER MODAL */}
      {createModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/40 backdrop-blur-2xs">
          <div className="bg-white rounded-xl shadow-2xl border border-slate-200 w-full max-w-2xl overflow-hidden flex flex-col max-h-[90vh]">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between bg-slate-50/70">
              <div>
                <h3 className="text-sm font-bold text-slate-900">Create &amp; Generate Offer Letter</h3>
                <p className="text-[11px] text-slate-500 mt-0.5">
                  Select a candidate application, enter compensation terms, and generate the offer PDF.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setCreateModalOpen(false)}
                className="p-1 text-slate-400 hover:text-slate-600 rounded-md cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleCreateOffer} className="p-5 overflow-y-auto space-y-4 flex-1 text-xs">
              {createError && (
                <div className="p-3 bg-rose-50 border border-rose-200 text-rose-700 rounded-lg flex items-center gap-2">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{createError}</span>
                </div>
              )}

              {/* Candidate Picker */}
              <div>
                <label className="block font-semibold text-slate-700 mb-1">
                  Candidate <span className="text-rose-500">*</span>
                </label>
                <input
                  type="text"
                  value={candSearch}
                  onChange={(e) => setCandSearch(e.target.value)}
                  placeholder="Filter candidates by name, email, or phone..."
                  className="w-full px-3 py-1.5 mb-1.5 bg-slate-50 border border-slate-200 rounded-lg text-xs"
                />
                <select
                  required
                  value={selectedCandidateId}
                  onChange={(e) => setSelectedCandidateId(e.target.value)}
                  className="w-full px-3 py-2 bg-white border border-slate-200 rounded-lg text-xs"
                >
                  <option value="">-- Select Candidate --</option>
                  {filteredCandidates.map((c) => {
                    const site = c.locations_present?.[0];
                    return (
                      <option key={c.id} value={c.id}>
                        {c.first_name} {c.last_name || ""} ({c.phone})
                        {site?.client_name ? ` — ${site.client_name} / ${site.site_name}` : ""}
                      </option>
                    );
                  })}
                </select>
                {selectedCandidateObj && (
                  <div className="mt-1.5 p-2 bg-slate-50 border border-slate-200 rounded text-[11px] text-slate-600 flex flex-wrap gap-3">
                    <span>Email: <strong>{selectedCandidateObj.email || "Missing"}</strong></span>
                    <span>Status: <strong>{selectedCandidateObj.display_status || "New"}</strong></span>
                    <span>
                      Site: <strong>{selectedCandidateObj.locations_present?.[0]?.client_name || "—"} — {selectedCandidateObj.locations_present?.[0]?.site_name || "—"}</strong>
                    </span>
                  </div>
                )}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Salutation <span className="text-rose-600">*</span>
                  </label>
                  <select
                    required
                    value={formSalutation}
                    onChange={(e) => setFormSalutation(e.target.value as "Mr./Ms." | "Mr." | "Ms.")}
                    className="w-full px-3 py-2 bg-white border border-slate-200 rounded-lg"
                  >
                    <option value="Mr./Ms.">Mr./Ms.</option>
                    <option value="Mr.">Mr.</option>
                    <option value="Ms.">Ms.</option>
                  </select>
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Offer Designation <span className="text-rose-500">*</span>
                  </label>
                  <input
                    type="text"
                    required
                    value={formDesignation}
                    onChange={(e) => setFormDesignation(e.target.value)}
                    placeholder="e.g. Site Supervisor"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg"
                  />
                  {positionsList.length > 0 && (() => {
                    const dq = formDesignation.trim().toLowerCase();
                    const matches = dq
                      ? positionsList.filter((p) => p.name.toLowerCase().includes(dq))
                      : positionsList;
                    if (matches.length === 0) return null;
                    return (
                      <div className="mt-1 flex flex-wrap items-center gap-1">
                        <span className="text-[10px] text-slate-500">Positions:</span>
                        {matches.slice(0, 5).map((p) => (
                          <button
                            key={p.id}
                            type="button"
                            onClick={() => setFormDesignation(p.name)}
                            className="px-2 py-0.5 rounded bg-slate-100 hover:bg-slate-200 text-slate-700 text-[10px] cursor-pointer"
                          >
                            {p.name}
                          </button>
                        ))}
                      </div>
                    );
                  })()}
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Offer Template</label>
                  <select
                    value={formTemplateId}
                    onChange={(e) => setFormTemplateId(e.target.value)}
                    className="w-full px-3 py-2 bg-white border border-slate-200 rounded-lg"
                  >
                    <option value="">Auto (AT BiZ Standard Default)</option>
                    {templates
                      .filter((t) => t.is_active)
                      .map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.template_name} ({t.client_name || "All Clients"})
                        </option>
                      ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Employee Address <span className="text-rose-600">*</span>
                  </label>
                  <textarea
                    required
                    rows={2}
                    value={formCandidateAddress}
                    onChange={(e) => setFormCandidateAddress(e.target.value)}
                    placeholder="House/Flat No, Street, Area, PIN"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg text-xs"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Location (City, State) <span className="text-rose-600">*</span>
                  </label>
                  <input
                    required
                    type="text"
                    value={formCandidateLocation}
                    onChange={(e) => setFormCandidateLocation(e.target.value)}
                    placeholder="e.g. Gwalior, Madhya Pradesh"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg text-xs"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Site / Office Address (Place of Work) <span className="text-rose-600">*</span>
                  </label>
                  <select
                    required
                    value={selectedAttendanceSiteId}
                    onChange={(e) => {
                      const id = e.target.value;
                      setSelectedAttendanceSiteId(id);
                      const picked = attendanceSitesList.find((s) => s.id === id);
                      setFormSiteAddress(picked ? picked.address || picked.name : "");
                    }}
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg text-xs bg-white text-slate-800"
                  >
                    <option value="">
                      {attendanceSitesList.length > 0
                        ? "Select a Site..."
                        : "No saved sites found for this Client/State"}
                    </option>
                    {attendanceSitesList.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name} — {s.address}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Offer Sharing Date <span className="text-rose-600">*</span>
                  </label>
                  <input
                    type="date"
                    required
                    value={formOfferDate}
                    onChange={(e) => setFormOfferDate(e.target.value)}
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Date of Joining <span className="text-rose-600">*</span>
                  </label>
                  <input
                    type="date"
                    required
                    value={formJoiningDate}
                    onChange={(e) => setFormJoiningDate(e.target.value)}
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Valid Until <span className="text-rose-600">*</span>
                  </label>
                  <input
                    type="date"
                    required
                    value={formValidUntil}
                    onChange={(e) => setFormValidUntil(e.target.value)}
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg"
                  />
                </div>
              </div>

              {/* Annexure A : Salary Package */}
              <AnnexureATable
                values={annexureValues}
                totals={annexureTotals}
                onMonthlyChange={handleAnnexureMonthlyChange}
                onAnnualChange={handleAnnexureAnnualChange}
              />

              <label className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={formGeneratePdf}
                  onChange={(e) => setFormGeneratePdf(e.target.checked)}
                  className="rounded border-slate-300 text-slate-900"
                />
                <span>Immediately generate and store Offer Letter PDF</span>
              </label>

              <div className="pt-3 border-t border-slate-200 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setCreateModalOpen(false)}
                  className="px-4 py-2 font-semibold text-slate-600 hover:bg-slate-100 rounded-lg cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creatingOffer}
                  className="px-4 py-2 font-semibold bg-slate-900 hover:bg-black text-white rounded-lg cursor-pointer disabled:opacity-50"
                >
                  {creatingOffer ? "Creating..." : formGeneratePdf ? "Create & Preview Offer PDF" : "Save Draft"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* OFFER DETAIL / SEND / STATUS MODAL */}
      {activeOfferId && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/40 backdrop-blur-2xs">
          <div className="bg-white rounded-xl shadow-2xl border border-slate-200 w-full max-w-3xl overflow-hidden flex flex-col max-h-[92vh]">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between bg-slate-50/70">
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  {activeOffer ? `Offer: ${activeOffer.candidate_name}` : "Loading Offer..."}
                </h3>
                {activeOffer && (
                  <p className="text-[11px] text-slate-500 mt-0.5">
                    {activeOffer.designation} • {activeOffer.client_name} ({activeOffer.site_name})
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => {
                  setActiveOfferId(null);
                  setActiveOffer(null);
                }}
                className="p-1 text-slate-400 hover:text-slate-600 rounded-md cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {loadingDetail || !activeOffer ? (
              <div className="py-16 text-center text-xs text-slate-400">
                <RefreshCw className="w-5 h-5 animate-spin mx-auto mb-2" />
                <span>Loading offer details &amp; history...</span>
              </div>
            ) : (
              <div className="p-5 overflow-y-auto space-y-5 flex-1 text-xs">
                {/* Top Summary + Icon-Only PDF Actions (Single Line) */}
                <div className="px-4 py-3 bg-white border border-slate-200 rounded-xl shadow-2xs flex items-center justify-between gap-4">
                  <div className="flex items-center gap-2.5 flex-wrap min-w-0 text-xs">
                    <span className="font-bold text-slate-900 text-sm whitespace-nowrap">
                      ₹{formatMoney(activeOffer.gross_salary_monthly)}/mo
                    </span>
                    <span className="text-slate-300">•</span>
                    <span className="text-slate-600 whitespace-nowrap">
                      CTC ₹{formatMoney(activeOffer.ctc_annual)}/yr
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border whitespace-nowrap ${(OFFER_STATUS_META[activeOffer.offer_status] || OFFER_STATUS_META.draft).bg
                        } ${(OFFER_STATUS_META[activeOffer.offer_status] || OFFER_STATUS_META.draft).text} ${(OFFER_STATUS_META[activeOffer.offer_status] || OFFER_STATUS_META.draft).border
                        }`}
                    >
                      {(OFFER_STATUS_META[activeOffer.offer_status] || OFFER_STATUS_META.draft).label}
                    </span>
                    <span className="h-3.5 w-px bg-slate-200 hidden sm:inline-block" />
                    <span className="text-[11px] text-slate-500 whitespace-nowrap">
                      Joining: <strong className="text-slate-700">{formatDateOnly(activeOffer.joining_date)}</strong>
                    </span>
                    <span className="text-slate-300">•</span>
                    <span className="text-[11px] text-slate-500 whitespace-nowrap">
                      Valid: <strong className="text-slate-700">{formatDateOnly(activeOffer.valid_until)}</strong>
                    </span>
                    <span className="text-slate-300">•</span>
                    <span className="text-[11px] text-slate-500 truncate max-w-[220px]" title={activeOffer.template_name}>
                      Template: <strong className="text-slate-700">{activeOffer.template_name}</strong>
                    </span>
                  </div>

                  <div className="flex items-center gap-1.5 shrink-0">
                    {(activeOffer.offer_status === "draft" ||
                      activeOffer.offer_status === "generated" ||
                      activeOffer.offer_status === "sent") && (
                      <button
                        type="button"
                        onClick={() => setShowEditOfferPdf((p) => !p)}
                        title={
                          activeOffer.offer_status === "sent"
                            ? "Amend Offer Details & Regenerate Revised PDF"
                            : "Edit Offer PDF Details"
                        }
                        className={`px-2.5 h-8 inline-flex items-center gap-1 text-[11px] font-semibold border rounded-lg transition cursor-pointer ${
                          showEditOfferPdf
                            ? "border-amber-300 bg-amber-50 text-amber-900"
                            : "border-slate-200 bg-white hover:bg-slate-100 text-slate-700"
                        }`}
                      >
                        <Edit3 className="w-3.5 h-3.5" />
                        <span>{activeOffer.offer_status === "sent" ? "Amend & Revise PDF" : "Edit PDF"}</span>
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={actionBusy === "generate"}
                      onClick={() => handleGeneratePdf(activeOffer.id)}
                      title={activeDocs.length > 0 ? "Regenerate PDF" : "Generate PDF"}
                      aria-label={activeDocs.length > 0 ? "Regenerate PDF" : "Generate PDF"}
                      className="w-8 h-8 inline-flex items-center justify-center border border-slate-200 bg-white hover:bg-slate-100 text-slate-700 rounded-lg transition cursor-pointer disabled:opacity-50"
                    >
                      <RefreshCw className={`w-3.5 h-3.5 ${actionBusy === "generate" ? "animate-spin" : ""}`} />
                    </button>
                    {activeDocs.length > 0 && (
                      <>
                        <button
                          type="button"
                          onClick={() => setShowPdfPreview((p) => !p)}
                          title={showPdfPreview ? "Hide Preview" : "Preview PDF"}
                          aria-label={showPdfPreview ? "Hide Preview" : "Preview PDF"}
                          className={`w-8 h-8 inline-flex items-center justify-center border rounded-lg transition cursor-pointer ${
                            showPdfPreview
                              ? "border-indigo-300 bg-indigo-50 text-indigo-700 hover:bg-indigo-100"
                              : "border-slate-200 bg-white text-slate-700 hover:bg-slate-100"
                          }`}
                        >
                          <Eye className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDownloadPdf(activeOffer.id)}
                          title="Open / Download PDF"
                          aria-label="Open / Download PDF"
                          className="w-8 h-8 inline-flex items-center justify-center bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg transition cursor-pointer shadow-2xs"
                        >
                          <Download className="w-3.5 h-3.5" />
                        </button>
                      </>
                    )}
                    <button
                      type="button"
                      disabled={actionBusy === `delete-${activeOffer.id}`}
                      onClick={() => handleDeleteOffer(activeOffer)}
                      title={actionBusy === `delete-${activeOffer.id}` ? "Deleting..." : "Delete Offer"}
                      aria-label="Delete Offer"
                      className="w-8 h-8 inline-flex items-center justify-center border border-rose-200 bg-rose-50 hover:bg-rose-100 text-rose-600 rounded-lg transition cursor-pointer disabled:opacity-50"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>

                {/* Inline Offer PDF Editor */}
                {showEditOfferPdf && (
                  <form onSubmit={handleSaveOfferPdfEdits} className="p-4 border border-amber-200 bg-amber-50/40 rounded-xl space-y-3 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-slate-900 flex items-center gap-1.5">
                        <Edit3 className="w-3.5 h-3.5 text-amber-700" />
                        <span>Edit Offer Letter PDF</span>
                      </span>
                      <button
                        type="button"
                        onClick={() => setShowEditOfferPdf(false)}
                        className="text-[11px] text-slate-500 hover:text-slate-800 cursor-pointer"
                      >
                        Cancel
                      </button>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      <div>
                        <label className="block text-[11px] font-semibold text-slate-600 mb-1">Designation</label>
                        <input
                          type="text"
                          required
                          value={editOfferForm.designation}
                          onChange={(e) => setEditOfferForm((f) => ({ ...f, designation: e.target.value }))}
                          className="w-full px-2.5 py-1.5 border border-slate-200 rounded-lg bg-white"
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                          Site / Office Address (Place of Work)
                        </label>
                        <select
                          value={editSelectedAttendanceSiteId}
                          onChange={(e) => {
                            const id = e.target.value;
                            setEditSelectedAttendanceSiteId(id);
                            const picked = editAttendanceSitesList.find((s) => s.id === id);
                            if (picked) {
                              setEditOfferForm((f) => ({
                                ...f,
                                site_address: picked.address || picked.name,
                              }));
                            }
                          }}
                          className="w-full px-2.5 py-1.5 border border-slate-200 rounded-lg bg-white text-slate-800"
                        >
                          <option value="">
                            {editOfferForm.site_address && !editSelectedAttendanceSiteId
                              ? `Current: ${editOfferForm.site_address}`
                              : editAttendanceSitesList.length > 0
                                ? "Select a Site..."
                                : "No saved sites found for this Client/State"}
                          </option>
                          {editAttendanceSitesList.map((s) => (
                            <option key={s.id} value={s.id}>
                              {s.name} — {s.address}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      <div>
                        <label className="block text-[11px] font-semibold text-slate-600 mb-1">Joining Date</label>
                        <input
                          type="date"
                          value={editOfferForm.joining_date}
                          onChange={(e) => setEditOfferForm((f) => ({ ...f, joining_date: e.target.value }))}
                          className="w-full px-2.5 py-1.5 border border-slate-200 rounded-lg bg-white"
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] font-semibold text-slate-600 mb-1">Valid Until</label>
                        <input
                          type="date"
                          value={editOfferForm.valid_until}
                          onChange={(e) => setEditOfferForm((f) => ({ ...f, valid_until: e.target.value }))}
                          className="w-full px-2.5 py-1.5 border border-slate-200 rounded-lg bg-white"
                        />
                      </div>
                    </div>
                    <AnnexureATable
                      values={editAnnexureValues}
                      totals={editAnnexureTotals}
                      onMonthlyChange={(key, val) =>
                        setEditAnnexureValues((prev) => updateAnnexureMonthly(prev, key, val))
                      }
                      onAnnualChange={(key, val) =>
                        setEditAnnexureValues((prev) => updateAnnexureAnnual(prev, key, val))
                      }
                    />
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-600 mb-1">Candidate Address</label>
                      <input
                        type="text"
                        value={editOfferForm.candidate_address}
                        onChange={(e) => setEditOfferForm((f) => ({ ...f, candidate_address: e.target.value }))}
                        className="w-full px-2.5 py-1.5 border border-slate-200 rounded-lg bg-white"
                      />
                    </div>
                    {activeOffer.offer_status === "sent" && (
                      <div>
                        <label className="block text-[11px] font-semibold text-amber-900 mb-1">
                          Revision Reason (Logged in Audit History)
                        </label>
                        <input
                          type="text"
                          value={editOfferForm.revision_reason}
                          onChange={(e) => setEditOfferForm((f) => ({ ...f, revision_reason: e.target.value }))}
                          placeholder="e.g. Corrected monthly gross salary / joining date"
                          className="w-full px-2.5 py-1.5 border border-amber-300 rounded-lg bg-white"
                        />
                      </div>
                    )}
                    <div className="flex justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => setShowEditOfferPdf(false)}
                        className="px-3 py-1.5 text-xs font-medium border border-slate-200 bg-white rounded-lg text-slate-700 cursor-pointer"
                      >
                        Cancel
                      </button>
                      <button
                        type="submit"
                        disabled={actionBusy === "edit-pdf"}
                        className="px-3.5 py-1.5 text-xs font-semibold bg-amber-600 hover:bg-amber-700 text-white rounded-lg cursor-pointer disabled:opacity-50"
                      >
                        {actionBusy === "edit-pdf" ? "Saving & Regenerating..." : "Save & Regenerate PDF"}
                      </button>
                    </div>
                  </form>
                )}

                {/* Inline Offer Letter PDF Preview */}
                {activeDocs.length > 0 && showPdfPreview && activePdfPreviewUrl && (
                  <div className="border border-slate-200 rounded-xl overflow-hidden bg-slate-100">
                    <div className="px-3.5 py-2 bg-slate-50 border-b border-slate-200 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                      <span>Offer Letter PDF Preview</span>
                      <span className="text-slate-400 font-normal">Review before sending via email</span>
                    </div>
                    <iframe
                      src={activePdfPreviewUrl}
                      title="Offer Letter PDF Preview"
                      className="w-full h-96 bg-white"
                    />
                  </div>
                )}

                {/* Send Offer Email Panel */}
                {activeOffer.offer_status !== "rejected" &&
                  activeOffer.offer_status !== "expired" &&
                  activeOffer.offer_status !== "cancelled" &&
                  canSendOffers && (
                    <form onSubmit={handleSendOfferEmail} className="p-4 border border-slate-200 rounded-xl space-y-3">
                      <div className="font-bold text-slate-900 flex items-center gap-1.5">
                        <Mail className="w-4 h-4 text-slate-700" />
                        <span>Dispatch Offer Letter PDF via Email</span>
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <div>
                          <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                            Recipient Email
                          </label>
                          <input
                            type="email"
                            required
                            value={sendRecipient}
                            onChange={(e) => setSendRecipient(e.target.value)}
                            placeholder="candidate@example.com"
                            className="w-full px-3 py-1.5 border border-slate-200 rounded-lg"
                          />
                        </div>
                        <div>
                          <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                            Email Subject (Optional)
                          </label>
                          <input
                            type="text"
                            value={sendSubject}
                            onChange={(e) => setSendSubject(e.target.value)}
                            placeholder={`Offer of Employment: ${activeOffer.designation}`}
                            className="w-full px-3 py-1.5 border border-slate-200 rounded-lg"
                          />
                        </div>
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <div>
                          <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                            CC (Optional, verified on add)
                          </label>
                          <div className="flex gap-1.5">
                            <input
                              type="email"
                              value={sendCcInput}
                              onChange={(e) => {
                                setSendCcInput(e.target.value);
                                if (ccError) setCcError(null);
                              }}
                              onKeyDown={(e) => {
                                if (e.key === "Enter" || e.key === ",") {
                                  e.preventDefault();
                                  handleAddCopyEmail("cc");
                                }
                              }}
                              placeholder="manager@company.com"
                              className="flex-1 min-w-0 px-3 py-1.5 border border-slate-200 rounded-lg"
                            />
                            <button
                              type="button"
                              disabled={ccVerifying || !sendCcInput.trim()}
                              onClick={() => handleAddCopyEmail("cc")}
                              className="px-2.5 py-1.5 text-[11px] font-semibold bg-slate-100 hover:bg-slate-200 text-slate-800 rounded-lg border border-slate-200 cursor-pointer disabled:opacity-50"
                            >
                              {ccVerifying ? "Checking..." : "Add"}
                            </button>
                          </div>
                          {ccError && (
                            <p className="text-[11px] text-rose-600 mt-1">{ccError}</p>
                          )}
                          {sendCc.length > 0 && (
                            <div className="flex flex-wrap gap-1.5 mt-1.5">
                              {sendCc.map((item) => (
                                <span
                                  key={item.email}
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-slate-100 text-slate-800 border border-slate-200"
                                >
                                  <CheckCircle2
                                    className={`w-3 h-3 ${
                                      item.exists === true ? "text-emerald-600" : "text-slate-400"
                                    }`}
                                  />
                                  <span>{item.email}</span>
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setSendCc((prev) => prev.filter((c) => c.email !== item.email))
                                    }
                                    className="text-slate-400 hover:text-slate-700 cursor-pointer ml-0.5"
                                    aria-label={`Remove ${item.email}`}
                                  >
                                    ×
                                  </button>
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                        <div>
                          <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                            BCC (Optional, verified on add)
                          </label>
                          <div className="flex gap-1.5">
                            <input
                              type="email"
                              value={sendBccInput}
                              onChange={(e) => {
                                setSendBccInput(e.target.value);
                                if (bccError) setBccError(null);
                              }}
                              onKeyDown={(e) => {
                                if (e.key === "Enter" || e.key === ",") {
                                  e.preventDefault();
                                  handleAddCopyEmail("bcc");
                                }
                              }}
                              placeholder="hr-audit@company.com"
                              className="flex-1 min-w-0 px-3 py-1.5 border border-slate-200 rounded-lg"
                            />
                            <button
                              type="button"
                              disabled={bccVerifying || !sendBccInput.trim()}
                              onClick={() => handleAddCopyEmail("bcc")}
                              className="px-2.5 py-1.5 text-[11px] font-semibold bg-slate-100 hover:bg-slate-200 text-slate-800 rounded-lg border border-slate-200 cursor-pointer disabled:opacity-50"
                            >
                              {bccVerifying ? "Checking..." : "Add"}
                            </button>
                          </div>
                          {bccError && (
                            <p className="text-[11px] text-rose-600 mt-1">{bccError}</p>
                          )}
                          {sendBcc.length > 0 && (
                            <div className="flex flex-wrap gap-1.5 mt-1.5">
                              {sendBcc.map((item) => (
                                <span
                                  key={item.email}
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-slate-100 text-slate-800 border border-slate-200"
                                >
                                  <CheckCircle2
                                    className={`w-3 h-3 ${
                                      item.exists === true ? "text-emerald-600" : "text-slate-400"
                                    }`}
                                  />
                                  <span>{item.email}</span>
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setSendBcc((prev) => prev.filter((b) => b.email !== item.email))
                                    }
                                    className="text-slate-400 hover:text-slate-700 cursor-pointer ml-0.5"
                                    aria-label={`Remove ${item.email}`}
                                  >
                                    ×
                                  </button>
                                </span>
                              ))}
                            </div>
                          )}
                        </div>
                      </div>
                      <div>
                        <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                          Email Content (Editable before sending)
                        </label>
                        <textarea
                          rows={7}
                          value={sendEmailBody}
                          onChange={(e) => setSendEmailBody(e.target.value)}
                          placeholder="Write or edit the email content to send with the Offer Letter PDF..."
                          className="w-full px-3 py-1.5 border border-slate-200 rounded-lg text-xs leading-relaxed"
                        />
                      </div>
                      {/* Pre-Send Review Guard */}
                      <div className="p-2.5 bg-slate-50 border border-slate-200 rounded-lg space-y-2 text-[11px]">
                        <div className="flex flex-wrap gap-x-4 gap-y-1 text-slate-700">
                          <span>Candidate: <strong>{activeOffer.candidate_name}</strong></span>
                          <span>Role: <strong>{activeOffer.designation}</strong></span>
                          <span>Monthly Gross: <strong>INR {activeOffer.gross_salary_monthly}</strong></span>
                          <span>Joining: <strong>{formatDateOnly(activeOffer.joining_date)}</strong></span>
                          <span>To: <strong>{sendRecipient || "—"}</strong></span>
                        </div>
                        <label className="flex items-center gap-2 text-slate-800 font-medium cursor-pointer select-none">
                          <input
                            type="checkbox"
                            checked={sendVerified}
                            onChange={(e) => setSendVerified(e.target.checked)}
                            className="w-3.5 h-3.5 rounded border-slate-300 text-slate-900 cursor-pointer"
                          />
                          <span>I have previewed the Offer Letter PDF and verified all details above before sending.</span>
                        </label>
                      </div>
                      <div className="flex justify-end">
                        <button
                          type="submit"
                          disabled={actionBusy === "send" || !sendVerified}
                          className="inline-flex items-center gap-1.5 px-4 py-1.5 text-xs font-semibold bg-slate-900 hover:bg-black text-white rounded-lg cursor-pointer disabled:opacity-50"
                        >
                          <Send className="w-3.5 h-3.5" />
                          <span>
                            {actionBusy === "send"
                              ? "Sending..."
                              : activeOffer.offer_status === "sent"
                              ? "Re-send Revised Offer PDF via Email"
                              : "Send Offer PDF via Email"}
                          </span>
                        </button>
                      </div>
                    </form>
                  )}

                {/* Status Transition Controls */}
                <div className="p-4 border border-slate-200 rounded-xl space-y-2.5">
                  <div className="font-bold text-slate-900 flex items-center gap-1.5">
                    <UserCheck className="w-4 h-4 text-slate-700" />
                    <span>Update Offer Status</span>
                  </div>
                  <input
                    type="text"
                    value={statusReason}
                    onChange={(e) => setStatusReason(e.target.value)}
                    placeholder="Reason / remarks (optional, recorded in audit history)..."
                    className="w-full px-3 py-1.5 border border-slate-200 rounded-lg"
                  />
                  <div className="flex flex-wrap gap-2">
                    {(["accepted", "rejected", "expired", "cancelled", "sent", "draft"] as const).map((st) => (
                      <button
                        key={st}
                        type="button"
                        disabled={!!actionBusy || activeOffer.offer_status === st}
                        onClick={() => handleUpdateOfferStatus(activeOffer.id, st)}
                        className={`px-3 py-1 rounded-lg border text-[11px] font-semibold capitalize transition cursor-pointer disabled:opacity-40 ${st === "accepted"
                            ? "border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100"
                            : st === "rejected"
                              ? "border-rose-300 bg-rose-50 text-rose-800 hover:bg-rose-100"
                              : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                          }`}
                      >
                        Mark {st}
                      </button>
                    ))}
                  </div>
                </div>

                {/* Audit Logs: Email Delivery + Status History */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="border border-slate-200 rounded-xl p-3.5 space-y-2">
                    <div className="font-bold text-slate-800 flex items-center gap-1.5 text-xs">
                      <Mail className="w-3.5 h-3.5 text-slate-500" />
                      <span>Email Delivery History ({activeEmailLogs.length})</span>
                    </div>
                    {activeEmailLogs.length === 0 ? (
                      <p className="text-[11px] text-slate-400 italic">No emails dispatched yet.</p>
                    ) : (
                      <div className="space-y-1.5 max-h-44 overflow-y-auto">
                        {activeEmailLogs.map((em) => (
                          <div key={em.id} className="p-2 bg-slate-50 border border-slate-200/70 rounded text-[11px]">
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-semibold text-slate-800 truncate">{em.recipient_email}</span>
                              <span
                                className={`px-1.5 py-0.2 rounded text-[10px] font-semibold ${em.delivery_status === "sent"
                                    ? "bg-emerald-100 text-emerald-800"
                                    : em.delivery_status === "dev_logged"
                                      ? "bg-amber-100 text-amber-800"
                                      : "bg-rose-100 text-rose-800"
                                  }`}
                              >
                                {em.delivery_status}
                              </span>
                            </div>
                            <div className="text-[10px] text-slate-500 mt-0.5 truncate">{em.subject}</div>
                            <div className="text-[10px] text-slate-400 mt-0.5">
                              By {em.sent_by_name || "System"} • {formatTime(em.created_at)}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="border border-slate-200 rounded-xl p-3.5 space-y-2">
                    <div className="font-bold text-slate-800 flex items-center gap-1.5 text-xs">
                      <History className="w-3.5 h-3.5 text-slate-500" />
                      <span>Offer Status History ({activeStatusHistory.length})</span>
                    </div>
                    {activeStatusHistory.length === 0 ? (
                      <p className="text-[11px] text-slate-400 italic">No status history recorded.</p>
                    ) : (
                      <div className="space-y-1.5 max-h-44 overflow-y-auto">
                        {activeStatusHistory.map((h) => (
                          <div key={h.id} className="p-2 bg-slate-50 border border-slate-200/70 rounded text-[11px]">
                            <div className="font-semibold text-slate-800">
                              {h.from_status || "new"} → {h.to_status}
                            </div>
                            {h.reason && <div className="text-[10px] text-slate-600 mt-0.5">{h.reason}</div>}
                            <div className="text-[10px] text-slate-400 mt-0.5">
                              By {h.changed_by_name || "System"} • {formatTime(h.created_at)}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* CREATE / EDIT TEMPLATE MODAL */}
      {templateModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/40 backdrop-blur-2xs">
          <div className="bg-white rounded-xl shadow-2xl border border-slate-200 w-full max-w-3xl overflow-hidden flex flex-col max-h-[92vh]">
            <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between bg-slate-50/70">
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  {editingTemplate ? "Edit Offer Template" : "Upload Offer Template"}
                </h3>
                <p className="text-[11px] text-slate-500 mt-0.5">
                  Give your template a name and upload your pre-designed PDF. Candidate details, CTC, and location will be filled automatically when sending.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setTemplateModalOpen(false)}
                className="p-1 text-slate-400 hover:text-slate-600 rounded-md cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleSaveTemplate} className="p-5 overflow-y-auto space-y-4 flex-1 text-xs">
              {tplError && (
                <div className="p-3 bg-rose-50 border border-rose-200 text-rose-700 rounded-lg flex items-center gap-2">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{tplError}</span>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Template Name <span className="text-rose-500">*</span>
                  </label>
                  <input
                    type="text"
                    required
                    value={tplName}
                    onChange={(e) => setTplName(e.target.value)}
                    placeholder="e.g. RIL Field Operations Offer"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Client Scope</label>
                  <select
                    value={tplClientId}
                    onChange={(e) => setTplClientId(e.target.value)}
                    className="w-full px-3 py-2 bg-white border border-slate-200 rounded-lg"
                  >
                    <option value="">All Clients (Default)</option>
                    {clients.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {/* Clean Drag & Drop Offer Template PDF Upload */}
              <div>
                <label className="block font-semibold text-slate-700 mb-1.5">
                  Offer Template File (PDF)
                </label>
                <div
                  onDragOver={(e) => {
                    e.preventDefault();
                    setTplDragActive(true);
                  }}
                  onDragLeave={(e) => {
                    e.preventDefault();
                    setTplDragActive(false);
                  }}
                  onDrop={(e) => {
                    e.preventDefault();
                    setTplDragActive(false);
                    const file = e.dataTransfer.files?.[0];
                    if (!file) return;
                    if (file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) {
                      setTplError("Please drop a valid .pdf file.");
                      return;
                    }
                    setTplError(null);
                    setTplPendingLetterheadFile(file);
                  }}
                  className={`border-2 border-dashed rounded-xl p-6 text-center transition ${
                    tplDragActive
                      ? "border-indigo-500 bg-indigo-50/80"
                      : "border-slate-300 bg-slate-50/60 hover:border-slate-400"
                  }`}
                >
                  <div className="mx-auto w-10 h-10 rounded-full bg-indigo-50 border border-indigo-100 flex items-center justify-center text-indigo-600 mb-2.5">
                    <Upload className="w-5 h-5" />
                  </div>
                  {tplPendingLetterheadFile ? (
                    <div className="space-y-1">
                      <p className="font-semibold text-slate-900">{tplPendingLetterheadFile.name}</p>
                      <p className="text-[11px] text-emerald-700">Ready to upload on save</p>
                    </div>
                  ) : tplLetterheadPath ? (
                    <div className="space-y-1">
                      <p className="font-semibold text-slate-900">Pre-designed PDF template attached</p>
                      <p className="text-[11px] text-slate-500">Drop a new PDF here to replace it</p>
                    </div>
                  ) : (
                    <div className="space-y-1">
                      <p className="font-semibold text-slate-800">
                        Drag &amp; drop your offer template PDF here
                      </p>
                      <p className="text-[11px] text-slate-500">
                        or click below to browse from your computer (PDF, max 5 MB)
                      </p>
                    </div>
                  )}

                  <div className="mt-3 flex items-center justify-center gap-3">
                    <label className="px-3.5 py-1.5 bg-slate-900 hover:bg-black text-white rounded-lg font-semibold text-[11px] cursor-pointer transition">
                      {uploadingLetterhead
                        ? "Uploading..."
                        : tplPendingLetterheadFile || tplLetterheadPath
                          ? "Change PDF"
                          : "Browse PDF"}
                      <input
                        type="file"
                        accept="application/pdf"
                        onChange={(e) => {
                          const file = e.target.files?.[0];
                          if (!file) return;
                          setTplError(null);
                          if (editingTemplate) {
                            handleUploadTemplateLetterhead(e);
                          } else {
                            setTplPendingLetterheadFile(file);
                          }
                        }}
                        className="hidden"
                      />
                    </label>
                    {(tplPendingLetterheadFile || tplLetterheadPath) && (
                      <button
                        type="button"
                        onClick={() => {
                          if (tplPendingLetterheadFile) {
                            setTplPendingLetterheadFile(null);
                          } else {
                            handleRemoveTemplateLetterhead();
                          }
                        }}
                        className="text-[11px] text-rose-600 hover:underline font-medium cursor-pointer"
                      >
                        Remove
                      </button>
                    )}
                  </div>
                </div>
              </div>

              <label className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={tplIsActive}
                  onChange={(e) => setTplIsActive(e.target.checked)}
                  className="rounded border-slate-300 text-slate-900"
                />
                <span>Template is active</span>
              </label>

              <div className="pt-3 border-t border-slate-200 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setTemplateModalOpen(false)}
                  className="px-4 py-2 font-semibold text-slate-600 hover:bg-slate-100 rounded-lg cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingTemplate}
                  className="px-4 py-2 font-semibold bg-slate-900 hover:bg-black text-white rounded-lg cursor-pointer disabled:opacity-50"
                >
                  {savingTemplate ? "Saving..." : editingTemplate ? "Update Template" : "Save Template"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <OfferEmailSettingsModal
        isOpen={emailSettingsModalOpen}
        onClose={() => setEmailSettingsModalOpen(false)}
        accessToken={session?.access_token}
        defaultTenantId={profile?.tenant_id || undefined}
        onSaved={(msg) => setBannerSuccess(msg)}
      />

      <ConfirmDialog
        open={confirmDialog.open}
        title={confirmDialog.title}
        message={confirmDialog.message}
        confirmLabel={confirmDialog.confirmLabel}
        variant="danger"
        busy={confirmBusy}
        onCancel={() => {
          if (!confirmBusy) setConfirmDialog((prev) => ({ ...prev, open: false }));
        }}
        onConfirm={async () => {
          setConfirmBusy(true);
          try {
            await confirmDialog.onConfirm();
          } finally {
            setConfirmBusy(false);
            setConfirmDialog((prev) => ({ ...prev, open: false }));
          }
        }}
      />
    </div>
  );
}
