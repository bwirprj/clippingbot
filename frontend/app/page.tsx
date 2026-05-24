"use client";

import {
  Check,
  Clock3,
  Copy,
  Download,
  ExternalLink,
  ListChecks,
  Loader2,
  Play,
  RefreshCcw,
  Scissors,
  Send,
  Terminal,
  Trash2,
  X
} from "lucide-react";
import { FormEvent, useEffect, useMemo, useState } from "react";
import {
  API_BASE_URL,
  ActivityLogEvent,
  Clip,
  Job,
  StorageUsage,
  approveClip,
  batchRenderClips,
  createJob,
  exportUrl,
  formatBytes,
  formatTime,
  getLogs,
  getStorageUsage,
  deleteJob,
  listClips,
  listJobs,
  rejectClip,
  resetMediaStorage,
  restartBot,
  rerenderClip,
  restoreJob
} from "@/lib/api";

const activeJobStatuses = new Set(["queued", "downloading", "downloaded", "analyzing"]);
const activeClipStatuses = new Set(["render_queued", "rendering"]);
const completedRenderStatuses = new Set(["rendered", "delivered", "render_failed"]);
const metricLabels = {
  hook_strength: "Hook",
  emotional_intensity: "Emotion",
  retention_tension: "Retention",
  story_momentum: "Story",
  controversy_score: "Controversy",
  relatability: "Relatability",
  information_density: "Density",
  quoteability: "Quote"
} as const;
const riskFlagLabels = {
  needs_context: "Needs context",
  weak_opening: "Weak opening",
  excessive_filler: "Filler risk",
  repetitive: "Repetitive",
  sensitive_claim: "Sensitive claim"
} as const;

export default function DashboardPage() {
  const [youtubeUrl, setYoutubeUrl] = useState("");
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [showDeletedJobs, setShowDeletedJobs] = useState(false);
  const [clips, setClips] = useState<Clip[]>([]);
  const [logs, setLogs] = useState<ActivityLogEvent[]>([]);
  const [storage, setStorage] = useState<StorageUsage | null>(null);
  const [isSubmitting, setSubmitting] = useState(false);
  const [isResetting, setResetting] = useState(false);
  const [isRestarting, setRestarting] = useState(false);
  const [isBatchRendering, setBatchRendering] = useState(false);
  const [isRefreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selectedClipIds, setSelectedClipIds] = useState<Set<string>>(() => new Set());

  const selectedJob = useMemo(
    () => jobs.find((job) => job.id === selectedJobId) ?? jobs[0] ?? null,
    [jobs, selectedJobId]
  );
  const renderableCandidateIds = useMemo(() => {
    if (!selectedJob || selectedJob.deleted_at || !selectedJob.raw_video_path || !selectedJob.subtitle_path) {
      return [];
    }
    return clips.filter((clip) => clip.status === "candidate").map((clip) => clip.id);
  }, [clips, selectedJob]);
  const selectedRenderableIds = useMemo(
    () => renderableCandidateIds.filter((clipId) => selectedClipIds.has(clipId)),
    [renderableCandidateIds, selectedClipIds]
  );
  const renderQueueItems = useMemo(() => buildRenderQueueItems(jobs, logs), [jobs, logs]);
  const allRenderableSelected =
    renderableCandidateIds.length > 0 && selectedRenderableIds.length === renderableCandidateIds.length;

  async function refreshAll(
    nextJobId: string | null | undefined = selectedJob?.id ?? selectedJobId,
    deletedMode = showDeletedJobs
  ) {
    setRefreshing(true);
    try {
      const [nextJobs, nextStorage, nextLogs] = await Promise.all([
        listJobs({ deleted: deletedMode }),
        getStorageUsage(),
        getLogs(240)
      ]);
      setJobs(nextJobs);
      setStorage(nextStorage);
      setLogs(nextLogs.events);
      const jobId = nextJobs.some((job) => job.id === nextJobId) ? nextJobId : nextJobs[0]?.id ?? null;
      setSelectedJobId(jobId);
      if (jobId) {
        setClips(await listClips(jobId));
      } else {
        setClips([]);
      }
      setError(null);
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Unable to refresh dashboard");
    } finally {
      setRefreshing(false);
    }
  }

  useEffect(() => {
    void refreshAll();
    const interval = window.setInterval(() => {
      void refreshAll();
    }, 5000);
    return () => window.clearInterval(interval);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    setSelectedClipIds((current) => {
      const allowed = new Set(renderableCandidateIds);
      const next = new Set([...current].filter((clipId) => allowed.has(clipId)));
      return next.size === current.size ? current : next;
    });
  }, [renderableCandidateIds]);

  async function submitJob(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!youtubeUrl.trim()) return;
    setSubmitting(true);
    try {
      const job = await createJob(youtubeUrl.trim());
      setYoutubeUrl("");
      setNotice(null);
      await refreshAll(job.id);
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Unable to create job");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleApprove(clipId: string) {
    await approveClip(clipId);
    await refreshAll(selectedJob?.id ?? undefined);
  }

  function handleToggleClipSelection(clipId: string, checked: boolean) {
    setSelectedClipIds((current) => {
      const next = new Set(current);
      if (checked) {
        next.add(clipId);
      } else {
        next.delete(clipId);
      }
      return next;
    });
  }

  function handleSelectAllRenderable() {
    setSelectedClipIds((current) => {
      const next = new Set(current);
      const allSelected = renderableCandidateIds.every((clipId) => next.has(clipId));
      if (allSelected) {
        renderableCandidateIds.forEach((clipId) => next.delete(clipId));
      } else {
        renderableCandidateIds.forEach((clipId) => next.add(clipId));
      }
      return next;
    });
  }

  async function handleBatchRender() {
    if (!selectedRenderableIds.length) return;
    setBatchRendering(true);
    try {
      const result = await batchRenderClips(selectedRenderableIds);
      setSelectedClipIds(new Set());
      setError(null);
      setNotice(
        result.skipped.length
          ? `Queued ${result.queued.length} clip. Skipped ${result.skipped.length}.`
          : `Queued ${result.queued.length} clip for render.`
      );
      await refreshAll(selectedJob?.id ?? undefined);
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Unable to queue selected clips");
    } finally {
      setBatchRendering(false);
    }
  }

  async function handleReject(clipId: string) {
    await rejectClip(clipId);
    await refreshAll(selectedJob?.id ?? undefined);
  }

  async function handleRerender(clipId: string) {
    try {
      await rerenderClip(clipId);
      setNotice(null);
      await refreshAll(selectedJob?.id ?? undefined);
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Unable to queue re-render");
    }
  }

  async function handleResetMedia() {
    const confirmed = window.confirm(
      "Reset media storage now? This permanently deletes all raw, temp, and final rendered files. Existing jobs will need to be submitted again."
    );
    if (!confirmed) return;
    setResetting(true);
    try {
      const result = await resetMediaStorage();
      setError(null);
      setNotice(
        `Media reset complete. Deleted raw:${result.raw_deleted}, temp:${result.temp_deleted}, final:${result.final_deleted}.`
      );
      await refreshAll(null);
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Unable to reset media storage");
    } finally {
      setResetting(false);
    }
  }

  async function handleRestartBot() {
    const confirmed = window.confirm(
      "Restart backend and workers now? Running jobs may be interrupted, so use this after updates and before submitting again."
    );
    if (!confirmed) return;
    setRestarting(true);
    try {
      await restartBot();
      setError(null);
      setNotice("Restart requested. Give the backend a few seconds, then continue submitting jobs.");
      window.setTimeout(() => {
        setRestarting(false);
        void refreshAll(selectedJob?.id ?? undefined);
      }, 4000);
    } catch (nextError) {
      setRestarting(false);
      setError(nextError instanceof Error ? nextError.message : "Unable to restart bot");
    }
  }

  async function handleDeleteJob(job: Job) {
    const confirmed = window.confirm(
      `Delete "${job.title ?? job.youtube_url}" and permanently remove its raw, temp, and rendered files?`
    );
    if (!confirmed) return;
    await deleteJob(job.id);
    await refreshAll(job.id);
  }

  async function handleRestoreJob(job: Job) {
    await restoreJob(job.id);
    setShowDeletedJobs(false);
    await refreshAll(job.id, false);
  }

  return (
    <main className="min-h-dvh overflow-x-hidden px-3 py-4 md:px-6 lg:px-8 lg:py-6">
      <div className="mx-auto flex w-full max-w-[1800px] flex-col gap-5">
        <header className="flex flex-col gap-4 border-b border-border pb-6 xl:flex-row xl:items-end xl:justify-between">
          <div>
            <div className="flex items-center gap-2 text-sm font-medium text-muted-foreground">
              <Scissors className="h-4 w-4 text-accent" aria-hidden />
              Local clipping workstation
            </div>
            <h1 className="mt-2 text-2xl font-semibold md:text-3xl">AI Viral Video Clipper</h1>
          </div>
          <form onSubmit={submitJob} className="flex w-full flex-col gap-2 sm:flex-row xl:max-w-6xl">
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void handleResetMedia()}
                disabled={isResetting || isSubmitting || isRestarting}
                title="Permanently delete raw, temp, and final media files"
                className="inline-flex h-11 min-w-11 items-center justify-center gap-2 rounded-md border border-danger/30 px-3 text-sm font-semibold text-danger transition hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {isResetting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trash2 className="h-4 w-4" />}
                <span className="hidden md:inline">Reset</span>
              </button>
              <button
                type="button"
                onClick={() => void handleRestartBot()}
                disabled={isRestarting || isResetting}
                title="Restart backend and workers"
                className="inline-flex h-11 min-w-11 items-center justify-center gap-2 rounded-md border border-border px-3 text-sm font-semibold text-foreground transition hover:bg-muted disabled:cursor-not-allowed disabled:opacity-60"
              >
                <RefreshCcw className={`h-4 w-4 ${isRestarting ? "animate-spin" : ""}`} />
                <span className="hidden md:inline">Restart</span>
              </button>
            </div>
            <input
              value={youtubeUrl}
              onChange={(event) => setYoutubeUrl(event.target.value)}
              placeholder="https://youtube.com/watch?v=..."
              className="h-11 min-w-0 flex-1 rounded-md border border-border bg-panel px-3 text-sm outline-none ring-accent/30 transition focus:ring-4"
            />
            <button
              type="submit"
              disabled={isSubmitting}
              className="inline-flex h-11 items-center justify-center gap-2 rounded-md bg-accent px-4 text-sm font-semibold text-accent-foreground transition hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {isSubmitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
              Submit
            </button>
          </form>
        </header>

        {error ? (
          <div className="rounded-md border border-danger/40 bg-red-50 px-4 py-3 text-sm text-danger">
            {error}
          </div>
        ) : null}
        {notice ? (
          <div className="rounded-md border border-green-200 bg-green-50 px-4 py-3 text-sm text-success">
            {notice}
          </div>
        ) : null}

        <section className="grid gap-5 xl:grid-cols-[360px_minmax(0,1fr)]">
          <aside className="grid content-start gap-5">
            <div className="rounded-lg border border-border bg-panel p-4 shadow-panel">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-sm font-semibold uppercase text-muted-foreground">Jobs</h2>
                <div className="flex flex-wrap items-center justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setShowDeletedJobs(false);
                      void refreshAll(null, false);
                    }}
                    className={`h-8 rounded-md border px-3 text-xs font-semibold transition ${
                      !showDeletedJobs ? "border-accent bg-teal-50 text-accent" : "border-border text-muted-foreground hover:bg-muted"
                    }`}
                  >
                    Active
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setShowDeletedJobs(true);
                      setSelectedJobId(null);
                      void refreshAll(null, true);
                    }}
                    className={`h-8 rounded-md border px-3 text-xs font-semibold transition ${
                      showDeletedJobs ? "border-accent bg-teal-50 text-accent" : "border-border text-muted-foreground hover:bg-muted"
                    }`}
                  >
                    Deleted
                  </button>
                  <button
                    type="button"
                    onClick={() => void refreshAll()}
                    className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-border text-muted-foreground transition hover:bg-muted"
                    title="Refresh"
                  >
                    <RefreshCcw className={`h-4 w-4 ${isRefreshing ? "animate-spin" : ""}`} />
                  </button>
                </div>
              </div>
              <div className="flex max-h-[520px] flex-col gap-2 overflow-auto pr-1">
                {jobs.length ? (
                  jobs.map((job) => (
                    <div
                      key={job.id}
                      className={`rounded-md border p-3 text-left transition ${
                        selectedJob?.id === job.id
                          ? "border-accent bg-teal-50"
                          : "border-border bg-white hover:bg-muted"
                      }`}
                    >
                      <div className="flex items-start gap-2">
                        <button type="button" onClick={() => void refreshAll(job.id)} className="min-w-0 flex-1 text-left">
                          <div className="flex items-start justify-between gap-3">
                            <p className="line-clamp-2 text-sm font-medium">{job.title ?? job.youtube_url}</p>
                            <StatusBadge status={job.status} />
                          </div>
                          <p className="mt-2 truncate text-xs text-muted-foreground">{job.youtube_url}</p>
                        </button>
                        {showDeletedJobs ? (
                          <button
                            type="button"
                            onClick={() => void handleRestoreJob(job)}
                            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border text-muted-foreground transition hover:bg-muted"
                            title="Restore job"
                          >
                            <RefreshCcw className="h-4 w-4" />
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => void handleDeleteJob(job)}
                            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border text-muted-foreground transition hover:border-danger/40 hover:bg-red-50 hover:text-danger"
                            title="Delete job and purge media files"
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        )}
                      </div>
                    </div>
                  ))
                ) : (
                  <p className="rounded-md bg-muted px-3 py-8 text-center text-sm text-muted-foreground">
                    {showDeletedJobs ? "No deleted jobs." : "No jobs yet."}
                  </p>
                )}
              </div>
            </div>

            <div className="rounded-lg border border-border bg-panel p-4 shadow-panel">
              <h2 className="text-sm font-semibold uppercase text-muted-foreground">Storage</h2>
              <div className="mt-4 grid grid-cols-2 gap-2 text-sm">
                <StorageCell label="Raw" value={storage?.raw_bytes} />
                <StorageCell label="Temp" value={storage?.temp_bytes} />
                <StorageCell label="Final" value={storage?.final_bytes} />
                <StorageCell label="Logs" value={storage?.logs_bytes} />
              </div>
              <div className="mt-3 rounded-md bg-muted px-3 py-2 text-sm">
                <span className="text-muted-foreground">Total </span>
                <span className="font-semibold">{formatBytes(storage?.total_bytes ?? 0)}</span>
              </div>
            </div>
          </aside>

          <section className="min-w-0 rounded-lg border border-border bg-panel shadow-panel">
            <div className="flex flex-col gap-3 border-b border-border p-5 md:flex-row md:items-center md:justify-between">
              <div className="min-w-0">
                <h2 className="truncate text-lg font-semibold">{selectedJob?.title ?? "Clip candidates"}</h2>
                <p className="mt-1 truncate text-sm text-muted-foreground">
                  {selectedJob ? selectedJob.youtube_url : "Submit a YouTube URL to start a local clipping job."}
                </p>
              </div>
              {selectedJob ? <StatusBadge status={selectedJob.status} large /> : null}
            </div>

            {selectedJob?.error_message ? (
              <div className="border-b border-danger/30 bg-red-50 px-4 py-3 text-sm text-danger">
                {selectedJob.error_message}
              </div>
            ) : null}

            <div className="p-4 sm:p-5">
              {selectedJob && activeJobStatuses.has(selectedJob.status) ? (
                <div className="mb-4 flex items-center gap-3 rounded-md border border-border bg-muted px-4 py-3 text-sm text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin text-accent" />
                  Processing pipeline is running.
                </div>
              ) : null}

              {clips.length > 0 && !selectedJob?.deleted_at ? (
                <div className="mb-5 flex flex-col gap-3 rounded-md border border-border bg-white px-4 py-4 sm:flex-row sm:items-center sm:justify-between">
                  <div className="flex items-center gap-3 text-sm">
                    <button
                      type="button"
                      onClick={handleSelectAllRenderable}
                      disabled={!renderableCandidateIds.length || isBatchRendering}
                      className="inline-flex h-9 items-center justify-center rounded-md border border-border px-3 font-semibold text-foreground transition hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {allRenderableSelected ? "Clear selected" : "Select candidates"}
                    </button>
                    <span className="text-muted-foreground">
                      {selectedRenderableIds.length} / {renderableCandidateIds.length} selected
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleBatchRender()}
                    disabled={!selectedRenderableIds.length || isBatchRendering}
                    className="inline-flex h-9 items-center justify-center gap-2 rounded-md bg-accent px-3 text-sm font-semibold text-accent-foreground transition hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {isBatchRendering ? <Loader2 className="h-4 w-4 animate-spin" /> : <ListChecks className="h-4 w-4" />}
                    Render selected
                  </button>
                </div>
              ) : null}

              <div className="grid gap-4">
                {clips.length ? (
                  clips.map((clip) => (
                    <ClipCandidateCard
                      key={clip.id}
                      clip={clip}
                      readOnly={Boolean(selectedJob?.deleted_at)}
                      hasRenderableSource={Boolean(selectedJob?.raw_video_path && selectedJob.subtitle_path)}
                      canSelect={renderableCandidateIds.includes(clip.id)}
                      isSelected={selectedClipIds.has(clip.id)}
                      onSelectChange={(checked) => handleToggleClipSelection(clip.id, checked)}
                      onApprove={() => void handleApprove(clip.id)}
                      onReject={() => void handleReject(clip.id)}
                      onRerender={() => void handleRerender(clip.id)}
                    />
                  ))
                ) : (
                  <div className="rounded-md bg-muted px-4 py-16 text-center text-sm text-muted-foreground">
                    {selectedJob ? "Clip candidates will appear here after analysis." : "No active job selected."}
                  </div>
                )}
              </div>
            </div>
          </section>
        </section>

        <RenderQueuePanel items={renderQueueItems} isRefreshing={isRefreshing} />

        <ActivityLogPanel logs={logs} isRefreshing={isRefreshing} />

        <footer className="flex flex-col gap-2 border-t border-border pt-4 text-xs text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
          <span>API: {API_BASE_URL}</span>
          <span>Render queue should run with concurrency 1.</span>
        </footer>
      </div>
    </main>
  );
}

type RenderQueueItem = {
  clip: Clip;
  job: Job;
  progressFromLogs?: number;
};

function RenderQueuePanel({ items, isRefreshing }: { items: RenderQueueItem[]; isRefreshing: boolean }) {
  return (
    <section className="rounded-lg border border-border bg-panel shadow-panel">
      <div className="flex flex-col gap-2 border-b border-border p-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-2">
          <ListChecks className="h-4 w-4 text-accent" />
          <h2 className="text-sm font-semibold uppercase text-muted-foreground">Render Queue</h2>
        </div>
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          {isRefreshing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
          Polling every 5s
        </div>
      </div>
      <div className="max-h-56 overflow-auto p-3">
        {items.length ? (
          <div className="grid gap-2">
            {items.map((item, index) => {
              const progress = renderProgressPercent(item.clip, item.progressFromLogs);
              return (
                <div
                  key={`${item.clip.id}-${item.clip.updated_at}`}
                  className="grid gap-3 rounded-md border border-border bg-white px-3 py-3 md:grid-cols-[44px_minmax(0,1fr)_132px_180px] md:items-center"
                >
                  <div className="flex h-8 w-8 items-center justify-center rounded-md bg-muted text-sm font-semibold text-muted-foreground">
                    {index + 1}
                  </div>
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold">{item.clip.title}</p>
                    <p className="mt-1 truncate text-xs text-muted-foreground">
                      {item.job.title ?? item.job.youtube_url} · clip:{shortId(item.clip.id)}
                    </p>
                  </div>
                  <StatusBadge status={item.clip.status} />
                  <div className="min-w-0">
                    <div className="flex items-center justify-between gap-2 text-xs font-semibold text-muted-foreground">
                      <span>{renderProgressLabel(item.clip.status)}</span>
                      <span>{progress}%</span>
                    </div>
                    <div className="mt-2 h-2 overflow-hidden rounded-full bg-muted">
                      <div
                        className={`h-full rounded-full transition-all ${
                          item.clip.status === "render_failed" ? "bg-danger" : "bg-accent"
                        }`}
                        style={{ width: `${progress}%` }}
                      />
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <p className="rounded-md bg-muted px-3 py-8 text-center text-sm text-muted-foreground">
            No render queue yet.
          </p>
        )}
      </div>
    </section>
  );
}

function ActivityLogPanel({ logs, isRefreshing }: { logs: ActivityLogEvent[]; isRefreshing: boolean }) {
  const orderedLogs = [...logs].reverse();

  return (
    <section className="rounded-lg border border-border bg-panel shadow-panel">
      <div className="flex flex-col gap-2 border-b border-border p-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-2">
          <Terminal className="h-4 w-4 text-accent" />
          <h2 className="text-sm font-semibold uppercase text-muted-foreground">Activity Log</h2>
        </div>
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          {isRefreshing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
          Polling every 5s
        </div>
      </div>
      <div className="max-h-64 overflow-auto bg-slate-950 p-3 font-mono text-xs text-slate-100 lg:max-h-40">
        {orderedLogs.length ? (
          <div className="flex flex-col gap-2">
            {orderedLogs.map((log, index) => (
              <div key={`${log.timestamp}-${index}`} className="grid gap-1 rounded-md bg-white/5 px-3 py-2 md:grid-cols-[150px_88px_1fr]">
                <span className="text-slate-400">{formatLogTime(log.timestamp)}</span>
                <span className={logLevelClass(log.level)}>{log.stage ?? log.level}</span>
                <span className="min-w-0 break-words">
                  {log.message}
                  {log.job_id ? <span className="ml-2 text-slate-500">job:{shortId(log.job_id)}</span> : null}
                  {log.clip_id ? <span className="ml-2 text-slate-500">clip:{shortId(log.clip_id)}</span> : null}
                  {Object.keys(log.extra ?? {}).length ? (
                    <span className="ml-2 text-slate-500">{JSON.stringify(log.extra)}</span>
                  ) : null}
                </span>
              </div>
            ))}
          </div>
        ) : (
          <p className="rounded-md bg-white/5 px-3 py-8 text-center text-slate-400">
            No activity events yet. New submit, worker, analysis, and render steps will appear here.
          </p>
        )}
      </div>
    </section>
  );
}

type MetricKey = keyof typeof metricLabels;
type RiskFlagKey = keyof typeof riskFlagLabels;

function buildRenderQueueItems(jobs: Job[], logs: ActivityLogEvent[]): RenderQueueItem[] {
  const progressByClipId = latestRenderProgressByClip(logs);
  const items = jobs.flatMap((job) =>
    job.clips
      .filter((clip) => shouldShowRenderQueueItem(clip))
      .map((clip) => ({
        clip,
        job,
        progressFromLogs: progressByClipId.get(clip.id)
      }))
  );
  const activeItems = items
    .filter((item) => activeClipStatuses.has(item.clip.status))
    .sort((a, b) => renderQueuedTime(a.clip) - renderQueuedTime(b.clip));
  const completedItems = items
    .filter((item) => completedRenderStatuses.has(item.clip.status))
    .sort((a, b) => renderCompletedTime(b.clip) - renderCompletedTime(a.clip))
    .slice(0, 6);
  return [...activeItems, ...completedItems].slice(0, Math.max(activeItems.length, 12));
}

function latestRenderProgressByClip(logs: ActivityLogEvent[]) {
  const progressByClipId = new Map<string, number>();
  for (const log of logs) {
    if (log.stage !== "render" || !log.clip_id) continue;
    const rawPercent = log.extra?.percent;
    const percent =
      typeof rawPercent === "number"
        ? rawPercent
        : typeof rawPercent === "string"
          ? Number.parseInt(rawPercent, 10)
          : Number.NaN;
    if (Number.isFinite(percent)) {
      progressByClipId.set(log.clip_id, clampPercent(percent));
    }
  }
  return progressByClipId;
}

function shouldShowRenderQueueItem(clip: Clip) {
  if (activeClipStatuses.has(clip.status)) return true;
  return completedRenderStatuses.has(clip.status) && Boolean(clip.render_queued_at || clip.render_completed_at || clip.render_progress);
}

function renderQueuedTime(clip: Clip) {
  return dateValue(clip.render_queued_at ?? clip.updated_at ?? clip.created_at);
}

function renderCompletedTime(clip: Clip) {
  return dateValue(clip.render_completed_at ?? clip.updated_at ?? clip.created_at);
}

function dateValue(value: string) {
  const parsed = new Date(value).getTime();
  return Number.isFinite(parsed) ? parsed : 0;
}

function renderProgressPercent(clip: Clip, progressFromLogs?: number) {
  if (clip.status === "rendered" || clip.status === "delivered") return 100;
  const progress = Math.max(clampPercent(clip.render_progress ?? 0), progressFromLogs ?? 0);
  if (clip.status === "rendering") return Math.max(1, progress);
  return progress;
}

function renderProgressLabel(status: string) {
  if (status === "render_queued") return "Queued";
  if (status === "rendering") return "Rendering";
  if (status === "render_failed") return "Failed";
  if (status === "delivered") return "Delivered";
  return "Completed";
}

function clampPercent(value: number) {
  return Math.max(0, Math.min(100, Math.round(value)));
}

function getTopMetrics(clip: Clip): [MetricKey, number][] {
  const metrics = clip.metrics ?? {
    hook_strength: clip.hook_strength ?? 0,
    emotional_intensity: clip.emotional_intensity ?? 0,
    retention_tension: clip.retention_tension ?? 0,
    story_momentum: clip.story_momentum ?? 0,
    controversy_score: clip.controversy_score ?? 0,
    relatability: clip.relatability ?? 0,
    information_density: clip.information_density ?? 0,
    quoteability: clip.quoteability ?? 0
  };

  return (Object.keys(metricLabels) as MetricKey[])
    .map((key) => [key, metrics[key] ?? 0] as [MetricKey, number])
    .filter(([, value]) => value > 0)
    .sort((a, b) => b[1] - a[1]);
}

function getActiveRiskFlags(clip: Clip): RiskFlagKey[] {
  const flags = clip.risk_flags ?? {};
  return (Object.keys(riskFlagLabels) as RiskFlagKey[]).filter((key) => Boolean(flags[key]));
}

function getEvidenceSnippets(clip: Clip): [string, string][] {
  const evidence = clip.evidence ?? {};
  return [
    ["Hook", evidence.hook],
    ["Retention", evidence.retention],
    ["Emotion", evidence.emotion],
    ["Quote", evidence.quote]
  ].filter((item): item is [string, string] => Boolean(item[1]));
}

function ClipCandidateCard({
  clip,
  readOnly,
  hasRenderableSource,
  canSelect,
  isSelected,
  onSelectChange,
  onApprove,
  onReject,
  onRerender
}: {
  clip: Clip;
  readOnly?: boolean;
  hasRenderableSource: boolean;
  canSelect?: boolean;
  isSelected?: boolean;
  onSelectChange?: (checked: boolean) => void;
  onApprove: () => void;
  onReject: () => void;
  onRerender: () => void;
}) {
  const canApprove = clip.status === "candidate" && !readOnly && hasRenderableSource;
  const canReject = clip.status === "candidate" && !readOnly;
  const isRendering = activeClipStatuses.has(clip.status);
  const canDownload = clip.status === "rendered" || clip.status === "delivered";
  const canRerender =
    !readOnly &&
    hasRenderableSource &&
    ["rendered", "delivered", "render_failed", "expired"].includes(clip.status);
  const topMetrics = getTopMetrics(clip).slice(0, 3);
  const activeRiskFlags = getActiveRiskFlags(clip);
  const evidenceSnippets = getEvidenceSnippets(clip).slice(0, 2);

  return (
    <article className="rounded-lg border border-border bg-white p-5 shadow-panel">
      <div className="grid gap-5 lg:grid-cols-[104px_minmax(0,1fr)_176px]">
        <div className="flex w-full max-w-24 flex-col gap-2">
          {canSelect ? (
            <label className="inline-flex h-9 items-center justify-center gap-2 rounded-md border border-border bg-white px-2 text-xs font-semibold text-muted-foreground">
              <input
                type="checkbox"
                checked={Boolean(isSelected)}
                onChange={(event) => onSelectChange?.(event.target.checked)}
                className="h-4 w-4 accent-teal-700"
              />
              Queue
            </label>
          ) : null}
          <div className="flex h-24 flex-col items-center justify-center rounded-md bg-muted">
            <span className="text-xs font-semibold uppercase text-muted-foreground">Score</span>
            <span className="text-3xl font-semibold text-accent">{clip.virality_score}</span>
          </div>
        </div>

        <div className="min-w-0">
          <div className="flex flex-col gap-2 md:flex-row md:items-center">
            <h3 className="text-lg font-semibold">{clip.title}</h3>
            <StatusBadge status={clip.status} />
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
            <span className="inline-flex items-center gap-1">
              <Clock3 className="h-4 w-4" />
              {formatTime(clip.start_time)} - {formatTime(clip.end_time)}
            </span>
            <span>{Math.round(clip.end_time - clip.start_time)}s</span>
            {clip.telegram_sent ? (
              <span className="inline-flex items-center gap-1 text-success">
                <Send className="h-4 w-4" />
                Telegram sent
              </span>
            ) : null}
          </div>
          <p className="mt-4 text-sm leading-6 text-foreground">{clip.reason}</p>
          {topMetrics.length ? (
            <div className="mt-3 grid gap-2 sm:grid-cols-3">
              {topMetrics.map(([key, value]) => (
                <div key={key} className="min-w-0 rounded-md border border-border px-3 py-2">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="truncate font-medium text-muted-foreground">{metricLabels[key]}</span>
                    <span className="font-semibold text-foreground">{value}</span>
                  </div>
                  <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted">
                    <div className="h-full rounded-full bg-accent" style={{ width: `${Math.max(0, Math.min(value, 100))}%` }} />
                  </div>
                </div>
              ))}
            </div>
          ) : null}
          {activeRiskFlags.length ? (
            <div className="mt-3 flex flex-wrap gap-2">
              {activeRiskFlags.map((flag) => (
                <span
                  key={flag}
                  className="rounded-full border border-warning/30 bg-amber-50 px-2.5 py-1 text-xs font-medium text-warning"
                >
                  {riskFlagLabels[flag]}
                </span>
              ))}
            </div>
          ) : null}
          {evidenceSnippets.length ? (
            <div className="mt-3 space-y-1 text-xs text-muted-foreground">
              {evidenceSnippets.map(([label, text]) => (
                <p key={label}>
                  <span className="font-semibold text-foreground">{label}:</span> {text}
                </p>
              ))}
            </div>
          ) : null}
          {clip.transcript_preview ? (
            <p className="mt-3 rounded-md bg-muted px-3 py-2 text-sm leading-6 text-muted-foreground">
              {clip.transcript_preview}
            </p>
          ) : null}
          <SocialCopyPanel clip={clip} />
          {clip.error_message ? (
            <p className="mt-3 rounded-md border border-danger/30 bg-red-50 px-3 py-2 text-sm text-danger">
              {clip.error_message}
            </p>
          ) : null}
          {canDownload ? (
            <video
              key={`${clip.id}-${clip.updated_at}`}
              controls
              className="mt-4 aspect-[9/16] max-h-[min(420px,48dvh)] w-full max-w-[min(240px,100%)] rounded-md border border-border bg-black"
              src={exportUrl(clip.id, clip.updated_at)}
            />
          ) : null}
        </div>

        <div className="flex flex-row gap-2 lg:flex-col">
          <button
            type="button"
            disabled={!canApprove}
            onClick={onApprove}
            title={hasRenderableSource ? "Approve and queue render" : "Raw video or subtitle has expired"}
            className="inline-flex h-10 min-w-10 items-center justify-center gap-2 rounded-md bg-accent px-3 text-sm font-semibold text-accent-foreground transition hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isRendering ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
            <span className="hidden sm:inline">Approve</span>
          </button>
          <button
            type="button"
            disabled={!canReject}
            onClick={onReject}
            title="Reject candidate"
            className="inline-flex h-10 min-w-10 items-center justify-center gap-2 rounded-md border border-border px-3 text-sm font-semibold text-muted-foreground transition hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
          >
            <X className="h-4 w-4" />
            <span className="hidden sm:inline">Reject</span>
          </button>
          {canDownload ? (
            <a
              href={exportUrl(clip.id, clip.updated_at)}
              className="inline-flex h-10 min-w-10 items-center justify-center gap-2 rounded-md border border-border px-3 text-sm font-semibold text-foreground transition hover:bg-muted"
              title="Download MP4"
            >
              <Download className="h-4 w-4" />
              <span className="hidden sm:inline">Download</span>
            </a>
          ) : null}
          {canDownload || clip.status === "render_failed" || clip.status === "expired" ? (
            <button
              type="button"
              disabled={!canRerender}
              onClick={onRerender}
              title={hasRenderableSource ? "Queue a fresh render" : "Raw video or subtitle has expired"}
              className="inline-flex h-10 min-w-10 items-center justify-center gap-2 rounded-md border border-border px-3 text-sm font-semibold text-foreground transition hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
            >
              <RefreshCcw className="h-4 w-4" />
              <span className="hidden sm:inline">Re-render</span>
            </button>
          ) : null}
        </div>
      </div>
    </article>
  );
}

function SocialCopyPanel({ clip }: { clip: Clip }) {
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const socialCopy = clip.social_copy;
  if (!socialCopy) return null;

  const tiktokText = [socialCopy.tiktok_caption, socialCopy.tiktok_hashtags.join(" ")].filter(Boolean).join("\n\n");
  const youtubeText = [
    socialCopy.youtube_shorts_title,
    socialCopy.youtube_shorts_description,
    socialCopy.youtube_hashtags.join(" ")
  ]
    .filter(Boolean)
    .join("\n\n");

  async function copyText(key: string, text: string) {
    await navigator.clipboard.writeText(text);
    setCopiedKey(key);
    window.setTimeout(() => setCopiedKey(null), 1200);
  }

  return (
    <div className="mt-4 rounded-md border border-border bg-slate-50 p-3">
      <div className="grid gap-3 xl:grid-cols-2">
        <SocialPlatformCopy
          label="TikTok"
          caption={socialCopy.tiktok_caption}
          hashtags={socialCopy.tiktok_hashtags}
          copied={copiedKey === "tiktok"}
          onCopy={() => void copyText("tiktok", tiktokText)}
        />
        <SocialPlatformCopy
          label="YouTube Shorts"
          caption={socialCopy.youtube_shorts_title}
          description={socialCopy.youtube_shorts_description}
          hashtags={socialCopy.youtube_hashtags}
          copied={copiedKey === "youtube"}
          onCopy={() => void copyText("youtube", youtubeText)}
        />
      </div>
      {socialCopy.seo_keywords.length ? (
        <div className="mt-3 flex flex-wrap gap-2 border-t border-border pt-3">
          {socialCopy.seo_keywords.slice(0, 8).map((keyword) => (
            <span key={keyword} className="rounded-md bg-white px-2 py-1 text-xs font-medium text-muted-foreground">
              {keyword}
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function SocialPlatformCopy({
  label,
  caption,
  description,
  hashtags,
  copied,
  onCopy
}: {
  label: string;
  caption: string;
  description?: string;
  hashtags: string[];
  copied: boolean;
  onCopy: () => void;
}) {
  return (
    <div className="min-w-0 rounded-md border border-border bg-white p-3">
      <div className="flex items-center justify-between gap-3">
        <h4 className="text-xs font-semibold uppercase text-muted-foreground">{label}</h4>
        <button
          type="button"
          onClick={onCopy}
          className="inline-flex h-8 items-center justify-center gap-2 rounded-md border border-border px-2.5 text-xs font-semibold text-foreground transition hover:bg-muted"
          title={`Copy ${label} caption and hashtags`}
        >
          <Copy className="h-3.5 w-3.5" />
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <p className="mt-2 text-sm leading-6 text-foreground">{caption}</p>
      {description ? <p className="mt-2 text-xs leading-5 text-muted-foreground">{description}</p> : null}
      <div className="mt-3 flex flex-wrap gap-2">
        {hashtags.map((hashtag) => (
          <span key={hashtag} className="rounded-full bg-teal-50 px-2.5 py-1 text-xs font-semibold text-accent">
            {hashtag}
          </span>
        ))}
      </div>
    </div>
  );
}

function StatusBadge({ status, large = false }: { status: string; large?: boolean }) {
  const styles = statusStyles(status);
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1 rounded-md border px-2 py-1 font-medium ${styles} ${
        large ? "text-sm" : "text-xs"
      }`}
    >
      {statusIcon(status)}
      {status.replaceAll("_", " ")}
    </span>
  );
}

function StorageCell({ label, value }: { label: string; value: number | undefined }) {
  return (
    <div className="rounded-md border border-border px-3 py-2">
      <p className="text-xs uppercase text-muted-foreground">{label}</p>
      <p className="mt-1 font-semibold">{formatBytes(value ?? 0)}</p>
    </div>
  );
}

function statusStyles(status: string) {
  if (["awaiting_review", "candidate", "rendered", "delivered"].includes(status)) {
    return "border-green-200 bg-green-50 text-success";
  }
  if (["queued", "downloading", "downloaded", "analyzing", "render_queued", "rendering"].includes(status)) {
    return "border-amber-200 bg-amber-50 text-warning";
  }
  if (["failed", "render_failed", "expired", "deleted"].includes(status)) {
    return "border-red-200 bg-red-50 text-danger";
  }
  return "border-border bg-muted text-muted-foreground";
}

function statusIcon(status: string) {
  if (["queued", "downloading", "downloaded", "analyzing", "render_queued", "rendering"].includes(status)) {
    return <Loader2 className="h-3.5 w-3.5 animate-spin" />;
  }
  if (["awaiting_review", "candidate", "rendered", "delivered"].includes(status)) {
    return <Check className="h-3.5 w-3.5" />;
  }
  if (["rejected", "failed", "render_failed", "expired", "deleted"].includes(status)) {
    return <Trash2 className="h-3.5 w-3.5" />;
  }
  return <ExternalLink className="h-3.5 w-3.5" />;
}

function formatLogTime(timestamp: string) {
  return new Intl.DateTimeFormat("id-ID", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit"
  }).format(new Date(timestamp));
}

function logLevelClass(level: string) {
  if (level === "error") return "font-semibold text-red-300";
  if (level === "warning") return "font-semibold text-amber-300";
  return "font-semibold text-teal-300";
}

function shortId(id: string) {
  return id.slice(0, 8);
}
