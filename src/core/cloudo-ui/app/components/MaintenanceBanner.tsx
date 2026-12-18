"use client";

import { useEffect, useState } from "react";
import { HiOutlineExclamation } from "react-icons/hi";
import { cloudoFetch } from "@/lib/api";

const POLL_MS = 30_000;

export function MaintenanceBanner() {
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    const load = async () => {
      try {
        const res = await cloudoFetch("/maintenance");
        if (!res.ok || cancelled) return;
        const data = await res.json();
        setMessage(data.active ? String(data.message || "") : null);
      } catch {
        // keep the last known state; the banner must never break the page
      }
    };

    load();
    const timer = setInterval(load, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, []);

  if (message === null) return null;

  return (
    <div
      role="alert"
      className="flex items-center gap-3 bg-cloudo-warn/15 border-b border-cloudo-warn px-4 py-2 text-[11px] font-black uppercase tracking-widest text-cloudo-warn"
    >
      <HiOutlineExclamation className="w-4 h-4 shrink-0" />
      <span>Maintenance mode</span>
      <span className="font-bold normal-case tracking-normal text-cloudo-text">
        {message}
      </span>
    </div>
  );
}
