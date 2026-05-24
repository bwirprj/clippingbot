export const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type JobStatus =
  | "queued"
  | "downloading"
  | "downloaded"
  | "analyzing"
  | "awaiting_review"
  | "failed"
  | "deleted";

export type ClipStatus =
  | "candidate"
  | "rejected"
  | "render_queued"
  | "rendering"
  | "rendered"
  | "delivered"
  | "render_failed"
  | "expired";

export type ViralityMetrics = {
  hook_strength: number;
  emotional_intensity: number;
  retention_tension: number;
  story_momentum: number;
  controversy_score: number;
  relatability: number;
  information_density: number;
  quoteability: number;
};

export type MetricEvidence = {
  hook?: string | null;
  emotion?: string | null;
  retention?: string | null;
  story?: string | null;
  controversy?: string | null;
  relatability?: string | null;
  density?: string | null;
  quote?: string | null;
};

export type CandidateRiskFlags = {
  needs_context?: boolean;
  weak_opening?: boolean;
  excessive_filler?: boolean;
  repetitive?: boolean;
  sensitive_claim?: boolean;
};

export type SocialCopy = {
  tiktok_caption: string;
  youtube_shorts_title: string;
  youtube_shorts_description: string;
  tiktok_hashtags: string[];
  youtube_hashtags: string[];
  seo_keywords: string[];
};

export type Clip = {
  id: string;
  job_id: string;
  start_time: number;
  end_time: number;
  duration: number;
  virality_score: number;
  hook_strength: number;
  emotional_intensity: number;
  retention_tension: number;
  story_momentum: number;
  controversy_score: number;
  relatability: number;
  information_density: number;
  quoteability: number;
  metrics: ViralityMetrics;
  evidence: MetricEvidence;
  risk_flags: CandidateRiskFlags;
  social_copy: SocialCopy;
  scoring_version: string | null;
  source_window_id: string | null;
  title: string;
  reason: string;
  transcript_preview: string | null;
  approved: boolean;
  status: ClipStatus;
  render_progress: number;
  render_queued_at: string | null;
  render_started_at: string | null;
  render_completed_at: string | null;
  final_video_path: string | null;
  telegram_sent: boolean;
  error_message: string | null;
  created_at: string;
  updated_at: string;
};

export type Job = {
  id: string;
  youtube_url: string;
  title: string | null;
  status: JobStatus;
  raw_video_path: string | null;
  subtitle_path: string | null;
  error_message: string | null;
  deleted_at: string | null;
  status_before_delete: string | null;
  created_at: string;
  updated_at: string;
  clips: Clip[];
};

export type StorageUsage = {
  raw_bytes: number;
  temp_bytes: number;
  final_bytes: number;
  logs_bytes: number;
  total_bytes: number;
};

export type SystemActionResult = {
  ok: boolean;
  message: string;
  raw_deleted: number;
  temp_deleted: number;
  final_deleted: number;
  scheduled: boolean;
};

export type ActivityLogEvent = {
  timestamp: string;
  level: "debug" | "info" | "warning" | "error" | string;
  stage: string | null;
  job_id: string | null;
  clip_id: string | null;
  message: string;
  extra: Record<string, unknown>;
};

export type ClipBatchRenderResult = {
  queued: Clip[];
  skipped: { id: string; reason: string }[];
};

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options?.headers ?? {})
    }
  });

  if (!response.ok) {
    const body = await response.text();
    throw new Error(body || response.statusText);
  }

  return response.json() as Promise<T>;
}

export function createJob(youtubeUrl: string) {
  return request<Job>("/api/jobs", {
    method: "POST",
    body: JSON.stringify({ youtube_url: youtubeUrl })
  });
}

export function listJobs(options: { deleted?: boolean } = {}) {
  const query = options.deleted ? "?only_deleted=true" : "";
  return request<Job[]>(`/api/jobs${query}`);
}

export function deleteJob(jobId: string) {
  return request<Job>(`/api/jobs/${jobId}`, { method: "DELETE" });
}

export function restoreJob(jobId: string) {
  return request<Job>(`/api/jobs/${jobId}/restore`, { method: "POST" });
}

export function listClips(jobId: string) {
  return request<Clip[]>(`/api/clips/${jobId}`);
}

export function approveClip(clipId: string) {
  return request<Clip>(`/api/clips/${clipId}/approve`, { method: "POST" });
}

export function batchRenderClips(clipIds: string[]) {
  return request<ClipBatchRenderResult>("/api/clips/batch-render", {
    method: "POST",
    body: JSON.stringify({ clip_ids: clipIds })
  });
}

export function rejectClip(clipId: string) {
  return request<Clip>(`/api/clips/${clipId}/reject`, { method: "POST" });
}

export function rerenderClip(clipId: string) {
  return request<Clip>(`/api/clips/${clipId}/rerender`, { method: "POST" });
}

export function getStorageUsage() {
  return request<StorageUsage>("/api/storage/usage");
}

export function resetMediaStorage() {
  return request<SystemActionResult>("/api/system/reset", { method: "POST" });
}

export function restartBot() {
  return request<SystemActionResult>("/api/system/restart", { method: "POST" });
}

export function getLogs(limit = 200) {
  return request<{ events: ActivityLogEvent[] }>(`/api/logs?limit=${limit}`);
}

export function exportUrl(clipId: string, cacheKey?: string | null) {
  const version = cacheKey ? `?v=${encodeURIComponent(cacheKey)}` : "";
  return `${API_BASE_URL}/api/export/${clipId}${version}`;
}

export function formatBytes(bytes: number) {
  if (bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / 1024 ** index).toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
}

export function formatTime(seconds: number) {
  const minutes = Math.floor(seconds / 60);
  const remaining = Math.floor(seconds % 60);
  return `${minutes}:${remaining.toString().padStart(2, "0")}`;
}
