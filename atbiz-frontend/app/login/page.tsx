"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/src/context/AuthContext";
import { supabase } from "@/src/lib/supabase";
import {
  Lock,
  Mail,
  Eye,
  EyeOff,
  KeyRound,
  CheckCircle2,
  AlertCircle,
  ArrowRight,
  ArrowLeft,
} from "lucide-react";

export default function LoginPage() {
  const router = useRouter();
  const { user, profile, loading, isPasswordRecovery, login, logout, changePassword } = useAuth();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Forgot Password Mode
  const [forgotMode, setForgotMode] = useState(false);
  const [forgotEmail, setForgotEmail] = useState("");
  const [forgotSent, setForgotSent] = useState(false);

  // Forced First-Time Password Change Mode
  const [mustReset, setMustReset] = useState(false);
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showNewPassword, setShowNewPassword] = useState(false);
  const [resetSuccess, setResetSuccess] = useState(false);

  // Module Access Restricted State (User has 0 assigned modules)
  const [hasNoModuleAccess, setHasNoModuleAccess] = useState(false);

  const checkUserHasModuleAccess = (p: any): boolean => {
    if (!p) return false;
    if (
      p.account_tier === "developer" ||
      p.account_tier === "tenant_super_admin" ||
      p.account_tier === "tenant_admin"
    ) {
      return true;
    }
    const modules = p.assigned_modules || [];
    return modules.length > 0;
  };

  // If already logged in and no password change needed, redirect or show restricted state
  useEffect(() => {
    if (!loading && user && profile) {
      if (isPasswordRecovery || profile.must_change_password) {
        setMustReset(true);
      } else {
        if (checkUserHasModuleAccess(profile)) {
          router.push("/resume-desk");
        } else {
          setHasNoModuleAccess(true);
        }
      }
    }
  }, [loading, user, profile, isPasswordRecovery, router]);

  const handleForgotPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMessage(null);
    const targetEmail = forgotEmail.trim();
    if (!targetEmail) {
      setErrorMessage("Please enter your work email address.");
      return;
    }

    setIsSubmitting(true);
    try {
      const res = await fetch("/api/users/forgot-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: targetEmail }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setErrorMessage(data.detail || "Failed to send reset link. Please try again.");
      } else {
        setForgotSent(true);
      }
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to send reset link. Please try again.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMessage(null);
    setHasNoModuleAccess(false);
    setIsSubmitting(true);

    try {
      const res = await login(email, password);
      if (res.error) {
        setErrorMessage(res.error);
        setIsSubmitting(false);
        return;
      }

      if (res.mustChangePassword) {
        setMustReset(true);
      } else {
        const hasAccess = checkUserHasModuleAccess(res.profile);
        if (hasAccess) {
          router.push("/resume-desk");
        } else {
          setHasNoModuleAccess(true);
        }
      }
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to sign in. Please try again.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handlePasswordChange = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMessage(null);

    if (newPassword.length < 6) {
      setErrorMessage("New password must be at least 6 characters.");
      return;
    }

    if (newPassword !== confirmPassword) {
      setErrorMessage("Passwords do not match.");
      return;
    }

    setIsSubmitting(true);
    try {
      const res = await changePassword(newPassword);
      if (res.error) {
        setErrorMessage(res.error);
        setIsSubmitting(false);
        return;
      }

      setResetSuccess(true);
      setTimeout(() => {
        if (checkUserHasModuleAccess(profile)) {
          router.push("/resume-desk");
        } else {
          setMustReset(false);
          setHasNoModuleAccess(true);
        }
      }, 1200);
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to update password.");
      setIsSubmitting(false);
    }
  };

  return (
    <div className="relative min-h-screen w-full overflow-hidden bg-white text-black flex items-center justify-center p-4 sm:p-10 font-sans selection:bg-red-600 selection:text-white">
      {/* Outer Ambient Backdrop (Red, White, Black only) */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 overflow-hidden"
      >
        <div className="absolute -bottom-40 -left-32 h-[560px] w-[560px] rounded-full bg-red-600 blur-[130px] opacity-90" />
        <div className="absolute -top-32 -right-24 h-[620px] w-[620px] rounded-full bg-red-600 blur-[130px] opacity-90" />
        <div className="absolute bottom-[-15%] right-[18%] h-[420px] w-[420px] rounded-full bg-red-700 blur-[140px] opacity-80" />
        <div className="absolute inset-0 grid grid-cols-7 opacity-35">
          {Array.from({ length: 7 }).map((_, i) => (
            <div
              key={i}
              className="h-full border-l border-white/50 bg-gradient-to-r from-white/20 via-transparent to-black/5 backdrop-blur-[3px]"
            />
          ))}
        </div>
      </div>

      {/* Main Centered White Card */}
      <div className="relative z-10 w-full max-w-[960px] min-h-[540px] rounded-[24px] bg-white shadow-[0_32px_90px_-18px_rgba(0,0,0,0.28)] overflow-hidden flex flex-col justify-between">
        {/* Full-Height Right Enterprise Fire/Ember Visual */}
        <div
          aria-hidden="true"
          className="pointer-events-none hidden md:block absolute inset-y-0 right-0 w-[58%] overflow-hidden bg-transparent"
        >
          <svg
            viewBox="0 0 600 600"
            preserveAspectRatio="xMaxYMid slice"
            className="h-full w-full"
          >
            <defs>
              <radialGradient id="sparqLoginThermalBloom" cx="68%" cy="50%" r="72%">
                <stop offset="0%" stopColor="#dc2626" stopOpacity="0.28" />
                <stop offset="48%" stopColor="#ef4444" stopOpacity="0.14" />
                <stop offset="80%" stopColor="#ef4444" stopOpacity="0.03" />
                <stop offset="100%" stopColor="#ffffff" stopOpacity="0" />
              </radialGradient>
              <linearGradient id="emberLoginRibbonOuter" x1="10%" y1="95%" x2="90%" y2="5%">
                <stop offset="0%" stopColor="#991b1b" stopOpacity="0.9" />
                <stop offset="45%" stopColor="#dc2626" stopOpacity="0.94" />
                <stop offset="85%" stopColor="#ef4444" stopOpacity="0.82" />
                <stop offset="100%" stopColor="#fecaca" stopOpacity="0.25" />
              </linearGradient>
              <linearGradient id="emberLoginRibbonCore" x1="18%" y1="100%" x2="88%" y2="10%">
                <stop offset="0%" stopColor="#7f1d1d" stopOpacity="0.97" />
                <stop offset="42%" stopColor="#b91c1c" stopOpacity="0.96" />
                <stop offset="78%" stopColor="#dc2626" stopOpacity="0.92" />
                <stop offset="96%" stopColor="#ef4444" stopOpacity="0.85" />
                <stop offset="100%" stopColor="#fecaca" stopOpacity="0.45" />
              </linearGradient>
              <linearGradient id="emberLoginHighlight" x1="20%" y1="92%" x2="85%" y2="18%">
                <stop offset="0%" stopColor="#ef4444" stopOpacity="0.55" />
                <stop offset="55%" stopColor="#dc2626" stopOpacity="0.85" />
                <stop offset="100%" stopColor="#ffffff" stopOpacity="0.4" />
              </linearGradient>
              <filter id="emberLoginSoftBlur" x="-25%" y="-25%" width="150%" height="150%">
                <feGaussianBlur stdDeviation="16" />
              </filter>
              <filter id="sparkLoginLineGlow" x="-25%" y="-25%" width="150%" height="150%">
                <feGaussianBlur stdDeviation="2.5" result="blur" />
                <feMerge>
                  <feMergeNode in="blur" />
                  <feMergeNode in="SourceGraphic" />
                </feMerge>
              </filter>
            </defs>

            <circle cx="410" cy="300" r="410" fill="url(#sparqLoginThermalBloom)" />
            <path d="M 105 615 C 85 405, 225 205, 520 -10 L 620 -10 L 620 620 Z" fill="#dc2626" fillOpacity="0.18" filter="url(#emberLoginSoftBlur)" />
            <path d="M 130 615 C 115 410, 245 215, 545 10 C 595 140, 615 360, 615 615 Z" fill="url(#emberLoginRibbonOuter)" />
            <path d="M 195 615 C 185 430, 300 245, 590 55 L 615 615 Z" fill="url(#emberLoginRibbonCore)" />
            <path d="M 285 615 C 295 465, 395 315, 615 165 L 615 615 Z" fill="url(#emberLoginHighlight)" fillOpacity="0.45" />
            <path d="M 130 615 C 115 410, 245 215, 545 10" fill="none" stroke="#ffffff" strokeOpacity="0.7" strokeWidth="1.5" filter="url(#sparkLoginLineGlow)" />
            <path d="M 195 615 C 185 430, 300 245, 590 55" fill="none" stroke="#ffffff" strokeOpacity="0.85" strokeWidth="1.7" filter="url(#sparkLoginLineGlow)" />
            <path d="M 88 575 C 72 375, 195 180, 475 -15" fill="none" stroke="#dc2626" strokeOpacity="0.22" strokeWidth="1.2" />

            <path d="M 145 148.5 Q 145 155 151.5 155 Q 145 155 145 161.5 Q 145 155 138.5 155 Q 145 155 145 148.5 Z" fill="#dc2626" fillOpacity="0.65" />
            <path d="M 435 86.5 Q 435 92 440.5 92 Q 435 92 435 97.5 Q 435 92 429.5 92 Q 435 92 435 86.5 Z" fill="#ffffff" fillOpacity="0.75" />
            <path d="M 245 432 Q 245 438 251 438 Q 245 438 245 444 Q 245 438 239 438 Q 245 438 245 432 Z" fill="#ffffff" fillOpacity="0.7" />

            <circle cx="118" cy="405" r="1.7" fill="#dc2626" fillOpacity="0.5" />
            <circle cx="142" cy="335" r="1.3" fill="#dc2626" fillOpacity="0.45" />
            <circle cx="175" cy="255" r="1.9" fill="#dc2626" fillOpacity="0.6" />
            <circle cx="215" cy="185" r="1.4" fill="#dc2626" fillOpacity="0.5" />
            <circle cx="270" cy="112" r="1.6" fill="#ffffff" fillOpacity="0.55" />
            <circle cx="390" cy="470" r="1.5" fill="#ffffff" fillOpacity="0.5" />
            <circle cx="475" cy="175" r="1.7" fill="#ffffff" fillOpacity="0.6" />
            <circle cx="525" cy="105" r="1.3" fill="#ffffff" fillOpacity="0.45" />
          </svg>

          <div className="absolute inset-0 z-10 flex flex-col justify-between p-8 sm:p-10 pointer-events-none">
            <div className="flex justify-end">
              
            </div>
            <div className="flex items-end justify-between pl-6">
              
            </div>
          </div>

          <div className="absolute inset-0 z-20 flex items-center justify-center pl-20 pt-8">
            <span className="text-2xl sm:text-[32px] font-bold tracking-[0.28em] text-white drop-shadow-[0_2px_14px_rgba(127,29,29,0.55)]">
              sparq
            </span>
          </div>
        </div>

        {/* Left Content Column (Login / Password Reset / Access Restricted) */}
        <div className="relative z-20 w-full md:w-[50%] flex-1 px-8 sm:px-14 py-9 sm:py-11 flex flex-col justify-between">
          {/* Top-Left Brand + Back Link */}
          <div className="flex items-center justify-between">
            <Link
              href="/"
              className="text-xs sm:text-[13px] font-bold tracking-[0.18em] text-black"
            >
              sparq
            </Link>
            <Link
              href="/"
              className="inline-flex items-center gap-1 text-[11px] font-medium text-black/60 hover:text-red-600 transition-colors"
            >
              <ArrowLeft className="w-3 h-3" />
              <span>back</span>
            </Link>
          </div>

          {/* Heading */}
          <div className="mt-6 mb-5">
            <h1 className="text-[24px] sm:text-[28px] font-bold tracking-[0.04em] text-black leading-[1.16]">
              {hasNoModuleAccess
                ? "ACCESS REQUIRED"
                : mustReset
                ? "SET NEW PASSWORD"
                : forgotMode
                ? "RESET PASSWORD"
                : "SIGN IN TO sparq"}
            </h1>
            <p className="text-xs text-black/60 mt-1.5">
              {hasNoModuleAccess
                ? "Your workspace administrator needs to assign module access."
                : mustReset
                ? isPasswordRecovery
                  ? "Enter a new password for your account."
                  : "Replace your temporary password to continue."
                : forgotMode
                ? "Enter your work email and we will send you a password reset link."
                : "Enter your work credentials to open your workspace."}
            </p>
          </div>

          {/* Error Alert */}
          {errorMessage && (
            <div className="mb-4 p-3 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-red-600" />
              <span className="font-medium">{errorMessage}</span>
            </div>
          )}

          {/* Forms */}
          <div className="max-w-[340px] w-full">
            {hasNoModuleAccess ? (
              <div className="space-y-4">
                <div className="p-4 rounded-xl bg-black/[0.03] border border-black/10 text-black">
                  <div className="flex items-center gap-2 font-semibold text-xs">
                    <AlertCircle className="w-4 h-4 text-red-600 shrink-0" />
                    <span>Workspace Permission Required</span>
                  </div>
                  <p className="text-xs text-black/75 mt-2 leading-relaxed">
                    Your account ({user?.email || profile?.email || email}) has been verified, but no workspace modules have been assigned yet.
                  </p>
                  <p className="text-[11px] text-black/60 mt-2">
                    Please contact your workspace administrator to assign permissions in <strong>Team Management</strong>.
                  </p>
                </div>

                <div className="flex flex-col gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => router.push("/")}
                    className="w-full rounded-full bg-black hover:bg-red-600 text-white font-medium py-2.5 px-6 text-xs transition-colors flex items-center justify-center gap-2 cursor-pointer"
                  >
                    <span>back to welcome</span>
                    <ArrowRight className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await logout();
                      setHasNoModuleAccess(false);
                      setEmail("");
                      setPassword("");
                    }}
                    className="w-full rounded-full bg-white hover:bg-black/5 border border-black/15 text-black font-medium py-2 px-4 text-xs transition cursor-pointer"
                  >
                    sign in with different account
                  </button>
                </div>
              </div>
            ) : mustReset ? (
              <div>
                <div className="mb-4 p-3.5 rounded-xl bg-black/[0.03] border border-black/10 text-black">
                  <div className="flex items-center gap-2 font-semibold text-xs">
                    <KeyRound className="w-4 h-4 text-red-600" />
                    <span>First-Time Sign In Required</span>
                  </div>
                  <p className="text-[11px] text-black/65 mt-1 leading-relaxed">
                    Please replace your temporary password before entering the platform.
                  </p>
                </div>

                {resetSuccess ? (
                  <div className="p-5 text-center bg-black/[0.03] border border-black/10 rounded-xl">
                    <CheckCircle2 className="w-8 h-8 text-red-600 mx-auto mb-2" />
                    <h3 className="text-sm font-bold text-black">Password Updated</h3>
                    <p className="text-xs text-black/60 mt-1">Redirecting to your workspace...</p>
                  </div>
                ) : (
                  <form onSubmit={handlePasswordChange} className="space-y-3.5">
                    <div>
                      <label className="block text-[11px] font-semibold text-black/80 mb-1">
                        New Permanent Password
                      </label>
                      <div className="relative">
                        <input
                          type={showNewPassword ? "text" : "password"}
                          value={newPassword}
                          onChange={(e) => setNewPassword(e.target.value)}
                          placeholder="At least 6 characters"
                          required
                          className="w-full bg-white border border-black/20 rounded-xl px-3.5 py-2.5 text-xs text-black placeholder-black/35 focus:outline-none focus:border-red-600 focus:ring-1 focus:ring-red-600 transition"
                        />
                        <button
                          type="button"
                          onClick={() => setShowNewPassword(!showNewPassword)}
                          className="absolute right-3 top-2.5 text-black/40 hover:text-black cursor-pointer"
                        >
                          {showNewPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                        </button>
                      </div>
                    </div>

                    <div>
                      <label className="block text-[11px] font-semibold text-black/80 mb-1">
                        Confirm New Password
                      </label>
                      <input
                        type={showNewPassword ? "text" : "password"}
                        value={confirmPassword}
                        onChange={(e) => setConfirmPassword(e.target.value)}
                        placeholder="Repeat new password"
                        required
                        className="w-full bg-white border border-black/20 rounded-xl px-3.5 py-2.5 text-xs text-black placeholder-black/35 focus:outline-none focus:border-red-600 focus:ring-1 focus:ring-red-600 transition"
                      />
                    </div>

                    <button
                      type="submit"
                      disabled={isSubmitting}
                      className="w-full mt-2 rounded-full bg-black hover:bg-red-600 text-white font-medium py-2.5 px-6 text-xs transition-colors flex items-center justify-center gap-2 cursor-pointer disabled:opacity-50"
                    >
                      <span>{isSubmitting ? "updating..." : "save & continue"}</span>
                      <ArrowRight className="w-3.5 h-3.5" />
                    </button>
                  </form>
                )}
              </div>
            ) : forgotMode ? (
              forgotSent ? (
                <div className="space-y-4">
                  <div className="p-5 text-center bg-black/[0.03] border border-black/10 rounded-xl">
                    <CheckCircle2 className="w-8 h-8 text-red-600 mx-auto mb-2" />
                    <h3 className="text-sm font-bold text-black">Reset Link Sent</h3>
                    <p className="text-xs text-black/65 mt-1.5 leading-relaxed">
                      We sent a password reset link to <strong>{forgotEmail}</strong>. Check your inbox (and spam folder) to set a new password.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setForgotMode(false);
                      setForgotSent(false);
                      setErrorMessage(null);
                    }}
                    className="w-full rounded-full bg-black hover:bg-red-600 text-white font-medium py-2.5 px-6 text-xs transition-colors flex items-center justify-center gap-2 cursor-pointer"
                  >
                    <ArrowLeft className="w-3.5 h-3.5" />
                    <span>back to sign in</span>
                  </button>
                </div>
              ) : (
                <form onSubmit={handleForgotPassword} className="space-y-4">
                  <div>
                    <label className="block text-[11px] font-semibold text-black/80 mb-1.5">
                      Work Email Address
                    </label>
                    <div className="relative">
                      <input
                        type="email"
                        value={forgotEmail}
                        onChange={(e) => setForgotEmail(e.target.value)}
                        placeholder="name@company.com"
                        required
                        autoComplete="email"
                        className="w-full bg-white border border-black/20 rounded-xl pl-10 pr-3.5 py-2.5 text-xs text-black placeholder-black/35 focus:outline-none focus:border-red-600 focus:ring-1 focus:ring-red-600 transition"
                      />
                      <Mail className="w-4 h-4 text-black/40 absolute left-3.5 top-2.5" />
                    </div>
                  </div>

                  <div className="pt-1 flex flex-col gap-2.5">
                    <button
                      type="submit"
                      disabled={isSubmitting}
                      className="w-full rounded-full bg-black hover:bg-red-600 text-white font-medium py-2.5 px-6 text-xs transition-colors inline-flex items-center justify-center gap-2 cursor-pointer disabled:opacity-50"
                    >
                      <span>{isSubmitting ? "sending link..." : "send reset link"}</span>
                      <ArrowRight className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setForgotMode(false);
                        setForgotSent(false);
                        setErrorMessage(null);
                      }}
                      className="w-full rounded-full bg-white hover:bg-black/5 border border-black/15 text-black font-medium py-2 px-4 text-xs transition cursor-pointer inline-flex items-center justify-center gap-1.5"
                    >
                      <ArrowLeft className="w-3 h-3" />
                      <span>back to sign in</span>
                    </button>
                  </div>
                </form>
              )
            ) : (
              <form onSubmit={handleLogin} className="space-y-4">
                <div>
                  <label className="block text-[11px] font-semibold text-black/80 mb-1.5">
                    Work Email Address
                  </label>
                  <div className="relative">
                    <input
                      type="email"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="name@company.com"
                      required
                      autoComplete="email"
                      className="w-full bg-white border border-black/20 rounded-xl pl-10 pr-3.5 py-2.5 text-xs text-black placeholder-black/35 focus:outline-none focus:border-red-600 focus:ring-1 focus:ring-red-600 transition"
                    />
                    <Mail className="w-4 h-4 text-black/40 absolute left-3.5 top-2.5" />
                  </div>
                </div>

                <div>
                  <div className="flex items-center justify-between mb-1.5">
                    <label className="block text-[11px] font-semibold text-black/80">
                      Password
                    </label>
                    <button
                      type="button"
                      onClick={() => {
                        setForgotMode(true);
                        setForgotSent(false);
                        setForgotEmail(email);
                        setErrorMessage(null);
                      }}
                      className="text-[11px] font-medium text-black/60 hover:text-red-600 transition-colors cursor-pointer"
                    >
                      Forgot password?
                    </button>
                  </div>
                  <div className="relative">
                    <input
                      type={showPassword ? "text" : "password"}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="••••••••••••"
                      required
                      autoComplete="current-password"
                      className="w-full bg-white border border-black/20 rounded-xl pl-10 pr-10 py-2.5 text-xs text-black placeholder-black/35 focus:outline-none focus:border-red-600 focus:ring-1 focus:ring-red-600 transition"
                    />
                    <Lock className="w-4 h-4 text-black/40 absolute left-3.5 top-2.5" />
                    <button
                      type="button"
                      onClick={() => setShowPassword(!showPassword)}
                      className="absolute right-3 top-2.5 text-black/40 hover:text-black cursor-pointer"
                    >
                      {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                  </div>
                </div>

                <div className="pt-2">
                  <button
                    type="submit"
                    disabled={isSubmitting}
                    className="rounded-full bg-black hover:bg-red-600 text-white font-medium py-2.5 px-8 text-xs transition-colors inline-flex items-center justify-center gap-2 cursor-pointer disabled:opacity-50"
                  >
                    <span>{isSubmitting ? "signing in..." : "sign in"}</span>
                    <ArrowRight className="w-3.5 h-3.5" />
                  </button>
                </div>
              </form>
            )}
          </div>

          {/* Subtle Footer Note */}
          <div className="pt-6 text-[11px] text-black/40">
            Powered by Workfloww.ai
          </div>
        </div>
      </div>
    </div>
  );
}
