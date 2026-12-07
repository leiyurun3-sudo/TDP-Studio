import pytest

from studio.backend.spatial_review import SpatialReview


def row(track_id, kind, points, *, slot="front", frame=7, visible=True):
    return {
        "slot": slot,
        "frame": frame,
        "track_id": track_id,
        "kind": kind,
        "label": track_id,
        "visibility": "visible" if visible else "occluded",
        "points": points,
    }


def test_comparison_uses_source_pixels_and_exact_frame_identity():
    human = [
        row("ball", "point", [[0.1, 0.2]]),
        row("player", "box", [[0, 0], [0.5, 1]]),
        row("net", "polyline", [[0, 0], [1, 0]]),
        row("racket", "point", [[0.4, 0.4]], visible=False),
    ]
    machine = [
        row("ball", "point", [[0.4, 0.6]]),
        row("player", "box", [[0.25, 0], [0.75, 1]]),
        row("net", "polyline", [[0, 0], [1, 0]], frame=8),
        row("racket", "point", [[0.1, 0.1]]),
    ]
    review = SpatialReview()
    review.observe(human, machine, {"front": (200, 200)})
    r = review.report()
    assert r["mean_point_error_px"] == pytest.approx(100)
    assert r["mean_box_iou"] == pytest.approx(1 / 3)
    assert r["point_pairs"] == r["box_pairs"] == r["attribute_mismatches"] == 1
    assert r["shared"] == 3
    assert r["manual_only"] == r["algorithm_only"] == 1


def test_absent_partner_is_different_from_an_explicit_empty_field():
    review = SpatialReview()
    obs = [row("ball", "point", [[0.1, 0.1]], visible=False)]
    review.observe(obs, None, {})
    review.observe(obs, [], {})
    review.observe(obs, obs, {})
    r = review.report()
    assert r["manual_observations"] == 3 and r["algorithm_observations"] == 1
    assert r["paired_answers"] == 2 and r["manual_only"] == 1
    assert r["mean_point_error_px"] is None and r["mean_box_iou"] is None
