"use client";

import {
  useEffect,
  useState,
  useCallback,
  useMemo,
  useRef,
  type ReactNode,
} from "react";
import { cloudoFetch } from "@/lib/api";
import {
  HiOutlineChartBar,
  HiOutlineExclamationCircle,
  HiOutlineCheckCircle,
  HiOutlineXCircle,
  HiOutlineQuestionMarkCircle,
  HiOutlineCalendar,
  HiOutlineClock,
  HiOutlineRefresh,
  HiOutlineDownload,
  HiOutlinePlay,
} from "react-icons/hi";

interface LogEntry {
  ExecId: string;
  Runbook: string;
  RequestedAt: string;
  Status: string;
}

interface ProcessedExecution {
  execId: string;
  runbook: string;
  status: string;
  requestedAt: string;
  durationMs: number | null;
}

interface AnalyticsData {
  totalRequests: number;
  successRate: number;
  peakThroughput: number;
  failedOnCalls: number;
  activeCount: number;
  avgDurationMs: number;
  p95DurationMs: number;
  requestsByStatus: Record<string, number>;
  requestsByHour: Record<string, number>;
  topRunbooks: { name: string; count: number; success: number }[];
  slowestRunbooks: { name: string; avgMs: number; count: number }[];
}

const EMPTY_DATA: AnalyticsData = {
  totalRequests: 0,
  successRate: 0,
  peakThroughput: 0,
  failedOnCalls: 0,
  activeCount: 0,
  avgDurationMs: 0,
  p95DurationMs: 0,
  requestsByStatus: {},
  requestsByHour: {},
  topRunbooks: [],
  slowestRunbooks: [],
};

const IN_PROGRESS_STATUSES = ["accepted", "pending", "routed", "scheduled"];
const TERMINAL_STATUSES = ["succeeded", "completed", "failed", "error"];
const SUCCESS_STATUSES = ["succeeded", "completed"];

// Theme-aware color (CSS var) for a given execution status.
function statusVar(status: string): string {
  if (SUCCESS_STATUSES.includes(status)) return "var(--color-cloudo-ok)";
  if (["failed", "error"].includes(status)) return "var(--color-cloudo-err)";
  if (IN_PROGRESS_STATUSES.includes(status))
    return "var(--color-cloudo-accent)";
  return "var(--color-cloudo-muted)";
}

const RANGE_TO_DAYS: Record<string, number> = { "24h": 1, "7d": 7, "30d": 30 };
const MAX_CUSTOM_DAYS = 92;

function partitionKeyFor(date: Date): string {
  return `${date.getFullYear()}${String(date.getMonth() + 1).padStart(
    2,
    "0",
  )}${String(date.getDate()).padStart(2, "0")}`;
}

function isoDateInput(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(
    2,
    "0",
  )}-${String(date.getDate()).padStart(2, "0")}`;
}

// Builds the list of calendar days to fetch for either a preset or a custom range.
function buildDateRange(
  timeRange: string,
  customStart: string,
  customEnd: string,
): Date[] {
  if (timeRange === "custom" && customStart && customEnd) {
    const start = new Date(`${customStart}T00:00:00`);
    const end = new Date(`${customEnd}T00:00:00`);
    if (isNaN(start.getTime()) || isNaN(end.getTime()) || end < start)
      return [];
    const dates: Date[] = [];
    const cur = new Date(start);
    while (cur <= end && dates.length < MAX_CUSTOM_DAYS) {
      dates.push(new Date(cur));
      cur.setDate(cur.getDate() + 1);
    }
    return dates;
  }
  const days = RANGE_TO_DAYS[timeRange] ?? 1;
  const today = new Date();
  return Array.from({ length: days }, (_, i) => {
    const d = new Date(today);
    d.setDate(today.getDate() - i);
    return d;
  });
}

function percentile(sortedAsc: number[], p: number): number {
  if (!sortedAsc.length) return 0;
  const idx = Math.min(
    sortedAsc.length - 1,
    Math.ceil((p / 100) * sortedAsc.length) - 1,
  );
  return sortedAsc[Math.max(0, idx)];
}

function formatDuration(ms: number): string {
  if (!ms || ms <= 0) return "—";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(1)}s`;
  const m = Math.floor(s / 60);
  return `${m}m ${Math.round(s % 60)}s`;
}

function downloadCsv(rows: ProcessedExecution[]) {
  const header = ["ExecId", "Runbook", "Status", "RequestedAt", "DurationMs"];
  const escape = (v: string | number) => `"${String(v).replace(/"/g, '""')}"`;
  const body = rows.map((r) =>
    [r.execId, r.runbook, r.status, r.requestedAt, r.durationMs ?? ""]
      .map(escape)
      .join(","),
  );
  const csv = [header.join(","), ...body].join("\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `cloudo-analytics-${isoDateInput(new Date())}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

export default function AnalyticsPage() {
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [timeRange, setTimeRange] = useState("24h");
  const [data, setData] = useState<AnalyticsData>(EMPTY_DATA);

  // Custom range + UX controls.
  const [showCustomPicker, setShowCustomPicker] = useState(false);
  const [customStart, setCustomStart] = useState(() =>
    isoDateInput(new Date(Date.now() - 6 * 86400000)),
  );
  const [customEnd, setCustomEnd] = useState(() => isoDateInput(new Date()));
  const [autoRefresh, setAutoRefresh] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  // Keep the last processed executions around for CSV export.
  const executionsRef = useRef<ProcessedExecution[]>([]);

  const fetchAnalytics = useCallback(async () => {
    // Cancel any in-flight request so stale responses can't overwrite fresh data.
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setRefreshing(true);
    setError(null);
    try {
      const rangeDates = buildDateRange(timeRange, customStart, customEnd);
      if (rangeDates.length === 0) {
        setError("Intervallo personalizzato non valido.");
        return;
      }
      // Hourly buckets only make sense for a single day, daily otherwise.
      const hourlyGranularity = rangeDates.length <= 1;

      const partitionKeys = rangeDates.map(partitionKeyFor);

      const results = await Promise.all(
        partitionKeys.map(async (partitionKey) => {
          try {
            const res = await cloudoFetch(
              `/logs/query?partitionKey=${partitionKey}&limit=5000&latestOnly=false&includeLogContent=false`,
              { signal: controller.signal },
            );
            if (!res.ok) return [] as LogEntry[];
            const result = await res.json();
            return (result.items || []) as LogEntry[];
          } catch (e) {
            if ((e as Error)?.name === "AbortError") throw e;
            console.error(`Failed to fetch logs for ${partitionKey}`, e);
            return [] as LogEntry[];
          }
        }),
      );

      const allLogs = results.flat();

      // Group by ExecId to derive final status and duration.
      const execMap: Record<
        string,
        {
          start?: number;
          end?: number;
          status: string;
          runbook: string;
          requestedAt: string;
        }
      > = {};

      for (const log of allLogs) {
        const id = log.ExecId;
        if (!id) continue;

        let exec = execMap[id];
        if (!exec) {
          exec = execMap[id] = {
            status: "unknown",
            runbook: log.Runbook || "Unknown",
            requestedAt: log.RequestedAt,
          };
        }

        const currentStatus = (log.Status || "").toLowerCase();
        const ts = new Date(log.RequestedAt).getTime();

        if (IN_PROGRESS_STATUSES.includes(currentStatus)) {
          if (exec.start === undefined || ts < exec.start) exec.start = ts;
          if (exec.status === "unknown") exec.status = currentStatus;
        }

        if (TERMINAL_STATUSES.includes(currentStatus)) {
          if (exec.end === undefined || ts > exec.end) {
            exec.end = ts;
            exec.status = currentStatus;
          }
        }
      }

      const processedExecutions = Object.entries(execMap);
      const statusMap: Record<string, number> = {};
      const runbookMap: Record<
        string,
        { count: number; success: number; durSum: number; durCount: number }
      > = {};
      const hourMap: Record<string, number> = {};
      const durations: number[] = [];
      const exportRows: ProcessedExecution[] = [];
      let succeeded = 0;
      let activeCount = 0;
      let durationSum = 0;

      for (const [execId, exec] of processedExecutions) {
        const status = exec.status;
        statusMap[status] = (statusMap[status] || 0) + 1;

        const isSuccess = SUCCESS_STATUSES.includes(status);
        if (isSuccess) succeeded++;
        if (IN_PROGRESS_STATUSES.includes(status)) activeCount++;

        const rb = exec.runbook;
        const rbStats = (runbookMap[rb] ??= {
          count: 0,
          success: 0,
          durSum: 0,
          durCount: 0,
        });
        rbStats.count++;
        if (isSuccess) rbStats.success++;

        let durationMs: number | null = null;
        if (exec.start !== undefined && exec.end !== undefined) {
          const d = exec.end - exec.start;
          if (d >= 0) {
            durationMs = d;
            durationSum += d;
            durations.push(d);
            rbStats.durSum += d;
            rbStats.durCount++;
          }
        }

        const date = new Date(exec.requestedAt);
        const timeKey = hourlyGranularity
          ? `${String(date.getHours()).padStart(2, "0")}:00`
          : date.toISOString().split("T")[0];
        hourMap[timeKey] = (hourMap[timeKey] || 0) + 1;

        exportRows.push({
          execId,
          runbook: rb,
          status,
          requestedAt: exec.requestedAt,
          durationMs,
        });
      }

      const topRunbooks = Object.entries(runbookMap)
        .map(([name, stats]) => ({
          name,
          count: stats.count,
          success: stats.success,
        }))
        .sort((a, b) => b.count - a.count)
        .slice(0, 5);

      const slowestRunbooks = Object.entries(runbookMap)
        .filter(([, stats]) => stats.durCount > 0)
        .map(([name, stats]) => ({
          name,
          avgMs: stats.durSum / stats.durCount,
          count: stats.durCount,
        }))
        .sort((a, b) => b.avgMs - a.avgMs)
        .slice(0, 5);

      const hourValues = Object.values(hourMap);
      const peakThroughput = hourValues.length ? Math.max(...hourValues) : 0;
      durations.sort((a, b) => a - b);

      executionsRef.current = exportRows;

      setData({
        totalRequests: processedExecutions.length,
        successRate: processedExecutions.length
          ? (succeeded / processedExecutions.length) * 100
          : 0,
        peakThroughput,
        failedOnCalls: (statusMap["failed"] || 0) + (statusMap["error"] || 0),
        activeCount,
        avgDurationMs: durations.length ? durationSum / durations.length : 0,
        p95DurationMs: percentile(durations, 95),
        requestsByStatus: statusMap,
        requestsByHour: hourMap,
        topRunbooks,
        slowestRunbooks,
      });
      setLastUpdated(new Date());
    } catch (err) {
      if ((err as Error)?.name === "AbortError") return;
      console.error("Error fetching analytics:", err);
      setError("Impossibile caricare i dati di analytics. Riprova.");
    } finally {
      if (abortRef.current === controller) {
        setRefreshing(false);
        setLoading(false);
      }
    }
  }, [timeRange, customStart, customEnd]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- refetch when the time range changes
    fetchAnalytics();
    return () => abortRef.current?.abort();
  }, [fetchAnalytics]);

  // Optional periodic auto-refresh.
  useEffect(() => {
    if (!autoRefresh) return;
    const id = setInterval(() => fetchAnalytics(), 30000);
    return () => clearInterval(id);
  }, [autoRefresh, fetchAnalytics]);

  const applyCustomRange = useCallback(() => {
    if (!customStart || !customEnd || customEnd < customStart) {
      setError(
        "Seleziona un intervallo valido (la fine deve seguire l'inizio).",
      );
      return;
    }
    setError(null);
    setShowCustomPicker(false);
    setTimeRange("custom");
  }, [customStart, customEnd]);

  // ---- Derived view-model ------------------------------------------------
  const hourly = useMemo(
    () => Object.keys(data.requestsByHour).some((k) => k.includes(":")),
    [data.requestsByHour],
  );

  // Dense timeline: empty slots are filled with zero so the x axis is honest.
  const timelineEntries = useMemo<[string, number][]>(() => {
    const keys = Object.keys(data.requestsByHour).sort();
    if (keys.length === 0) return [];
    if (hourly) {
      return Array.from({ length: 24 }, (_, h) => {
        const k = `${String(h).padStart(2, "0")}:00`;
        return [k, data.requestsByHour[k] ?? 0] as [string, number];
      });
    }
    const out: [string, number][] = [];
    const cur = new Date(`${keys[0]}T00:00:00Z`);
    const last = keys[keys.length - 1];
    for (let i = 0; i < 400; i++) {
      const k = cur.toISOString().slice(0, 10);
      if (k > last) break;
      out.push([k, data.requestsByHour[k] ?? 0]);
      cur.setUTCDate(cur.getUTCDate() + 1);
    }
    return out;
  }, [data.requestsByHour, hourly]);

  const statusEntries = useMemo(
    () => Object.entries(data.requestsByStatus).sort((a, b) => b[1] - a[1]),
    [data.requestsByStatus],
  );

  const rangeLabel =
    timeRange === "custom"
      ? `${customStart} → ${customEnd}`
      : timeRange === "24h"
        ? "Last 24 hours"
        : timeRange === "7d"
          ? "Last 7 days"
          : "Last 30 days";

  const slotUnit = hourly ? "hour" : "day";

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center h-full bg-cloudo-dark">
        <div className="w-8 h-8 border-2 border-cloudo-accent/30 border-t-cloudo-accent rounded-full animate-spin mb-4" />
        <span className="text-xs text-cloudo-muted">
          Calculating analytics…
        </span>
      </div>
    );
  }

  const success = successTone(data.successRate);
  const maxRunbook = data.topRunbooks[0]?.count || 1;
  const maxSlow = data.slowestRunbooks[0]?.avgMs || 1;

  return (
    <div className="flex flex-col h-full bg-cloudo-dark text-cloudo-text font-mono">
      {/* Title + filter row (single row of controls above all charts) */}
      <div className="sticky top-0 z-20 bg-cloudo-panel border-b border-cloudo-border">
        <div className="flex flex-wrap items-center justify-between gap-4 px-8 pt-5 pb-3">
          <div className="flex items-center gap-3">
            <HiOutlineChartBar className="text-cloudo-accent w-6 h-6 shrink-0" />
            <div>
              <h1 className="text-lg font-bold leading-tight">Analytics</h1>
              <p className="text-xs text-cloudo-muted">
                Execution volume, reliability and latency
              </p>
            </div>
          </div>
          {lastUpdated && (
            <span className="flex items-center gap-1.5 text-xs text-cloudo-muted">
              <HiOutlineClock className="w-3.5 h-3.5" />
              Updated {lastUpdated.toLocaleTimeString()}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3 px-8 pb-4">
          <div
            role="group"
            aria-label="Date range"
            className="relative flex items-center border border-cloudo-border"
          >
            {["24h", "7d", "30d"].map((range) => (
              <button
                key={range}
                aria-pressed={timeRange === range}
                onClick={() => {
                  setShowCustomPicker(false);
                  setTimeRange(range);
                }}
                className={`px-4 py-1.5 text-xs font-bold transition-colors ${
                  timeRange === range
                    ? "bg-cloudo-accent text-cloudo-dark"
                    : "text-cloudo-muted hover:text-cloudo-text hover:bg-cloudo-accent/10"
                }`}
              >
                {range}
              </button>
            ))}
            <span className="w-px self-stretch bg-cloudo-border" />
            <button
              aria-pressed={timeRange === "custom"}
              aria-expanded={showCustomPicker}
              onClick={() => setShowCustomPicker((v) => !v)}
              className={`flex items-center gap-2 px-3 py-1.5 text-xs font-bold transition-colors ${
                timeRange === "custom"
                  ? "bg-cloudo-accent text-cloudo-dark"
                  : "text-cloudo-muted hover:text-cloudo-text hover:bg-cloudo-accent/10"
              }`}
            >
              <HiOutlineCalendar className="w-4 h-4" />
              {timeRange === "custom" ? rangeLabel : "Custom range"}
            </button>

            {showCustomPicker && (
              <div className="absolute top-full left-0 mt-2 w-72 bg-cloudo-panel border border-cloudo-border p-4 z-30 shadow-2xl space-y-3">
                <label className="block space-y-1">
                  <span className="text-xs text-cloudo-muted">From</span>
                  <input
                    type="date"
                    value={customStart}
                    max={customEnd}
                    onChange={(e) => setCustomStart(e.target.value)}
                    className="w-full bg-cloudo-dark border border-cloudo-border px-2 py-1.5 text-xs text-cloudo-text focus:border-cloudo-accent outline-none"
                  />
                </label>
                <label className="block space-y-1">
                  <span className="text-xs text-cloudo-muted">To</span>
                  <input
                    type="date"
                    value={customEnd}
                    min={customStart}
                    max={isoDateInput(new Date())}
                    onChange={(e) => setCustomEnd(e.target.value)}
                    className="w-full bg-cloudo-dark border border-cloudo-border px-2 py-1.5 text-xs text-cloudo-text focus:border-cloudo-accent outline-none"
                  />
                </label>
                <p className="text-xs text-cloudo-muted">
                  Up to {MAX_CUSTOM_DAYS} days
                </p>
                <div className="flex gap-2">
                  <button
                    onClick={() => setShowCustomPicker(false)}
                    className="flex-1 py-1.5 text-xs font-bold border border-cloudo-border text-cloudo-muted hover:text-cloudo-text transition-colors"
                  >
                    Cancel
                  </button>
                  <button
                    onClick={applyCustomRange}
                    className="flex-1 py-1.5 text-xs font-bold bg-cloudo-accent text-cloudo-dark hover:opacity-90 transition-opacity"
                  >
                    Apply
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className="flex items-center gap-2 ml-auto">
            <button
              onClick={() => setAutoRefresh((v) => !v)}
              aria-pressed={autoRefresh}
              title="Auto-refresh every 30s"
              className={`flex items-center gap-2 px-3 py-1.5 border text-xs font-bold transition-colors ${
                autoRefresh
                  ? "border-cloudo-accent text-cloudo-text bg-cloudo-accent/10"
                  : "border-cloudo-border text-cloudo-muted hover:text-cloudo-text"
              }`}
            >
              <span
                className={`w-2 h-2 rounded-full ${
                  autoRefresh
                    ? "bg-cloudo-accent animate-pulse"
                    : "bg-cloudo-muted/50"
                }`}
              />
              Auto-refresh
            </button>
            <button
              onClick={() => downloadCsv(executionsRef.current)}
              disabled={data.totalRequests === 0}
              title="Export CSV"
              aria-label="Export CSV"
              className="p-2 border border-cloudo-border text-cloudo-muted hover:text-cloudo-text hover:border-cloudo-accent transition-colors disabled:opacity-40"
            >
              <HiOutlineDownload className="w-4 h-4" />
            </button>
            <button
              onClick={fetchAnalytics}
              disabled={refreshing}
              title="Refresh"
              aria-label="Refresh"
              className="p-2 border border-cloudo-border text-cloudo-muted hover:text-cloudo-text hover:border-cloudo-accent transition-colors disabled:opacity-50"
            >
              <HiOutlineRefresh
                className={`w-4 h-4 ${refreshing ? "animate-spin" : ""}`}
              />
            </button>
          </div>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-center gap-3 px-8 py-3 bg-cloudo-err/10 border-b border-cloudo-err/40 text-cloudo-text"
        >
          <HiOutlineExclamationCircle className="w-5 h-5 shrink-0 text-cloudo-err" />
          <span className="text-sm">{error}</span>
          <button
            onClick={fetchAnalytics}
            className="ml-auto text-xs font-bold underline underline-offset-2 hover:opacity-80"
          >
            Riprova
          </button>
        </div>
      )}

      {/* Refetch keeps the frame: previous render stays, dimmed. */}
      <main
        aria-busy={refreshing}
        className={`flex-1 overflow-auto p-8 transition-opacity duration-200 ${
          refreshing ? "opacity-60" : "opacity-100"
        }`}
      >
        <div className="max-w-[1400px] mx-auto space-y-6">
          {/* KPI row: one hero figure + supporting tiles */}
          <section
            aria-label="Key metrics"
            className="grid grid-cols-1 lg:grid-cols-12 gap-4"
          >
            <div className="lg:col-span-5 bg-cloudo-panel border border-cloudo-border p-6 flex flex-col justify-between gap-6">
              <div>
                <p className="text-sm text-cloudo-muted">Executions</p>
                <p className="text-6xl font-bold leading-none mt-3">
                  {formatCompact(data.totalRequests)}
                </p>
                <p className="text-xs text-cloudo-muted mt-3">{rangeLabel}</p>
              </div>
              <Sparkline entries={timelineEntries} />
            </div>

            <div className="lg:col-span-7 grid grid-cols-2 md:grid-cols-3 gap-4">
              <StatTile
                label="Success rate"
                value={`${data.successRate.toFixed(1)}%`}
                tone={data.totalRequests === 0 ? "neutral" : success}
                note={
                  data.totalRequests === 0
                    ? "No data"
                    : success === "ok"
                      ? "On target"
                      : success === "warn"
                        ? "Below 95%"
                        : "Below 80%"
                }
              />
              <StatTile
                label="Failed executions"
                value={data.failedOnCalls.toLocaleString()}
                tone={data.failedOnCalls === 0 ? "ok" : "err"}
                note={data.failedOnCalls === 0 ? "None" : "Needs attention"}
              />
              <StatTile
                label="Active now"
                value={data.activeCount.toLocaleString()}
                tone="active"
                note={data.activeCount > 0 ? "Running" : "Idle"}
              />
              <StatTile
                label="Avg latency"
                value={formatDuration(data.avgDurationMs)}
                tone={data.avgDurationMs > 600000 ? "warn" : "neutral"}
                note={data.avgDurationMs > 600000 ? "Slow" : "Mean duration"}
              />
              <StatTile
                label="P95 latency"
                value={formatDuration(data.p95DurationMs)}
                tone={data.p95DurationMs > 120000 ? "warn" : "neutral"}
                note={
                  data.p95DurationMs > 120000 ? "Long tail" : "95th percentile"
                }
              />
              <StatTile
                label={`Peak per ${slotUnit}`}
                value={data.peakThroughput.toLocaleString()}
                tone="neutral"
                note="Busiest slot"
              />
            </div>
          </section>

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            <ChartCard
              className="lg:col-span-2"
              title="Traffic over time"
              subtitle={`Executions per ${slotUnit}`}
              chart={
                <AreaChart entries={timelineEntries} slotUnit={slotUnit} />
              }
              table={
                <DataTable
                  columns={[hourly ? "Hour" : "Day", "Executions"]}
                  rows={timelineEntries.map(([k, v]) => [
                    k,
                    v.toLocaleString(),
                  ])}
                  empty="No timeline data"
                />
              }
            />

            <ChartCard
              title="Status mix"
              subtitle="Share of executions by final status"
              chart={
                <SegmentedBar
                  total={data.totalRequests}
                  segments={statusEntries.map(([status, count]) => ({
                    status,
                    value: count,
                  }))}
                />
              }
              table={
                <DataTable
                  columns={["Status", "Executions", "Share"]}
                  rows={statusEntries.map(([s, c]) => [
                    s,
                    c.toLocaleString(),
                    `${((c / (data.totalRequests || 1)) * 100).toFixed(1)}%`,
                  ])}
                  empty="No status data"
                />
              }
            />
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <ChartCard
              title="Top runbooks"
              subtitle="By number of executions, with success rate"
              chart={
                <RankedBars
                  empty="No runbook activity"
                  rows={data.topRunbooks.map((rb) => {
                    const rate = (rb.success / rb.count) * 100;
                    return {
                      key: rb.name,
                      name: rb.name,
                      ratio: rb.count / maxRunbook,
                      value: rb.count.toLocaleString(),
                      tip: `${rb.count.toLocaleString()} executions · ${rate.toFixed(
                        1,
                      )}% succeeded`,
                      extra: <RateBadge rate={rate} />,
                    };
                  })}
                />
              }
              table={
                <DataTable
                  columns={[
                    "Runbook",
                    "Executions",
                    "Succeeded",
                    "Success rate",
                  ]}
                  rows={data.topRunbooks.map((rb) => [
                    rb.name,
                    rb.count.toLocaleString(),
                    rb.success.toLocaleString(),
                    `${((rb.success / rb.count) * 100).toFixed(1)}%`,
                  ])}
                  empty="No runbook activity"
                />
              }
            />

            <ChartCard
              title="Slowest runbooks"
              subtitle="Average duration of completed executions"
              chart={
                <RankedBars
                  empty="No duration data"
                  rows={data.slowestRunbooks.map((rb) => ({
                    key: rb.name,
                    name: rb.name,
                    ratio: rb.avgMs / maxSlow,
                    value: formatDuration(rb.avgMs),
                    tip: `${formatDuration(
                      rb.avgMs,
                    )} average · ${rb.count.toLocaleString()} samples`,
                    extra:
                      rb.avgMs > 60000 ? (
                        <span className="flex items-center gap-1 text-xs text-cloudo-muted">
                          <HiOutlineExclamationCircle className="w-4 h-4 text-cloudo-warn" />
                          &gt;1m
                        </span>
                      ) : null,
                  }))}
                />
              }
              table={
                <DataTable
                  columns={["Runbook", "Samples", "Avg duration"]}
                  rows={data.slowestRunbooks.map((rb) => [
                    rb.name,
                    rb.count.toLocaleString(),
                    formatDuration(rb.avgMs),
                  ])}
                  empty="No duration data"
                />
              }
            />
          </div>
        </div>
      </main>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */

type Tone = "ok" | "warn" | "err" | "active" | "neutral";

function successTone(rate: number): "ok" | "warn" | "err" {
  if (rate >= 95) return "ok";
  if (rate >= 80) return "warn";
  return "err";
}

function formatCompact(n: number): string {
  if (n < 10000) return n.toLocaleString();
  return new Intl.NumberFormat("en", {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(n);
}

function niceStep(max: number): number {
  const raw = Math.max(max, 1) / 4;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const f = raw / pow;
  const nf = f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10;
  return Math.max(1, nf * pow);
}

// Keeps a tooltip/label inside the plot when its anchor is near an edge.
function anchorTransform(xPct: number): string {
  if (xPct < 12) return "translateX(0)";
  if (xPct > 88) return "translateX(-100%)";
  return "translateX(-50%)";
}

function statusKind(
  status: string,
): "success" | "failure" | "active" | "other" {
  if (SUCCESS_STATUSES.includes(status)) return "success";
  if (["failed", "error"].includes(status)) return "failure";
  if (IN_PROGRESS_STATUSES.includes(status)) return "active";
  return "other";
}

function StatusIcon({
  status,
  className = "w-4 h-4",
}: {
  status: string;
  className?: string;
}) {
  const style = { color: statusVar(status) };
  switch (statusKind(status)) {
    case "success":
      return <HiOutlineCheckCircle className={className} style={style} />;
    case "failure":
      return <HiOutlineXCircle className={className} style={style} />;
    case "active":
      return <HiOutlinePlay className={className} style={style} />;
    default:
      return (
        <HiOutlineQuestionMarkCircle className={className} style={style} />
      );
  }
}

function ToneIcon({ tone }: { tone: Tone }) {
  const cls = "w-4 h-4 shrink-0";
  switch (tone) {
    case "ok":
      return <HiOutlineCheckCircle className={`${cls} text-cloudo-ok`} />;
    case "warn":
      return (
        <HiOutlineExclamationCircle className={`${cls} text-cloudo-warn`} />
      );
    case "err":
      return <HiOutlineXCircle className={`${cls} text-cloudo-err`} />;
    case "active":
      return <HiOutlinePlay className={`${cls} text-cloudo-accent`} />;
    default:
      return null;
  }
}

/* ------------------------------------------------------------------ */
/* Components                                                          */
/* ------------------------------------------------------------------ */

function StatTile({
  label,
  value,
  note,
  tone,
}: {
  label: string;
  value: string;
  note: string;
  tone: Tone;
}) {
  return (
    <div className="bg-cloudo-panel border border-cloudo-border p-5 flex flex-col justify-between gap-4">
      <p className="text-sm text-cloudo-muted">{label}</p>
      <p className="text-3xl font-bold leading-none">{value}</p>
      <p className="flex items-center gap-1.5 text-xs text-cloudo-muted min-h-4">
        <ToneIcon tone={tone} />
        {note}
      </p>
    </div>
  );
}

function RateBadge({ rate }: { rate: number }) {
  const tone = successTone(rate);
  return (
    <span className="flex items-center gap-1 text-xs text-cloudo-text tabular-nums">
      <ToneIcon tone={tone} />
      {rate.toFixed(0)}%
    </span>
  );
}

function ChartCard({
  title,
  subtitle,
  chart,
  table,
  className = "",
}: {
  title: string;
  subtitle: string;
  chart: ReactNode;
  table: ReactNode;
  className?: string;
}) {
  const [view, setView] = useState<"chart" | "table">("chart");
  return (
    <section
      className={`bg-cloudo-panel border border-cloudo-border p-6 ${className}`}
    >
      <header className="flex items-start justify-between gap-4 mb-5">
        <div>
          <h2 className="text-base font-bold">{title}</h2>
          <p className="text-xs text-cloudo-muted mt-0.5">{subtitle}</p>
        </div>
        <div
          role="group"
          aria-label={`${title} view`}
          className="flex border border-cloudo-border shrink-0"
        >
          {(["chart", "table"] as const).map((v) => (
            <button
              key={v}
              aria-pressed={view === v}
              onClick={() => setView(v)}
              className={`px-2.5 py-1 text-xs capitalize transition-colors ${
                view === v
                  ? "bg-cloudo-accent/15 text-cloudo-text font-bold"
                  : "text-cloudo-muted hover:text-cloudo-text"
              }`}
            >
              {v}
            </button>
          ))}
        </div>
      </header>
      {view === "chart" ? chart : table}
    </section>
  );
}

function DataTable({
  columns,
  rows,
  empty,
}: {
  columns: string[];
  rows: string[][];
  empty: string;
}) {
  if (rows.length === 0) {
    return <EmptyState text={empty} />;
  }
  return (
    <div className="max-h-72 overflow-auto">
      <table className="w-full text-left text-sm border-collapse">
        <thead>
          <tr className="text-xs text-cloudo-muted border-b border-cloudo-border">
            {columns.map((c, i) => (
              <th
                key={c}
                scope="col"
                className={`py-2 pr-4 font-normal ${i > 0 ? "text-right" : ""}`}
              >
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-b border-cloudo-border/40">
              {r.map((cell, j) => (
                <td
                  key={j}
                  className={`py-2 pr-4 ${
                    j > 0 ? "text-right tabular-nums" : "truncate max-w-[16rem]"
                  }`}
                >
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function EmptyState({ text }: { text: string }) {
  return (
    <div className="h-48 flex items-center justify-center text-sm text-cloudo-muted">
      {text}
    </div>
  );
}

function Sparkline({ entries }: { entries: [string, number][] }) {
  if (entries.length < 2) return <div className="h-10" aria-hidden />;
  const max = Math.max(...entries.map(([, v]) => v), 1);
  const n = entries.length;
  const d = entries
    .map(
      ([, v], i) =>
        `${i === 0 ? "M" : "L"}${((i / (n - 1)) * 100).toFixed(2)},${(
          36 -
          (v / max) * 34
        ).toFixed(2)}`,
    )
    .join(" ");
  return (
    <svg
      viewBox="0 0 100 40"
      preserveAspectRatio="none"
      className="w-full h-10"
      aria-hidden
    >
      <path
        d={d}
        fill="none"
        stroke="var(--color-cloudo-accent)"
        strokeWidth="2"
        vectorEffect="non-scaling-stroke"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
    </svg>
  );
}

function AreaChart({
  entries,
  slotUnit,
}: {
  entries: [string, number][];
  slotUnit: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const n = entries.length;

  if (n === 0) return <EmptyState text="No timeline data" />;

  const maxValue = Math.max(...entries.map(([, v]) => v), 0);
  const step = niceStep(maxValue);
  const top = step * 4;
  const ticks = [0, 1, 2, 3, 4].map((i) => i * step);

  const xPct = (i: number) => (n > 1 ? (i / (n - 1)) * 100 : 50);
  const yPct = (v: number) => 100 - (v / top) * 100;

  const line = entries
    .map(
      ([, v], i) =>
        `${i === 0 ? "M" : "L"}${xPct(i).toFixed(2)},${yPct(v).toFixed(2)}`,
    )
    .join(" ");
  const area = `${line} L${xPct(n - 1).toFixed(2)},100 L${xPct(0).toFixed(
    2,
  )},100 Z`;

  const peakIdx =
    maxValue > 0 ? entries.findIndex(([, v]) => v === maxValue) : -1;

  // ~6 evenly spaced x labels.
  const labelEvery = Math.max(1, Math.ceil(n / 6));
  const xLabels = entries
    .map(([k], i) => ({ k, i }))
    .filter(({ i }) => i % labelEvery === 0);

  const onMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const ratio = (e.clientX - r.left) / Math.max(r.width, 1);
    setHover(
      n > 1 ? Math.min(n - 1, Math.max(0, Math.round(ratio * (n - 1)))) : 0,
    );
  };

  const onKey = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") return setHover(null);
    const cur = hover ?? n - 1;
    if (e.key === "ArrowLeft") setHover(Math.max(0, cur - 1));
    else if (e.key === "ArrowRight") setHover(Math.min(n - 1, cur + 1));
    else if (e.key === "Home") setHover(0);
    else if (e.key === "End") setHover(n - 1);
    else return;
    e.preventDefault();
  };

  return (
    <div className="flex gap-3">
      {/* Y axis */}
      <div className="relative h-56 w-8 shrink-0 text-xs text-cloudo-muted tabular-nums">
        {ticks.map((t) => (
          <span
            key={t}
            className="absolute right-0 -translate-y-1/2"
            style={{ top: `${yPct(t)}%` }}
          >
            {formatCompact(t)}
          </span>
        ))}
      </div>

      <div className="flex-1 min-w-0">
        <div
          role="group"
          tabIndex={0}
          aria-label={`Executions per ${slotUnit}. Use left and right arrow keys to inspect values.`}
          onPointerMove={onMove}
          onPointerLeave={() => setHover(null)}
          onFocus={() => setHover((h) => h ?? n - 1)}
          onBlur={() => setHover(null)}
          onKeyDown={onKey}
          className="relative h-56 mx-2 outline-none focus-visible:ring-1 focus-visible:ring-cloudo-accent"
        >
          <svg
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
            className="absolute inset-0 w-full h-full overflow-visible"
            aria-hidden
          >
            {ticks.map((t) => (
              <line
                key={t}
                x1="0"
                x2="100"
                y1={yPct(t)}
                y2={yPct(t)}
                stroke="var(--color-cloudo-border)"
                strokeOpacity={t === 0 ? 1 : 0.45}
                strokeWidth="1"
                vectorEffect="non-scaling-stroke"
              />
            ))}
            <path
              d={area}
              fill="var(--color-cloudo-accent)"
              fillOpacity="0.1"
            />
            <path
              d={line}
              fill="none"
              stroke="var(--color-cloudo-accent)"
              strokeWidth="2"
              vectorEffect="non-scaling-stroke"
              strokeLinejoin="round"
              strokeLinecap="round"
            />
            {hover !== null && (
              <line
                x1={xPct(hover)}
                x2={xPct(hover)}
                y1="0"
                y2="100"
                stroke="var(--color-cloudo-muted)"
                strokeOpacity="0.6"
                strokeWidth="1"
                vectorEffect="non-scaling-stroke"
              />
            )}
          </svg>

          {/* Direct label on the peak only */}
          {peakIdx >= 0 && hover === null && (
            <span
              className="absolute -translate-y-full pb-2 text-xs text-cloudo-text pointer-events-none whitespace-nowrap"
              style={{
                left: `${xPct(peakIdx)}%`,
                top: `${yPct(maxValue)}%`,
                transform: `${anchorTransform(
                  xPct(peakIdx),
                )} translateY(-100%)`,
              }}
            >
              Peak {maxValue.toLocaleString()}
            </span>
          )}

          {hover !== null && (
            <>
              <span
                className="absolute w-3 h-3 rounded-full bg-cloudo-accent border-2 border-cloudo-panel -translate-x-1/2 -translate-y-1/2 pointer-events-none"
                style={{
                  left: `${xPct(hover)}%`,
                  top: `${yPct(entries[hover][1])}%`,
                }}
              />
              <div
                role="status"
                className="absolute top-0 pointer-events-none bg-cloudo-panel-2 border border-cloudo-border px-3 py-2 whitespace-nowrap z-10 shadow-lg"
                style={{
                  left: `${xPct(hover)}%`,
                  transform: anchorTransform(xPct(hover)),
                  marginLeft: xPct(hover) < 12 ? 8 : xPct(hover) > 88 ? -8 : 0,
                }}
              >
                <p className="text-xs text-cloudo-muted">{entries[hover][0]}</p>
                <p className="flex items-center gap-2 mt-1">
                  <span
                    className="inline-block w-3 h-0.5"
                    style={{ background: "var(--color-cloudo-accent)" }}
                  />
                  <span className="text-base font-bold tabular-nums">
                    {entries[hover][1].toLocaleString()}
                  </span>
                  <span className="text-xs text-cloudo-muted">executions</span>
                </p>
              </div>
            </>
          )}
        </div>

        {/* X axis */}
        <div className="relative h-5 mx-2 mt-2 text-xs text-cloudo-muted">
          {xLabels.map(({ k, i }) => (
            <span
              key={k}
              className="absolute whitespace-nowrap"
              style={{
                left: `${xPct(i)}%`,
                transform: anchorTransform(xPct(i)),
              }}
            >
              {hourlyLabel(k)}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}

// "2026-05-04" -> "May 4"; hourly keys pass through.
function hourlyLabel(key: string): string {
  if (key.includes(":")) return key;
  const d = new Date(`${key}T00:00:00Z`);
  if (isNaN(d.getTime())) return key;
  return d.toLocaleDateString("en", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

function SegmentedBar({
  segments,
  total,
}: {
  segments: { status: string; value: number }[];
  total: number;
}) {
  if (total === 0 || segments.length === 0) {
    return <EmptyState text="No status data" />;
  }
  const summary = segments
    .map(
      (s) =>
        `${s.status}: ${s.value.toLocaleString()} (${(
          (s.value / total) *
          100
        ).toFixed(1)}%)`,
    )
    .join(", ");

  return (
    <div className="space-y-5">
      <div role="img" aria-label={summary} className="flex gap-[2px] h-7">
        {segments
          .filter((s) => s.value > 0)
          .map((s) => {
            const share = (s.value / total) * 100;
            return (
              <div
                key={s.status}
                tabIndex={0}
                className="group relative h-full rounded-[4px] outline-none transition-[filter] hover:brightness-110 focus-visible:brightness-110 focus-visible:ring-1 focus-visible:ring-cloudo-text"
                style={{
                  flex: `${s.value} 1 0`,
                  minWidth: 2,
                  backgroundColor: statusVar(s.status),
                }}
              >
                {share >= 12 && (
                  <span className="absolute inset-y-0 left-2 flex items-center text-xs font-bold text-cloudo-dark pointer-events-none">
                    {share.toFixed(0)}%
                  </span>
                )}
                <div
                  role="tooltip"
                  className="hidden group-hover:block group-focus-visible:block absolute bottom-full left-0 mb-2 z-10 bg-cloudo-panel-2 border border-cloudo-border px-3 py-2 whitespace-nowrap pointer-events-none"
                >
                  <p className="text-base font-bold tabular-nums text-cloudo-text">
                    {s.value.toLocaleString()}
                    <span className="text-xs font-normal text-cloudo-muted ml-2">
                      {share.toFixed(1)}%
                    </span>
                  </p>
                  <p className="text-xs text-cloudo-muted">{s.status}</p>
                </div>
              </div>
            );
          })}
      </div>

      {/* Legend: names only, in block order */}
      <ul className="flex flex-wrap gap-x-5 gap-y-2">
        {segments.map((s) => (
          <li key={s.status} className="flex items-center gap-2 text-xs">
            <span
              className="w-3 h-3 rounded-[2px] shrink-0"
              style={{ backgroundColor: statusVar(s.status) }}
            />
            <StatusIcon status={s.status} className="w-3.5 h-3.5" />
            <span className="text-cloudo-text">{s.status}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

interface RankedRow {
  key: string;
  name: string;
  ratio: number;
  value: string;
  tip: string;
  extra?: ReactNode;
}

function RankedBars({ rows, empty }: { rows: RankedRow[]; empty: string }) {
  if (rows.length === 0) return <EmptyState text={empty} />;
  return (
    <ol className="space-y-3">
      {rows.map((r) => (
        <li
          key={r.key}
          tabIndex={0}
          className="group relative grid grid-cols-[minmax(0,10rem)_minmax(0,1fr)_auto] items-center gap-3 outline-none focus-visible:ring-1 focus-visible:ring-cloudo-accent"
        >
          <span className="truncate text-sm" title={r.name}>
            {r.name}
          </span>
          <div className="h-6 flex items-center bg-cloudo-border/20">
            <div
              className="h-3 rounded-r-[4px] bg-cloudo-accent transition-[filter] group-hover:brightness-125 group-focus-visible:brightness-125"
              style={{ width: `${Math.max(r.ratio * 100, 1)}%` }}
            />
          </div>
          <span className="flex items-center gap-3 justify-end min-w-[5.5rem]">
            <span className="text-sm font-bold tabular-nums">{r.value}</span>
            {r.extra}
          </span>
          <div
            role="tooltip"
            className="hidden group-hover:block group-focus-visible:block absolute -top-9 left-[10.75rem] z-10 bg-cloudo-panel-2 border border-cloudo-border px-3 py-1.5 text-xs whitespace-nowrap pointer-events-none"
          >
            {r.tip}
          </div>
        </li>
      ))}
    </ol>
  );
}
