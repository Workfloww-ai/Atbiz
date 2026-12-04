"use client";

import React from "react";
import { usePathname } from "next/navigation";

export default function AppFooter() {
  const pathname = usePathname();
  const isLandingOrAuth = pathname === "/" || pathname === "/login";

  if (isLandingOrAuth) {
    return (
      <footer className="fixed bottom-2 right-4 z-40 pointer-events-auto">
        <a
          href="https://sparq.workfloww.ai"
          target="_blank"
          rel="noopener noreferrer"
          className="text-[11px] font-medium text-white/80 hover:text-white transition-colors"
        >
           Powered by sparq.workfloww.ai
        </a>
      </footer>
    );
  }

  return (
    <footer className="w-full bg-white border-t border-slate-200 px-6 py-2 flex items-center justify-end shrink-0 z-20">
      <a
        href="https://sparq.workfloww.ai"
        target="_blank"
        rel="noopener noreferrer"
        className="text-[11px] font-medium text-slate-500 hover:text-slate-900 transition-colors"
      >
        sparq.workfloww.ai
      </a>
    </footer>
  );
}
