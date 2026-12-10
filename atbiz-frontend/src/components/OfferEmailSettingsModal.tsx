"use client";

import React, { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Mail, RefreshCw, Send, X } from "lucide-react";

interface TenantOption {
  id: string;
  name: string;
  slug?: string;
}

interface OfferEmailSettingsModalProps {
  isOpen: boolean;
  onClose?: () => void;
  accessToken?: string;
  defaultTenantId?: string;
  onSaved?: (message: string) => void;
  inline?: boolean;
}

export default function OfferEmailSettingsModal({
  isOpen,
  onClose,
  accessToken,
  defaultTenantId,
  onSaved,
  inline = false,
}: OfferEmailSettingsModalProps) {
  const [tenants, setTenants] = useState<TenantOption[]>([]);
  const [selectedTenantId, setSelectedTenantId] = useState<string>(defaultTenantId || "");
  const [loadingTenants, setLoadingTenants] = useState(false);
  const [loadingSettings, setLoadingSettings] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);

  const [provider, setProvider] = useState<"resend" | "gmail" | "smtp">("resend");
  const [fromEmail, setFromEmail] = useState("");
  const [fromName, setFromName] = useState("AT BiZ HR");
  const [replyToEmail, setReplyToEmail] = useState("");
  const [welcomeFromEmail, setWelcomeFromEmail] = useState("");
  const [welcomeFromName, setWelcomeFromName] = useState("");
  const [isActive, setIsActive] = useState(true);

  const [googleAuthMode, setGoogleAuthMode] = useState<"service_account" | "oauth">("service_account");
  const [smtpHost, setSmtpHost] = useState("");
  const [smtpPort, setSmtpPort] = useState("587");
  const [smtpUsername, setSmtpUsername] = useState("");
  const [smtpPassword, setSmtpPassword] = useState("");
  const [hasSmtpPassword, setHasSmtpPassword] = useState(false);

  const [testRecipient, setTestRecipient] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const authHeaders = (): Record<string, string> =>
    accessToken ? { Authorization: `Bearer ${accessToken}` } : {};

  useEffect(() => {
    if (!isOpen || !accessToken) return;
    let cancelled = false;

    const loadTenants = async () => {
      setLoadingTenants(true);
      setErrorMsg(null);
      try {
        const res = await fetch("/api/users/tenants", { headers: authHeaders() });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Failed to load tenants");
        if (cancelled) return;
        const list: TenantOption[] = data.tenants || [];
        setTenants(list);
        if (!selectedTenantId) {
          const initial =
            (defaultTenantId && list.some((t) => t.id === defaultTenantId) && defaultTenantId) ||
            list[0]?.id ||
            "";
          setSelectedTenantId(initial);
        }
      } catch (err: unknown) {
        if (!cancelled) {
          setErrorMsg(err instanceof Error ? err.message : "Failed to load tenants");
        }
      } finally {
        if (!cancelled) setLoadingTenants(false);
      }
    };

    loadTenants();
    return () => {
      cancelled = true;
    };
  }, [isOpen, accessToken]);

  useEffect(() => {
    if (!isOpen || !accessToken || !selectedTenantId) return;
    let cancelled = false;

    const loadSettings = async () => {
      setLoadingSettings(true);
      setErrorMsg(null);
      setSuccessMsg(null);
      try {
        const res = await fetch(
          `/api/offers/email-settings?tenant_id=${encodeURIComponent(selectedTenantId)}`,
          { headers: authHeaders() }
        );
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Failed to load email settings");
        if (cancelled) return;

        const cfg = data.settings;
        const tenantName = tenants.find((t) => t.id === selectedTenantId)?.name || "AT BiZ";
        if (cfg) {
          setProvider((cfg.provider as "resend" | "gmail" | "smtp") || "resend");
          setFromEmail(cfg.from_email || "");
          setFromName(cfg.from_name || `${tenantName} HR`);
          setReplyToEmail(cfg.reply_to_email || "");
          setWelcomeFromEmail(cfg.welcome_from_email || "");
          setWelcomeFromName(cfg.welcome_from_name || "");
          setIsActive(cfg.is_active !== false);
          setGoogleAuthMode(
            (cfg.google_auth_mode as "service_account" | "oauth") || "service_account"
          );
          setSmtpHost(cfg.smtp_host || "");
          setSmtpPort(String(cfg.smtp_port || 587));
          setSmtpUsername(cfg.smtp_username || "");
          setSmtpPassword("");
          setHasSmtpPassword(Boolean(cfg.has_smtp_password));
        } else {
          setProvider("resend");
          setFromEmail("");
          setFromName(`${tenantName} HR`);
          setReplyToEmail("");
          setWelcomeFromEmail("");
          setWelcomeFromName("");
          setIsActive(true);
          setGoogleAuthMode("service_account");
          setSmtpHost("");
          setSmtpPort("587");
          setSmtpUsername("");
          setSmtpPassword("");
          setHasSmtpPassword(false);
        }
      } catch (err: unknown) {
        if (!cancelled) {
          setErrorMsg(err instanceof Error ? err.message : "Failed to load email settings");
        }
      } finally {
        if (!cancelled) setLoadingSettings(false);
      }
    };

    loadSettings();
    return () => {
      cancelled = true;
    };
  }, [isOpen, accessToken, selectedTenantId]);

  if (!isOpen) return null;

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedTenantId) {
      setErrorMsg("Please select a tenant/client.");
      return;
    }
    if (!fromEmail.trim() || !fromEmail.includes("@")) {
      setErrorMsg("Please enter a valid sender email address.");
      return;
    }

    setSaving(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const payload: Record<string, unknown> = {
        tenant_id: selectedTenantId,
        provider,
        from_email: fromEmail.trim(),
        from_name: fromName.trim() || "AT BiZ HR",
        reply_to_email: replyToEmail.trim() || null,
        welcome_from_email: welcomeFromEmail.trim() || null,
        welcome_from_name: welcomeFromName.trim() || null,
        google_auth_mode: googleAuthMode,
        is_active: isActive,
      };
      if (provider === "smtp") {
        payload.smtp_host = smtpHost.trim() || null;
        payload.smtp_port = Number(smtpPort) || 587;
        payload.smtp_username = smtpUsername.trim() || null;
        if (smtpPassword.trim()) {
          payload.smtp_password = smtpPassword.trim();
        }
      }

      const res = await fetch("/api/offers/email-settings", {
        method: "PUT",
        headers: {
          ...authHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to save email settings");

      const tenantName = tenants.find((t) => t.id === selectedTenantId)?.name || "Tenant";
      const msg = `Offer sender email saved for ${tenantName} (${data.settings?.from_email}).`;
      setSuccessMsg(msg);
      setSmtpPassword("");
      setHasSmtpPassword(Boolean(data.settings?.has_smtp_password));
      onSaved?.(msg);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save email settings");
    } finally {
      setSaving(false);
    }
  };

  const handleSendTest = async () => {
    if (!selectedTenantId) return;
    if (!testRecipient.trim() || !testRecipient.includes("@")) {
      setErrorMsg("Enter a valid recipient email to send a test.");
      return;
    }
    setTesting(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const res = await fetch("/api/offers/email-settings/test", {
        method: "POST",
        headers: {
          ...authHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          tenant_id: selectedTenantId,
          recipient_email: testRecipient.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to send test email");
      setSuccessMsg(
        `Test email sent to ${testRecipient.trim()} from ${data.result?.from_email || fromEmail}.`
      );
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Test email failed");
    } finally {
      setTesting(false);
    }
  };

  const card = (
    <div
      className={
        inline
          ? "bg-white border border-slate-200 rounded-xl w-full shadow-xs overflow-hidden"
          : "bg-white border border-slate-200 rounded-2xl w-full max-w-lg shadow-xl overflow-hidden max-h-[90vh] overflow-y-auto"
      }
    >
      <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Mail className="w-4 h-4 text-slate-700" />
          <div>
            <h3 className="text-sm font-bold text-slate-900">
              Tenant Email Settings (Offers & Welcome)
            </h3>
            <p className="text-[11px] text-slate-500">
              Configure per-tenant sender emails for Offer Letters and User Welcome Emails.
            </p>
          </div>
        </div>
        {!inline && onClose && (
          <button
            type="button"
            onClick={onClose}
            className="text-slate-400 hover:text-slate-700 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        )}
      </div>

        <form onSubmit={handleSave} className="p-5 space-y-4 text-xs">
          {errorMsg && (
            <div className="p-2.5 bg-rose-50 border border-rose-200 text-rose-800 rounded-lg flex items-center gap-2">
              <AlertCircle className="w-4 h-4 text-rose-600 shrink-0" />
              <span>{errorMsg}</span>
            </div>
          )}
          {successMsg && (
            <div className="p-2.5 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-lg flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
              <span>{successMsg}</span>
            </div>
          )}

          <div>
            <label className="block font-semibold text-slate-700 mb-1">
              Client / Tenant
            </label>
            <select
              value={selectedTenantId}
              onChange={(e) => setSelectedTenantId(e.target.value)}
              disabled={loadingTenants}
              className="w-full px-3 py-2 border border-slate-200 rounded-lg bg-white text-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/10"
            >
              {tenants.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          </div>

          {loadingSettings ? (
            <div className="py-6 flex items-center justify-center gap-2 text-slate-500">
              <RefreshCw className="w-4 h-4 animate-spin" />
              <span>Loading tenant email settings...</span>
            </div>
          ) : (
            <>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Email Provider
                  </label>
                  <select
                    value={provider}
                    onChange={(e) =>
                      setProvider(e.target.value as "resend" | "gmail" | "smtp")
                    }
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg bg-white text-slate-900"
                  >
                    <option value="resend">Resend (Verified Domain)</option>
                    <option value="gmail">Google Workspace (Gmail API)</option>
                    <option value="smtp">Custom SMTP</option>
                  </select>
                </div>

                <div className="flex items-end pb-2">
                  <label className="flex items-center gap-2 text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={isActive}
                      onChange={(e) => setIsActive(e.target.checked)}
                      className="rounded border-slate-300 text-slate-900"
                    />
                    <span className="font-medium">Active for this tenant</span>
                  </label>
                </div>
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">
                  Sender Email (From) *
                </label>
                <input
                  type="email"
                  required
                  value={fromEmail}
                  onChange={(e) => setFromEmail(e.target.value)}
                  placeholder="offers@yourdomain.com"
                  className="w-full px-3 py-2 border border-slate-200 rounded-lg text-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                />
                {provider === "resend" && (
                  <p className="text-[11px] text-slate-500 mt-1">
                    Must belong to a domain verified in your Resend account.
                  </p>
                )}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Sender Name
                  </label>
                  <input
                    type="text"
                    value={fromName}
                    onChange={(e) => setFromName(e.target.value)}
                    placeholder="AT BiZ HR"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg text-slate-900"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">
                    Reply-To Email
                  </label>
                  <input
                    type="email"
                    value={replyToEmail}
                    onChange={(e) => setReplyToEmail(e.target.value)}
                    placeholder="hr@clientdomain.com"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg text-slate-900"
                  />
                </div>
              </div>

              <div className="p-3 bg-slate-50 border border-slate-200 rounded-lg space-y-2.5">
                <div>
                  <div className="font-semibold text-slate-800">User Welcome Email Sender (Resend)</div>
                  <p className="text-[11px] text-slate-500">
                    Optional sender email used when inviting new users for this tenant (uses the shared Resend API key).
                  </p>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block font-semibold text-slate-700 mb-1">
                      Welcome From Email
                    </label>
                    <input
                      type="email"
                      value={welcomeFromEmail}
                      onChange={(e) => setWelcomeFromEmail(e.target.value)}
                      placeholder="welcome@clientdomain.com"
                      className="w-full px-3 py-2 border border-slate-200 rounded-lg bg-white text-slate-900"
                    />
                  </div>
                  <div>
                    <label className="block font-semibold text-slate-700 mb-1">
                      Welcome Sender Name
                    </label>
                    <input
                      type="text"
                      value={welcomeFromName}
                      onChange={(e) => setWelcomeFromName(e.target.value)}
                      placeholder="Client HR Team"
                      className="w-full px-3 py-2 border border-slate-200 rounded-lg bg-white text-slate-900"
                    />
                  </div>
                </div>
              </div>

              {provider === "smtp" && (
                <div className="p-3 bg-slate-50 border border-slate-200 rounded-lg space-y-2.5">
                  <div className="grid grid-cols-3 gap-2">
                    <div className="col-span-2">
                      <label className="block font-semibold text-slate-700 mb-1">
                        SMTP Host
                      </label>
                      <input
                        type="text"
                        value={smtpHost}
                        onChange={(e) => setSmtpHost(e.target.value)}
                        placeholder="smtp.gmail.com"
                        className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-700 mb-1">
                        Port
                      </label>
                      <input
                        type="number"
                        value={smtpPort}
                        onChange={(e) => setSmtpPort(e.target.value)}
                        className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                      />
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label className="block font-semibold text-slate-700 mb-1">
                        Username
                      </label>
                      <input
                        type="text"
                        value={smtpUsername}
                        onChange={(e) => setSmtpUsername(e.target.value)}
                        className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                      />
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-700 mb-1">
                        Password {hasSmtpPassword ? "(saved)" : ""}
                      </label>
                      <input
                        type="password"
                        value={smtpPassword}
                        onChange={(e) => setSmtpPassword(e.target.value)}
                        placeholder={hasSmtpPassword ? "Leave blank to keep" : "App password"}
                        className="w-full px-2.5 py-1.5 border border-slate-200 rounded-md bg-white"
                      />
                    </div>
                  </div>
                </div>
              )}

              <div className="pt-2 border-t border-slate-200 space-y-2">
                <label className="block font-semibold text-slate-700">
                  Test Saved Configuration
                </label>
                <div className="flex gap-2">
                  <input
                    type="email"
                    value={testRecipient}
                    onChange={(e) => setTestRecipient(e.target.value)}
                    placeholder="your-email@example.com"
                    className="flex-1 px-3 py-1.5 border border-slate-200 rounded-lg text-slate-900"
                  />
                  <button
                    type="button"
                    disabled={testing || saving}
                    onClick={handleSendTest}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 font-semibold border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 rounded-lg cursor-pointer disabled:opacity-50"
                  >
                    <Send className="w-3.5 h-3.5" />
                    <span>{testing ? "Sending..." : "Send Test"}</span>
                  </button>
                </div>
                <p className="text-[11px] text-slate-400">
                  Save changes first before sending a test email.
                </p>
              </div>
            </>
          )}

          <div className="pt-3 border-t border-slate-200 flex justify-end gap-2">
            {!inline && onClose && (
              <button
                type="button"
                onClick={onClose}
                className="px-4 py-2 font-semibold text-slate-600 hover:bg-slate-100 rounded-lg cursor-pointer"
              >
                Close
              </button>
            )}
            <button
              type="submit"
              disabled={saving || loadingSettings}
              className="px-4 py-2 font-semibold bg-slate-900 hover:bg-black text-white rounded-lg cursor-pointer disabled:opacity-50"
            >
              {saving ? "Saving..." : "Save Email Settings"}
            </button>
          </div>
        </form>
      </div>
  );

  if (inline) {
    return card;
  }

  return (
    <div className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-[1px] flex items-center justify-center p-4">
      {card}
    </div>
  );
}
