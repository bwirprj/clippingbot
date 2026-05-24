from app.services.face_tracker import CropPlan, CropSegment, FaceLayoutPlan
from app.services.renderer import motion_base_video_filter


def test_motion_base_video_filter_uses_continuous_crop_expression() -> None:
    first_crop = CropPlan(
        source_width=1920,
        source_height=1080,
        crop_x=500,
        crop_y=0,
        crop_width=606,
        crop_height=1080,
        face_detected=True,
    )
    second_crop = CropPlan(
        source_width=1920,
        source_height=1080,
        crop_x=700,
        crop_y=0,
        crop_width=606,
        crop_height=1080,
        face_detected=True,
    )
    plan = FaceLayoutPlan(
        layout="motion_center",
        source_width=1920,
        source_height=1080,
        crop=first_crop,
        motion_segments=[
            CropSegment(start=0.0, end=1.0, crop=first_crop),
            CropSegment(start=1.0, end=2.0, crop=second_crop),
        ],
        face_detected=True,
    )

    filter_graph = motion_base_video_filter(plan, 1080, 1920, "base")

    assert "trim=start" not in filter_graph
    assert "concat=n=" not in filter_graph
    assert "crop=606:1080:x='if(lte(t\\," in filter_graph
    assert "scale=1080:1920" in filter_graph
