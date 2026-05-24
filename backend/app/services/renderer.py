import json
import os
import shutil
import subprocess
import sys
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable

from app.config import PROJECT_ROOT, get_settings
from app.services.activity_log import log_event
from app.services.face_tracker import CropPlan, CropSegment, FaceLayoutPlan, face_layout_plan_from_dict
from app.services.storage import clip_final_dir, clip_temp_dir
from app.services.subtitle_parser import SubtitleChunk
from app.services.subtitle_renderer import (
    CaptionOverlayTrack,
    write_ass_subtitles,
    write_png_subtitles,
    write_srt_subtitles,
)


settings = get_settings()


def render_vertical_clip(
    clip_id: str,
    job_id: str,
    source_video: Path,
    subtitle_chunks: list[SubtitleChunk],
    start_time: float,
    end_time: float,
) -> Path:
    temp_dir = clip_temp_dir(clip_id)
    final_dir = clip_final_dir(clip_id)
    temp_dir.mkdir(parents=True, exist_ok=True)
    final_dir.mkdir(parents=True, exist_ok=True)

    extracted_clip = temp_dir / "source_clip.mp4"
    caption_dir = temp_dir / "captions"
    ass_sidecar = final_dir / "captions.ass"
    srt_sidecar = final_dir / "captions.srt"
    output_file = final_dir / "final.mp4"
    rendering_file = final_dir / "final.rendering.mp4"
    rendering_file.unlink(missing_ok=True)
    progress = RenderProgressLogger(job_id=job_id, clip_id=clip_id)

    progress.emit(0, "starting")
    log_event("Extracting approved clip with ffmpeg", stage="render", clip_id=clip_id)
    extract_clip(source_video, extracted_clip, start_time, end_time)
    progress.emit(10, "clip_extracted")
    layout_plan = build_render_layout_plan(extracted_clip, job_id, clip_id)
    progress.emit(20, "layout_ready")

    log_event("Writing editable ASS/SRT subtitle sidecars", stage="render", clip_id=clip_id)
    write_ass_subtitles(subtitle_chunks, start_time, end_time, ass_sidecar)
    write_srt_subtitles(subtitle_chunks, start_time, end_time, srt_sidecar)
    progress.emit(30, "subtitles_ready")

    subtitle_filter = ffmpeg_subtitle_filter()
    if subtitle_filter:
        log_event(
            "Burning ASS subtitles and exporting 9:16 MP4",
            stage="render",
            clip_id=clip_id,
            extra={"filter": subtitle_filter, "ass": str(ass_sidecar)},
        )
        try:
            burn_vertical_video_with_ass(
                extracted_clip,
                ass_sidecar,
                rendering_file,
                layout_plan,
                subtitle_filter,
                progress,
                end_time - start_time,
            )
            progress.emit(95, "finalizing")
            rendering_file.replace(output_file)
            return output_file
        except RuntimeError as exc:
            if layout_plan and layout_plan.is_split:
                rendering_file.unlink(missing_ok=True)
                fallback_plan = layout_plan.stable_fallback()
                log_event(
                    f"Split layout ASS render failed, retrying {fallback_plan.layout}: {exc}",
                    level="warning",
                    stage="render",
                    job_id=job_id,
                    clip_id=clip_id,
                    extra={"fallback_layout": fallback_plan.layout},
                )
                try:
                    burn_vertical_video_with_ass(
                        extracted_clip,
                        ass_sidecar,
                        rendering_file,
                        fallback_plan,
                        subtitle_filter,
                        progress,
                        end_time - start_time,
                    )
                    progress.emit(95, "finalizing")
                    rendering_file.replace(output_file)
                    return output_file
                except RuntimeError as fallback_exc:
                    rendering_file.unlink(missing_ok=True)
                    layout_plan = fallback_plan
                    log_event(
                        f"ASS subtitle render failed after layout fallback, falling back to PNG overlay: {fallback_exc}",
                        level="warning",
                        stage="render",
                        job_id=job_id,
                        clip_id=clip_id,
                    )
            else:
                rendering_file.unlink(missing_ok=True)
                log_event(
                    f"ASS subtitle render failed, falling back to PNG overlay: {exc}",
                    level="warning",
                    stage="render",
                    job_id=job_id,
                    clip_id=clip_id,
                )
    else:
        log_event(
            "ffmpeg subtitle/libass filter unavailable; falling back to PNG subtitle overlay",
            level="warning",
            stage="render",
            clip_id=clip_id,
        )

    log_event("Writing PNG subtitle fallback overlays", stage="render", clip_id=clip_id)
    caption_track = write_png_subtitles(subtitle_chunks, start_time, end_time, caption_dir)
    log_event(
        "PNG subtitle fallback track ready",
        stage="render",
        clip_id=clip_id,
        extra={"overlays": caption_track.overlay_count},
    )
    log_event("Burning PNG subtitle fallback and exporting 9:16 MP4", stage="render", clip_id=clip_id)
    try:
        burn_vertical_video_with_png(extracted_clip, caption_track, rendering_file, layout_plan, progress, end_time - start_time)
    except RuntimeError as exc:
        if layout_plan and layout_plan.is_split:
            rendering_file.unlink(missing_ok=True)
            fallback_plan = layout_plan.stable_fallback()
            log_event(
                f"Split layout PNG render failed, retrying {fallback_plan.layout}: {exc}",
                level="warning",
                stage="render",
                job_id=job_id,
                clip_id=clip_id,
                extra={"fallback_layout": fallback_plan.layout},
            )
            burn_vertical_video_with_png(
                extracted_clip,
                caption_track,
                rendering_file,
                fallback_plan,
                progress,
                end_time - start_time,
            )
        else:
            raise
    progress.emit(95, "finalizing")
    rendering_file.replace(output_file)
    return output_file


def extract_clip(source_video: Path, output_path: Path, start_time: float, end_time: float) -> None:
    duration = max(0.1, end_time - start_time)
    command = [
        ffmpeg_executable(),
        "-y",
        "-ss",
        f"{start_time:.3f}",
        "-t",
        f"{duration:.3f}",
        "-i",
        str(source_video),
        "-c",
        "copy",
        str(output_path),
    ]
    run_ffmpeg(command)


def build_render_layout_plan(source_clip: Path, job_id: str, clip_id: str) -> FaceLayoutPlan | None:
    layout_mode = normalized_face_layout_mode()
    if layout_mode == "off":
        log_event("Face layout disabled; using stable ffmpeg center crop", stage="render", job_id=job_id, clip_id=clip_id)
        return None

    try:
        log_event(
            "Running isolated face layout detection",
            stage="render",
            job_id=job_id,
            clip_id=clip_id,
            extra={
                "mode": layout_mode,
                "split_min_seconds": settings.face_split_min_seconds,
                "split_min_ratio": settings.face_split_min_ratio,
                "sample_interval_seconds": settings.face_sample_interval_seconds,
                "sampling": "ffmpeg_timestamp",
                "face_scan_ffmpeg": face_scan_ffmpeg_executable(),
                "timeout_seconds": settings.face_detection_timeout_seconds,
                "max_samples": settings.face_detection_max_samples,
                "motion_switch_confirmation_samples": settings.face_motion_switch_confirmation_samples,
            },
        )
        plan = build_face_layout_plan_isolated(
            source_clip,
            layout_mode=layout_mode,
            split_pane_aspect_ratio=settings.output_width / (settings.output_height / 2),
            min_dual_face_seconds=settings.face_split_min_seconds,
            min_dual_face_ratio=settings.face_split_min_ratio,
            sample_interval_seconds=settings.face_sample_interval_seconds,
            max_samples=settings.face_detection_max_samples,
            ffmpeg_path=face_scan_ffmpeg_executable(),
            motion_min_zoom=settings.face_motion_min_zoom,
            motion_max_zoom=settings.face_motion_max_zoom,
            motion_target_face_height_ratio=settings.face_motion_target_face_height_ratio,
            motion_target_y_ratio=settings.face_motion_target_y_ratio,
            motion_smoothing=settings.face_motion_smoothing,
            motion_switch_confirmation_samples=settings.face_motion_switch_confirmation_samples,
        )
        log_event(
            "Face layout plan ready",
            stage="render",
            job_id=job_id,
            clip_id=clip_id,
            extra=layout_plan_log(plan),
        )
        return plan
    except Exception as exc:
        log_event(
            f"Face layout detection failed; falling back to stable center crop: {exc}",
            level="warning",
            stage="render",
            job_id=job_id,
            clip_id=clip_id,
        )
        return None


def build_face_layout_plan_isolated(
    source_clip: Path,
    *,
    layout_mode: str,
    split_pane_aspect_ratio: float,
    min_dual_face_seconds: float,
    min_dual_face_ratio: float,
    sample_interval_seconds: float,
    max_samples: int,
    ffmpeg_path: str,
    motion_min_zoom: float,
    motion_max_zoom: float,
    motion_target_face_height_ratio: float,
    motion_target_y_ratio: float,
    motion_smoothing: float,
    motion_switch_confirmation_samples: int,
) -> FaceLayoutPlan:
    script = """
import json
import sys
from pathlib import Path

from app.services.face_tracker import build_face_layout_plan, face_layout_plan_to_dict

plan = build_face_layout_plan(
    Path(sys.argv[1]),
    layout_mode=sys.argv[2],
    split_pane_aspect_ratio=float(sys.argv[3]),
    min_dual_face_seconds=float(sys.argv[4]),
    min_dual_face_ratio=float(sys.argv[5]),
    sample_interval_seconds=float(sys.argv[6]),
    max_samples=int(sys.argv[7]),
    ffmpeg_path=sys.argv[8],
    motion_min_zoom=float(sys.argv[9]),
    motion_max_zoom=float(sys.argv[10]),
    motion_target_face_height_ratio=float(sys.argv[11]),
    motion_target_y_ratio=float(sys.argv[12]),
    motion_smoothing=float(sys.argv[13]),
    motion_switch_confirmation_samples=int(sys.argv[14]),
)
print(json.dumps(face_layout_plan_to_dict(plan)))
""".strip()
    env = os.environ.copy()
    backend_path = str(PROJECT_ROOT / "backend")
    env["PYTHONPATH"] = f"{backend_path}:{env['PYTHONPATH']}" if env.get("PYTHONPATH") else backend_path
    try:
        process = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(source_clip),
                layout_mode,
                str(split_pane_aspect_ratio),
                str(min_dual_face_seconds),
                str(min_dual_face_ratio),
                str(sample_interval_seconds),
                str(max_samples),
                ffmpeg_path,
                str(motion_min_zoom),
                str(motion_max_zoom),
                str(motion_target_face_height_ratio),
                str(motion_target_y_ratio),
                str(motion_smoothing),
                str(motion_switch_confirmation_samples),
            ],
            cwd=PROJECT_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=settings.face_detection_timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Face detection timed out after {settings.face_detection_timeout_seconds}s") from exc
    if process.returncode != 0:
        raise RuntimeError(
            "Face detection subprocess failed with exit code {code}\nSTDOUT:\n{stdout}\nSTDERR:\n{stderr}".format(
                code=process.returncode,
                stdout=process.stdout[-1000:],
                stderr=process.stderr[-2000:],
            )
        )
    lines = [line for line in process.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("Face detection subprocess returned no layout data")
    try:
        return face_layout_plan_from_dict(json.loads(lines[-1]))
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"Face detection returned invalid layout data: {lines[-1][:500]}") from exc


def normalized_face_layout_mode() -> str:
    mode = settings.face_layout_mode.strip().lower()
    if mode in {"off", "none", "disabled", "false", "0"}:
        if settings.enable_face_tracking:
            return "single"
        return "off"
    if mode in {"single", "single_face", "face"}:
        return "single"
    if mode in {"auto", "auto_split", "split"}:
        return "auto_split"
    if mode in {"motion", "motion_center", "face_motion"}:
        return "motion_center"
    log_event(
        f"Unknown FACE_LAYOUT_MODE={settings.face_layout_mode!r}; using stable center crop",
        level="warning",
        stage="render",
    )
    return "off"


def layout_plan_log(plan: FaceLayoutPlan) -> dict[str, object]:
    data: dict[str, object] = {
        "layout": plan.layout,
        "face_detected": plan.face_detected,
        "sampled_frames": plan.sampled_frames,
        "dual_face_frames": plan.dual_face_frames,
        "dual_face_seconds": round(plan.dual_face_seconds, 2),
        "dual_face_ratio": round(plan.dual_face_ratio, 3),
        "reason": plan.reason,
    }
    if plan.crop:
        data["crop"] = crop_log(plan.crop)
    if plan.top_crop:
        data["top_crop"] = crop_log(plan.top_crop)
    if plan.bottom_crop:
        data["bottom_crop"] = crop_log(plan.bottom_crop)
    if plan.split_segments:
        data["split_segments"] = [
            {"start": round(segment.start, 2), "end": round(segment.end, 2)}
            for segment in plan.split_segments
        ]
    if plan.motion_segments:
        data["motion_segments"] = {
            "count": len(plan.motion_segments),
            "first": motion_segment_log(plan.motion_segments[0]),
            "last": motion_segment_log(plan.motion_segments[-1]),
        }
    return data


def crop_log(crop: CropPlan) -> list[int]:
    return [crop.crop_x, crop.crop_y, crop.crop_width, crop.crop_height]


def motion_segment_log(segment: CropSegment) -> dict[str, object]:
    return {
        "start": round(segment.start, 2),
        "end": round(segment.end, 2),
        "crop": crop_log(segment.crop),
    }


def burn_vertical_video_with_ass(
    source_clip: Path,
    ass_path: Path,
    output_file: Path,
    layout_plan: FaceLayoutPlan | None,
    subtitle_filter: str,
    progress: "RenderProgressLogger",
    duration: float,
) -> None:
    if layout_plan and layout_plan.is_motion:
        base_filter = motion_base_video_filter(layout_plan, settings.output_width, settings.output_height, "base")
        if layout_plan.is_split:
            split_filter = split_video_filter(layout_plan, settings.output_width, settings.output_height // 2)
            filter_complex = (
                f"{base_filter};"
                f"{split_filter};"
                "[top][bottom]vstack=inputs=2,setsar=1[split];"
                f"[base][split]overlay=0:0:enable='{split_enable_expression(layout_plan)}'[mixed];"
                f"[mixed]{build_ass_filter(subtitle_filter, ass_path)},setsar=1,format=yuv420p[vout]"
            )
        else:
            filter_complex = (
                f"{base_filter};"
                f"[base]{build_ass_filter(subtitle_filter, ass_path)},setsar=1,format=yuv420p[vout]"
            )
        command = [
            ffmpeg_executable(),
            "-y",
            *ffmpeg_hwaccel_args(),
            "-i",
            str(source_clip),
            *filter_complex_args(filter_complex, output_file),
            "-map",
            "[vout]",
            "-map",
            "0:a?",
            *render_output_args(output_file),
        ]
        run_render_command(command, progress, duration)
        return

    if layout_plan and layout_plan.is_split:
        split_filter = split_video_filter(layout_plan, settings.output_width, settings.output_height // 2)
        base_filter = base_video_filter(layout_plan.crop, settings.output_width, settings.output_height, "base")
        filter_complex = (
            f"{base_filter};"
            f"{split_filter};"
            "[top][bottom]vstack=inputs=2,setsar=1[split];"
            f"[base][split]overlay=0:0:enable='{split_enable_expression(layout_plan)}',"
            f"{build_ass_filter(subtitle_filter, ass_path)},"
            "setsar=1,format=yuv420p[vout]"
        )
        command = [
            ffmpeg_executable(),
            "-y",
            *ffmpeg_hwaccel_args(),
            "-i",
            str(source_clip),
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "0:a?",
            *render_output_args(output_file),
        ]
        run_render_command(command, progress, duration)
        return

    crop_plan = layout_plan.crop if layout_plan and layout_plan.crop else None
    if crop_plan is None:
        video_filter = (
            f"scale={settings.output_width}:{settings.output_height}:force_original_aspect_ratio=increase,"
            f"crop={settings.output_width}:{settings.output_height},"
            f"fps={settings.output_fps},"
            f"{build_ass_filter(subtitle_filter, ass_path)},"
            "setsar=1,format=yuv420p"
        )
    else:
        video_filter = (
            f"crop={crop_plan.crop_width}:{crop_plan.crop_height}:{crop_plan.crop_x}:{crop_plan.crop_y},"
            f"scale={settings.output_width}:{settings.output_height},"
            f"fps={settings.output_fps},"
            f"{build_ass_filter(subtitle_filter, ass_path)},"
            "setsar=1,format=yuv420p"
        )
    command = [
        ffmpeg_executable(),
        "-y",
        *ffmpeg_hwaccel_args(),
        "-i",
        str(source_clip),
        "-vf",
        video_filter,
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        *render_output_args(output_file),
    ]
    run_render_command(command, progress, duration)


def burn_vertical_video_with_png(
    source_clip: Path,
    caption_track: CaptionOverlayTrack,
    output_file: Path,
    layout_plan: FaceLayoutPlan | None,
    progress: "RenderProgressLogger",
    duration: float,
) -> None:
    if layout_plan and layout_plan.is_motion:
        base_filter = motion_base_video_filter(layout_plan, settings.output_width, settings.output_height, "base")
        if layout_plan.is_split:
            split_filter = split_video_filter(layout_plan, settings.output_width, settings.output_height // 2)
            mixed_filter = (
                f"{base_filter};"
                f"{split_filter};"
                "[top][bottom]vstack=inputs=2,setsar=1[split];"
                f"[base][split]overlay=0:0:enable='{split_enable_expression(layout_plan)}'[mixed]"
            )
        else:
            mixed_filter = f"{base_filter};[base]null[mixed]"
        filter_complex = (
            f"{mixed_filter};"
            f"[mixed][1:v]overlay=0:{settings.output_height - caption_track.height}:format=auto:shortest=1,"
            "format=yuv420p[vout]"
        )
        hwaccel_args = []
        if settings.ffmpeg_hwaccel and settings.ffmpeg_hwaccel.lower() != "none":
            hwaccel_args = ["-hwaccel", settings.ffmpeg_hwaccel]
        command = [
            ffmpeg_executable(),
            "-y",
            *hwaccel_args,
            "-i",
            str(source_clip),
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(caption_track.playlist_path),
            *filter_complex_args(filter_complex, output_file),
            "-map",
            "[vout]",
            "-map",
            "0:a?",
            *render_output_args(output_file),
        ]
        run_render_command(command, progress, duration)
        return

    if layout_plan and layout_plan.is_split:
        base_filter = base_video_filter(layout_plan.crop, settings.output_width, settings.output_height, "base")
        split_filter = split_video_filter(layout_plan, settings.output_width, settings.output_height // 2)
        filter_complex = (
            f"{base_filter};"
            f"{split_filter};"
            "[top][bottom]vstack=inputs=2,setsar=1[split];"
            f"[base][split]overlay=0:0:enable='{split_enable_expression(layout_plan)}'[mixed];"
            f"[mixed][1:v]overlay=0:{settings.output_height - caption_track.height}:format=auto:shortest=1,"
            "format=yuv420p[vout]"
        )
        hwaccel_args = []
        if settings.ffmpeg_hwaccel and settings.ffmpeg_hwaccel.lower() != "none":
            hwaccel_args = ["-hwaccel", settings.ffmpeg_hwaccel]
        command = [
            ffmpeg_executable(),
            "-y",
            *hwaccel_args,
            "-i",
            str(source_clip),
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(caption_track.playlist_path),
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "0:a?",
            *render_output_args(output_file),
        ]
        run_render_command(command, progress, duration)
        return

    crop_plan = layout_plan.crop if layout_plan and layout_plan.crop else None
    if crop_plan is None:
        base_filter = (
            f"scale={settings.output_width}:{settings.output_height}:force_original_aspect_ratio=increase,"
            f"crop={settings.output_width}:{settings.output_height},"
            f"fps={settings.output_fps}"
        )
    else:
        base_filter = (
            f"crop={crop_plan.crop_width}:{crop_plan.crop_height}:{crop_plan.crop_x}:{crop_plan.crop_y},"
            f"scale={settings.output_width}:{settings.output_height},"
            f"fps={settings.output_fps}"
        )
    overlay_y = settings.output_height - caption_track.height
    filter_complex = (
        f"[0:v]{base_filter},setsar=1[base];"
        f"[base][1:v]overlay=0:{overlay_y}:format=auto:shortest=1,format=yuv420p[vout]"
    )
    hwaccel_args = []
    if settings.ffmpeg_hwaccel and settings.ffmpeg_hwaccel.lower() != "none":
        hwaccel_args = ["-hwaccel", settings.ffmpeg_hwaccel]
    command = [
        ffmpeg_executable(),
        "-y",
        *hwaccel_args,
        "-i",
        str(source_clip),
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(caption_track.playlist_path),
        "-filter_complex",
        filter_complex,
        "-map",
        "[vout]",
        "-map",
        "0:a?",
        *render_output_args(output_file),
    ]
    run_render_command(command, progress, duration)


def base_video_filter(crop_plan: CropPlan | None, output_width: int, output_height: int, label: str) -> str:
    if crop_plan is None:
        filter_body = (
            "setpts=PTS-STARTPTS,"
            f"scale={output_width}:{output_height}:force_original_aspect_ratio=increase,"
            f"crop={output_width}:{output_height},"
            f"fps={settings.output_fps},setsar=1"
        )
    else:
        filter_body = (
            "setpts=PTS-STARTPTS,"
            f"{crop_filter(crop_plan)},"
            f"scale={output_width}:{output_height},"
            f"fps={settings.output_fps},setsar=1"
        )
    return f"[0:v]{filter_body}[{label}]"


def motion_base_video_filter(plan: FaceLayoutPlan, output_width: int, output_height: int, label: str) -> str:
    segments = [segment for segment in plan.motion_segments or [] if segment.end > segment.start]
    if not segments:
        return base_video_filter(plan.crop, output_width, output_height, label)
    crop_width, crop_height = smooth_motion_crop_size(plan, segments, output_width / output_height)
    keyframes = motion_crop_keyframes(segments, crop_width, crop_height)
    x_expression = motion_axis_expression(keyframes, axis=0)
    y_expression = motion_axis_expression(keyframes, axis=1)
    return (
        "[0:v]setpts=PTS-STARTPTS,"
        f"crop={crop_width}:{crop_height}:x='{x_expression}':y='{y_expression}',"
        f"scale={output_width}:{output_height},"
        f"fps={settings.output_fps},setsar=1[{label}]"
    )


def smooth_motion_crop_size(
    plan: FaceLayoutPlan,
    segments: list[CropSegment],
    output_aspect_ratio: float,
) -> tuple[int, int]:
    source_width = plan.source_width
    source_height = plan.source_height
    crops = [segment.crop for segment in segments]
    if plan.crop:
        crops.append(plan.crop)
    crop_height = max(crop.crop_height for crop in crops)
    crop_width = int(crop_height * output_aspect_ratio)
    if crop_width > source_width:
        crop_width = source_width
        crop_height = int(crop_width / output_aspect_ratio)
    if crop_height > source_height:
        crop_height = source_height
        crop_width = int(crop_height * output_aspect_ratio)
    crop_width = max(2, even_int(crop_width))
    crop_height = max(2, even_int(crop_height))
    return crop_width, crop_height


def motion_crop_keyframes(
    segments: list[CropSegment],
    crop_width: int,
    crop_height: int,
) -> list[tuple[float, int, int]]:
    keyframes: list[tuple[float, int, int]] = []
    for segment in segments:
        keyframes.append((segment.start, *fixed_motion_crop_xy(segment.crop, crop_width, crop_height)))
    last = segments[-1]
    keyframes.append((last.end, *fixed_motion_crop_xy(last.crop, crop_width, crop_height)))
    return dedupe_motion_keyframes(keyframes)


def fixed_motion_crop_xy(crop: CropPlan, crop_width: int, crop_height: int) -> tuple[int, int]:
    center_x = crop.crop_x + crop.crop_width / 2
    center_y = crop.crop_y + crop.crop_height / 2
    max_x = max(0, crop.source_width - crop_width)
    max_y = max(0, crop.source_height - crop_height)
    crop_x = clamp_int(int(center_x - crop_width / 2), 0, max_x)
    crop_y = clamp_int(int(center_y - crop_height / 2), 0, max_y)
    return even_int(crop_x), even_int(crop_y)


def dedupe_motion_keyframes(keyframes: list[tuple[float, int, int]]) -> list[tuple[float, int, int]]:
    deduped: list[tuple[float, int, int]] = []
    for timestamp, crop_x, crop_y in keyframes:
        if deduped and timestamp <= deduped[-1][0]:
            deduped[-1] = (timestamp, crop_x, crop_y)
            continue
        deduped.append((timestamp, crop_x, crop_y))
    return deduped or keyframes[:1]


def motion_axis_expression(keyframes: list[tuple[float, int, int]], *, axis: int) -> str:
    if not keyframes:
        return "0"
    value_index = 1 if axis == 0 else 2
    if len(keyframes) == 1:
        return f"{keyframes[0][value_index]:.3f}"
    expression = f"{keyframes[-1][value_index]:.3f}"
    for index in range(len(keyframes) - 2, -1, -1):
        start_time = keyframes[index][0]
        end_time = keyframes[index + 1][0]
        start_value = keyframes[index][value_index]
        end_value = keyframes[index + 1][value_index]
        duration = max(0.001, end_time - start_time)
        interpolated = (
            f"{start_value:.3f}+"
            f"({end_value - start_value:.3f})*"
            f"(t-{start_time:.3f})/{duration:.3f}"
        )
        expression = f"if(lte(t\\,{end_time:.3f})\\,{interpolated}\\,{expression})"
    return expression


def filter_complex_args(filter_complex: str, output_file: Path) -> list[str]:
    if len(filter_complex) < 7000:
        return ["-filter_complex", filter_complex]
    script_path = output_file.with_suffix(output_file.suffix + ".filter_complex.txt")
    script_path.write_text(filter_complex, encoding="utf-8")
    return ["-filter_complex_script", str(script_path)]


def split_enable_expression(plan: FaceLayoutPlan) -> str:
    segments = plan.split_segments or []
    if not segments:
        raise RuntimeError("Dynamic split layout requested without split segments")
    return "+".join(f"between(t\\,{segment.start:.3f}\\,{segment.end:.3f})" for segment in segments)


def split_video_filter(plan: FaceLayoutPlan, output_width: int, pane_height: int) -> str:
    if not plan.top_crop or not plan.bottom_crop:
        raise RuntimeError("Split layout requested without top and bottom crop regions")
    return (
        f"[0:v]setpts=PTS-STARTPTS,{crop_filter(plan.top_crop)},"
        f"scale={output_width}:{pane_height},fps={settings.output_fps},setsar=1[top];"
        f"[0:v]setpts=PTS-STARTPTS,{crop_filter(plan.bottom_crop)},"
        f"scale={output_width}:{pane_height},fps={settings.output_fps},setsar=1[bottom]"
    )


def crop_filter(crop_plan: CropPlan) -> str:
    return f"crop={crop_plan.crop_width}:{crop_plan.crop_height}:{crop_plan.crop_x}:{crop_plan.crop_y}"


def clamp_int(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, value))


def even_int(value: int | float) -> int:
    integer = int(round(value))
    return integer if integer % 2 == 0 else max(0, integer - 1)


def render_output_args(output_file: Path) -> list[str]:
    return [
        "-c:v",
        settings.ffmpeg_encoder,
        "-pix_fmt",
        "yuv420p",
        "-b:v",
        settings.output_video_bitrate,
        "-maxrate",
        "10M",
        "-c:a",
        "aac",
        "-b:a",
        settings.output_audio_bitrate,
        "-shortest",
        "-movflags",
        "+faststart",
        str(output_file),
    ]


def run_render_command(command: list[str], progress: "RenderProgressLogger", duration: float) -> None:
    try:
        run_ffmpeg(command, progress=progress.ffmpeg_progress(duration, start_percent=30, end_percent=95))
    except RuntimeError:
        log_event(
            "Primary render encoder failed, retrying with fallback encoder",
            level="warning",
            stage="render",
            job_id=progress.job_id,
            clip_id=progress.clip_id,
        )
        fallback = command.copy()
        encoder_index = fallback.index(settings.ffmpeg_encoder)
        fallback[encoder_index] = settings.ffmpeg_fallback_encoder
        if "-hwaccel" in fallback:
            hwaccel_index = fallback.index("-hwaccel")
            del fallback[hwaccel_index : hwaccel_index + 2]
        run_ffmpeg(fallback, progress=progress.ffmpeg_progress(duration, start_percent=30, end_percent=95))


class RenderProgressLogger:
    def __init__(self, *, job_id: str, clip_id: str) -> None:
        self.job_id = job_id
        self.clip_id = clip_id
        self.last_bucket = -10
        self.last_emit_at = 0.0

    def emit(self, percent: float, step: str, *, heartbeat: bool = False) -> None:
        bounded = max(0, min(100, int(percent)))
        bucket = 100 if bounded >= 100 else (bounded // 10) * 10
        now = time.monotonic()
        is_repeated_bucket = bucket <= self.last_bucket
        if is_repeated_bucket and not (heartbeat and now - self.last_emit_at >= 20):
            return
        self.last_bucket = max(self.last_bucket, bucket)
        self.last_emit_at = now
        suffix = " heartbeat" if heartbeat and is_repeated_bucket else ""
        log_event(
            f"Render progress {bucket}%{suffix}",
            stage="render",
            job_id=self.job_id,
            clip_id=self.clip_id,
            extra={"percent": bucket, "step": step},
        )
        self.persist_progress(bucket)

    def persist_progress(self, percent: int) -> None:
        try:
            from app import models
            from app.database import session_scope

            with session_scope() as db:
                clip = db.get(models.Clip, self.clip_id)
                if clip and clip.status in {"render_queued", "rendering"}:
                    clip.render_progress = max(clip.render_progress or 0, percent)
        except Exception:
            return

    def ffmpeg_progress(self, duration: float, *, start_percent: int, end_percent: int) -> Callable[[float], None]:
        safe_duration = max(duration, 0.1)
        progress_range = max(0, end_percent - start_percent)

        def update(encoded_seconds: float) -> None:
            ratio = max(0.0, min(1.0, encoded_seconds / safe_duration))
            self.emit(start_percent + progress_range * ratio, "encoding", heartbeat=True)

        return update


def ffmpeg_hwaccel_args() -> list[str]:
    if settings.ffmpeg_hwaccel and settings.ffmpeg_hwaccel.lower() != "none":
        return ["-hwaccel", settings.ffmpeg_hwaccel]
    return []


def build_ass_filter(subtitle_filter: str, ass_path: Path) -> str:
    return f"{subtitle_filter}=filename='{escape_filter_path(ass_path.resolve())}'"


@lru_cache
def ffmpeg_subtitle_filter() -> str | None:
    try:
        process = subprocess.run(
            [ffmpeg_executable(), "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if process.returncode != 0:
        return None
    filters = process.stdout
    if has_ffmpeg_filter(filters, "subtitles"):
        return "subtitles"
    if has_ffmpeg_filter(filters, "ass"):
        return "ass"
    return None


def has_ffmpeg_filter(filters: str, name: str) -> bool:
    for line in filters.splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[1] == name:
            return True
    return False


@lru_cache
def ffmpeg_executable() -> str:
    configured = settings.ffmpeg_bin.strip()
    if configured.lower() == "imageio":
        try:
            import imageio_ffmpeg
        except ImportError as exc:
            raise RuntimeError("imageio-ffmpeg is not installed. Run pip install -r backend/requirements-dev.txt") from exc
        return imageio_ffmpeg.get_ffmpeg_exe()
    return configured or "ffmpeg"


@lru_cache
def face_scan_ffmpeg_executable() -> str:
    configured = settings.ffmpeg_bin.strip()
    if configured.lower() == "imageio":
        return system_ffmpeg_executable() or ffmpeg_executable()
    return configured or system_ffmpeg_executable() or "ffmpeg"


def system_ffmpeg_executable() -> str | None:
    candidates = [
        "/opt/homebrew/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        shutil.which("ffmpeg") or "",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if path.exists() and path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def run_ffmpeg(command: list[str], progress: Callable[[float], None] | None = None) -> None:
    if progress:
        process = run_ffmpeg_with_progress(command, progress)
    else:
        process = subprocess.run(command, capture_output=True, text=True, check=False)
    if process.returncode != 0:
        raise RuntimeError(
            "ffmpeg failed with exit code {code}\nSTDOUT:\n{stdout}\nSTDERR:\n{stderr}".format(
                code=process.returncode,
                stdout=process.stdout[-2000:],
                stderr=process.stderr[-4000:],
            )
        )


def run_ffmpeg_with_progress(command: list[str], progress: Callable[[float], None]) -> subprocess.CompletedProcess:
    progress_command = [command[0], "-progress", "pipe:1", "-nostats", *command[1:]]
    process = subprocess.Popen(
        progress_command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    output_lines: list[str] = []
    assert process.stdout is not None
    for line in process.stdout:
        output_lines.append(line)
        if len(output_lines) > 400:
            del output_lines[:200]
        encoded_seconds = parse_ffmpeg_progress_time(line)
        if encoded_seconds is not None:
            progress(encoded_seconds)

    return subprocess.CompletedProcess(
        args=progress_command,
        returncode=process.wait(),
        stdout="",
        stderr="".join(output_lines),
    )


def parse_ffmpeg_progress_time(line: str) -> float | None:
    key, separator, value = line.strip().partition("=")
    if not separator:
        return None
    if key in {"out_time_us", "out_time_ms"}:
        try:
            return max(0.0, int(value) / 1_000_000)
        except ValueError:
            return None
    if key == "out_time":
        return parse_ffmpeg_timecode(value)
    return None


def parse_ffmpeg_timecode(value: str) -> float | None:
    try:
        hours, minutes, seconds = value.split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except ValueError:
        return None


def escape_filter_path(path: Path) -> str:
    return str(path).replace("\\", "\\\\").replace(":", "\\:").replace("'", r"\'")
