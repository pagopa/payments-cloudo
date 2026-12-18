"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { cloudoFetch } from "@/lib/api";
import {
  HiOutlineAdjustments,
  HiOutlineCheckCircle,
  HiOutlineExclamationCircle,
  HiOutlineLightningBolt,
  HiOutlineRefresh,
  HiOutlineX,
  HiOutlineXCircle,
} from "react-icons/hi";
import { LuBrain } from "react-icons/lu";
import {
  ApprovalsPanel,
  DoctorPanel,
  QueueTools,
  ReliabilityPanel,
  RetentionPanel,
  RoutedPanel,
  SimulatorPanel,
  UsersPanel,
} from "./panels";
import { useConfirm } from "./ConfirmModal";

type TabKey =
  | "executions"
  | "analyses"
  | "routed"
  | "approvals"
  | "reliability"
  | "simulator"
  | "doctor"
  | "infra"
  | "users"
  | "retention";

interface StuckExecution {
  exec_id: string;
  partition: string;
  status: string;
  reason: "no_progress" | "approval_expired";
  age_minutes: number;
  requested_at: string;
  runbook?: string;
  name?: string;
  worker?: string;
  initiator?: string;
  team?: string;
}

interface StuckAnalysis {
  exec_id: string;
  status: string;
  stuck: boolean;
  age_minutes: number | null;
  team?: string;
  error?: string;
}

interface Overview {
  days: number;
  stuck_minutes: number;
  executions: StuckExecution[];
  analyses: StuckAnalysis[];
  warnings?: string[];
  agent_enabled: boolean;
  maintenance: { active: boolean; message: string };
}

interface WorkerInfo {
  worker: string;
  capability: string;
  queue?: string;
  team?: string;
  age_seconds: number | null;
  active: boolean;
}

interface QueueInfo {
  name: string;
  messages: number | null;
  error?: string;
}

interface Health {
  workers: WorkerInfo[];
  queues: QueueInfo[];
  autoclose_minutes: number;
}

const AUTOCLOSE_OPTIONS = [0, 30, 60, 120, 360, 1440];

interface Toast {
  kind: "ok" | "err";
  text: string;
}

const REASON_LABEL: Record<string, string> = {
  no_progress: "No progress",
  approval_expired: "Approval expired",
};

function formatAge(min: number | null): string {
  if (min === null) return "—";
  if (min < 60) return `${min}m`;
  const h = Math.floor(min / 60);
  if (h < 48) return `${h}h ${min % 60}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

async function errorOf(res: Response): Promise<string> {
  try {
    return (await res.json()).error || `HTTP ${res.status}`;
  } catch {
    return `HTTP ${res.status}`;
  }
}

export default function BackofficePage() {
  const router = useRouter();
  const [allowed, setAllowed] = useState(false);
  const [data, setData] = useState<Overview | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [days, setDays] = useState(2);
  const [stuckMinutes, setStuckMinutes] = useState(30);
  const [tab, setTab] = useState<TabKey>("executions");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [closing, setClosing] = useState<StuckExecution[] | null>(null);
  const [toast, setToast] = useState<Toast | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [autoclose, setAutoclose] = useState(0);
  const { confirm, dialog: confirmDialog } = useConfirm();

  useEffect(() => {
    try {
      const user = JSON.parse(localStorage.getItem("cloudo_user") || "null");
      if (user?.role !== "ADMIN") {
        router.push(user ? "/" : "/login");
        return;
      }
      // eslint-disable-next-line react-hooks/set-state-in-effect -- role gate resolved on mount
      setAllowed(true);
    } catch {
      router.push("/login");
    }
  }, [router]);

  const load = useCallback(async () => {
    setRefreshing(true);
    setError(null);
    try {
      const res = await cloudoFetch(
        `/backoffice/overview?days=${days}&stuckMinutes=${stuckMinutes}`,
      );
      if (!res.ok) throw new Error(await errorOf(res));
      const body = (await res.json()) as Overview;
      setData(body);
      setSelected(new Set());
      const hres = await cloudoFetch("/backoffice/health");
      if (hres.ok) {
        const h = (await hres.json()) as Health;
        setHealth(h);
        setAutoclose(h.autoclose_minutes);
      }
    } catch (e) {
      setError(`Impossibile caricare il backoffice: ${(e as Error).message}`);
    } finally {
      setRefreshing(false);
      setLoading(false);
    }
  }, [days, stuckMinutes]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- refetch when filters change
    if (allowed) load();
  }, [allowed, load]);

  const post = async (path: string, body: object = {}) => {
    const res = await cloudoFetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(await errorOf(res));
    return res.json();
  };

  const closeExecutions = async (
    items: StuckExecution[],
    status: "failed" | "stopped",
    reason: string,
    stopProcess: boolean,
  ) => {
    setBusy("close");
    let ok = 0;
    const failures: string[] = [];
    for (const ex of items) {
      try {
        if (stopProcess && ex.worker) {
          // Best effort: the process may already be gone.
          await cloudoFetch(
            `/workers/stop?worker=${encodeURIComponent(
              ex.worker,
            )}&exec_id=${encodeURIComponent(ex.exec_id)}`,
            { method: "POST" },
          ).catch(() => undefined);
        }
        await post(
          `/backoffice/executions/${encodeURIComponent(ex.exec_id)}/close`,
          { partition: ex.partition, status, reason },
        );
        ok++;
      } catch (e) {
        failures.push(`${ex.exec_id.slice(0, 8)}: ${(e as Error).message}`);
      }
    }
    setBusy(null);
    setClosing(null);
    setToast(
      failures.length
        ? {
            kind: "err",
            text: `${ok} closed, ${failures.length} failed — ${failures[0]}`,
          }
        : {
            kind: "ok",
            text: `${ok} execution${ok === 1 ? "" : "s"} closed as ${status}`,
          },
    );
    load();
  };

  const analysisAction = async (
    a: StuckAnalysis,
    action: "reanalyze" | "clear",
  ) => {
    setBusy(`${action}:${a.exec_id}`);
    try {
      await post(
        action === "reanalyze"
          ? `/backoffice/executions/${encodeURIComponent(a.exec_id)}/reanalyze`
          : `/backoffice/analyses/${encodeURIComponent(a.exec_id)}/clear`,
      );
      setToast({
        kind: "ok",
        text:
          action === "reanalyze" ? "Analysis re-queued" : "Analysis cleared",
      });
      load();
    } catch (e) {
      setToast({ kind: "err", text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const requeueExecution = async (ex: StuckExecution) => {
    const ok = await confirm({
      title: "Re-queue execution",
      message:
        "Re-send this execution to a worker. If the original queue message still exists the runbook may run twice.",
      confirmLabel: "Re-queue",
    });
    if (!ok) return;
    setBusy(`requeue:${ex.exec_id}`);
    try {
      const r = await post(
        `/backoffice/executions/${encodeURIComponent(ex.exec_id)}/requeue`,
        { partition: ex.partition },
      );
      setToast({ kind: "ok", text: `Re-queued on ${r.queue}` });
      load();
    } catch (e) {
      setToast({ kind: "err", text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const saveAutoclose = async (minutes: number) => {
    setBusy("autoclose");
    try {
      await post("/settings", {
        BACKOFFICE_AUTOCLOSE_MINUTES: String(minutes),
      });
      setAutoclose(minutes);
      setToast({
        kind: "ok",
        text: minutes
          ? `Auto-close enabled after ${formatAge(minutes)}`
          : "Auto-close disabled",
      });
    } catch (e) {
      setToast({ kind: "err", text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const panelToast = useCallback(
    (kind: "ok" | "err", text: string) => setToast({ kind, text }),
    [],
  );

  const executions = useMemo(() => data?.executions ?? [], [data]);
  const analyses = data?.analyses ?? [];
  const expired = executions.filter(
    (e) => e.reason === "approval_expired",
  ).length;
  const selectedItems = executions.filter((e) => selected.has(e.exec_id));
  const allSelected =
    executions.length > 0 && selected.size === executions.length;

  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  if (!allowed || loading) {
    return (
      <div className="flex items-center justify-center h-full bg-cloudo-dark">
        <div className="w-8 h-8 border-2 border-cloudo-accent/30 border-t-cloudo-accent rounded-full animate-spin" />
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full bg-cloudo-dark text-cloudo-text font-mono">
      <div className="sticky top-0 z-20 bg-cloudo-panel border-b border-cloudo-border">
        <div className="flex flex-wrap items-center justify-between gap-4 px-8 pt-5 pb-3">
          <div className="flex items-center gap-3">
            <HiOutlineAdjustments className="text-cloudo-accent w-6 h-6 shrink-0" />
            <div>
              <h1 className="text-lg font-bold leading-tight">Backoffice</h1>
              <p className="text-xs text-cloudo-muted">
                Operations console for runbooks, alerts, users and storage —
                admin only, every action is audited
              </p>
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-3 px-8 pb-4">
          <label className="flex items-center gap-2 text-xs text-cloudo-muted">
            Look back
            <select
              value={days}
              onChange={(e) => setDays(Number(e.target.value))}
              className="bg-cloudo-dark border border-cloudo-border px-2 py-1.5 text-xs text-cloudo-text outline-none focus:border-cloudo-accent"
            >
              {[1, 2, 7, 14].map((d) => (
                <option key={d} value={d}>
                  {d} day{d > 1 ? "s" : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2 text-xs text-cloudo-muted">
            Stuck after
            <select
              value={stuckMinutes}
              onChange={(e) => setStuckMinutes(Number(e.target.value))}
              className="bg-cloudo-dark border border-cloudo-border px-2 py-1.5 text-xs text-cloudo-text outline-none focus:border-cloudo-accent"
            >
              {[15, 30, 60, 120, 360].map((m) => (
                <option key={m} value={m}>
                  {formatAge(m)}
                </option>
              ))}
            </select>
          </label>
          <button
            onClick={load}
            disabled={refreshing}
            aria-label="Refresh"
            title="Refresh"
            className="ml-auto p-2 border border-cloudo-border text-cloudo-muted hover:text-cloudo-text hover:border-cloudo-accent transition-colors disabled:opacity-50"
          >
            <HiOutlineRefresh
              className={`w-4 h-4 ${refreshing ? "animate-spin" : ""}`}
            />
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-center gap-3 px-8 py-3 bg-cloudo-err/10 border-b border-cloudo-err/40"
        >
          <HiOutlineExclamationCircle className="w-5 h-5 shrink-0 text-cloudo-err" />
          <span className="text-sm">{error}</span>
          <button
            onClick={load}
            className="ml-auto text-xs font-bold underline underline-offset-2"
          >
            Riprova
          </button>
        </div>
      )}

      {(data?.warnings?.length ?? 0) > 0 && (
        <div
          role="status"
          className="flex items-center gap-3 px-8 py-3 bg-cloudo-panel-2 border-b border-cloudo-border"
        >
          <HiOutlineExclamationCircle className="w-5 h-5 shrink-0 text-cloudo-warn" />
          <span className="text-sm">{data!.warnings!.join(" · ")}</span>
        </div>
      )}

      {toast && (
        <div
          role="status"
          className="flex items-center gap-3 px-8 py-3 bg-cloudo-panel-2 border-b border-cloudo-border"
        >
          {toast.kind === "ok" ? (
            <HiOutlineCheckCircle className="w-5 h-5 text-cloudo-ok shrink-0" />
          ) : (
            <HiOutlineXCircle className="w-5 h-5 text-cloudo-err shrink-0" />
          )}
          <span className="text-sm">{toast.text}</span>
          <button
            onClick={() => setToast(null)}
            aria-label="Dismiss"
            className="ml-auto text-cloudo-muted hover:text-cloudo-text"
          >
            <HiOutlineX className="w-4 h-4" />
          </button>
        </div>
      )}

      <main
        aria-busy={refreshing}
        className={`flex-1 min-h-0 flex flex-col p-8 transition-opacity ${
          refreshing ? "opacity-60" : ""
        }`}
      >
        <div className="flex-1 min-h-0 w-full flex flex-col gap-6">
          <section
            className="grid grid-cols-2 lg:grid-cols-4 gap-4 shrink-0"
            aria-label="Summary"
          >
            <Tile
              label="Stuck executions"
              value={executions.length}
              ok={executions.length === 0}
              note={
                executions.length === 0
                  ? "All clear"
                  : `${expired} with expired approval`
              }
            />
            <Tile
              label="Problem analyses"
              value={analyses.length}
              ok={analyses.length === 0}
              note={analyses.length === 0 ? "All clear" : "Stuck or errored"}
            />
            <Tile
              label="AI agent"
              text={data?.agent_enabled ? "Enabled" : "Disabled"}
              ok={!!data?.agent_enabled}
              note="AI_AGENT_ENABLED"
            />
            <Tile
              label="Maintenance mode"
              text={data?.maintenance.active ? "Active" : "Off"}
              ok={!data?.maintenance.active}
              note={
                data?.maintenance.active
                  ? "Runbooks are routed"
                  : "Runbooks execute"
              }
            />
          </section>

          <section className="flex-1 min-h-0 flex flex-col bg-cloudo-panel border border-cloudo-border">
            <div className="shrink-0 flex items-center justify-between gap-4 border-b border-cloudo-border px-6 pt-4">
              <div role="tablist" className="flex gap-6 overflow-x-auto">
                {(
                  [
                    ["executions", "Stuck executions", executions.length],
                    ["analyses", "AI analyses", analyses.length],
                    ["routed", "Held alerts", null],
                    ["approvals", "Approvals", null],
                    ["reliability", "Reliability", null],
                    ["simulator", "Routing simulator", null],
                    ["doctor", "Config doctor", null],
                    ["infra", "Workers & queues", health?.workers.length ?? 0],
                    ["users", "Users & tokens", null],
                    ["retention", "Log retention", null],
                  ] as const
                ).map(([key, label, count]) => (
                  <button
                    key={key}
                    role="tab"
                    aria-selected={tab === key}
                    onClick={() => setTab(key)}
                    className={`pb-3 text-sm font-bold border-b-2 transition-colors whitespace-nowrap ${
                      tab === key
                        ? "border-cloudo-accent text-cloudo-text"
                        : "border-transparent text-cloudo-muted hover:text-cloudo-text"
                    }`}
                  >
                    {label}
                    {count !== null && (
                      <span className="ml-2 text-xs font-normal tabular-nums text-cloudo-muted">
                        {count}
                      </span>
                    )}
                  </button>
                ))}
              </div>
              {tab === "executions" && selectedItems.length > 0 && (
                <button
                  onClick={() => setClosing(selectedItems)}
                  className="mb-3 px-3 py-1.5 text-xs font-bold bg-cloudo-accent text-cloudo-dark hover:opacity-90"
                >
                  Close {selectedItems.length} selected…
                </button>
              )}
            </div>

            <div className="flex-1 min-h-0 overflow-auto">
              {tab === "routed" ? (
                <RoutedPanel toast={panelToast} />
              ) : tab === "approvals" ? (
                <ApprovalsPanel toast={panelToast} />
              ) : tab === "reliability" ? (
                <ReliabilityPanel />
              ) : tab === "simulator" ? (
                <SimulatorPanel />
              ) : tab === "doctor" ? (
                <DoctorPanel />
              ) : tab === "users" ? (
                <UsersPanel toast={panelToast} />
              ) : tab === "retention" ? (
                <RetentionPanel toast={panelToast} />
              ) : tab === "executions" ? (
                executions.length === 0 ? (
                  <Empty
                    text={`No execution stuck for more than ${formatAge(
                      stuckMinutes,
                    )} in the last ${days} day(s).`}
                  />
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-sm border-collapse">
                      <thead>
                        <tr className="text-xs text-cloudo-muted border-b border-cloudo-border">
                          <th className="pl-6 py-3 w-8">
                            <input
                              type="checkbox"
                              aria-label="Select all"
                              checked={allSelected}
                              onChange={() =>
                                setSelected(
                                  allSelected
                                    ? new Set()
                                    : new Set(executions.map((e) => e.exec_id)),
                                )
                              }
                            />
                          </th>
                          {[
                            "Runbook",
                            "Exec ID",
                            "Status",
                            "Reason",
                            "Stuck for",
                            "Worker",
                            "Team",
                            "",
                          ].map((h) => (
                            <th
                              key={h}
                              scope="col"
                              className="py-3 pr-4 font-normal"
                            >
                              {h}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {executions.map((ex) => (
                          <tr
                            key={ex.exec_id}
                            className="border-b border-cloudo-border/40 hover:bg-cloudo-accent/5"
                          >
                            <td className="pl-6 py-3">
                              <input
                                type="checkbox"
                                aria-label={`Select ${ex.exec_id}`}
                                checked={selected.has(ex.exec_id)}
                                onChange={() => toggle(ex.exec_id)}
                              />
                            </td>
                            <td
                              className="py-3 pr-4 max-w-[16rem] truncate"
                              title={ex.name || ex.runbook}
                            >
                              {ex.name || ex.runbook || "—"}
                            </td>
                            <td
                              className="py-3 pr-4 text-xs"
                              title={ex.exec_id}
                            >
                              {ex.exec_id.slice(0, 8)}…
                            </td>
                            <td className="py-3 pr-4">{ex.status}</td>
                            <td className="py-3 pr-4">
                              <span className="inline-flex items-center gap-1.5">
                                <HiOutlineExclamationCircle className="w-4 h-4 text-cloudo-warn" />
                                {REASON_LABEL[ex.reason] ?? ex.reason}
                              </span>
                            </td>
                            <td className="py-3 pr-4 tabular-nums">
                              {formatAge(ex.age_minutes)}
                            </td>
                            <td className="py-3 pr-4 text-xs">
                              {ex.worker || "—"}
                            </td>
                            <td className="py-3 pr-4 text-xs">
                              {ex.team || "—"}
                            </td>
                            <td className="py-3 pr-6 text-right">
                              {ex.status === "accepted" &&
                                ex.reason === "no_progress" && (
                                  <button
                                    onClick={() => requeueExecution(ex)}
                                    disabled={busy !== null}
                                    title="Send it again to an active worker"
                                    className="mr-2 px-3 py-1 text-xs font-bold border border-cloudo-border hover:border-cloudo-accent hover:text-cloudo-text text-cloudo-muted transition-colors disabled:opacity-40"
                                  >
                                    Re-queue
                                  </button>
                                )}
                              <button
                                onClick={() => setClosing([ex])}
                                className="px-3 py-1 text-xs font-bold border border-cloudo-border hover:border-cloudo-accent hover:text-cloudo-text text-cloudo-muted transition-colors"
                              >
                                Close…
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )
              ) : tab === "infra" ? (
                <InfraPanel
                  health={health}
                  autoclose={autoclose}
                  busy={busy === "autoclose"}
                  onAutoclose={saveAutoclose}
                  toast={panelToast}
                  onChanged={load}
                />
              ) : analyses.length === 0 ? (
                <Empty text="No stuck or errored AI analyses." />
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-sm border-collapse">
                    <thead>
                      <tr className="text-xs text-cloudo-muted border-b border-cloudo-border">
                        {["Exec ID", "State", "Age", "Team", "Error", ""].map(
                          (h, i) => (
                            <th
                              key={h + i}
                              scope="col"
                              className={`py-3 pr-4 font-normal ${
                                i === 0 ? "pl-6" : ""
                              }`}
                            >
                              {h}
                            </th>
                          ),
                        )}
                      </tr>
                    </thead>
                    <tbody>
                      {analyses.map((a) => (
                        <tr
                          key={a.exec_id}
                          className="border-b border-cloudo-border/40 hover:bg-cloudo-accent/5"
                        >
                          <td
                            className="pl-6 py-3 pr-4 text-xs"
                            title={a.exec_id}
                          >
                            {a.exec_id.slice(0, 8)}…
                          </td>
                          <td className="py-3 pr-4">
                            <span className="inline-flex items-center gap-1.5">
                              {a.stuck ? (
                                <HiOutlineExclamationCircle className="w-4 h-4 text-cloudo-warn" />
                              ) : (
                                <HiOutlineXCircle className="w-4 h-4 text-cloudo-err" />
                              )}
                              {a.stuck ? "Stuck processing" : a.status}
                            </span>
                          </td>
                          <td className="py-3 pr-4 tabular-nums">
                            {formatAge(a.age_minutes)}
                          </td>
                          <td className="py-3 pr-4 text-xs">{a.team || "—"}</td>
                          <td
                            className="py-3 pr-4 max-w-[20rem] truncate text-xs text-cloudo-muted"
                            title={a.error}
                          >
                            {a.error || "—"}
                          </td>
                          <td className="py-3 pr-6 text-right whitespace-nowrap space-x-2">
                            <button
                              onClick={() => analysisAction(a, "reanalyze")}
                              disabled={busy !== null || !data?.agent_enabled}
                              title={
                                data?.agent_enabled
                                  ? "Queue the analysis again"
                                  : "AI agent is disabled"
                              }
                              className="inline-flex items-center gap-1.5 px-3 py-1 text-xs font-bold border border-cloudo-border hover:border-cloudo-accent text-cloudo-muted hover:text-cloudo-text transition-colors disabled:opacity-40"
                            >
                              <LuBrain className="w-3.5 h-3.5" /> Re-analyze
                            </button>
                            <button
                              onClick={() => analysisAction(a, "clear")}
                              disabled={busy !== null}
                              className="px-3 py-1 text-xs font-bold border border-cloudo-border hover:border-cloudo-accent text-cloudo-muted hover:text-cloudo-text transition-colors disabled:opacity-40"
                            >
                              Clear
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </section>
        </div>
      </main>

      {confirmDialog}

      {closing && (
        <CloseDialog
          items={closing}
          busy={busy === "close"}
          onCancel={() => setClosing(null)}
          onConfirm={(status, reason, stop) =>
            closeExecutions(closing, status, reason, stop)
          }
        />
      )}
    </div>
  );
}

function Tile({
  label,
  value,
  text,
  note,
  ok,
}: {
  label: string;
  value?: number;
  text?: string;
  note: string;
  ok: boolean;
}) {
  return (
    <div className="bg-cloudo-panel border border-cloudo-border p-5 flex flex-col gap-3">
      <p className="text-sm text-cloudo-muted">{label}</p>
      <p className="text-3xl font-bold leading-none">
        {text ?? value?.toLocaleString()}
      </p>
      <p className="flex items-center gap-1.5 text-xs text-cloudo-muted">
        {ok ? (
          <HiOutlineCheckCircle className="w-4 h-4 text-cloudo-ok shrink-0" />
        ) : (
          <HiOutlineExclamationCircle className="w-4 h-4 text-cloudo-warn shrink-0" />
        )}
        {note}
      </p>
    </div>
  );
}

function InfraPanel({
  health,
  autoclose,
  busy,
  onAutoclose,
  toast,
  onChanged,
}: {
  health: Health | null;
  autoclose: number;
  busy: boolean;
  onAutoclose: (minutes: number) => void;
  toast: (kind: "ok" | "err", text: string) => void;
  onChanged: () => void;
}) {
  if (!health) return <Empty text="Worker and queue data unavailable." />;
  return (
    <div className="p-6 space-y-8">
      <div className="flex flex-wrap items-center gap-3 border border-cloudo-border px-4 py-3">
        <div className="mr-auto">
          <div className="text-sm font-bold">Auto-close stuck executions</div>
          <p className="text-xs text-cloudo-muted">
            Every few minutes, executions with no progress for longer than this
            are closed as failed. Pending approvals are never touched.
          </p>
        </div>
        <select
          aria-label="Auto-close after"
          value={autoclose}
          disabled={busy}
          onChange={(e) => onAutoclose(Number(e.target.value))}
          className="bg-cloudo-dark border border-cloudo-border px-2 py-1.5 text-xs text-cloudo-text outline-none focus:border-cloudo-accent disabled:opacity-50"
        >
          {AUTOCLOSE_OPTIONS.map((m) => (
            <option key={m} value={m}>
              {m === 0 ? "Off" : `After ${formatAge(m)}`}
            </option>
          ))}
        </select>
      </div>

      <div>
        <h2 className="text-sm font-bold mb-3">Workers</h2>
        {health.workers.length === 0 ? (
          <Empty text="No worker registered." />
        ) : (
          <table className="w-full text-left text-sm border-collapse">
            <thead>
              <tr className="text-xs text-cloudo-muted border-b border-cloudo-border">
                {[
                  "State",
                  "Worker",
                  "Capability",
                  "Queue",
                  "Team",
                  "Last seen",
                ].map((h) => (
                  <th key={h} scope="col" className="py-2 pr-4 font-normal">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {health.workers.map((w) => (
                <tr
                  key={`${w.capability}/${w.worker}`}
                  className="border-b border-cloudo-border/40"
                >
                  <td className="py-2 pr-4">
                    <span className="inline-flex items-center gap-1.5">
                      {w.active ? (
                        <HiOutlineCheckCircle className="w-4 h-4 text-cloudo-ok" />
                      ) : (
                        <HiOutlineXCircle className="w-4 h-4 text-cloudo-err" />
                      )}
                      {w.active ? "Active" : "Offline"}
                    </span>
                  </td>
                  <td className="py-2 pr-4">{w.worker}</td>
                  <td className="py-2 pr-4 text-xs">{w.capability}</td>
                  <td className="py-2 pr-4 text-xs">{w.queue || "—"}</td>
                  <td className="py-2 pr-4 text-xs">{w.team || "—"}</td>
                  <td className="py-2 pr-4 tabular-nums">
                    {w.age_seconds === null
                      ? "—"
                      : `${formatAge(Math.floor(w.age_seconds / 60))} ago`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div>
        <h2 className="text-sm font-bold mb-3">Queues</h2>
        <table className="w-full text-left text-sm border-collapse">
          <thead>
            <tr className="text-xs text-cloudo-muted border-b border-cloudo-border">
              <th scope="col" className="py-2 pr-4 font-normal">
                Queue
              </th>
              <th scope="col" className="py-2 pr-4 font-normal text-right">
                Messages
              </th>
            </tr>
          </thead>
          <tbody>
            {health.queues.map((q) => (
              <tr key={q.name} className="border-b border-cloudo-border/40">
                <td className="py-2 pr-4">{q.name}</td>
                <td
                  className="py-2 pr-4 text-right tabular-nums"
                  title={q.error}
                >
                  {q.messages === null ? "unavailable" : q.messages}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <QueueTools
        queues={health.queues.map((q) => q.name)}
        toast={toast}
        onChanged={onChanged}
      />
    </div>
  );
}

function Empty({ text }: { text: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 h-48 text-sm text-cloudo-muted">
      <HiOutlineLightningBolt className="w-6 h-6" />
      {text}
    </div>
  );
}

function CloseDialog({
  items,
  busy,
  onCancel,
  onConfirm,
}: {
  items: StuckExecution[];
  busy: boolean;
  onCancel: () => void;
  onConfirm: (
    status: "failed" | "stopped",
    reason: string,
    stop: boolean,
  ) => void;
}) {
  const [status, setStatus] = useState<"failed" | "stopped">("failed");
  const [reason, setReason] = useState("");
  const [stop, setStop] = useState(true);
  const hasWorker = items.some((i) => i.worker);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Close executions"
      className="fixed inset-0 bg-cloudo-dark/95 backdrop-blur-md flex items-center justify-center z-[60] p-4"
      onKeyDown={(e) => e.key === "Escape" && !busy && onCancel()}
    >
      <div className="bg-cloudo-panel border border-cloudo-border max-w-sm w-full p-10 space-y-6 animate-in zoom-in-95 relative overflow-hidden">
        <div className="absolute top-0 left-0 w-full h-1 bg-cloudo-accent/50" />
        <div className="text-center space-y-3">
          <h3 className="text-[11px] font-black text-cloudo-text uppercase tracking-[0.3em]">
            Close {items.length} execution{items.length > 1 ? "s" : ""}
          </h3>
          <p className="text-[9px] text-cloudo-muted uppercase font-bold leading-relaxed">
            Writes a final status so the run stops showing as in progress. No
            notification is sent and nothing is re-executed.
          </p>
        </div>
        <fieldset className="space-y-2">
          <legend className="text-[9px] text-cloudo-muted uppercase font-bold mb-1">
            Final status
          </legend>
          {(["failed", "stopped"] as const).map((s) => (
            <label key={s} className="flex items-center gap-2 text-xs">
              <input
                type="radio"
                name="status"
                checked={status === s}
                onChange={() => setStatus(s)}
              />
              {s === "failed"
                ? "Failed (counts as a failure)"
                : "Stopped (cancelled by an operator)"}
            </label>
          ))}
        </fieldset>
        <label className="block space-y-1">
          <span className="text-[9px] text-cloudo-muted uppercase font-bold">
            Reason (saved in log and audit)
          </span>
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            maxLength={500}
            rows={3}
            className="w-full bg-cloudo-dark border border-cloudo-border px-2 py-1.5 text-xs outline-none focus:border-cloudo-accent"
          />
        </label>
        {hasWorker && (
          <label className="flex items-center gap-2 text-xs">
            <input
              type="checkbox"
              checked={stop}
              onChange={(e) => setStop(e.target.checked)}
            />
            Also try to stop the process on its worker
          </label>
        )}
        <div className="flex flex-col gap-3 pt-2">
          <button
            onClick={() => onConfirm(status, reason.trim(), stop)}
            disabled={busy}
            className="w-full bg-cloudo-accent text-cloudo-dark py-4 text-[10px] font-black uppercase tracking-[0.3em] hover:opacity-90 transition-all disabled:opacity-50"
          >
            {busy ? "Closing..." : "Confirm Close"}
          </button>
          <button
            onClick={onCancel}
            disabled={busy}
            className="text-[9px] font-black text-cloudo-muted hover:text-cloudo-text uppercase tracking-widest py-2 transition-all"
          >
            Cancel Action
          </button>
        </div>
      </div>
    </div>
  );
}
