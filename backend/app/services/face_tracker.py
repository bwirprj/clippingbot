from dataclasses import asdict, dataclass
from pathlib import Path
import shutil
import subprocess


@dataclass(frozen=True)
class CropPlan:
    source_width: int
    source_height: int
    crop_x: int
    crop_y: int
    crop_width: int
    crop_height: int
    face_detected: bool


@dataclass(frozen=True)
class FaceDetection:
    center_x: float
    center_y: float
    area: float


@dataclass(frozen=True)
class FaceBox:
    x: float
    y: float
    width: float
    height: float

    @property
    def center_x(self) -> float:
        return self.x + self.width / 2

    @property
    def center_y(self) -> float:
        return self.y + self.height / 2

    @property
    def area(self) -> float:
        return self.width * self.height

    def to_detection(self) -> FaceDetection:
        return FaceDetection(center_x=self.center_x, center_y=self.center_y, area=self.area)


@dataclass(frozen=True)
class SplitSegment:
    start: float
    end: float


@dataclass(frozen=True)
class CropSegment:
    start: float
    end: float
    crop: CropPlan


@dataclass(frozen=True)
class FaceLayoutPlan:
    layout: str
    source_width: int
    source_height: int
    crop: CropPlan | None = None
    top_crop: CropPlan | None = None
    bottom_crop: CropPlan | None = None
    split_segments: list[SplitSegment] | None = None
    motion_segments: list[CropSegment] | None = None
    face_detected: bool = False
    sampled_frames: int = 0
    dual_face_frames: int = 0
    dual_face_seconds: float = 0.0
    dual_face_ratio: float = 0.0
    reason: str = "not_scanned"

    @property
    def is_split(self) -> bool:
        return (
            self.layout == "dynamic_split_two_faces"
            and self.top_crop is not None
            and self.bottom_crop is not None
            and bool(self.split_segments)
        )

    @property
    def is_motion(self) -> bool:
        return bool(self.motion_segments)

    def stable_fallback(self) -> "FaceLayoutPlan":
        if self.crop:
            return FaceLayoutPlan(
                layout="single_face",
                source_width=self.source_width,
                source_height=self.source_height,
                crop=self.crop,
                face_detected=self.face_detected,
                sampled_frames=self.sampled_frames,
                dual_face_frames=self.dual_face_frames,
                dual_face_seconds=self.dual_face_seconds,
                dual_face_ratio=self.dual_face_ratio,
                reason="split_layout_fallback_to_single",
            )
        return FaceLayoutPlan(
            layout="center",
            source_width=self.source_width,
            source_height=self.source_height,
            face_detected=self.face_detected,
            sampled_frames=self.sampled_frames,
            dual_face_frames=self.dual_face_frames,
            dual_face_seconds=self.dual_face_seconds,
            dual_face_ratio=self.dual_face_ratio,
            reason="split_layout_fallback_to_center",
        )


def face_layout_plan_to_dict(plan: FaceLayoutPlan) -> dict:
    return asdict(plan)


def face_layout_plan_from_dict(data: dict) -> FaceLayoutPlan:
    return FaceLayoutPlan(
        layout=str(data["layout"]),
        source_width=int(data["source_width"]),
        source_height=int(data["source_height"]),
        crop=crop_plan_from_dict(data.get("crop")),
        top_crop=crop_plan_from_dict(data.get("top_crop")),
        bottom_crop=crop_plan_from_dict(data.get("bottom_crop")),
        split_segments=[split_segment_from_dict(item) for item in data.get("split_segments") or []],
        motion_segments=[crop_segment_from_dict(item) for item in data.get("motion_segments") or []],
        face_detected=bool(data.get("face_detected", False)),
        sampled_frames=int(data.get("sampled_frames", 0)),
        dual_face_frames=int(data.get("dual_face_frames", 0)),
        dual_face_seconds=float(data.get("dual_face_seconds", 0.0)),
        dual_face_ratio=float(data.get("dual_face_ratio", 0.0)),
        reason=str(data.get("reason", "not_scanned")),
    )


def split_segment_from_dict(data: dict) -> SplitSegment:
    return SplitSegment(start=float(data["start"]), end=float(data["end"]))


def crop_segment_from_dict(data: dict) -> CropSegment:
    crop = crop_plan_from_dict(data.get("crop"))
    if crop is None:
        raise ValueError("Crop segment missing crop")
    return CropSegment(start=float(data["start"]), end=float(data["end"]), crop=crop)


def crop_plan_from_dict(data: dict | None) -> CropPlan | None:
    if not data:
        return None
    return CropPlan(
        source_width=int(data["source_width"]),
        source_height=int(data["source_height"]),
        crop_x=int(data["crop_x"]),
        crop_y=int(data["crop_y"]),
        crop_width=int(data["crop_width"]),
        crop_height=int(data["crop_height"]),
        face_detected=bool(data.get("face_detected", False)),
    )


def build_crop_plan(video_path: Path, output_aspect_ratio: float = 9 / 16) -> CropPlan:
    plan = build_face_layout_plan(video_path, layout_mode="single", output_aspect_ratio=output_aspect_ratio)
    if plan.crop:
        return plan.crop
    return center_crop_plan(plan.source_width, plan.source_height, output_aspect_ratio, face_detected=False)


def build_face_layout_plan(
    video_path: Path,
    *,
    layout_mode: str = "auto_split",
    output_aspect_ratio: float = 9 / 16,
    split_pane_aspect_ratio: float = 1080 / 960,
    min_dual_face_seconds: float = 2.0,
    min_dual_face_ratio: float = 0.08,
    sample_interval_seconds: float = 0.75,
    max_samples: int = 90,
    ffmpeg_path: str = "ffmpeg",
    motion_min_zoom: float = 1.0,
    motion_max_zoom: float = 1.12,
    motion_target_face_height_ratio: float = 0.2,
    motion_target_y_ratio: float = 0.42,
    motion_smoothing: float = 0.35,
    motion_switch_confirmation_samples: int = 4,
) -> FaceLayoutPlan:
    import cv2

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Unable to open video for face tracking: {video_path}")

    source_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    source_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
    if fps <= 0:
        fps = 25.0
    duration = probe_video_duration_seconds(video_path, ffmpeg_path) or (frame_count / fps)
    cap.release()

    if source_width <= 0 or source_height <= 0:
        raise RuntimeError(f"Invalid source dimensions for {video_path}")

    measured_interval, detections_by_sample = sample_face_detections_with_ffmpeg(
        video_path,
        source_width=source_width,
        source_height=source_height,
        requested_interval_seconds=sample_interval_seconds,
        max_samples=max_samples,
        duration_seconds=duration,
        ffmpeg_path=ffmpeg_path,
    )

    return build_layout_from_detections(
        source_width=source_width,
        source_height=source_height,
        detections_by_sample=detections_by_sample,
        layout_mode=layout_mode,
        output_aspect_ratio=output_aspect_ratio,
        split_pane_aspect_ratio=split_pane_aspect_ratio,
        min_dual_face_seconds=min_dual_face_seconds,
        min_dual_face_ratio=min_dual_face_ratio,
        sample_interval_seconds=measured_interval,
        motion_min_zoom=motion_min_zoom,
        motion_max_zoom=motion_max_zoom,
        motion_target_face_height_ratio=motion_target_face_height_ratio,
        motion_target_y_ratio=motion_target_y_ratio,
        motion_smoothing=motion_smoothing,
        motion_switch_confirmation_samples=motion_switch_confirmation_samples,
    )


def probe_video_duration_seconds(video_path: Path, ffmpeg_path: str) -> float | None:
    ffprobe_path = ffprobe_executable_for(ffmpeg_path)
    if not ffprobe_path:
        return None
    process = subprocess.run(
        [
            ffprobe_path,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if process.returncode != 0:
        return None
    try:
        duration = float(process.stdout.strip())
    except ValueError:
        return None
    return duration if duration > 0 else None


def ffprobe_executable_for(ffmpeg_path: str) -> str | None:
    ffmpeg = Path(ffmpeg_path)
    candidates = []
    if ffmpeg.name.startswith("ffmpeg"):
        candidates.append(ffmpeg.with_name("ffprobe"))
    candidates.extend(
        Path(path)
        for path in [
            shutil.which("ffprobe") or "",
            "/opt/homebrew/bin/ffprobe",
            "/usr/local/bin/ffprobe",
        ]
        if path
    )
    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return str(candidate)
    return shutil.which("ffprobe")


def sample_face_detections_with_ffmpeg(
    video_path: Path,
    *,
    source_width: int,
    source_height: int,
    requested_interval_seconds: float,
    max_samples: int,
    duration_seconds: float,
    ffmpeg_path: str,
) -> tuple[float, list[list[FaceDetection]]]:
    import cv2
    import numpy as np

    safe_duration = max(duration_seconds, 0.1)
    requested_interval = max(requested_interval_seconds, 0.1)
    requested_sample_rate = 1 / requested_interval
    max_sample_rate = max_samples / safe_duration if max_samples > 0 else requested_sample_rate
    sample_rate = min(requested_sample_rate, max_sample_rate) if max_sample_rate > 0 else requested_sample_rate
    sample_rate = max(sample_rate, 1 / safe_duration)
    measured_interval = 1 / sample_rate

    scan_width, scan_height = scaled_scan_size(source_width, source_height, max_width=640)
    frame_size = scan_width * scan_height * 3
    command = [
        ffmpeg_path,
        "-v",
        "error",
        "-i",
        str(video_path),
        "-vf",
        f"fps={sample_rate:.6f},scale={scan_width}:{scan_height}",
        "-an",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "pipe:1",
    ]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdout is not None

    detectors = load_face_detectors(cv2)
    mediapipe_detector = load_mediapipe_face_detector()
    detections_by_sample: list[list[FaceDetection]] = []
    scale_x = source_width / scan_width
    scale_y = source_height / scan_height
    min_face_edge = max(32, min(scan_width, scan_height) // 12)

    while True:
        raw_frame = process.stdout.read(frame_size)
        if len(raw_frame) == 0:
            break
        if len(raw_frame) != frame_size:
            process.kill()
            _, stderr = process.communicate()
            raise RuntimeError(f"ffmpeg returned a partial face-scan frame: {stderr.decode(errors='replace')[-1000:]}")
        frame = np.frombuffer(raw_frame, dtype=np.uint8).reshape((scan_height, scan_width, 3))
        detections_by_sample.append(
            detect_faces_in_frame(
                cv2,
                frame,
                detectors,
                mediapipe_detector=mediapipe_detector,
                min_face_edge=min_face_edge,
                scale_x=scale_x,
                scale_y=scale_y,
                source_width=source_width,
                source_height=source_height,
            )
        )

    stderr = process.stderr.read().decode(errors="replace") if process.stderr else ""
    returncode = process.wait()
    if mediapipe_detector is not None:
        mediapipe_detector.close()
    if returncode != 0:
        raise RuntimeError(f"ffmpeg face sampling failed with exit code {returncode}: {stderr[-2000:]}")
    return measured_interval, detections_by_sample


def scaled_scan_size(source_width: int, source_height: int, *, max_width: int) -> tuple[int, int]:
    if source_width <= max_width:
        return even_int(source_width), even_int(source_height)
    scan_width = max(2, even_int(max_width))
    scan_height = max(2, even_int(round(source_height * (scan_width / source_width))))
    return scan_width, scan_height


def load_face_detectors(cv2) -> list[tuple[str, object, bool]]:
    cascade_dir = Path(cv2.data.haarcascades)
    specs = [
        ("frontal_default", "haarcascade_frontalface_default.xml", False),
        ("frontal_alt", "haarcascade_frontalface_alt.xml", False),
        ("frontal_alt2", "haarcascade_frontalface_alt2.xml", False),
        ("profile", "haarcascade_profileface.xml", False),
        ("profile_flipped", "haarcascade_profileface.xml", True),
    ]
    detectors = []
    for name, filename, flipped in specs:
        cascade_path = cascade_dir / filename
        detector = cv2.CascadeClassifier(str(cascade_path))
        if detector.empty():
            raise RuntimeError(f"OpenCV face cascade not available: {cascade_path}")
        detectors.append((name, detector, flipped))
    return detectors


def load_mediapipe_face_detector():
    try:
        import mediapipe as mp
    except ImportError:
        return None
    model_path = Path(__file__).resolve().parents[2] / "models" / "blaze_face_short_range.tflite"
    if not model_path.exists():
        return None
    if hasattr(mp, "solutions"):
        return mp.solutions.face_detection.FaceDetection(model_selection=1, min_detection_confidence=0.65)
    try:
        from mediapipe.tasks import python
        from mediapipe.tasks.python import vision
    except ImportError:
        return None
    options = vision.FaceDetectorOptions(
        base_options=python.BaseOptions(model_asset_path=str(model_path)),
        running_mode=vision.RunningMode.IMAGE,
        min_detection_confidence=0.65,
    )
    return vision.FaceDetector.create_from_options(options)


def detect_faces_in_frame(
    cv2,
    frame,
    detectors: list[tuple[str, object, bool]],
    *,
    mediapipe_detector,
    min_face_edge: int,
    scale_x: float,
    scale_y: float,
    source_width: int,
    source_height: int,
) -> list[FaceDetection]:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    boxes: list[FaceBox] = []

    if mediapipe_detector is not None:
        for box in detect_mediapipe_faces(cv2, mediapipe_detector, frame, scale_x=scale_x, scale_y=scale_y):
            if is_plausible_face_box(box, source_width, source_height):
                add_distinct_box(boxes, box)
        if len(boxes) >= 2:
            return [box.to_detection() for box in sorted(boxes, key=lambda item: item.area, reverse=True)]

    for source_box in detect_haar_faces(
        cv2,
        gray,
        detectors,
        min_face_edge=min_face_edge,
        scale_x=scale_x,
        scale_y=scale_y,
    ):
        if not is_plausible_face_box(source_box, source_width, source_height):
            continue
        if mediapipe_detector is not None and not should_add_haar_fallback_box(
            boxes,
            source_box,
            source_width,
            source_height,
        ):
            continue
        add_distinct_box(boxes, source_box)

    return [box.to_detection() for box in sorted(boxes, key=lambda item: item.area, reverse=True)]


def detect_haar_faces(
    cv2,
    gray,
    detectors: list[tuple[str, object, bool]],
    *,
    min_face_edge: int,
    scale_x: float,
    scale_y: float,
) -> list[FaceBox]:
    frame_width = gray.shape[1]
    boxes: list[FaceBox] = []
    for _, detector, flipped in detectors:
        scan_gray = cv2.flip(gray, 1) if flipped else gray
        faces = detector.detectMultiScale(
            scan_gray,
            scaleFactor=1.05,
            minNeighbors=3,
            minSize=(min_face_edge, min_face_edge),
        )
        for x, y, width, height in faces:
            if flipped:
                x = frame_width - x - width
            source_box = FaceBox(
                x=float(x * scale_x),
                y=float(y * scale_y),
                width=float(width * scale_x),
                height=float(height * scale_y),
            )
            add_distinct_box(boxes, source_box)
    return boxes


def should_add_haar_fallback_box(
    existing_boxes: list[FaceBox],
    candidate: FaceBox,
    source_width: int,
    source_height: int,
) -> bool:
    if not existing_boxes:
        return True
    if any(box_iou(existing, candidate) > 0.1 for existing in existing_boxes):
        return True
    largest = max(existing_boxes, key=lambda item: item.area)
    x_distance = abs(candidate.center_x - largest.center_x)
    y_distance = abs(candidate.center_y - largest.center_y)
    if x_distance < source_width * 0.18 or y_distance > source_height * 0.22:
        return False
    smaller_area = min(candidate.area, largest.area)
    larger_area = max(candidate.area, largest.area)
    return larger_area > 0 and smaller_area / larger_area >= 0.35


def detect_mediapipe_faces(cv2, detector, frame, *, scale_x: float, scale_y: float) -> list[FaceBox]:
    import mediapipe as mp

    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    if hasattr(detector, "process"):
        result = detector.process(rgb)
        detections = result.detections or []
        frame_height, frame_width = frame.shape[:2]
        boxes: list[FaceBox] = []
        for detection in detections:
            location = detection.location_data.relative_bounding_box
            x = max(0.0, location.xmin * frame_width)
            y = max(0.0, location.ymin * frame_height)
            width = min(frame_width - x, location.width * frame_width)
            height = min(frame_height - y, location.height * frame_height)
            boxes.append(
                FaceBox(
                    x=x * scale_x,
                    y=y * scale_y,
                    width=width * scale_x,
                    height=height * scale_y,
                )
            )
        return boxes

    image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
    result = detector.detect(image)
    detections = result.detections or []
    if not detections:
        return []
    boxes: list[FaceBox] = []
    for detection in detections:
        location = detection.bounding_box
        boxes.append(
            FaceBox(
                x=float(location.origin_x * scale_x),
                y=float(location.origin_y * scale_y),
                width=float(location.width * scale_x),
                height=float(location.height * scale_y),
            )
        )
    return boxes


def is_plausible_face_box(box: FaceBox, source_width: int, source_height: int) -> bool:
    if box.width <= 0 or box.height <= 0:
        return False
    if box.area > source_width * source_height * 0.28:
        return False
    edge_ratio = box.width / box.height
    if edge_ratio < 0.65 or edge_ratio > 1.35:
        return False
    if box.center_y > source_height * 0.72:
        return False
    if box.center_x < source_width * 0.02 or box.center_x > source_width * 0.98:
        return False
    return True


def add_distinct_box(boxes: list[FaceBox], candidate: FaceBox) -> None:
    for index, existing in enumerate(boxes):
        if box_iou(existing, candidate) > 0.2:
            if candidate.area > existing.area:
                boxes[index] = candidate
            return
    boxes.append(candidate)


def box_iou(first: FaceBox, second: FaceBox) -> float:
    x1 = max(first.x, second.x)
    y1 = max(first.y, second.y)
    x2 = min(first.x + first.width, second.x + second.width)
    y2 = min(first.y + first.height, second.y + second.height)
    intersection = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = first.area + second.area - intersection
    if union <= 0:
        return 0.0
    return intersection / union


def build_layout_from_detections(
    *,
    source_width: int,
    source_height: int,
    detections_by_sample: list[list[FaceDetection]],
    layout_mode: str,
    output_aspect_ratio: float,
    split_pane_aspect_ratio: float,
    min_dual_face_seconds: float,
    min_dual_face_ratio: float,
    sample_interval_seconds: float,
    motion_min_zoom: float = 1.0,
    motion_max_zoom: float = 1.12,
    motion_target_face_height_ratio: float = 0.2,
    motion_target_y_ratio: float = 0.42,
    motion_smoothing: float = 0.35,
    motion_switch_confirmation_samples: int = 4,
) -> FaceLayoutPlan:
    sampled_frames = len(detections_by_sample)
    largest_faces = [max(detections, key=lambda item: item.area) for detections in detections_by_sample if detections]
    fallback_crop = crop_for_detections(source_width, source_height, largest_faces, output_aspect_ratio)
    face_detected = fallback_crop is not None
    normalized_mode = layout_mode.strip().lower()
    is_motion_mode = normalized_mode in {"motion", "motion_center", "face_motion"}
    split_min_area_ratio = 0.45 if is_motion_mode else 0.25

    distinct_samples = [
        (index, pair)
        for index, detections in enumerate(detections_by_sample)
        if (
            (pair := select_two_distinct_faces(
                detections,
                source_width,
                source_height,
                min_area_ratio=split_min_area_ratio,
            ))
            is not None
        )
    ]
    dual_face_frames = len(distinct_samples)
    dual_face_seconds = dual_face_frames * sample_interval_seconds
    dual_face_ratio = dual_face_frames / sampled_frames if sampled_frames else 0.0
    split_segments = build_split_segments(
        [index for index, _ in distinct_samples],
        sample_interval_seconds,
        min_dual_face_seconds,
    )
    motion_segments = (
        build_motion_crop_segments(
            source_width=source_width,
            source_height=source_height,
            detections_by_sample=detections_by_sample,
            output_aspect_ratio=output_aspect_ratio,
            sample_interval_seconds=sample_interval_seconds,
            min_zoom=motion_min_zoom,
            max_zoom=motion_max_zoom,
            target_face_height_ratio=motion_target_face_height_ratio,
            target_y_ratio=motion_target_y_ratio,
            smoothing=motion_smoothing,
            switch_confirmation_samples=motion_switch_confirmation_samples,
        )
        if is_motion_mode and face_detected
        else []
    )

    if normalized_mode in {"auto_split", "motion", "motion_center", "face_motion"} and split_segments and distinct_samples:
        split_sample_indexes = split_segment_sample_indexes(
            split_segments,
            [index for index, _ in distinct_samples],
            sample_interval_seconds,
        )
        first_faces: list[FaceDetection] = []
        second_faces: list[FaceDetection] = []
        for index, (first, second) in distinct_samples:
            if index not in split_sample_indexes:
                continue
            ordered = order_face_pair(first, second)
            first_faces.append(ordered[0])
            second_faces.append(ordered[1])
        top_crop = crop_for_detections(source_width, source_height, first_faces, split_pane_aspect_ratio)
        bottom_crop = crop_for_detections(source_width, source_height, second_faces, split_pane_aspect_ratio)
        if top_crop and bottom_crop:
            return FaceLayoutPlan(
                layout="dynamic_split_two_faces",
                source_width=source_width,
                source_height=source_height,
                crop=fallback_crop,
                top_crop=top_crop,
                bottom_crop=bottom_crop,
                split_segments=split_segments,
                motion_segments=motion_segments,
                face_detected=True,
                sampled_frames=sampled_frames,
                dual_face_frames=dual_face_frames,
                dual_face_seconds=dual_face_seconds,
                dual_face_ratio=dual_face_ratio,
                reason="dual_faces_detected",
            )

    if is_motion_mode and fallback_crop and motion_segments:
        return FaceLayoutPlan(
            layout="motion_center",
            source_width=source_width,
            source_height=source_height,
            crop=fallback_crop,
            motion_segments=motion_segments,
            face_detected=True,
            sampled_frames=sampled_frames,
            dual_face_frames=dual_face_frames,
            dual_face_seconds=dual_face_seconds,
            dual_face_ratio=dual_face_ratio,
            reason="motion_faces_detected",
        )

    if fallback_crop:
        return FaceLayoutPlan(
            layout="single_face",
            source_width=source_width,
            source_height=source_height,
            crop=fallback_crop,
            face_detected=True,
            sampled_frames=sampled_frames,
            dual_face_frames=dual_face_frames,
            dual_face_seconds=dual_face_seconds,
            dual_face_ratio=dual_face_ratio,
            reason="single_face_detected",
        )

    return FaceLayoutPlan(
        layout="center",
        source_width=source_width,
        source_height=source_height,
        face_detected=False,
        sampled_frames=sampled_frames,
        dual_face_frames=dual_face_frames,
        dual_face_seconds=dual_face_seconds,
        dual_face_ratio=dual_face_ratio,
        reason="no_face_detected",
    )


def build_split_segments(
    sample_indexes: list[int],
    sample_interval_seconds: float,
    min_segment_seconds: float,
) -> list[SplitSegment]:
    if not sample_indexes:
        return []
    segments: list[SplitSegment] = []
    sorted_indexes = sorted(set(sample_indexes))
    start_index = previous_index = sorted_indexes[0]
    for index in sorted_indexes[1:]:
        if index <= previous_index + 1:
            previous_index = index
            continue
        maybe_add_split_segment(segments, start_index, previous_index, sample_interval_seconds, min_segment_seconds)
        start_index = previous_index = index
    maybe_add_split_segment(segments, start_index, previous_index, sample_interval_seconds, min_segment_seconds)
    return segments


def maybe_add_split_segment(
    segments: list[SplitSegment],
    start_index: int,
    end_index: int,
    sample_interval_seconds: float,
    min_segment_seconds: float,
) -> None:
    raw_start = start_index * sample_interval_seconds
    end = (end_index + 1) * sample_interval_seconds
    if end - raw_start >= min_segment_seconds:
        start = max(0.0, raw_start - sample_interval_seconds / 2)
        segments.append(SplitSegment(start=start, end=end))


def split_segment_sample_indexes(
    segments: list[SplitSegment],
    sample_indexes: list[int],
    sample_interval_seconds: float,
) -> set[int]:
    included: set[int] = set()
    for index in sample_indexes:
        sample_start = index * sample_interval_seconds
        sample_end = (index + 1) * sample_interval_seconds
        if any(sample_start < segment.end and sample_end > segment.start for segment in segments):
            included.add(index)
    return included


def build_motion_crop_segments(
    *,
    source_width: int,
    source_height: int,
    detections_by_sample: list[list[FaceDetection]],
    output_aspect_ratio: float,
    sample_interval_seconds: float,
    min_zoom: float,
    max_zoom: float,
    target_face_height_ratio: float,
    target_y_ratio: float,
    smoothing: float,
    switch_confirmation_samples: int,
) -> list[CropSegment]:
    if not detections_by_sample:
        return []

    alpha = max(0.0, min(1.0, smoothing))
    safe_min_zoom = max(1.0, min_zoom)
    safe_max_zoom = max(safe_min_zoom, max_zoom)
    safe_face_ratio = max(0.12, min(0.32, target_face_height_ratio))
    safe_target_y = max(0.28, min(0.5, target_y_ratio))
    safe_switch_confirmation_samples = max(1, int(switch_confirmation_samples))

    previous_face: FaceDetection | None = None
    previous_center_x: float | None = None
    previous_center_y: float | None = None
    previous_crop_height: float | None = None
    pending_far_face: FaceDetection | None = None
    pending_far_count = 0
    segments: list[CropSegment] = []

    for index, detections in enumerate(detections_by_sample):
        target = choose_motion_target(detections, previous_face, source_width, source_height)
        if target is not None and previous_face is not None:
            target, pending_far_face, pending_far_count = stabilize_motion_target(
                detections,
                target,
                previous_face,
                pending_far_face,
                pending_far_count,
                source_width,
                source_height,
                safe_switch_confirmation_samples,
            )
        elif target is not None:
            pending_far_face = None
            pending_far_count = 0
        if target is not None:
            previous_face = target
            target_crop_height = motion_crop_height_for_face(
                source_width,
                source_height,
                target,
                output_aspect_ratio,
                min_zoom=safe_min_zoom,
                max_zoom=safe_max_zoom,
                target_face_height_ratio=safe_face_ratio,
            )
            target_center_x = target.center_x
            target_center_y = target.center_y - (safe_target_y - 0.5) * target_crop_height
        elif previous_face is not None:
            target_crop_height = previous_crop_height or max_crop_height(source_width, source_height, output_aspect_ratio)
            target_center_x = previous_center_x or previous_face.center_x
            target_center_y = previous_center_y or previous_face.center_y
        else:
            continue

        if previous_center_x is None or previous_center_y is None or previous_crop_height is None:
            smoothed_center_x = target_center_x
            smoothed_center_y = target_center_y
            smoothed_crop_height = target_crop_height
        else:
            smoothed_center_x = previous_center_x + alpha * (target_center_x - previous_center_x)
            smoothed_center_y = previous_center_y + alpha * (target_center_y - previous_center_y)
            smoothed_crop_height = previous_crop_height + alpha * (target_crop_height - previous_crop_height)

        crop = crop_around_center_with_height(
            source_width,
            source_height,
            smoothed_center_x,
            smoothed_center_y,
            smoothed_crop_height,
            output_aspect_ratio,
            face_detected=target is not None,
        )
        start = index * sample_interval_seconds
        end = (index + 1) * sample_interval_seconds
        add_motion_segment(segments, CropSegment(start=start, end=end, crop=crop))
        previous_center_x = crop.crop_x + crop.crop_width / 2
        previous_center_y = crop.crop_y + crop.crop_height / 2
        previous_crop_height = crop.crop_height

    return segments


def stabilize_motion_target(
    detections: list[FaceDetection],
    target: FaceDetection,
    previous_face: FaceDetection,
    pending_far_face: FaceDetection | None,
    pending_far_count: int,
    source_width: int,
    source_height: int,
    switch_confirmation_samples: int,
) -> tuple[FaceDetection | None, FaceDetection | None, int]:
    max_jump = max(source_width * 0.10, source_height * 0.18)
    close_detections = [
        detection for detection in detections if face_distance(detection, previous_face) <= max_jump
    ]
    if close_detections:
        return choose_motion_target(close_detections, previous_face, source_width, source_height), None, 0
    if face_distance(target, previous_face) <= max_jump:
        return target, None, 0

    if pending_far_face is not None and face_distance(target, pending_far_face) <= max_jump * 0.45:
        pending_far_count += 1
    else:
        pending_far_face = target
        pending_far_count = 1

    if pending_far_count >= switch_confirmation_samples:
        return target, None, 0
    return None, pending_far_face, pending_far_count


def choose_motion_target(
    detections: list[FaceDetection],
    previous_face: FaceDetection | None,
    source_width: int,
    source_height: int,
) -> FaceDetection | None:
    if not detections:
        return None
    if previous_face is None:
        return max(detections, key=lambda item: item.area)
    diagonal = (source_width**2 + source_height**2) ** 0.5
    return max(
        detections,
        key=lambda item: item.area * (1 + max(0.0, 1 - face_distance(item, previous_face) / diagonal)),
    )


def face_distance(first: FaceDetection, second: FaceDetection) -> float:
    return ((first.center_x - second.center_x) ** 2 + (first.center_y - second.center_y) ** 2) ** 0.5


def motion_crop_height_for_face(
    source_width: int,
    source_height: int,
    face: FaceDetection,
    output_aspect_ratio: float,
    *,
    min_zoom: float,
    max_zoom: float,
    target_face_height_ratio: float,
) -> float:
    largest_crop_height = max_crop_height(source_width, source_height, output_aspect_ratio) / min_zoom
    smallest_crop_height = max_crop_height(source_width, source_height, output_aspect_ratio) / max_zoom
    face_edge = face.area**0.5
    desired_crop_height = face_edge / target_face_height_ratio
    return max(smallest_crop_height, min(largest_crop_height, desired_crop_height))


def max_crop_height(source_width: int, source_height: int, output_aspect_ratio: float) -> float:
    if source_width / source_height > output_aspect_ratio:
        return float(source_height)
    return min(float(source_height), float(source_width / output_aspect_ratio))


def crop_around_center_with_height(
    source_width: int,
    source_height: int,
    center_x: float,
    center_y: float,
    crop_height: float,
    output_aspect_ratio: float,
    *,
    face_detected: bool,
) -> CropPlan:
    crop_height = max(2, min(int(crop_height), source_height))
    crop_width = int(crop_height * output_aspect_ratio)
    if crop_width > source_width:
        crop_width = source_width
        crop_height = min(source_height, int(crop_width / output_aspect_ratio))
    crop_x = clamp_int(int(center_x - crop_width / 2), 0, max(0, source_width - crop_width))
    crop_y = clamp_int(int(center_y - crop_height / 2), 0, max(0, source_height - crop_height))
    return CropPlan(
        source_width=source_width,
        source_height=source_height,
        crop_x=even_int(crop_x),
        crop_y=even_int(crop_y),
        crop_width=max(2, even_int(crop_width)),
        crop_height=max(2, even_int(crop_height)),
        face_detected=face_detected,
    )


def add_motion_segment(segments: list[CropSegment], segment: CropSegment) -> None:
    if segments and segments[-1].crop == segment.crop:
        previous = segments[-1]
        segments[-1] = CropSegment(start=previous.start, end=segment.end, crop=previous.crop)
        return
    segments.append(segment)


def select_two_distinct_faces(
    detections: list[FaceDetection],
    source_width: int,
    source_height: int,
    *,
    min_area_ratio: float = 0.25,
) -> tuple[FaceDetection, FaceDetection] | None:
    if len(detections) < 2:
        return None
    min_x_distance = source_width * 0.18
    best_pair: tuple[FaceDetection, FaceDetection] | None = None
    best_score = 0.0
    for index, first in enumerate(detections):
        for second in detections[index + 1 :]:
            x_distance = abs(first.center_x - second.center_x)
            y_distance = abs(first.center_y - second.center_y)
            is_wide_podcast_pair = x_distance >= source_width * 0.42
            allowed_y_distance = source_height * (0.3 if is_wide_podcast_pair else 0.18)
            effective_min_area_ratio = min_area_ratio
            if is_wide_podcast_pair and y_distance <= allowed_y_distance:
                effective_min_area_ratio = min(effective_min_area_ratio, 0.35)
            if x_distance < min_x_distance or y_distance > allowed_y_distance:
                continue
            smaller_area = min(first.area, second.area)
            larger_area = max(first.area, second.area)
            if larger_area <= 0 or smaller_area / larger_area < effective_min_area_ratio:
                continue
            y_penalty = max(0.1, 1 - (y_distance / allowed_y_distance))
            score = smaller_area * (1 + x_distance / source_width) * y_penalty
            if score > best_score:
                best_score = score
                best_pair = (first, second)
    return best_pair


def order_face_pair(first: FaceDetection, second: FaceDetection) -> tuple[FaceDetection, FaceDetection]:
    x_distance = abs(first.center_x - second.center_x)
    y_distance = abs(first.center_y - second.center_y)
    if x_distance >= y_distance:
        ordered = sorted((first, second), key=lambda item: item.center_x)
    else:
        ordered = sorted((first, second), key=lambda item: item.center_y)
    return ordered[0], ordered[1]


def crop_for_detections(
    source_width: int,
    source_height: int,
    detections: list[FaceDetection],
    output_aspect_ratio: float,
) -> CropPlan | None:
    if not detections:
        return None
    center_x = weighted_average([item.center_x for item in detections], [item.area for item in detections])
    center_y = weighted_average([item.center_y for item in detections], [item.area for item in detections])
    if center_x is None or center_y is None:
        return None
    return crop_around_center(
        source_width,
        source_height,
        center_x,
        center_y,
        output_aspect_ratio,
        face_detected=True,
    )


def center_crop_plan(
    source_width: int,
    source_height: int,
    output_aspect_ratio: float,
    *,
    face_detected: bool,
) -> CropPlan:
    return crop_around_center(
        source_width,
        source_height,
        source_width / 2,
        source_height / 2,
        output_aspect_ratio,
        face_detected=face_detected,
    )


def crop_around_center(
    source_width: int,
    source_height: int,
    center_x: float,
    center_y: float,
    output_aspect_ratio: float,
    *,
    face_detected: bool,
) -> CropPlan:
    if source_width / source_height > output_aspect_ratio:
        crop_height = source_height
        crop_width = int(source_height * output_aspect_ratio)
        crop_y = 0
        crop_x = clamp_int(int(center_x - crop_width / 2), 0, source_width - crop_width)
    else:
        crop_width = source_width
        crop_height = int(source_width / output_aspect_ratio)
        crop_x = 0
        crop_y = clamp_int(int(center_y - crop_height / 2), 0, max(0, source_height - crop_height))
        crop_height = min(crop_height, source_height)

    return CropPlan(
        source_width=source_width,
        source_height=source_height,
        crop_x=even_int(crop_x),
        crop_y=even_int(crop_y),
        crop_width=max(2, even_int(crop_width)),
        crop_height=max(2, even_int(crop_height)),
        face_detected=face_detected,
    )


def weighted_average(values: list[float], weights: list[float]) -> float | None:
    if not values or not weights or sum(weights) == 0:
        return None
    return sum(value * weight for value, weight in zip(values, weights)) / sum(weights)


def clamp_int(value: int, lower: int, upper: int) -> int:
    return max(lower, min(value, upper))


def even_int(value: int) -> int:
    return max(0, value - value % 2)
