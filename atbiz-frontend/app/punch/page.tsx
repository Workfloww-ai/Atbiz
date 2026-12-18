"use client";

import React, { useCallback, useEffect, useState } from "react";
import { MapPin, LogIn, LogOut, Smartphone, ShieldCheck, AlertTriangle } from "lucide-react";

interface PunchMeData {
  employee: {
    id: string;
    employee_code?: string;
    name: string;
    phone: string;
  };
  site: {
    id: string;
    name: string;
    address: string;
    lat?: number | null;
    lng?: number | null;
    radius_m: number;
    status: string;
  } | null;
  today_punches: Array<{
    id: string;
    punch_type: "IN" | "OUT";
    punched_at: string;
    geo_verified: boolean;
    verification_reason?: string | null;
  }>;
}

const TOKEN_KEY = "atbiz_employee_punch_token";

export default function MobilePunchPage() {
  return (
    <div className="min-h-screen bg-slate-50 flex flex-col items-center justify-center p-4 text-slate-900">
      <div className="w-full max-w-md bg-white border border-slate-200 rounded-2xl shadow-sm p-6 space-y-3 text-center">
        <div className="w-10 h-10 rounded-xl bg-slate-900 text-white flex items-center justify-center mx-auto">
          <Smartphone className="w-5 h-5" />
        </div>
        <h1 className="text-base font-bold">Mobile Web Punch Disabled</h1>
        <p className="text-xs text-slate-600">
          Attendance punch is now captured via <strong>WhatsApp</strong>. Send{" "}
          <strong>IN</strong> or <strong>OUT</strong> to the AT BiZ WhatsApp number and tap{" "}
          <em>Send your current location</em>.
        </p>
      </div>
    </div>
  );
}

function LegacyMobilePunchPageDisabled() {
  const [token, setToken] = useState<string | null>(null);
  const [phone, setPhone] = useState("");
  const [otp, setOtp] = useState("");
  const [otpSent, setOtpSent] = useState(false);
  const [me, setMe] = useState<PunchMeData | null>(null);
  const [loading, setLoading] = useState(false);
  const [punching, setPunching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  useEffect(() => {
    const saved = typeof window !== "undefined" ? localStorage.getItem(TOKEN_KEY) : null;
    if (saved) setToken(saved);
  }, []);

  const loadMe = useCallback(async (authToken: string) => {
    setLoading(true);
    try {
      const res = await fetch("/api/punch/me", {
        headers: { Authorization: `Bearer ${authToken}` },
      });
      if (res.status === 401) {
        localStorage.removeItem(TOKEN_KEY);
        setToken(null);
        setMe(null);
        return;
      }
      if (res.ok) {
        setMe(await res.json());
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (token) loadMe(token);
  }, [token, loadMe]);

  const handleRequestOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res = await fetch("/api/punch/auth/request-otp", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ phone: phone.trim() }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to send OTP");
      setOtpSent(true);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to send OTP");
    } finally {
      setLoading(false);
    }
  };

  const handleVerifyOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res = await fetch("/api/punch/auth/verify-otp", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ phone: phone.trim(), otp: otp.trim() }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Invalid OTP");
      localStorage.setItem(TOKEN_KEY, data.token);
      setToken(data.token);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Invalid OTP");
    } finally {
      setLoading(false);
    }
  };

  const handlePunch = async (punchType: "IN" | "OUT") => {
    if (!token) return;
    setPunching(true);
    setError(null);
    setStatusMsg(null);

    let lat: number | null = null;
    let lng: number | null = null;
    let accuracy_m: number | null = null;
    let altitude_m: number | null = null;
    let location_consent = false;

    if (typeof navigator !== "undefined" && navigator.geolocation) {
      try {
        const pos = await new Promise<GeolocationPosition>((resolve, reject) =>
          navigator.geolocation.getCurrentPosition(resolve, reject, {
            enableHighAccuracy: true,
            timeout: 8000,
            maximumAge: 0,
          })
        );
        lat = pos.coords.latitude;
        lng = pos.coords.longitude;
        accuracy_m = pos.coords.accuracy;
        altitude_m = pos.coords.altitude;
        location_consent = true;
      } catch {
        // Location denied or unavailable — punch is still accepted as NV
        location_consent = false;
      }
    }

    try {
      const res = await fetch("/api/punch", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          punch_type: punchType,
          lat,
          lng,
          accuracy_m,
          altitude_m,
          location_consent,
          source: "mobile_web",
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Punch failed");
      setStatusMsg(
        `Punch ${punchType} recorded (${data.verification_status}: ${data.verification_reason}).`
      );
      loadMe(token);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Punch failed");
    } finally {
      setPunching(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col items-center justify-center p-4 text-slate-900">
      <div className="w-full max-w-md bg-white border border-slate-200 rounded-2xl shadow-sm p-6 space-y-5">
        <div className="flex items-center gap-2.5">
          <div className="w-9 h-9 rounded-xl bg-slate-900 text-white flex items-center justify-center">
            <Smartphone className="w-4 h-4" />
          </div>
          <div>
            <h1 className="text-base font-bold">AT BiZ Mobile Punch</h1>
            <p className="text-xs text-slate-500">Location is requested only when punching in/out</p>
          </div>
        </div>

        {error && (
          <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs">
            {error}
          </div>
        )}
        {statusMsg && (
          <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-700 text-xs">
            {statusMsg}
          </div>
        )}

        {!token ? (
          <form onSubmit={otpSent ? handleVerifyOtp : handleRequestOtp} className="space-y-3 text-xs">
            <div>
              <label className="block font-medium text-slate-700 mb-1">Registered Mobile Number</label>
              <input
                required
                type="tel"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                placeholder="e.g. 8527880288"
                disabled={otpSent}
                className="w-full px-3 py-2 border border-slate-200 rounded-lg"
              />
            </div>
            {otpSent && (
              <div>
                <label className="block font-medium text-slate-700 mb-1">Enter 6-Digit OTP</label>
                <input
                  required
                  type="text"
                  value={otp}
                  onChange={(e) => setOtp(e.target.value)}
                  placeholder="6-digit OTP"
                  className="w-full px-3 py-2 border border-slate-200 rounded-lg"
                />
              </div>
            )}
            <button
              type="submit"
              disabled={loading}
              className="w-full py-2.5 rounded-lg bg-slate-900 text-white font-semibold cursor-pointer"
            >
              {loading ? "Please wait..." : otpSent ? "Verify & Continue" : "Send OTP"}
            </button>
          </form>
        ) : loading && !me ? (
          <div className="py-6 text-center text-xs text-slate-400">Loading profile...</div>
        ) : me ? (
          <div className="space-y-4 text-xs">
            <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 space-y-1">
              <div className="font-bold text-sm text-slate-900">{me.employee.name}</div>
              <div className="text-slate-500">
                {me.employee.employee_code} · {me.employee.phone}
              </div>
              {me.site && (
                <div className="pt-1 flex items-start gap-1.5 text-slate-700">
                  <MapPin className="w-3.5 h-3.5 mt-0.5 shrink-0 text-slate-500" />
                  <span>{me.site.address || me.site.name}</span>
                </div>
              )}
            </div>

            <div className="grid grid-cols-2 gap-3">
              <button
                type="button"
                disabled={punching}
                onClick={() => handlePunch("IN")}
                className="py-3 rounded-xl bg-emerald-600 text-white font-semibold flex items-center justify-center gap-1.5 hover:bg-emerald-700 cursor-pointer disabled:opacity-50"
              >
                <LogIn className="w-4 h-4" />
                Punch In
              </button>
              <button
                type="button"
                disabled={punching}
                onClick={() => handlePunch("OUT")}
                className="py-3 rounded-xl bg-slate-900 text-white font-semibold flex items-center justify-center gap-1.5 hover:bg-slate-800 cursor-pointer disabled:opacity-50"
              >
                <LogOut className="w-4 h-4" />
                Punch Out
              </button>
            </div>

            <div className="space-y-1.5">
              <div className="font-semibold text-slate-700">Today&apos;s Punches</div>
              {me.today_punches.length === 0 ? (
                <div className="text-slate-400">No punches recorded today yet.</div>
              ) : (
                me.today_punches.map((p) => (
                  <div
                    key={p.id}
                    className="flex items-center justify-between p-2 rounded-lg border border-slate-100 bg-slate-50"
                  >
                    <span className="font-semibold">
                      {p.punch_type} · {new Date(p.punched_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                    </span>
                    <span className="inline-flex items-center gap-1 text-[11px]">
                      {p.geo_verified ? (
                        <ShieldCheck className="w-3.5 h-3.5 text-emerald-600" />
                      ) : (
                        <AlertTriangle className="w-3.5 h-3.5 text-amber-600" />
                      )}
                      {p.verification_reason || (p.geo_verified ? "Verified" : "NV")}
                    </span>
                  </div>
                ))
              )}
            </div>

            <button
              type="button"
              onClick={() => {
                localStorage.removeItem(TOKEN_KEY);
                setToken(null);
                setMe(null);
                setOtpSent(false);
                setOtp("");
              }}
              className="w-full py-1.5 text-slate-500 underline cursor-pointer"
            >
              Sign out
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}
