"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { cloudoFetch } from "@/lib/api";
import { useConfirm } from "./ConfirmModal";
import {
  HiOutlineCheckCircle,
  HiOutlineExclamationCircle,
  HiOutlineInformationCircle,
  HiOutlineLightningBolt,
  HiOutlineXCircle,
} from "react-icons/hi";

export interface ToastFn {
  (kind: "ok" | "err", text: string): void;
}

async function errorOf(res: Response): Promise<string> {
  try {
    return (await res.json()).error || `HTTP ${res.status}`;
  } catch {
    return `HTTP ${res.status}`;
  }
}

async function getJson<T>(path: string): Promise<T> {
  const res = await cloudoFetch(path);
  if (!res.ok) throw new Error(await errorOf(res));
  return res.json();
}

async function postJson<T = Record<string, unknown>>(
  path: string,
  body: object = {},
): Promise<T> {
  const res = await cloudoFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(await errorOf(res));
  return res.json();
}

function useLoad<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const reload = useCallback(async () => {
    if (!path) return;
    setLoading(true);
    setError(null);
    try {
      setData(await getJson<T>(path));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [path]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on mount / path change
    reload();
  }, [reload]);
  return { data, error, loading, reload };
}

function age(min: number | null | undefined): string {
  if (min === null || min === undefined) return "—";
  if (min < 60) return `${min}m`;
  const h = Math.floor(min / 60);
  if (h < 48) return `${h}h ${min % 60}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

const BTN =
  "px-3 py-1 text-xs font-bold border border-cloudo-border text-cloudo-muted hover:border-cloudo-accent hover:text-cloudo-text transition-colors disabled:opacity-40";
const BTN_PRIMARY =
  "px-3 py-1.5 text-xs font-bold bg-cloudo-accent text-cloudo-dark hover:opacity-90 disabled:opacity-50";
const INPUT =
  "bg-cloudo-dark border border-cloudo-border px-2 py-1.5 text-xs text-cloudo-text outline-none focus:border-cloudo-accent";

function Empty({ text }: { text: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 h-40 text-sm text-cloudo-muted">
      <HiOutlineLightningBolt className="w-6 h-6" />
      {text}
    </div>
  );
}

function Status({
  loading,
  error,
  retry,
  children,
}: {
  loading: boolean;
  error: string | null;
  retry: () => void;
  children: ReactNode;
}) {
  if (loading)
    return (
      <div className="flex items-center justify-center h-40">
        <div className="w-6 h-6 border-2 border-cloudo-accent/30 border-t-cloudo-accent rounded-full animate-spin" />
      </div>
    );
  if (error)
    return (
      <div role="alert" className="flex items-center gap-3 m-6 text-sm">
        <HiOutlineExclamationCircle className="w-5 h-5 text-cloudo-err shrink-0" />
        {error}
        <button
          onClick={retry}
          className="ml-auto text-xs font-bold underline underline-offset-2"
        >
          Retry
        </button>
      </div>
    );
  return <>{children}</>;
}

function Th({ children, right }: { children?: ReactNode; right?: boolean }) {
  return (
    <th
      scope="col"
      className={`py-2 pr-4 font-normal ${right ? "text-right" : ""}`}
    >
      {children}
    </th>
  );
}

const HEAD = "text-xs text-cloudo-muted border-b border-cloudo-border";
const ROW = "border-b border-cloudo-border/40 hover:bg-cloudo-accent/5";

// ---------------------------------------------------------------- held alerts

interface RoutedItem {
  exec_id: string;
  partition: string;
  schema_id?: string;
  name?: string;
  runbook?: string;
  severity?: string;
  team?: string;
  age_minutes: number | null;
  kind: "unmatched" | "held";
  replayed: boolean;
}
interface RoutedData {
  items: RoutedItem[];
  total: number;
  missing_runbooks: { schema_id: string; name?: string; count: number }[];
  maintenance: { active: boolean };
}

export function RoutedPanel({ toast }: { toast: ToastFn }) {
  const { data, error, loading, reload } = useLoad<RoutedData>(
    "/backoffice/routed?days=7",
  );
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const { confirm, dialog } = useConfirm();

  const replayable = (data?.items ?? []).filter((i) => !i.replayed);
  const replay = async (items: RoutedItem[]) => {
    const ok = await confirm({
      title: "Replay held alerts",
      message: `Execute ${items.length} held alert${
        items.length > 1 ? "s" : ""
      } now? They will run as new executions.`,
      confirmLabel: "Replay now",
    });
    if (!ok) return;
    setBusy(true);
    try {
      const r = await postJson<{
        results: { ok: boolean; error?: string }[];
        replayed: number;
      }>("/backoffice/routed/replay", {
        items: items.map((i) => ({
          exec_id: i.exec_id,
          partition: i.partition,
        })),
      });
      const failed = r.results.filter((x) => !x.ok);
      toast(
        failed.length ? "err" : "ok",
        failed.length
          ? `${r.replayed} replayed, ${failed.length} failed — ${failed[0].error}`
          : `${r.replayed} replayed`,
      );
      setSel(new Set());
      reload();
    } catch (e) {
      toast("err", (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Status loading={loading} error={error} retry={reload}>
      <div className="p-6 space-y-6">
        {dialog}
        {data?.maintenance.active && (
          <p className="flex items-center gap-2 text-sm">
            <HiOutlineInformationCircle className="w-5 h-5 text-cloudo-warn" />
            Maintenance mode is active: replay is disabled until it is turned
            off.
          </p>
        )}
        {(data?.missing_runbooks.length ?? 0) > 0 && (
          <div>
            <h2 className="text-sm font-bold mb-2">
              Alerts with no runbook configured
            </h2>
            <ul className="text-xs space-y-1">
              {data!.missing_runbooks.map((m) => (
                <li key={m.schema_id} className="flex gap-3">
                  <span className="tabular-nums w-10 text-right">
                    {m.count}×
                  </span>
                  <span>{m.name || m.schema_id}</span>
                  <span className="text-cloudo-muted">{m.schema_id}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {(data?.items.length ?? 0) === 0 ? (
          <Empty text="No held alerts in the last 7 days." />
        ) : (
          <div className="overflow-x-auto">
            <div className="flex items-center justify-between mb-2">
              <h2 className="text-sm font-bold">Held alerts ({data!.total})</h2>
              {sel.size > 0 && (
                <button
                  className={BTN_PRIMARY}
                  disabled={busy || data!.maintenance.active}
                  onClick={() =>
                    replay(replayable.filter((i) => sel.has(i.exec_id)))
                  }
                >
                  Replay {sel.size} selected…
                </button>
              )}
            </div>
            <table className="w-full text-left text-sm border-collapse">
              <thead>
                <tr className={HEAD}>
                  <Th />
                  <Th>Alert</Th>
                  <Th>Why held</Th>
                  <Th>Severity</Th>
                  <Th>Team</Th>
                  <Th>Age</Th>
                  <Th />
                </tr>
              </thead>
              <tbody>
                {data!.items.map((i) => (
                  <tr key={i.exec_id} className={ROW}>
                    <td className="py-2 pr-2">
                      <input
                        type="checkbox"
                        aria-label={`Select ${i.exec_id}`}
                        disabled={i.replayed || i.kind === "unmatched"}
                        checked={sel.has(i.exec_id)}
                        onChange={() =>
                          setSel((p) => {
                            const n = new Set(p);
                            if (n.has(i.exec_id)) n.delete(i.exec_id);
                            else n.add(i.exec_id);
                            return n;
                          })
                        }
                      />
                    </td>
                    <td
                      className="py-2 pr-4 max-w-[18rem] truncate"
                      title={i.name}
                    >
                      {i.name || i.schema_id || "—"}
                    </td>
                    <td className="py-2 pr-4">
                      <span className="inline-flex items-center gap-1.5">
                        <HiOutlineExclamationCircle className="w-4 h-4 text-cloudo-warn" />
                        {i.kind === "unmatched"
                          ? "No runbook"
                          : "Held (maintenance/disabled)"}
                      </span>
                    </td>
                    <td className="py-2 pr-4 text-xs">{i.severity || "—"}</td>
                    <td className="py-2 pr-4 text-xs">{i.team || "—"}</td>
                    <td className="py-2 pr-4 tabular-nums">
                      {age(i.age_minutes)}
                    </td>
                    <td className="py-2 text-right">
                      {i.replayed ? (
                        <span className="inline-flex items-center gap-1.5 text-xs text-cloudo-muted">
                          <HiOutlineCheckCircle className="w-4 h-4 text-cloudo-ok" />{" "}
                          Replayed
                        </span>
                      ) : i.kind === "held" ? (
                        <button
                          className={BTN}
                          disabled={busy || data!.maintenance.active}
                          onClick={() => replay([i])}
                        >
                          Replay…
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Status>
  );
}

// ---------------------------------------------------------------- approvals

interface ApprovalItem {
  exec_id: string;
  name?: string;
  runbook?: string;
  team?: string;
  initiator?: string;
  age_minutes: number | null;
  expired: boolean;
}

export function ApprovalsPanel({ toast }: { toast: ToastFn }) {
  const { data, error, loading, reload } = useLoad<{ items: ApprovalItem[] }>(
    "/backoffice/approvals?days=7",
  );
  const [busy, setBusy] = useState<string | null>(null);
  const { confirm, dialog } = useConfirm();

  const cancel = async (i: ApprovalItem) => {
    const ok = await confirm({
      title: "Cancel approval",
      message: "The execution will be rejected and can no longer be approved.",
      confirmLabel: "Cancel approval",
      tone: "danger",
    });
    if (!ok) return;
    setBusy(i.exec_id);
    try {
      await postJson(
        `/backoffice/approvals/${encodeURIComponent(i.exec_id)}/cancel`,
      );
      toast("ok", "Approval cancelled");
      reload();
    } catch (e) {
      toast("err", (e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Status loading={loading} error={error} retry={reload}>
      {dialog}
      {(data?.items.length ?? 0) === 0 ? (
        <Empty text="No pending approvals." />
      ) : (
        <div className="overflow-x-auto p-6">
          <table className="w-full text-left text-sm border-collapse">
            <thead>
              <tr className={HEAD}>
                <Th>Runbook</Th>
                <Th>Requested by</Th>
                <Th>Team</Th>
                <Th>Waiting</Th>
                <Th>State</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {data!.items.map((i) => (
                <tr key={i.exec_id} className={ROW}>
                  <td
                    className="py-2 pr-4 max-w-[18rem] truncate"
                    title={i.exec_id}
                  >
                    {i.name || i.runbook || i.exec_id}
                  </td>
                  <td className="py-2 pr-4 text-xs">{i.initiator || "—"}</td>
                  <td className="py-2 pr-4 text-xs">{i.team || "—"}</td>
                  <td className="py-2 pr-4 tabular-nums">
                    {age(i.age_minutes)}
                  </td>
                  <td className="py-2 pr-4">
                    <span className="inline-flex items-center gap-1.5">
                      {i.expired ? (
                        <HiOutlineExclamationCircle className="w-4 h-4 text-cloudo-warn" />
                      ) : (
                        <HiOutlineInformationCircle className="w-4 h-4 text-cloudo-muted" />
                      )}
                      {i.expired ? "Expired" : "Waiting"}
                    </span>
                  </td>
                  <td className="py-2 text-right">
                    <button
                      className={BTN}
                      disabled={busy !== null}
                      onClick={() => cancel(i)}
                    >
                      Cancel…
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Status>
  );
}

// ---------------------------------------------------------------- doctor

interface Check {
  id: string;
  title: string;
  status: "ok" | "warn" | "error" | "info";
  detail: string;
  items: string[];
  count: number;
  link?: string | null;
}

const CHECK_ICON = {
  ok: <HiOutlineCheckCircle className="w-5 h-5 text-cloudo-ok shrink-0" />,
  warn: (
    <HiOutlineExclamationCircle className="w-5 h-5 text-cloudo-warn shrink-0" />
  ),
  error: <HiOutlineXCircle className="w-5 h-5 text-cloudo-err shrink-0" />,
  info: (
    <HiOutlineInformationCircle className="w-5 h-5 text-cloudo-muted shrink-0" />
  ),
} as const;
const CHECK_LABEL = {
  ok: "OK",
  warn: "Warning",
  error: "Error",
  info: "Info",
} as const;

export function DoctorPanel() {
  const { data, error, loading, reload } = useLoad<{
    checks: Check[];
    errors: number;
    warnings: number;
  }>("/backoffice/doctor");
  if (!data)
    return (
      <Status loading={loading} error={error} retry={reload}>
        {null}
      </Status>
    );
  return (
    <Status loading={false} error={null} retry={reload}>
      <div className="p-6 space-y-4">
        <div className="flex items-center justify-between">
          <p className="text-sm">
            {data!.errors} error{data!.errors === 1 ? "" : "s"},{" "}
            {data!.warnings} warning{data!.warnings === 1 ? "" : "s"}
          </p>
          <button className={BTN} onClick={reload}>
            Run again
          </button>
        </div>
        <ul className="space-y-2">
          {data!.checks.map((c) => (
            <li key={c.id} className="border border-cloudo-border px-4 py-3">
              <div className="flex items-center gap-3">
                {CHECK_ICON[c.status]}
                <div className="mr-auto">
                  <div className="text-sm font-bold">
                    {c.title}{" "}
                    <span className="ml-2 text-xs font-normal text-cloudo-muted">
                      {CHECK_LABEL[c.status]}
                    </span>
                  </div>
                  <div className="text-xs text-cloudo-muted">{c.detail}</div>
                </div>
                {c.link && c.status !== "ok" && (
                  <Link
                    href={c.link}
                    className="text-xs font-bold underline underline-offset-2"
                  >
                    Fix
                  </Link>
                )}
              </div>
              {c.items.length > 0 && (
                <ul className="mt-2 ml-8 text-xs text-cloudo-muted space-y-0.5 list-disc list-inside">
                  {c.items.map((it, n) => (
                    <li key={n}>{it}</li>
                  ))}
                  {c.count > c.items.length && (
                    <li>…and {c.count - c.items.length} more</li>
                  )}
                </ul>
              )}
            </li>
          ))}
        </ul>
      </div>
    </Status>
  );
}

// ---------------------------------------------------------------- reliability

interface RunbookStat {
  schema_id: string;
  name?: string;
  team?: string;
  runs: number;
  failed: number;
  success_rate: number | null;
  previous_rate: number | null;
  avg_seconds: number | null;
  previous_avg_seconds: number | null;
  flaky: boolean;
  slower: boolean;
}
interface Reliability {
  runbooks: RunbookStat[];
  unused: {
    schema_id: string;
    name?: string;
    team?: string;
    enabled: boolean;
  }[];
  total_runs: number;
}

function dur(s: number | null): string {
  if (s === null) return "—";
  return s < 90 ? `${Math.round(s)}s` : `${Math.round(s / 60)}m`;
}

export function ReliabilityPanel() {
  const [days, setDays] = useState(7);
  const { data, error, loading, reload } = useLoad<Reliability>(
    `/backoffice/reliability?days=${days}`,
  );
  return (
    <div className="p-6 space-y-6">
      <label className="flex items-center gap-2 text-xs text-cloudo-muted">
        Period
        <select
          value={days}
          onChange={(e) => setDays(Number(e.target.value))}
          className={INPUT}
        >
          {[1, 3, 7, 14].map((d) => (
            <option key={d} value={d}>
              {d} day{d > 1 ? "s" : ""}
            </option>
          ))}
        </select>
        <span>
          compared with the previous {days} day{days > 1 ? "s" : ""}
        </span>
      </label>
      <Status loading={loading} error={error} retry={reload}>
        {!data ? null : data.runbooks.length === 0 ? (
          <Empty text="No executions in this period." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm border-collapse">
              <thead>
                <tr className={HEAD}>
                  <Th>Runbook</Th>
                  <Th right>Runs</Th>
                  <Th right>Failed</Th>
                  <Th right>Success</Th>
                  <Th right>vs previous</Th>
                  <Th right>Avg duration</Th>
                  <Th>Flags</Th>
                </tr>
              </thead>
              <tbody>
                {data!.runbooks.map((r) => {
                  const delta =
                    r.success_rate !== null && r.previous_rate !== null
                      ? Math.round((r.success_rate - r.previous_rate) * 10) / 10
                      : null;
                  return (
                    <tr key={r.schema_id} className={ROW}>
                      <td
                        className="py-2 pr-4 max-w-[18rem] truncate"
                        title={r.schema_id}
                      >
                        {r.name || r.schema_id}
                      </td>
                      <td className="py-2 pr-4 text-right tabular-nums">
                        {r.runs}
                      </td>
                      <td className="py-2 pr-4 text-right tabular-nums">
                        {r.failed}
                      </td>
                      <td className="py-2 pr-4 text-right tabular-nums">
                        {r.success_rate === null ? "—" : `${r.success_rate}%`}
                      </td>
                      <td className="py-2 pr-4 text-right tabular-nums">
                        {delta === null
                          ? "—"
                          : `${
                              delta > 0 ? "▲ +" : delta < 0 ? "▼ " : "= "
                            }${delta} pt`}
                      </td>
                      <td className="py-2 pr-4 text-right tabular-nums">
                        {dur(r.avg_seconds)}
                      </td>
                      <td className="py-2 pr-4 text-xs space-x-3">
                        {r.flaky && (
                          <span className="inline-flex items-center gap-1">
                            <HiOutlineExclamationCircle className="w-4 h-4 text-cloudo-warn" />{" "}
                            Flaky
                          </span>
                        )}
                        {r.slower && (
                          <span className="inline-flex items-center gap-1">
                            <HiOutlineExclamationCircle className="w-4 h-4 text-cloudo-warn" />{" "}
                            Slower ({dur(r.previous_avg_seconds)} →{" "}
                            {dur(r.avg_seconds)})
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {data && data.unused.length > 0 && (
          <div>
            <h2 className="text-sm font-bold mb-2">
              Never executed in the last {days * 2} days ({data!.unused.length})
            </h2>
            <p className="text-xs text-cloudo-muted">
              {data!.unused
                .slice(0, 40)
                .map((u) => u.name || u.schema_id)
                .join(" · ")}
              {data!.unused.length > 40 ? " …" : ""}
            </p>
          </div>
        )}
      </Status>
    </div>
  );
}

// ---------------------------------------------------------------- simulator

interface SimResult {
  outcome: string;
  parsed: {
    source?: string;
    resource_name?: string;
    severity?: string;
    monitor_condition?: string;
    schema_ids: string[];
    is_alert: boolean;
  };
  schema: {
    name?: string;
    runbook?: string;
    worker?: string;
    team: string;
    enabled: boolean;
    require_approval: boolean;
  } | null;
  routing: {
    error?: string;
    reason?: string;
    matched_team?: string;
    matched_rule_index?: number | null;
    actions?: {
      type: string;
      channel?: string;
      team?: string;
      has_token: boolean;
      has_api_key: boolean;
    }[];
  } | null;
}

const OUTCOME: Record<string, string> = {
  dispatch: "Runbook would be executed",
  approval_requested: "Approval would be requested first",
  routed_maintenance: "Held: maintenance mode is on",
  routed_disabled: "Held: the schema is disabled",
  routed_unmatched: "Held: no runbook matches this alert",
  ignored: "Ignored: not an alert and no runbook matches",
};

export function SimulatorPanel() {
  const [payload, setPayload] = useState(
    '{\n  "data": {\n    "essentials": {}\n  }\n}',
  );
  const [status, setStatus] = useState("accepted");
  const [result, setResult] = useState<SimResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setErr(null);
    setResult(null);
    let parsed: unknown;
    try {
      parsed = JSON.parse(payload);
    } catch {
      setErr("The payload is not valid JSON.");
      return;
    }
    setBusy(true);
    try {
      setResult(
        await postJson<SimResult>("/backoffice/routing/simulate", {
          payload: parsed,
          status,
        }),
      );
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="p-6 grid lg:grid-cols-2 gap-6">
      <div className="space-y-3">
        <label className="block space-y-1">
          <span className="text-xs text-cloudo-muted">
            Alert payload (JSON) — nothing is executed or sent
          </span>
          <textarea
            value={payload}
            onChange={(e) => setPayload(e.target.value)}
            rows={14}
            spellCheck={false}
            className={`${INPUT} w-full font-mono`}
          />
        </label>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-xs text-cloudo-muted">
            Status
            <select
              value={status}
              onChange={(e) => setStatus(e.target.value)}
              className={INPUT}
            >
              {[
                "accepted",
                "succeeded",
                "error",
                "failed",
                "timeout",
                "routed",
                "scheduled",
              ].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </label>
          <button className={BTN_PRIMARY} disabled={busy} onClick={run}>
            {busy ? "Simulating…" : "Simulate"}
          </button>
        </div>
        {err && (
          <p role="alert" className="flex items-center gap-2 text-sm">
            <HiOutlineXCircle className="w-5 h-5 text-cloudo-err" /> {err}
          </p>
        )}
      </div>
      <div aria-live="polite">
        {result ? (
          <div className="space-y-4 text-sm">
            <p className="flex items-center gap-2 font-bold">
              {result.outcome === "dispatch" ? (
                <HiOutlineCheckCircle className="w-5 h-5 text-cloudo-ok" />
              ) : (
                <HiOutlineExclamationCircle className="w-5 h-5 text-cloudo-warn" />
              )}
              {OUTCOME[result.outcome] ?? result.outcome}
            </p>
            <dl className="grid grid-cols-[8rem_1fr] gap-y-1 text-xs">
              <dt className="text-cloudo-muted">Source</dt>
              <dd>{result.parsed.source || "—"}</dd>
              <dt className="text-cloudo-muted">Resource</dt>
              <dd>{result.parsed.resource_name || "—"}</dd>
              <dt className="text-cloudo-muted">Severity</dt>
              <dd>{result.parsed.severity || "—"}</dd>
              <dt className="text-cloudo-muted">Schema</dt>
              <dd>
                {result.schema
                  ? `${result.schema.name} (${result.schema.runbook} on ${result.schema.worker}, team ${result.schema.team})`
                  : "no match"}
              </dd>
            </dl>
            <div>
              <h3 className="text-xs font-bold mb-1">Notification routing</h3>
              {result.routing?.error ? (
                <p className="text-xs">{result.routing.error}</p>
              ) : (
                <>
                  <p className="text-xs text-cloudo-muted mb-1">
                    {result.routing?.reason || "—"}
                    {result.routing?.matched_team
                      ? ` · team ${result.routing.matched_team}`
                      : ""}
                  </p>
                  {(result.routing?.actions?.length ?? 0) === 0 ? (
                    <p className="text-xs">No notification would be sent.</p>
                  ) : (
                    <ul className="text-xs space-y-0.5">
                      {result.routing!.actions!.map((a, n) => (
                        <li key={n}>
                          {a.type}
                          {a.channel ? ` → ${a.channel}` : ""}
                          {a.team ? ` (${a.team})` : ""}
                          {!a.has_token && !a.has_api_key
                            ? " — credentials missing"
                            : ""}
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              )}
            </div>
          </div>
        ) : (
          <Empty text="Paste an alert and press Simulate." />
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- users

interface UserRow {
  username: string;
  email?: string;
  role?: string;
  team?: string;
  sso: boolean;
  has_api_token: boolean;
  legacy_token: boolean;
  sessions_valid_after?: string | null;
}

export function UsersPanel({ toast }: { toast: ToastFn }) {
  const { data, error, loading, reload } = useLoad<{ users: UserRow[] }>(
    "/backoffice/users",
  );
  const [busy, setBusy] = useState<string | null>(null);
  const { confirm, dialog } = useConfirm();

  const act = async (
    key: string,
    path: string,
    title: string,
    message: string,
    okText: string,
  ) => {
    const ok = await confirm({
      title,
      message,
      confirmLabel: title,
      tone: "danger",
    });
    if (!ok) return;
    setBusy(key);
    try {
      await postJson(path);
      toast("ok", okText);
      reload();
    } catch (e) {
      toast("err", (e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const legacy = (data?.users ?? []).filter((u) => u.legacy_token).length;

  if (!data)
    return (
      <Status loading={loading} error={error} retry={reload}>
        {null}
      </Status>
    );
  return (
    <Status loading={false} error={null} retry={reload}>
      <div className="p-6 space-y-4">
        {dialog}
        {legacy > 0 && (
          <div className="flex items-center gap-3 border border-cloudo-border px-4 py-3 text-sm">
            <HiOutlineExclamationCircle className="w-5 h-5 text-cloudo-warn shrink-0" />
            <span className="mr-auto">
              {legacy} API token{legacy > 1 ? "s are" : " is"} still stored in
              clear text.
            </span>
            <button
              className={BTN}
              disabled={busy !== null}
              onClick={() =>
                act(
                  "hash",
                  "/backoffice/users/secure-tokens",
                  "Hash tokens",
                  "Hash all legacy API tokens. Existing tokens keep working.",
                  "Tokens hashed",
                )
              }
            >
              Hash them now
            </button>
          </div>
        )}
        <table className="w-full text-left text-sm border-collapse">
          <thead>
            <tr className={HEAD}>
              <Th>User</Th>
              <Th>Role</Th>
              <Th>Team</Th>
              <Th>API token</Th>
              <Th />
            </tr>
          </thead>
          <tbody>
            {data!.users.map((u) => (
              <tr key={u.username} className={ROW}>
                <td className="py-2 pr-4">
                  {u.username}
                  {u.sso && (
                    <span className="ml-2 text-xs text-cloudo-muted">SSO</span>
                  )}
                  <div className="text-xs text-cloudo-muted">{u.email}</div>
                </td>
                <td className="py-2 pr-4 text-xs">{u.role || "—"}</td>
                <td className="py-2 pr-4 text-xs">{u.team}</td>
                <td className="py-2 pr-4 text-xs">
                  {!u.has_api_token
                    ? "None"
                    : u.legacy_token
                      ? "Clear text"
                      : "Hashed"}
                </td>
                <td className="py-2 text-right whitespace-nowrap space-x-2">
                  <button
                    className={BTN}
                    disabled={busy !== null || !u.has_api_token}
                    onClick={() =>
                      act(
                        `t:${u.username}`,
                        `/backoffice/users/${encodeURIComponent(
                          u.username,
                        )}/revoke-token`,
                        "Revoke token",
                        `Revoke the API token of ${u.username}.`,
                        "Token revoked",
                      )
                    }
                  >
                    Revoke token
                  </button>
                  <button
                    className={BTN}
                    disabled={busy !== null}
                    onClick={() =>
                      act(
                        `s:${u.username}`,
                        `/backoffice/users/${encodeURIComponent(
                          u.username,
                        )}/revoke-sessions`,
                        "Sign out everywhere",
                        `Sign ${u.username} out of every device.`,
                        "Sessions revoked",
                      )
                    }
                  >
                    Sign out everywhere
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Status>
  );
}

// ---------------------------------------------------------------- retention

interface RetentionPreview {
  rows: number;
  capped: boolean;
  days_affected: number;
  oldest_partition: string | null;
}

export function RetentionPanel({ toast }: { toast: ToastFn }) {
  const [days, setDays] = useState(90);
  const [preview, setPreview] = useState<RetentionPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const { confirm, dialog } = useConfirm();

  const check = async () => {
    setBusy(true);
    setPreview(null);
    try {
      setPreview(
        await getJson<RetentionPreview>(
          `/backoffice/retention?olderThanDays=${days}`,
        ),
      );
    } catch (e) {
      toast("err", (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const purge = async () => {
    const ok = await confirm({
      title: "Delete logs",
      message: `Permanently delete about ${preview?.rows.toLocaleString()} log rows older than ${days} days, with their stored output. This cannot be undone.`,
      confirmLabel: "Delete permanently",
      tone: "danger",
      requireText: "PURGE",
    });
    if (!ok) return;
    setBusy(true);
    let total = 0;
    try {
      for (let guard = 0; guard < 50; guard++) {
        const r = await postJson<{ deleted: number; remaining: boolean }>(
          "/backoffice/retention/purge",
          {
            olderThanDays: days,
            confirm: "PURGE",
          },
        );
        total += r.deleted;
        if (!r.remaining) break;
      }
      toast("ok", `${total} log rows deleted`);
      setPreview(null);
    } catch (e) {
      toast("err", `${total} deleted before failing — ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="p-6 space-y-4 max-w-xl">
      {dialog}
      <p className="text-xs text-cloudo-muted">
        Permanently deletes execution logs (and their stored output) older than
        the chosen age. This cannot be undone.
      </p>
      <div className="flex items-center gap-3">
        <label className="flex items-center gap-2 text-xs text-cloudo-muted">
          Older than
          <select
            value={days}
            onChange={(e) => {
              setDays(Number(e.target.value));
              setPreview(null);
            }}
            className={INPUT}
          >
            {[30, 60, 90, 180, 365].map((d) => (
              <option key={d} value={d}>
                {d} days
              </option>
            ))}
          </select>
        </label>
        <button className={BTN} disabled={busy} onClick={check}>
          Preview
        </button>
      </div>
      {preview && (
        <div className="border border-cloudo-border p-4 space-y-3 text-sm">
          {preview.rows === 0 ? (
            <p className="flex items-center gap-2">
              <HiOutlineCheckCircle className="w-5 h-5 text-cloudo-ok" />{" "}
              Nothing to delete.
            </p>
          ) : (
            <>
              <p className="flex items-center gap-2">
                <HiOutlineExclamationCircle className="w-5 h-5 text-cloudo-warn" />
                {preview.capped ? "More than " : ""}
                {preview.rows.toLocaleString()} rows across{" "}
                {preview.days_affected} days (oldest {preview.oldest_partition}
                ).
              </p>
              <button className={BTN_PRIMARY} disabled={busy} onClick={purge}>
                {busy ? "Deleting…" : "Delete permanently…"}
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- queue tools

interface PeekMsg {
  id: string;
  inserted_on?: string | null;
  dequeue_count?: number;
  exec_id?: string;
  name?: string;
  runbook?: string;
  status?: string;
  note?: string;
}

export function QueueTools({
  queues,
  toast,
  onChanged,
}: {
  queues: string[];
  toast: ToastFn;
  onChanged: () => void;
}) {
  const [queue, setQueue] = useState(queues[0] ?? "");
  const [msgs, setMsgs] = useState<PeekMsg[] | null>(null);
  const [busy, setBusy] = useState(false);
  const { confirm, dialog } = useConfirm();

  if (queues.length === 0) return null;

  const peek = async () => {
    setBusy(true);
    try {
      const r = await getJson<{ messages: PeekMsg[] }>(
        `/backoffice/queues/${encodeURIComponent(queue)}/peek?limit=10`,
      );
      setMsgs(r.messages);
    } catch (e) {
      toast("err", (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const purge = async () => {
    const ok = await confirm({
      title: "Purge queue",
      message: (
        <>
          Discard every message in{" "}
          <span className="text-cloudo-err font-mono normal-case">{queue}</span>
          . Pending work in it will never run.
        </>
      ),
      confirmLabel: "Purge queue",
      tone: "danger",
      requireText: queue,
    });
    if (!ok) return;
    setBusy(true);
    try {
      const r = await postJson<{ discarded: number }>(
        `/backoffice/queues/${encodeURIComponent(queue)}/purge`,
        { confirm: queue },
      );
      toast("ok", `~${r.discarded} messages discarded from ${queue}`);
      setMsgs(null);
      onChanged();
    } catch (e) {
      toast("err", (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      {dialog}
      <h2 className="text-sm font-bold mb-3">Queue tools</h2>
      <div className="flex flex-wrap items-center gap-3">
        <select
          aria-label="Queue"
          value={queue}
          onChange={(e) => {
            setQueue(e.target.value);
            setMsgs(null);
          }}
          className={INPUT}
        >
          {queues.map((q) => (
            <option key={q}>{q}</option>
          ))}
        </select>
        <button className={BTN} disabled={busy} onClick={peek}>
          Peek first 10
        </button>
        <button className={BTN} disabled={busy} onClick={purge}>
          Purge…
        </button>
      </div>
      {msgs &&
        (msgs.length === 0 ? (
          <p className="mt-3 text-xs text-cloudo-muted">The queue is empty.</p>
        ) : (
          <table className="mt-3 w-full text-left text-xs border-collapse">
            <thead>
              <tr className={HEAD}>
                <Th>Exec</Th>
                <Th>Runbook</Th>
                <Th>Status</Th>
                <Th right>Delivered</Th>
              </tr>
            </thead>
            <tbody>
              {msgs.map((m) => (
                <tr key={m.id} className={ROW}>
                  <td className="py-1.5 pr-4" title={m.exec_id}>
                    {m.exec_id ? `${m.exec_id.slice(0, 8)}…` : m.note || "—"}
                  </td>
                  <td className="py-1.5 pr-4">{m.name || m.runbook || "—"}</td>
                  <td className="py-1.5 pr-4">{m.status || "—"}</td>
                  <td className="py-1.5 pr-4 text-right tabular-nums">
                    {m.dequeue_count ?? 0}×
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
    </div>
  );
}
