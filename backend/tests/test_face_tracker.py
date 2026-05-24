from app.services.face_tracker import (
    FaceBox,
    FaceDetection,
    build_layout_from_detections,
    select_two_distinct_faces,
    should_add_haar_fallback_box,
)


def test_build_layout_from_detections_uses_split_when_two_faces_last_for_seconds() -> None:
    detections = [
        [
            FaceDetection(center_x=500, center_y=420, area=12000),
            FaceDetection(center_x=1420, center_y=430, area=11500),
        ],
        [
            FaceDetection(center_x=510, center_y=425, area=11800),
            FaceDetection(center_x=1410, center_y=428, area=11600),
        ],
        [
            FaceDetection(center_x=505, center_y=422, area=12100),
            FaceDetection(center_x=1415, center_y=432, area=11700),
        ],
    ]

    plan = build_layout_from_detections(
        source_width=1920,
        source_height=1080,
        detections_by_sample=detections,
        layout_mode="auto_split",
        output_aspect_ratio=9 / 16,
        split_pane_aspect_ratio=1080 / 960,
        min_dual_face_seconds=2.0,
        min_dual_face_ratio=0.08,
        sample_interval_seconds=0.75,
    )

    assert plan.layout == "dynamic_split_two_faces"
    assert plan.is_split
    assert plan.dual_face_frames == 3
    assert plan.dual_face_seconds == 2.25
    assert plan.split_segments is not None
    assert [(segment.start, segment.end) for segment in plan.split_segments] == [(0, 2.25)]
    assert plan.top_crop is not None
    assert plan.bottom_crop is not None
    assert plan.top_crop.crop_x < plan.bottom_crop.crop_x


def test_select_two_distinct_faces_prefers_same_row_face_pair_over_large_lower_false_positive() -> None:
    left_face = FaceDetection(center_x=430, center_y=410, area=21000)
    right_face = FaceDetection(center_x=1520, center_y=408, area=23000)
    lower_false_positive = FaceDetection(center_x=295, center_y=585, area=39000)

    pair = select_two_distinct_faces(
        [lower_false_positive, right_face, left_face],
        source_width=1920,
        source_height=1080,
    )

    assert pair is not None
    assert set(pair) == {left_face, right_face}


def test_select_two_distinct_faces_allows_wide_podcast_pair_when_one_face_is_tilted() -> None:
    left_face = FaceDetection(center_x=506, center_y=406, area=19881)
    tilted_right_face = FaceDetection(center_x=1548, center_y=633, area=51984)

    pair = select_two_distinct_faces(
        [tilted_right_face, left_face],
        source_width=1920,
        source_height=1080,
        min_area_ratio=0.45,
    )

    assert pair is not None
    assert set(pair) == {left_face, tilted_right_face}


def test_select_two_distinct_faces_rejects_wide_pair_when_vertical_gap_is_too_large() -> None:
    left_face = FaceDetection(center_x=506, center_y=406, area=21000)
    lower_false_positive = FaceDetection(center_x=1548, center_y=780, area=52000)

    pair = select_two_distinct_faces(
        [lower_false_positive, left_face],
        source_width=1920,
        source_height=1080,
        min_area_ratio=0.45,
    )

    assert pair is None


def test_haar_fallback_can_add_second_same_row_face_after_mediapipe_miss() -> None:
    mediapipe_face = FaceBox(x=440, y=350, width=130, height=130)
    second_face = FaceBox(x=1400, y=355, width=130, height=130)

    assert should_add_haar_fallback_box(
        [mediapipe_face],
        second_face,
        source_width=1920,
        source_height=1080,
    )


def test_haar_fallback_rejects_distant_lower_false_positive() -> None:
    mediapipe_face = FaceBox(x=440, y=350, width=130, height=130)
    lower_false_positive = FaceBox(x=1380, y=720, width=130, height=130)

    assert not should_add_haar_fallback_box(
        [mediapipe_face],
        lower_false_positive,
        source_width=1920,
        source_height=1080,
    )


def test_build_layout_from_detections_falls_back_to_single_when_dual_seconds_are_short() -> None:
    detections = [
        [
            FaceDetection(center_x=500, center_y=420, area=12000),
            FaceDetection(center_x=1420, center_y=430, area=11500),
        ],
        [FaceDetection(center_x=510, center_y=425, area=11800)],
    ]

    plan = build_layout_from_detections(
        source_width=1920,
        source_height=1080,
        detections_by_sample=detections,
        layout_mode="auto_split",
        output_aspect_ratio=9 / 16,
        split_pane_aspect_ratio=1080 / 960,
        min_dual_face_seconds=2.0,
        min_dual_face_ratio=0.08,
        sample_interval_seconds=0.75,
    )

    assert plan.layout == "single_face"
    assert plan.crop is not None
    assert not plan.is_split


def test_build_layout_from_detections_adds_motion_segments_for_single_face_mode() -> None:
    detections = [
        [FaceDetection(center_x=500, center_y=420, area=12000)],
        [FaceDetection(center_x=560, center_y=420, area=12000)],
        [FaceDetection(center_x=620, center_y=420, area=12000)],
    ]

    plan = build_layout_from_detections(
        source_width=1920,
        source_height=1080,
        detections_by_sample=detections,
        layout_mode="motion_center",
        output_aspect_ratio=9 / 16,
        split_pane_aspect_ratio=1080 / 960,
        min_dual_face_seconds=2.0,
        min_dual_face_ratio=0.08,
        sample_interval_seconds=0.75,
    )

    assert plan.layout == "motion_center"
    assert plan.is_motion
    assert plan.motion_segments is not None
    assert plan.motion_segments[0].crop.crop_x < plan.motion_segments[-1].crop.crop_x
    assert plan.motion_segments[0].crop.crop_height >= 964


def test_motion_switch_confirmation_samples_controls_far_face_delay() -> None:
    detections = [
        [FaceDetection(center_x=500, center_y=420, area=12000)],
        [FaceDetection(center_x=1420, center_y=420, area=12000)],
        [FaceDetection(center_x=1420, center_y=420, area=12000)],
        [FaceDetection(center_x=1420, center_y=420, area=12000)],
    ]

    plan = build_layout_from_detections(
        source_width=1920,
        source_height=1080,
        detections_by_sample=detections,
        layout_mode="motion_center",
        output_aspect_ratio=9 / 16,
        split_pane_aspect_ratio=1080 / 960,
        min_dual_face_seconds=2.0,
        min_dual_face_ratio=0.08,
        sample_interval_seconds=0.5,
        motion_smoothing=1.0,
        motion_switch_confirmation_samples=3,
    )

    assert plan.motion_segments is not None
    assert plan.motion_segments[-1].start == 1.5
    assert plan.motion_segments[0].crop.crop_x == plan.motion_segments[-2].crop.crop_x
    assert plan.motion_segments[0].crop.crop_x < plan.motion_segments[-1].crop.crop_x


def test_build_layout_from_detections_keeps_motion_base_and_split_ranges_for_two_faces() -> None:
    detections = [
        [
            FaceDetection(center_x=500, center_y=420, area=12000),
            FaceDetection(center_x=1420, center_y=430, area=11500),
        ],
        [
            FaceDetection(center_x=510, center_y=425, area=11800),
            FaceDetection(center_x=1410, center_y=428, area=11600),
        ],
        [
            FaceDetection(center_x=505, center_y=422, area=12100),
            FaceDetection(center_x=1415, center_y=432, area=11700),
        ],
        [FaceDetection(center_x=700, center_y=420, area=12000)],
    ]

    plan = build_layout_from_detections(
        source_width=1920,
        source_height=1080,
        detections_by_sample=detections,
        layout_mode="motion_center",
        output_aspect_ratio=9 / 16,
        split_pane_aspect_ratio=1080 / 960,
        min_dual_face_seconds=2.0,
        min_dual_face_ratio=0.08,
        sample_interval_seconds=0.75,
    )

    assert plan.layout == "dynamic_split_two_faces"
    assert plan.is_motion
    assert plan.is_split
    assert plan.split_segments is not None
    assert [(segment.start, segment.end) for segment in plan.split_segments] == [(0, 2.25)]


def test_build_layout_from_detections_keeps_short_dynamic_split_even_when_clip_ratio_is_low() -> None:
    detections = [
        [
            FaceDetection(center_x=500, center_y=420, area=12000),
            FaceDetection(center_x=1420, center_y=430, area=11500),
        ]
        for _ in range(5)
    ]
    detections.extend([[FaceDetection(center_x=510, center_y=425, area=11800)] for _ in range(95)])

    plan = build_layout_from_detections(
        source_width=1920,
        source_height=1080,
        detections_by_sample=detections,
        layout_mode="auto_split",
        output_aspect_ratio=9 / 16,
        split_pane_aspect_ratio=1080 / 960,
        min_dual_face_seconds=2.0,
        min_dual_face_ratio=0.08,
        sample_interval_seconds=1.0,
    )

    assert plan.layout == "dynamic_split_two_faces"
    assert plan.dual_face_seconds == 5.0
    assert plan.dual_face_ratio == 0.05
    assert plan.split_segments is not None
    assert [(segment.start, segment.end) for segment in plan.split_segments] == [(0, 5.0)]


def test_build_layout_from_detections_ignores_isolated_two_face_samples() -> None:
    detections = [
        [
            FaceDetection(center_x=500, center_y=420, area=12000),
            FaceDetection(center_x=1420, center_y=430, area=11500),
        ],
        [FaceDetection(center_x=510, center_y=425, area=11800)],
        [
            FaceDetection(center_x=500, center_y=420, area=12000),
            FaceDetection(center_x=1420, center_y=430, area=11500),
        ],
    ]

    plan = build_layout_from_detections(
        source_width=1920,
        source_height=1080,
        detections_by_sample=detections,
        layout_mode="auto_split",
        output_aspect_ratio=9 / 16,
        split_pane_aspect_ratio=1080 / 960,
        min_dual_face_seconds=1.5,
        min_dual_face_ratio=0.08,
        sample_interval_seconds=0.75,
    )

    assert plan.layout == "single_face"
    assert not plan.is_split


def test_build_layout_from_detections_uses_center_when_no_faces_exist() -> None:
    plan = build_layout_from_detections(
        source_width=1920,
        source_height=1080,
        detections_by_sample=[[], []],
        layout_mode="auto_split",
        output_aspect_ratio=9 / 16,
        split_pane_aspect_ratio=1080 / 960,
        min_dual_face_seconds=2.0,
        min_dual_face_ratio=0.08,
        sample_interval_seconds=0.75,
    )

    assert plan.layout == "center"
    assert plan.crop is None
    assert not plan.face_detected
