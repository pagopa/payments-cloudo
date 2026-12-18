"use client";

import React, { useState, useEffect, useMemo } from "react";
import { cloudoFetch } from "@/lib/api";
import { nextCronRun } from "@/lib/cron";
import { formatRome } from "@/lib/time";
import { DeleteConfirmationModal } from "../utils/modals";
import { parseRunbookIntoCells } from "../utils/parser";

import {
  HiOutlinePlus,
  HiOutlineSearch,
  HiOutlineClock,
  HiOutlineTerminal,
  HiOutlineTrash,
  HiOutlinePencil,
  HiOutlineEye,
  HiOutlineX,
  HiOutlineCheck,
  HiOutlineCheckCircle,
  HiOutlineExclamationCircle,
  HiOutlineRefresh,
  HiOutlineSwitchHorizontal,
  HiOutlineBan,
  HiOutlineClipboardCopy,
  HiOutlineChip,
  HiOutlineChevronDown,
  HiOutlineChevronUp,
  HiOutlineSelector,
  HiCode,
  HiPlay,
} from "react-icons/hi";
import { HiMiniComputerDesktop } from "react-icons/hi2";

interface Schedule {
  id: string;
  name: string;
  cron: string;
  runbook: string;
  run_args: string;
  queue?: string;
  worker_pool?: string;
  enabled: boolean;
  oncall: boolean;
  severity?: string;
  last_run?: string;
  managed_by?: string;
  locked?: boolean;
  team?: string;
}

interface Notification {
  id: string;
  type: "success" | "error";
  message: string;
}

type SortKey = "status" | "name" | "cron" | "runbook" | "last_run" | "next_run";
type SortDir = "asc" | "desc";

const isTerraform = (s: Schedule) =>
  s.locked === true || (s.managed_by || "").toLowerCase() === "terraform";

const FILTER_SELECT =
  "bg-cloudo-dark border border-cloudo-border px-2 py-1.5 text-[11px] font-bold uppercase tracking-widest text-cloudo-text outline-none focus:border-cloudo-accent";

const createNotificationId = () =>
  `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

export default function SchedulesPage() {
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [loading, setLoading] = useState(true);
  const [searchQuery, setSearchQuery] = useState("");
  const [modalMode, setModalMode] = useState<"create" | "edit" | "view" | null>(
    null,
  );
  const [selectedSchedule, setSelectedSchedule] = useState<Schedule | null>(
    null,
  );
  const [scheduleToDelete, setScheduleToDelete] = useState<Schedule | null>(
    null,
  );
  const [scheduleToRun, setScheduleToRun] = useState<Schedule | null>(null);
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [togglingId, setTogglingId] = useState<string | null>(null);
  const [runningId, setRunningId] = useState<string | null>(null);
  const [user, setUser] = useState<{ role: string; team?: string } | null>(
    null,
  );
  const [statusFilter, setStatusFilter] = useState<
    "all" | "enabled" | "disabled"
  >("all");
  const [teamFilter, setTeamFilter] = useState("all");
  const [sourceFilter, setSourceFilter] = useState<
    "all" | "terraform" | "manual"
  >("all");
  const [oncallOnly, setOncallOnly] = useState(false);
  const [sort, setSort] = useState<{ key: SortKey; dir: SortDir }>({
    key: "name",
    dir: "asc",
  });
  const [codeSourceSelector, setCodeSourceSelector] = useState<
    "parsed" | "source"
  >("parsed");

  const [runbookContent, setRunbookContent] = useState<string | null>(null);
  const [isRunbookModalOpen, setIsRunbookModalOpen] = useState(false);
  const [fetchingRunbook, setFetchingRunbook] = useState(false);
  const [availableRunbooks, setAvailableRunbooks] = useState<string[]>([]);
  const [availableWorkers, setAvailableWorkers] = useState<string[]>([]);

  const addNotification = (type: "success" | "error", message: string) => {
    const id = createNotificationId();
    setNotifications((prev) => [...prev, { id, type, message }]);
    setTimeout(() => {
      setNotifications((prev) => prev.filter((n) => n.id !== id));
    }, 4000);
  };

  const removeNotification = (id: string) => {
    setNotifications((prev) => prev.filter((n) => n.id !== id));
  };

  const isViewer = user?.role === "VIEWER";

  const fetchSchedules = async () => {
    setLoading(true);
    try {
      const res = await cloudoFetch(`/schedules`);
      const data = await res.json();
      setSchedules(Array.isArray(data) ? data : []);
    } catch {
      setSchedules([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial data fetch on mount
    fetchSchedules();
    const userData = localStorage.getItem("cloudo_user");
    if (userData) {
      try {
        setUser(JSON.parse(userData));
      } catch (e) {
        console.error("Failed to parse user data", e);
      }
    }
  }, []);

  const fetchAvailableRunbooks = async () => {
    try {
      const res = await cloudoFetch(`/runbooks/list`);
      const data = await res.json();
      if (res.ok && Array.isArray(data.runbooks)) {
        setAvailableRunbooks(data.runbooks);
      }
    } catch {
      console.error("Failed to fetch available runbooks");
    }
  };

  const fetchWorkers = async () => {
    try {
      const res = await cloudoFetch(`/workers`);
      const data = await res.json();
      if (res.ok && Array.isArray(data)) {
        // Use PartitionKey as the capability as requested
        const capabilities = Array.from(
          new Set(
            data
              .map((w: { PartitionKey?: string }) => w.PartitionKey)
              .filter((c) => c),
          ),
        ) as string[];
        setAvailableWorkers(capabilities);
      }
    } catch {
      console.error("Failed to fetch available workers");
    }
  };

  const fetchRunbookContent = async (runbook: string) => {
    setFetchingRunbook(true);
    setRunbookContent(null);
    setIsRunbookModalOpen(true);
    try {
      const res = await cloudoFetch(
        `/runbooks/content?name=${encodeURIComponent(runbook)}`,
      );
      const data = await res.json();
      if (res.ok) {
        setRunbookContent(data.content);
      } else {
        setRunbookContent(`Error: ${data.error || "Failed to fetch content"}`);
      }
    } catch {
      setRunbookContent(
        "Error: Network failure while fetching runbook content",
      );
    } finally {
      setFetchingRunbook(false);
    }
  };

  const toggleSchedule = async (schedule: Schedule) => {
    setTogglingId(schedule.id);
    try {
      const updatedSchedule = { ...schedule, enabled: !schedule.enabled };

      const res = await cloudoFetch(`/schedules`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(updatedSchedule),
      });

      if (res.ok) {
        addNotification(
          "success",
          `Schedule ${schedule.id} ${
            updatedSchedule.enabled ? "enabled" : "disabled"
          }`,
        );
        fetchSchedules();
      } else {
        const d = await res.json();
        addNotification("error", d.error || "Operation failed");
      }
    } catch {
      addNotification("error", "Network error");
    } finally {
      setTogglingId(null);
    }
  };

  const runScheduleNow = async (schedule: Schedule) => {
    setRunningId(schedule.id);
    try {
      const res = await cloudoFetch(`/schedules/run`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ id: schedule.id }),
      });

      if (res.ok) {
        addNotification("success", `Schedule ${schedule.id} run triggered`);
      } else {
        const d = await res.json();
        addNotification("error", d.error || "Operation failed");
      }
    } catch {
      addNotification("error", "Network error");
    } finally {
      setRunningId(null);
      setScheduleToRun(null);
    }
  };

  const teams = useMemo(
    () => Array.from(new Set(schedules.map((s) => s.team || "default"))).sort(),
    [schedules],
  );

  // Next run is derived from the cron: compute once per schedule, not per sort compare.
  const nextRuns = useMemo(() => {
    const map = new Map<string, string | null>();
    for (const s of schedules) {
      map.set(s.id, s.enabled ? nextCronRun(s.cron) : null);
    }
    return map;
  }, [schedules]);

  const filteredSchedules = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filtered = schedules.filter((s) => {
      if (
        q &&
        ![s.name, s.id, s.runbook, s.cron].some(
          (v) => v?.toLowerCase().includes(q),
        )
      )
        return false;
      if (statusFilter === "enabled" && !s.enabled) return false;
      if (statusFilter === "disabled" && s.enabled) return false;
      if (teamFilter !== "all" && (s.team || "default") !== teamFilter)
        return false;
      if (sourceFilter === "terraform" && !isTerraform(s)) return false;
      if (sourceFilter === "manual" && isTerraform(s)) return false;
      if (oncallOnly && !s.oncall) return false;
      return true;
    });

    const value = (s: Schedule): string | number | null => {
      switch (sort.key) {
        case "status":
          return s.enabled ? 1 : 0;
        case "name":
          return (s.name || s.id || "").toLowerCase();
        case "cron":
          return (s.cron || "").toLowerCase();
        case "runbook":
          return (s.runbook || "").toLowerCase();
        case "last_run": {
          const t = s.last_run ? Date.parse(s.last_run) : NaN;
          return Number.isNaN(t) ? null : t;
        }
        case "next_run":
          return nextRuns.get(s.id) ?? null;
      }
    };
    const dir = sort.dir === "asc" ? 1 : -1;
    return [...filtered].sort((a, b) => {
      const va = value(a);
      const vb = value(b);
      // Missing values (never run / disabled) always sink to the bottom.
      if (va === null && vb === null) return 0;
      if (va === null) return 1;
      if (vb === null) return -1;
      if (va < vb) return -1 * dir;
      if (va > vb) return 1 * dir;
      return 0;
    });
  }, [
    schedules,
    searchQuery,
    statusFilter,
    teamFilter,
    sourceFilter,
    oncallOnly,
    sort,
    nextRuns,
  ]);

  const hasFilters =
    searchQuery !== "" ||
    statusFilter !== "all" ||
    teamFilter !== "all" ||
    sourceFilter !== "all" ||
    oncallOnly;

  const clearFilters = () => {
    setSearchQuery("");
    setStatusFilter("all");
    setTeamFilter("all");
    setSourceFilter("all");
    setOncallOnly(false);
  };

  const toggleSort = (key: SortKey) =>
    setSort((prev) =>
      prev.key === key
        ? { key, dir: prev.dir === "asc" ? "desc" : "asc" }
        : // Dates read best newest-first, text oldest/alphabetical-first.
          { key, dir: key === "last_run" ? "desc" : "asc" },
    );

  if (
    user &&
    user.role !== "ADMIN" &&
    user.role !== "OPERATOR" &&
    user.role !== "VIEWER"
  ) {
    return (
      <div className="flex flex-col items-center justify-center h-full bg-cloudo-dark text-cloudo-text font-mono">
        <HiOutlineBan className="w-16 h-16 text-cloudo-err mb-4" />
        <h1 className="text-xl font-black uppercase tracking-[0.3em]">
          Access Denied
        </h1>
        <p className="text-cloudo-muted mt-2 uppercase tracking-widest text-sm">
          Authorized role required to view schedules
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full bg-cloudo-dark text-cloudo-text font-mono selection:bg-cloudo-accent/30">
      {/* Notifications */}
      <div className="fixed top-8 right-8 z-[100] flex flex-col gap-3 pointer-events-none">
        {notifications.map((n) => (
          <div
            key={n.id}
            className={`px-6 py-4 flex items-center gap-4 animate-in slide-in-from-right-full duration-300 border shadow-2xl pointer-events-auto min-w-[300px] relative overflow-hidden ${
              n.type === "success"
                ? "bg-cloudo-panel border-cloudo-ok/30 text-cloudo-ok"
                : "bg-cloudo-panel border-cloudo-err/30 text-cloudo-err"
            }`}
          >
            {/* Background Accent */}
            <div
              className={`absolute top-0 left-0 w-1 h-full ${
                n.type === "success" ? "bg-cloudo-ok" : "bg-cloudo-err"
              }`}
            />

            <div
              className={`p-2 ${
                n.type === "success" ? "bg-cloudo-ok/10" : "bg-cloudo-err/10"
              } shrink-0`}
            >
              {n.type === "success" ? (
                <HiOutlineCheckCircle className="w-5 h-5" />
              ) : (
                <HiOutlineExclamationCircle className="w-5 h-5" />
              )}
            </div>

            <div className="flex flex-col gap-1 flex-1">
              <span className="text-[10px] font-black uppercase tracking-[0.2em]">
                {n.type === "success" ? "System Success" : "Engine Error"}
              </span>
              <span className="text-[11px] font-bold text-cloudo-text/90 uppercase tracking-widest leading-tight">
                {n.message}
              </span>
            </div>

            <button
              onClick={() => removeNotification(n.id)}
              className="p-1 hover:bg-white/5 transition-colors opacity-40 hover:opacity-100"
            >
              <HiOutlineX className="w-3.5 h-3.5" />
            </button>
          </div>
        ))}
      </div>

      {/* Top Bar */}
      <div className="flex items-center justify-between px-8 py-4 border-b border-cloudo-border bg-cloudo-panel sticky top-0 z-20">
        <div className="flex items-center gap-4 shrink-0">
          <div className="p-2 bg-cloudo-accent/5 border border-cloudo-accent/20 shrink-0">
            <HiOutlineClock className="text-cloudo-accent w-4 h-4" />
          </div>
          <div>
            <h1 className="text-sm font-black tracking-[0.2em] text-cloudo-text uppercase">
              Automated Schedules
            </h1>
            <p className="text-[11px] text-cloudo-muted font-bold uppercase tracking-[0.3em] opacity-70">
              Cron Engine // CRON_DB
            </p>
          </div>
        </div>

        <div className="flex items-center gap-6">
          <div className="relative group">
            <HiOutlineSearch className="absolute left-3 top-1/2 -translate-y-1/2 text-cloudo-muted/70 w-4 h-4 group-focus-within:text-cloudo-accent transition-colors" />
            <input
              type="text"
              placeholder="Search schedules..."
              className="input input-icon pr-10"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
            {searchQuery && (
              <button
                onClick={() => setSearchQuery("")}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-cloudo-muted hover:text-cloudo-accent transition-colors"
              >
                <HiOutlineX className="w-4 h-4" />
              </button>
            )}
          </div>
          <button
            onClick={() => {
              setSelectedSchedule(null);
              setModalMode("create");
              fetchAvailableRunbooks();
              fetchWorkers();
            }}
            className={`btn btn-primary h-10 px-4 flex items-center gap-2 group ${
              isViewer || (user?.role !== "ADMIN" && user?.role !== "OPERATOR")
                ? "hidden"
                : ""
            }`}
          >
            <HiOutlinePlus className="w-4 h-4 group-hover:rotate-90 transition-transform" />{" "}
            New Schedule
          </button>
        </div>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3 px-8 py-3 border-b border-cloudo-border bg-cloudo-panel/60">
        <label className="flex items-center gap-2 text-[10px] font-black uppercase tracking-widest text-cloudo-muted">
          Status
          <select
            value={statusFilter}
            onChange={(e) =>
              setStatusFilter(e.target.value as "all" | "enabled" | "disabled")
            }
            className={FILTER_SELECT}
          >
            <option value="all">All</option>
            <option value="enabled">Enabled</option>
            <option value="disabled">Disabled</option>
          </select>
        </label>
        <label className="flex items-center gap-2 text-[10px] font-black uppercase tracking-widest text-cloudo-muted">
          Team
          <select
            value={teamFilter}
            onChange={(e) => setTeamFilter(e.target.value)}
            className={FILTER_SELECT}
          >
            <option value="all">All</option>
            {teams.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2 text-[10px] font-black uppercase tracking-widest text-cloudo-muted">
          Managed by
          <select
            value={sourceFilter}
            onChange={(e) =>
              setSourceFilter(e.target.value as "all" | "terraform" | "manual")
            }
            className={FILTER_SELECT}
          >
            <option value="all">All</option>
            <option value="terraform">Terraform</option>
            <option value="manual">Manual</option>
          </select>
        </label>
        <label className="flex items-center gap-2 text-[10px] font-black uppercase tracking-widest text-cloudo-muted cursor-pointer">
          <input
            type="checkbox"
            checked={oncallOnly}
            onChange={(e) => setOncallOnly(e.target.checked)}
          />
          On call only
        </label>
        <div className="ml-auto flex items-center gap-4 text-[10px] font-black uppercase tracking-widest text-cloudo-muted">
          <span aria-live="polite">
            {filteredSchedules.length} of {schedules.length}
          </span>
          {hasFilters && (
            <button
              onClick={clearFilters}
              className="text-cloudo-accent hover:text-cloudo-text transition-colors underline underline-offset-2"
            >
              Clear filters
            </button>
          )}
        </div>
      </div>

      <div className="flex-1 overflow-auto p-8">
        <div className="w-full">
          <div className="border border-cloudo-border bg-cloudo-panel overflow-hidden relative">
            <div className="absolute top-0 left-0 w-8 h-8 border-t border-l border-cloudo-accent/20 pointer-events-none z-10" />
            <div className="absolute bottom-0 right-0 w-8 h-8 border-b border-r border-cloudo-accent/20 pointer-events-none z-10" />

            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-cloudo-border bg-cloudo-accent/10">
                    <SortTh
                      label="Task"
                      k="name"
                      sort={sort}
                      onSort={toggleSort}
                    />
                    <SortTh
                      label="Status"
                      k="status"
                      sort={sort}
                      onSort={toggleSort}
                    />
                    <SortTh
                      label="Cron"
                      k="cron"
                      sort={sort}
                      onSort={toggleSort}
                    />
                    <SortTh
                      label="Runbook"
                      k="runbook"
                      sort={sort}
                      onSort={toggleSort}
                      className="hidden md:table-cell"
                    />
                    <SortTh
                      label="Last (Rome)"
                      k="last_run"
                      sort={sort}
                      onSort={toggleSort}
                      className="hidden md:table-cell"
                    />
                    <SortTh
                      label="Next (Rome)"
                      k="next_run"
                      sort={sort}
                      onSort={toggleSort}
                      className="hidden md:table-cell"
                    />
                    <th className="px-3 py-3 font-black text-cloudo-muted uppercase tracking-[0.2em] text-right text-[10px]">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-cloudo-border/30">
                  {loading ? (
                    <tr>
                      <td
                        colSpan={7}
                        className="py-32 text-center text-cloudo-muted italic animate-pulse uppercase tracking-[0.5em] font-black opacity-50"
                      >
                        Syncing Cron Registry...
                      </td>
                    </tr>
                  ) : filteredSchedules.length === 0 ? (
                    <tr>
                      <td
                        colSpan={7}
                        className="py-32 text-center text-sm font-black uppercase tracking-[0.5em] opacity-40 italic"
                      >
                        {hasFilters
                          ? "NO_MATCH_FOR_FILTERS"
                          : "NO_SCHEDULES_FOUND"}
                      </td>
                    </tr>
                  ) : (
                    filteredSchedules.map((s) =>
                      (() => {
                        const isTerraformSchedule =
                          s.locked === true ||
                          (s.managed_by || "").toLowerCase() === "terraform";
                        const canModify =
                          user?.role === "ADMIN" ||
                          (s.team || "default") === (user?.team || "default");
                        return (
                          <tr
                            key={s.id}
                            className="group hover:bg-cloudo-accent/[0.02] transition-colors relative border-l-2 border-l-transparent hover:border-l-cloudo-accent/40"
                          >
                            <td className="px-3 py-2.5 max-w-[260px]">
                              <div className="flex items-center gap-2">
                                <div
                                  className={`w-2 h-2 rounded-full flex-shrink-0 ${
                                    s.enabled
                                      ? "bg-cloudo-ok animate-pulse"
                                      : "bg-cloudo-muted opacity-60"
                                  }`}
                                />
                                <div className="flex flex-col min-w-0">
                                  <div className="flex items-center gap-1.5 min-w-0">
                                    <span
                                      className="text-xs font-black text-cloudo-text tracking-[0.05em] uppercase group-hover:text-cloudo-accent transition-colors truncate"
                                      title={s.name}
                                    >
                                      {s.name}
                                    </span>
                                    {s.oncall && (
                                      <span
                                        className="w-1.5 h-1.5 bg-cloudo-err animate-pulse flex-shrink-0"
                                        title="On call"
                                      />
                                    )}
                                  </div>
                                  <div className="flex items-center gap-1.5 mt-0.5 min-w-0">
                                    <span
                                      className="text-[10px] text-cloudo-muted/70 font-mono truncate"
                                      title={s.id}
                                    >
                                      {s.id}
                                    </span>
                                    <span className="text-[9px] px-1 border border-cloudo-border text-cloudo-accent uppercase tracking-widest flex-shrink-0">
                                      {s.team || "default"}
                                    </span>
                                    <span
                                      className={`text-[9px] px-1 border font-black uppercase tracking-widest flex-shrink-0 ${
                                        isTerraformSchedule
                                          ? "text-violet-300 border-violet-400/40 bg-violet-500/15"
                                          : "text-cloudo-ok border-cloudo-ok/30 bg-cloudo-ok/10"
                                      }`}
                                      title={
                                        isTerraformSchedule
                                          ? "Managed by Terraform (toggle enabled only)"
                                          : "Managed manually"
                                      }
                                    >
                                      {isTerraformSchedule ? "TF" : "Manual"}
                                    </span>
                                  </div>
                                </div>
                              </div>
                            </td>
                            <td className="px-3 py-2.5 whitespace-nowrap">
                              <span
                                className={`inline-flex items-center gap-1.5 text-[10px] font-black uppercase tracking-widest ${
                                  s.enabled
                                    ? "text-cloudo-ok"
                                    : "text-cloudo-muted"
                                }`}
                              >
                                {s.enabled ? (
                                  <HiOutlineCheckCircle className="w-4 h-4" />
                                ) : (
                                  <HiOutlineBan className="w-4 h-4" />
                                )}
                                {s.enabled ? "Enabled" : "Disabled"}
                              </span>
                            </td>
                            <td className="px-3 py-2.5">
                              <span className="bg-cloudo-accent/10 border border-cloudo-border px-2 py-1 font-mono text-cloudo-accent/80 text-[11px] whitespace-nowrap">
                                {s.cron}
                              </span>
                            </td>
                            <td className="hidden md:table-cell px-3 py-2.5 text-cloudo-text/70 font-mono max-w-[200px]">
                              <button
                                onClick={() => fetchRunbookContent(s.runbook)}
                                className="flex items-center gap-1.5 max-w-full hover:text-cloudo-accent transition-colors cursor-pointer"
                                title={`View source: ${s.runbook}`}
                              >
                                <HiOutlineTerminal className="w-3.5 h-3.5 flex-shrink-0" />
                                <span className="truncate">{s.runbook}</span>
                              </button>
                            </td>
                            <td className="hidden md:table-cell px-3 py-2.5 font-mono text-[11px] whitespace-nowrap text-cloudo-muted">
                              {s.last_run
                                ? formatRome(s.last_run)
                                : "NEVER_EXECUTED"}
                            </td>
                            <td className="hidden md:table-cell px-3 py-2.5 font-mono text-[11px] whitespace-nowrap">
                              {s.enabled ? (
                                <span className="text-cloudo-accent/80">
                                  {nextRuns.get(s.id) || "NOT_SCHEDULED"}
                                </span>
                              ) : (
                                <span className="text-cloudo-muted opacity-60">
                                  DISABLED
                                </span>
                              )}
                            </td>
                            <td className="px-3 py-2.5 text-right">
                              <div className="flex items-center justify-end gap-1">
                                <button
                                  onClick={() => setScheduleToRun(s)}
                                  disabled={runningId === s.id}
                                  className={`p-1.5 bg-cloudo-accent/10 border border-cloudo-border text-cloudo-accent hover:border-cloudo-accent/60 hover:text-white transition-all ${
                                    runningId === s.id
                                      ? "opacity-50 cursor-not-allowed"
                                      : "cursor-pointer"
                                  } ${!canModify || isViewer ? "hidden" : ""}`}
                                  title="Run Now"
                                >
                                  {runningId === s.id ? (
                                    <HiOutlineRefresh className="w-4 h-4 animate-spin" />
                                  ) : (
                                    <HiPlay className="w-4 h-4" />
                                  )}
                                </button>
                                <button
                                  onClick={() => toggleSchedule(s)}
                                  disabled={togglingId === s.id}
                                  className={`p-1.5 border transition-all ${
                                    s.enabled
                                      ? "bg-cloudo-accent/10 border-cloudo-border text-cloudo-ok hover:border-white/20"
                                      : "bg-cloudo-accent/10 border-cloudo-border text-cloudo-muted hover:border-cloudo-muted/40"
                                  } ${
                                    togglingId === s.id
                                      ? "opacity-50 cursor-not-allowed"
                                      : "cursor-pointer"
                                  } ${
                                    user?.role !== "ADMIN" &&
                                    user?.role !== "OPERATOR"
                                      ? "hidden"
                                      : ""
                                  }`}
                                  title={
                                    s.enabled
                                      ? "Disable Schedule"
                                      : "Enable Schedule"
                                  }
                                >
                                  {togglingId === s.id ? (
                                    <HiOutlineRefresh className="w-4 h-4 animate-spin" />
                                  ) : s.enabled ? (
                                    <HiOutlineCheck className="w-4 h-4" />
                                  ) : (
                                    <HiOutlineBan className="w-4 h-4" />
                                  )}
                                </button>
                                <button
                                  onClick={() => {
                                    setSelectedSchedule(s);
                                    setModalMode(
                                      isTerraformSchedule ? "view" : "edit",
                                    );
                                    fetchAvailableRunbooks();
                                    fetchWorkers();
                                  }}
                                  className={`p-1.5 bg-cloudo-accent/10 border border-cloudo-border hover:border-white/20 text-cloudo-muted hover:text-cloudo-text transition-all group/btn ${
                                    !canModify ||
                                    (user?.role !== "ADMIN" &&
                                      user?.role !== "OPERATOR")
                                      ? "hidden"
                                      : ""
                                  }`}
                                  title={
                                    isTerraformSchedule
                                      ? "View Schedule (Terraform-managed, read-only)"
                                      : "Edit Schedule"
                                  }
                                >
                                  {isTerraformSchedule ? (
                                    <HiOutlineEye className="w-4 h-4" />
                                  ) : (
                                    <HiOutlinePencil className="w-4 h-4" />
                                  )}
                                </button>
                                <button
                                  onClick={() => {
                                    if (isTerraformSchedule) {
                                      addNotification(
                                        "error",
                                        "Terraform schedule is read-only and cannot be deleted",
                                      );
                                      return;
                                    }
                                    setScheduleToDelete(s);
                                  }}
                                  disabled={isTerraformSchedule}
                                  className={`p-1.5 bg-cloudo-accent/10 border border-cloudo-border hover:border-cloudo-err/40 text-cloudo-err hover:bg-cloudo-err hover:text-cloudo-text transition-all group/btn ${
                                    isTerraformSchedule
                                      ? "opacity-50 cursor-not-allowed hover:bg-cloudo-accent/10 hover:text-cloudo-err"
                                      : ""
                                  } ${
                                    !canModify ||
                                    (user?.role !== "ADMIN" &&
                                      user?.role !== "OPERATOR")
                                      ? "hidden"
                                      : ""
                                  }`}
                                  title={
                                    isTerraformSchedule
                                      ? "Terraform-managed schedule (read-only)"
                                      : "Delete Schedule"
                                  }
                                >
                                  <HiOutlineTrash className="w-4 h-4" />
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })(),
                    )
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>

      {/* Modal */}
      {modalMode && (
        <div
          className="fixed inset-0 bg-cloudo-dark/90 backdrop-blur-sm flex items-center justify-center z-50 p-4"
          onClick={() => setModalMode(null)}
        >
          <div
            className="bg-cloudo-panel border border-cloudo-border shadow-2xl w-full max-w-4xl max-h-[85vh] overflow-hidden flex flex-col animate-in zoom-in-95 duration-200"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-8 py-5 border-b border-cloudo-border flex justify-between items-center bg-cloudo-accent/5 shrink-0">
              <div className="flex items-center gap-3">
                <HiOutlineClock className="text-cloudo-accent w-5 h-5" />
                <h3 className="text-sm font-black uppercase tracking-[0.3em] text-cloudo-text">
                  {modalMode === "create"
                    ? "Provision Schedule"
                    : modalMode === "view"
                      ? "View Schedule (Read-Only)"
                      : "Update Cron Schedule"}
                </h3>
              </div>
              <button
                onClick={() => setModalMode(null)}
                className="p-1.5 hover:bg-cloudo-err hover:text-cloudo-text border border-cloudo-border text-cloudo-muted transition-colors"
              >
                <HiOutlineX className="w-5 h-5" />
              </button>
            </div>

            <ScheduleForm
              initialData={selectedSchedule}
              mode={modalMode}
              availableRunbooks={availableRunbooks}
              availableWorkers={availableWorkers}
              onSuccess={(msg: string) => {
                fetchSchedules();
                setModalMode(null);
                addNotification("success", msg);
              }}
              onCancel={() => setModalMode(null)}
              onError={(msg: string) => addNotification("error", msg)}
            />
          </div>
        </div>
      )}

      {/* Run Now Confirmation Modal */}
      {scheduleToRun && (
        <div
          className="fixed inset-0 bg-cloudo-dark/95 backdrop-blur-md flex items-center justify-center z-[60] p-4"
          onClick={() => !runningId && setScheduleToRun(null)}
        >
          <div
            className="bg-cloudo-panel border border-cloudo-accent/30 max-w-sm w-full p-10 text-center space-y-8 animate-in zoom-in-95 relative overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="absolute top-0 left-0 w-full h-1 bg-cloudo-accent/50" />

            <div className="w-14 h-14 bg-cloudo-accent/10 border border-cloudo-accent/20 flex items-center justify-center mx-auto text-cloudo-accent">
              <HiPlay className="w-7 h-7" />
            </div>

            <div className="space-y-3">
              <h3 className="text-base font-black text-cloudo-text uppercase tracking-[0.15em]">
                Trigger Instant Run
              </h3>
              <p className="text-sm text-cloudo-muted uppercase font-bold leading-relaxed">
                This will run the schedule outside its cron right now:
                <br />
                <span className="text-cloudo-accent mt-2 block font-mono text-base">
                  {scheduleToRun.name} ({scheduleToRun.id})
                </span>
              </p>
            </div>

            <div className="flex flex-col gap-3 pt-4">
              <button
                onClick={() => runScheduleNow(scheduleToRun)}
                disabled={runningId === scheduleToRun.id}
                className="w-full bg-cloudo-accent text-cloudo-dark py-4 text-sm font-black uppercase tracking-[0.15em] hover:bg-cloudo-accent/90 transition-all disabled:opacity-50"
              >
                {runningId === scheduleToRun.id
                  ? "Triggering..."
                  : "Confirm Run Now"}
              </button>
              <button
                onClick={() => setScheduleToRun(null)}
                disabled={runningId === scheduleToRun.id}
                className="text-sm font-black text-cloudo-muted hover:text-cloudo-text uppercase tracking-wide py-2 transition-all"
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Delete Confirmation Modal */}
      {scheduleToDelete && (
        <DeleteConfirmationModal
          schema={scheduleToDelete}
          onClose={() => setScheduleToDelete(null)}
          type="schedules"
          onSuccess={(message) => {
            fetchSchedules();
            addNotification("success", message);
          }}
          onError={(message) => addNotification("error", message)}
        />
      )}

      {/* Runbook Source Modal */}
      {isRunbookModalOpen && (
        <div
          className="fixed inset-0 bg-cloudo-dark/95 backdrop-blur-md flex items-center justify-center z-[70] p-4"
          onClick={() => setIsRunbookModalOpen(false)}
        >
          <div
            className="bg-cloudo-panel border border-cloudo-border shadow-2xl w-full max-w-4xl max-h-[80vh] flex flex-col animate-in zoom-in-95 duration-200 relative"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-8 py-4 border-b border-cloudo-border flex justify-between items-center bg-cloudo-accent/5">
              <div className="flex items-center gap-3">
                <HiOutlineTerminal className="text-cloudo-accent w-4 h-4" />
                <h3 className="text-[10px] font-black uppercase tracking-[0.3em] text-cloudo-text">
                  Runbook Source Viewer
                </h3>
                <button
                  onClick={() => setCodeSourceSelector("parsed")}
                  className={`px-3 py-1 text-[10px] cursor-pointer font-black uppercase tracking-widest transition-all flex items-center gap-2 ${
                    codeSourceSelector === "parsed"
                      ? "bg-cloudo-accent text-cloudo-dark"
                      : "text-cloudo-muted hover:text-cloudo-text"
                  }`}
                >
                  <HiMiniComputerDesktop className="w-3 h-3" /> Parsed Code
                </button>
                <button
                  onClick={() => setCodeSourceSelector("source")}
                  className={`px-3 py-1 text-[10px] cursor-pointer font-black uppercase tracking-widest transition-all flex items-center gap-2 ${
                    codeSourceSelector === "source"
                      ? "bg-cloudo-accent text-cloudo-dark"
                      : "text-cloudo-muted hover:text-cloudo-text"
                  }`}
                >
                  <HiCode className="w-3 h-3" /> Raw Code
                </button>
              </div>
              <button
                onClick={() => setIsRunbookModalOpen(false)}
                className="p-1.5 hover:bg-cloudo-err hover:text-cloudo-text border border-cloudo-border text-cloudo-muted transition-colors"
              >
                <HiOutlineX className="w-4 h-4" />
              </button>
            </div>

            {/* ── content area ── */}
            <div className="flex-1 overflow-auto p-6 input-editor font-mono text-xs bg-black/40 space-y-2">
              {fetchingRunbook ? (
                <div className="flex items-center justify-center h-64 text-cloudo-accent animate-pulse uppercase tracking-widest font-black">
                  Retrieving Source from Git...
                </div>
              ) : codeSourceSelector === "parsed" ? (
                parseRunbookIntoCells(runbookContent || "").map((cell, i) => (
                  <div key={i}>
                    {cell.heading && (
                      <p className="text-[9px] font-black uppercase tracking-widest text-cloudo-accent/70 mb-1.5 mt-4 first:mt-0">
                        {cell.heading}
                      </p>
                    )}
                    <div className="border border-cloudo-border bg-cloudo-panel/60">
                      <pre className="p-4 text-cloudo-text/90 whitespace-pre-wrap break-all leading-relaxed">
                        {cell.code}
                      </pre>
                    </div>
                  </div>
                ))
              ) : (
                <pre className="text-cloudo-text/90 whitespace-pre-wrap break-all leading-relaxed">
                  {runbookContent || "No content available."}
                </pre>
              )}
            </div>

            <div className="px-8 py-3 border-t border-cloudo-border bg-cloudo-panel flex justify-between items-center">
              <span className="text-[9px] text-cloudo-muted uppercase font-bold tracking-widest opacity-60">
                System Isolated Viewer // READ_ONLY
              </span>
              <button
                onClick={() => {
                  if (runbookContent) {
                    navigator.clipboard.writeText(runbookContent);
                    addNotification("success", "Source copied to clipboard");
                  }
                }}
                disabled={!runbookContent || fetchingRunbook}
                className="flex items-center gap-2 text-[9px] font-black uppercase tracking-widest text-cloudo-accent hover:text-white transition-colors disabled:opacity-30"
              >
                <HiOutlineClipboardCopy className="w-3.5 h-3.5" /> Copy Code
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function SortTh({
  label,
  k,
  sort,
  onSort,
  className = "",
}: {
  label: string;
  k: SortKey;
  sort: { key: SortKey; dir: SortDir };
  onSort: (key: SortKey) => void;
  className?: string;
}) {
  const active = sort.key === k;
  return (
    <th
      scope="col"
      aria-sort={
        active ? (sort.dir === "asc" ? "ascending" : "descending") : "none"
      }
      className={`px-3 py-3 ${className}`}
    >
      <button
        onClick={() => onSort(k)}
        className={`inline-flex items-center gap-1 font-black uppercase tracking-[0.2em] text-[10px] transition-colors ${
          active
            ? "text-cloudo-accent"
            : "text-cloudo-muted hover:text-cloudo-text"
        }`}
      >
        {label}
        {active ? (
          sort.dir === "asc" ? (
            <HiOutlineChevronUp className="w-3 h-3" />
          ) : (
            <HiOutlineChevronDown className="w-3 h-3" />
          )
        ) : (
          <HiOutlineSelector className="w-3 h-3 opacity-50" />
        )}
      </button>
    </th>
  );
}

function ScheduleForm({
  initialData,
  mode,
  availableRunbooks,
  availableWorkers,
  onSuccess,
  onCancel,
  onError,
}: {
  initialData: Schedule | null;
  mode: "create" | "edit" | "view";
  availableRunbooks: string[];
  availableWorkers: string[];
  onSuccess: (msg: string) => void;
  onCancel: () => void;
  onError: (msg: string) => void;
}) {
  const currentUserTeam = (() => {
    if (typeof window === "undefined") return "default";
    try {
      return (
        JSON.parse(localStorage.getItem("cloudo_user") || "null")?.team ||
        "default"
      );
    } catch {
      return "default";
    }
  })();
  const isAdmin = (() => {
    if (typeof window === "undefined") return false;
    try {
      return (
        JSON.parse(localStorage.getItem("cloudo_user") || "null")?.role ===
        "ADMIN"
      );
    } catch {
      return false;
    }
  })();
  const [formData, setFormData] = useState({
    id: initialData?.id || "",
    name: initialData?.name || "",
    cron: initialData?.cron || "0 */1 * * * *",
    runbook: initialData?.runbook || "",
    run_args: initialData?.run_args || "",
    worker_pool: initialData?.worker_pool || "",
    enabled: initialData?.enabled ?? true,
    oncall: initialData?.oncall ?? false,
    severity: initialData?.severity || "",
    team: initialData?.team || (isAdmin ? "default" : currentUserTeam),
  });
  const [submitting, setSubmitting] = useState(false);
  const [teams, setTeams] = useState<
    { id: string; name: string; enabled: boolean }[]
  >([]);

  useEffect(() => {
    cloudoFetch("/teams")
      .then((response) => (response.ok ? response.json() : []))
      .then((data) => setTeams(Array.isArray(data) ? data : []))
      .catch(() => setTeams([]));
  }, []);

  const isDisabled = mode === "view" || submitting;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    try {
      const res = await cloudoFetch(`/schedules`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(formData),
      });
      if (res.ok) {
        onSuccess(
          mode === "create" ? "Schedule provisioned" : "Schedule updated",
        );
      } else {
        const d = await res.json();
        onError(d.error || "Operation failed");
      }
    } catch {
      onError("Uplink failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <form
      onSubmit={handleSubmit}
      className="p-5 space-y-4 overflow-y-auto flex-1"
    >
      <div className="grid grid-cols-3 gap-5">
        <div className="space-y-1.5">
          <label className="text-[11px] font-black uppercase tracking-widest text-cloudo-muted ml-1 block">
            Task Name
          </label>
          <input
            type="text"
            required
            disabled={isDisabled}
            className="input h-11 w-full disabled:opacity-50 disabled:cursor-not-allowed"
            value={formData.name}
            onChange={(e) => setFormData({ ...formData, name: e.target.value })}
            placeholder="NIGHTLY_CLEANUP"
          />
        </div>

        <div className="space-y-1.5">
          <label className="text-[11px] font-black uppercase tracking-widest text-cloudo-muted ml-1 block">
            Team
          </label>
          <select
            disabled={isDisabled || !isAdmin}
            className="input h-11 w-full disabled:opacity-50"
            value={formData.team}
            onChange={(e) => setFormData({ ...formData, team: e.target.value })}
          >
            {teams
              .filter(
                (team) =>
                  (team.enabled || team.id === formData.team) &&
                  (isAdmin ||
                    team.id === currentUserTeam ||
                    team.id === formData.team),
              )
              .map((team) => (
                <option key={team.id} value={team.id}>
                  {team.name}
                </option>
              ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <label className="text-[11px] font-black uppercase tracking-widest text-cloudo-muted ml-1 block">
            Cron Expression (Azure Format)
          </label>
          <input
            type="text"
            required
            disabled={isDisabled}
            className="input h-11 font-mono text-cloudo-accent w-full disabled:opacity-50 disabled:cursor-not-allowed"
            value={formData.cron}
            onChange={(e) => setFormData({ ...formData, cron: e.target.value })}
            placeholder="0 */5 * * * *"
          />
        </div>
      </div>

      <div className="border border-cloudo-border bg-cloudo-accent/5 p-4 space-y-2">
        <p className="text-[11px] font-black uppercase tracking-[0.18em] text-cloudo-accent flex items-center gap-2">
          <HiOutlineClock className="w-4 h-4" /> Cron Quick Guide (Azure)
        </p>
        <p className="text-[11px] text-cloudo-text/80 font-mono">
          Format:{" "}
          <span className="text-cloudo-accent">{`{sec} {min} {hour} {day} {month} {dow}`}</span>
        </p>
        <p className="text-[11px] text-cloudo-muted font-mono">
          day-of-week: 0=Sunday, 1=Monday, 2=Tuesday, 3=Wednesday, 4=Thursday,
          5=Friday, 6=Saturday
        </p>
        <div className="text-[11px] text-cloudo-text/80 font-mono space-y-1">
          <p>
            Example 1:{" "}
            <span className="text-cloudo-accent">{"0 */10 * * * *"}</span> =
            every 10 minutes
          </p>
          <p>
            Example 2:{" "}
            <span className="text-cloudo-accent">{"0 0 9 * * 1-5"}</span> =
            09:00 from Monday to Friday
          </p>
          <p>
            Example 3:{" "}
            <span className="text-cloudo-accent">{"0 30 8 * * 3"}</span> = every
            Wednesday at 08:30
          </p>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-5">
        <div className="space-y-1.5">
          <label className="text-[11px] font-black uppercase tracking-widest text-cloudo-muted ml-1 block">
            Runbook Path
          </label>
          <div className="relative group">
            <div className="absolute inset-y-0 left-0 w-10 flex items-center justify-center border-r border-cloudo-border/30 group-focus-within:border-cloudo-accent/50 bg-cloudo-accent/5">
              <HiOutlineTerminal className="text-cloudo-muted/70 w-4 h-4" />
            </div>
            <input
              type="text"
              required
              disabled={isDisabled}
              className="input input-icon h-11 font-mono w-full disabled:opacity-50 disabled:cursor-not-allowed"
              value={formData.runbook}
              onChange={(e) =>
                setFormData({ ...formData, runbook: e.target.value })
              }
              placeholder="scripts/cleanup.sh"
              list="runbooks-list-schedules"
            />
            <datalist id="runbooks-list-schedules">
              {availableRunbooks.map((rb: string) => (
                <option key={rb} value={rb} />
              ))}
            </datalist>
          </div>
        </div>
        <div className="space-y-1.5">
          <label className="text-[11px] font-black uppercase tracking-widest text-cloudo-muted ml-1 block">
            Runtime Arguments
          </label>
          <input
            type="text"
            disabled={isDisabled}
            className="input h-11 font-mono w-full disabled:opacity-50 disabled:cursor-not-allowed"
            value={formData.run_args}
            onChange={(e) =>
              setFormData({ ...formData, run_args: e.target.value })
            }
            placeholder="arg1 arg2 --quiet"
          />
        </div>
      </div>

      <div className="space-y-1.5">
        Worker Capability *
        <div className="relative group">
          <div className="absolute inset-y-0 left-0 w-10 flex items-center justify-center border-r border-cloudo-border/30 group-focus-within:border-cloudo-accent/50 bg-cloudo-accent/5">
            <HiOutlineChip className="text-cloudo-muted/70 w-4 h-4" />
          </div>
          <select
            required
            disabled={isDisabled}
            className="input input-icon font-mono w-full appearance-none cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
            value={formData.worker_pool}
            onChange={(e) =>
              setFormData({ ...formData, worker_pool: e.target.value })
            }
          >
            <option
              value=""
              disabled
              className="bg-cloudo-panel text-cloudo-muted italic"
            >
              Select Worker Capability...
            </option>
            {availableWorkers.map((worker_pool) => (
              <option
                key={worker_pool}
                value={worker_pool}
                className="bg-cloudo-panel text-cloudo-text py-2"
              >
                {worker_pool}
              </option>
            ))}
          </select>
          <div className="absolute inset-y-0 right-0 flex items-center px-4 pointer-events-none text-cloudo-muted">
            <svg
              className="w-4 h-4"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth="2"
                d="M19 9l-7 7-7-7"
              />
            </svg>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-5">
        <div
          className={`flex items-center justify-between p-3 bg-cloudo-accent/10 border border-cloudo-border group hover:border-cloudo-accent/40 transition-all ${
            isDisabled ? "cursor-default" : "cursor-pointer"
          }`}
          onClick={() =>
            !isDisabled &&
            setFormData({ ...formData, enabled: !formData.enabled })
          }
        >
          <div className="space-y-0.5">
            <p className="text-sm font-black text-cloudo-text uppercase tracking-widest">
              Enabled
            </p>
            <p className="text-[11px] text-cloudo-muted uppercase font-bold opacity-70">
              Set Schedule State
            </p>
          </div>
          <div
            className={`flex items-center gap-2 px-3 py-1 border font-black text-[11px] uppercase tracking-widest transition-all ${
              formData.enabled
                ? "bg-cloudo-ok/10 border-cloudo-ok text-cloudo-ok"
                : "bg-cloudo-muted/10 border-cloudo-muted text-cloudo-muted opacity-70"
            }`}
          >
            {formData.enabled ? (
              <HiOutlineSwitchHorizontal className="w-4 h-4 text-cloudo-accent" />
            ) : (
              <HiOutlineBan className="w-4 h-4 text-cloudo-muted" />
            )}
            {formData.enabled ? "Yes" : "Nope"}
          </div>
        </div>
        <div
          className={`flex items-center justify-between p-3 bg-cloudo-accent/10 border border-cloudo-border group hover:border-cloudo-accent/40 transition-all ${
            isDisabled ? "cursor-default" : "cursor-pointer"
          }`}
          onClick={() =>
            !isDisabled &&
            setFormData({ ...formData, oncall: !formData.oncall })
          }
        >
          <div className="space-y-0.5">
            <p className="text-sm font-black text-cloudo-text uppercase tracking-widest">
              On Call
            </p>
            <p className="text-[11px] text-cloudo-muted uppercase font-bold opacity-70">
              Set On Call Flow
            </p>
          </div>
          <div
            className={`flex items-center gap-2 px-3 py-1 border font-black text-[11px] uppercase tracking-widest transition-all ${
              formData.oncall
                ? "bg-cloudo-ok/10 border-cloudo-ok text-cloudo-ok"
                : "bg-cloudo-muted/10 border-cloudo-muted text-cloudo-muted opacity-70"
            }`}
          >
            {formData.oncall ? (
              <HiOutlineSwitchHorizontal className="w-4 h-4 text-cloudo-accent" />
            ) : (
              <HiOutlineBan className="w-4 h-4 text-cloudo-muted" />
            )}
            {formData.oncall ? "Yes" : "Nope"}
          </div>
        </div>
      </div>

      <div className="space-y-1.5">
        <label className="text-[11px] font-black uppercase tracking-widest text-cloudo-muted ml-1 block">
          Severity
        </label>
        <select
          disabled={isDisabled}
          className="input h-11 font-mono w-full appearance-none cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          value={formData.severity}
          onChange={(e) =>
            setFormData({ ...formData, severity: e.target.value })
          }
        >
          <option value="">Unset (empty)</option>
          {["Sev0", "Sev1", "Sev2", "Sev3", "Sev4"].map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </select>
        <p className="text-[11px] text-cloudo-muted uppercase font-bold opacity-70 ml-1">
          Used for on-call paging priority when this schedule fails — there is
          no alert payload to read it from.
        </p>
      </div>

      <div className="flex gap-3 pt-4 border-t border-cloudo-border">
        <button
          type="button"
          onClick={onCancel}
          className="btn btn-ghost flex-1 h-10"
        >
          {mode === "view" ? "Close" : "Abort"}
        </button>
        {mode === "view" ? (
          <div className="flex-1 flex items-center justify-center gap-2 px-4 h-10 bg-cloudo-accent/5 border border-cloudo-accent/20 text-cloudo-muted text-[10px] font-black uppercase tracking-widest">
            <HiOutlineEye className="w-4 h-4 text-cloudo-accent" />
            READ_ONLY_ACCESS
          </div>
        ) : (
          <button
            type="submit"
            disabled={submitting}
            className="btn btn-primary flex-1 h-10"
          >
            {submitting ? "Saving..." : "Save Schedule"}
          </button>
        )}
      </div>
    </form>
  );
}
