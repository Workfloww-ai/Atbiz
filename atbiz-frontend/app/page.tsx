"use client";

import React from "react";
import Link from "next/link";
import { useAuth } from "@/src/context/AuthContext";

export default function WelcomePage() {
  const {
    user,
    profile,
    loading: authLoading,
    isAdmin,
    canAccessModule,
  } = useAuth();

  const hasAccess =
    isAdmin ||
    canAccessModule("resume_desk") ||
    canAccessModule("pipeline") ||
    ((profile?.assigned_modules?.length ?? 0) > 0);

  const portalHref = user ? (hasAccess ? "/resume-desk" : "/login") : "/login";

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
        {/* Soft vertical fluted streaks in outer backdrop */}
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
              <radialGradient id="sparqThermalBloom" cx="68%" cy="50%" r="72%">
                <stop offset="0%" stopColor="#dc2626" stopOpacity="0.28" />
                <stop offset="48%" stopColor="#ef4444" stopOpacity="0.14" />
                <stop offset="80%" stopColor="#ef4444" stopOpacity="0.03" />
                <stop offset="100%" stopColor="#ffffff" stopOpacity="0" />
              </radialGradient>
              <linearGradient id="emberRibbonOuter" x1="10%" y1="95%" x2="90%" y2="5%">
                <stop offset="0%" stopColor="#991b1b" stopOpacity="0.9" />
                <stop offset="45%" stopColor="#dc2626" stopOpacity="0.94" />
                <stop offset="85%" stopColor="#ef4444" stopOpacity="0.82" />
                <stop offset="100%" stopColor="#fecaca" stopOpacity="0.25" />
              </linearGradient>
              <linearGradient id="emberRibbonCore" x1="18%" y1="100%" x2="88%" y2="10%">
                <stop offset="0%" stopColor="#7f1d1d" stopOpacity="0.97" />
                <stop offset="42%" stopColor="#b91c1c" stopOpacity="0.96" />
                <stop offset="78%" stopColor="#dc2626" stopOpacity="0.92" />
                <stop offset="96%" stopColor="#ef4444" stopOpacity="0.85" />
                <stop offset="100%" stopColor="#fecaca" stopOpacity="0.45" />
              </linearGradient>
              <linearGradient id="emberHighlight" x1="20%" y1="92%" x2="85%" y2="18%">
                <stop offset="0%" stopColor="#ef4444" stopOpacity="0.55" />
                <stop offset="55%" stopColor="#dc2626" stopOpacity="0.85" />
                <stop offset="100%" stopColor="#ffffff" stopOpacity="0.4" />
              </linearGradient>
              <filter id="emberSoftBlur" x="-25%" y="-25%" width="150%" height="150%">
                <feGaussianBlur stdDeviation="16" />
              </filter>
              <filter id="sparkLineGlow" x="-25%" y="-25%" width="150%" height="150%">
                <feGaussianBlur stdDeviation="2.5" result="blur" />
                <feMerge>
                  <feMergeNode in="blur" />
                  <feMergeNode in="SourceGraphic" />
                </feMerge>
              </filter>
            </defs>

            <circle cx="410" cy="300" r="410" fill="url(#sparqThermalBloom)" />
            <path d="M 105 615 C 85 405, 225 205, 520 -10 L 620 -10 L 620 620 Z" fill="#dc2626" fillOpacity="0.18" filter="url(#emberSoftBlur)" />
            <path d="M 130 615 C 115 410, 245 215, 545 10 C 595 140, 615 360, 615 615 Z" fill="url(#emberRibbonOuter)" />
            <path d="M 195 615 C 185 430, 300 245, 590 55 L 615 615 Z" fill="url(#emberRibbonCore)" />
            <path d="M 285 615 C 295 465, 395 315, 615 165 L 615 615 Z" fill="url(#emberHighlight)" fillOpacity="0.45" />
            <path d="M 130 615 C 115 410, 245 215, 545 10" fill="none" stroke="#ffffff" strokeOpacity="0.7" strokeWidth="1.5" filter="url(#sparkLineGlow)" />
            <path d="M 195 615 C 185 430, 300 245, 590 55" fill="none" stroke="#ffffff" strokeOpacity="0.85" strokeWidth="1.7" filter="url(#sparkLineGlow)" />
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
              <span className="text-[10px] leading-[1.35] text-white/85 font-medium tracking-wide text-right">
                Automated
                <br />
                screening
              </span>
            </div>
            <div className="flex items-end justify-between pl-6">
              <span className="text-[10px] leading-[1.35] text-black/55 font-medium tracking-wide">
                Smart
                <br />
                parsing
              </span>
              <span className="text-[10px] leading-[1.35] text-white/90 font-medium tracking-wide text-right">
                Seamless offer
                <br />
                &amp; onboarding
              </span>
            </div>
          </div>

          <div className="absolute inset-0 z-20 flex items-center justify-center pl-20 pt-8">
            <span className="text-2xl sm:text-[32px] font-bold tracking-[0.28em] text-white drop-shadow-[0_2px_14px_rgba(127,29,29,0.55)]">
              SPARq
            </span>
          </div>
        </div>

        {/* Left Content Column (overlaid cleanly on white left half) */}
        <div className="relative z-20 w-full md:w-[50%] flex-1 px-8 sm:px-14 py-9 sm:py-11 flex flex-col justify-between">
          {/* Top-Left Brand */}
          <div>
            <Link
              href="/"
              className="text-xs sm:text-[13px] font-bold tracking-[0.18em] text-black"
            >
              SPARq
            </Link>
          </div>

          {/* Headline */}
          <div className="my-10 md:my-0">
            <h1 className="text-[28px] sm:text-[34px] font-bold tracking-[0.04em] text-black leading-[1.16] uppercase">
              Welcome to our
              <br />
              Hiring Studio
            </h1>
          </div>

          {/* Description & Pill CTA */}
          <div className="max-w-[300px] space-y-3.5">
            <p className="text-[12px] sm:text-[13px] text-black/80 leading-relaxed">
              We power clean, fast, and intelligent workforce operations for
              your teams.
            </p>
            <p className="text-[12px] sm:text-[13px] text-black/75 leading-relaxed">
              Resume ingestion, automated screening, and offer management —
              everything you need to scale hiring effortlessly.
            </p>

            <div className="pt-3">
              {authLoading ? (
                <span className="inline-block text-xs text-black/40">
                  Verifying session...
                </span>
              ) : (
                <Link
                  href={portalHref}
                  className="inline-flex items-center justify-center rounded-full bg-black hover:bg-red-600 text-white text-xs font-medium px-8 py-2.5 transition-colors shadow-xs"
                >
                  {user ? "enter portal" : "sign in"}
                </Link>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
