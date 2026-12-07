from collections import Counter, defaultdict

from .domain import (
    ClockReader,
    VideoClock,
    Workspace,
    dataset_samples,
    definition_matches_dataset,
    voided_result_ids,
    widget,
)
from .spatial_review import SpatialReview


def _segment_iou(a, b, clock: VideoClock) -> float:
    """Map inclusive raw frame ranges to half-open presentation intervals."""
    pts = clock.frame_times_s

    def bounds(segment):
        stop = segment["end_frame"] + 1
        return pts[segment["start_frame"]], pts[stop] if stop < len(
            pts
        ) else clock.media_end_s

    start_a, end_a = bounds(a)
    start_b, end_b = bounds(b)
    overlap = max(0.0, min(end_a, end_b) - max(start_a, start_b))
    return overlap / ((end_a - start_a) + (end_b - start_b) - overlap)


def summary(
    state: Workspace, clock: ClockReader, dataset_id: str | None = None
) -> dict:
    """Compare latest active completed results by producer type. Denominators count paired fields."""
    types = {a.id: a.type for a in state.annotators}
    datasets = (
        [d for d in state.datasets if d.id == dataset_id]
        if dataset_id is not None
        else state.datasets
    )
    if dataset_id is not None:
        scoped_samples = dataset_samples(state, dataset_id)
        scoped_defs = [
            d for d in state.definitions if definition_matches_dataset(d, dataset_id)
        ]
    else:
        scoped_samples = list(state.samples)
        scoped_defs = list(state.definitions)
    scoped_sample_ids = {s.id for s in scoped_samples}
    scoped_def_ids = {d.id for d in scoped_defs}
    voided_targets = voided_result_ids(state)
    all_scoped_results = [
        r
        for r in state.results
        if r.sample_id in scoped_sample_ids and r.definition_id in scoped_def_ids
    ]
    scoped_results = [
        r
        for r in all_scoped_results
        if r.status == "completed" and r.id not in voided_targets
    ]
    scoped_clip_ids = (
        {ch.clip_id for s in scoped_samples for ch in s.channels}
        if dataset_id is not None
        else {c.id for c in state.clips}
    )
    scoped_asset_ids = (
        {c.asset_id for c in state.clips if c.id in scoped_clip_ids}
        if dataset_id is not None
        else {a.id for a in state.assets}
    )

    records = defaultdict(list)
    for result in scoped_results:
        records[result.definition_id].append(result)
    all_by_def = defaultdict(list)
    for result in all_scoped_results:
        all_by_def[result.definition_id].append(result)

    samples_by_dataset = {d.id: dataset_samples(state, d.id) for d in state.datasets}
    assets = {asset.id: asset for asset in state.assets}
    clips = {clip.id: clip for clip in state.clips}
    summaries = []
    disposition_by_def = {}
    total_pairs = total_hits = 0
    total_seg_pairs = 0
    total_iou = 0.0
    for definition in scoped_defs:
        def_samples = (
            scoped_samples
            if definition.dataset_id is None
            else samples_by_dataset.get(definition.dataset_id, [])
        )
        latest = {"human": {}, "ai": {}}
        counts = Counter()
        fields = {
            key: widget(spec)
            for key, spec in definition.answer_schema["properties"].items()
        }
        labels = {
            k: Counter()
            for k, kind in fields.items()
            if kind in {"single_choice", "multi_choice"}
        }
        for row in records[definition.id]:
            kind = types[row.annotator_id]
            counts[kind] += 1
            latest[kind][row.sample_id] = row.answer
            for k in labels.keys() & row.answer.keys():
                value = row.answer[k]
                labels[k].update(value if isinstance(value, list) else [value])

        skipped_samples = {
            r.sample_id
            for r in all_by_def[definition.id]
            if r.status == "skipped" and r.id not in voided_targets
        }
        voided_count = sum(
            1
            for r in all_by_def[definition.id]
            if r.status == "completed" and r.id in voided_targets
        )
        disposition_by_def[definition.id] = {
            "skipped_samples": len(skipped_samples),
            "voided_targets": voided_count,
        }

        geometry_keys = [
            key for key, kind in fields.items() if kind == "spatial_observations"
        ]
        spatial = SpatialReview() if geometry_keys else None
        paired = matches = frames = df = dt = 0
        seg_pairs = 0
        iou_sum = 0.0
        pending = None
        for sample in def_samples:
            human = latest["human"].get(sample.id)
            ai = latest["ai"].get(sample.id)
            if spatial is not None:
                dimensions = {}
                for channel in sample.channels:
                    asset = assets[clips[channel.clip_id].asset_id]
                    dimensions[channel.slot] = (asset.width, asset.height)
                for key in geometry_keys:
                    spatial.observe(
                        (human or {}).get(key), (ai or {}).get(key), dimensions
                    )
            if human is None and sample.id not in skipped_samples and pending is None:
                pending = sample.id
            if human is None or ai is None:
                continue
            for field in human.keys() & ai.keys():
                h, a = human[field], ai[field]
                if field in labels:
                    paired += 1
                    matches += (set(h) == set(a)) if isinstance(h, list) else h == a
                elif fields[field] == "keyframe_timestamp" and h["slot"] == a["slot"]:
                    channel = next(c for c in sample.channels if c.slot == h["slot"])
                    times = clock(assets[clips[channel.clip_id].asset_id]).frame_times_s
                    frames += 1
                    df += abs(a["frame"] - h["frame"])
                    dt += abs(times[a["frame"]] - times[h["frame"]]) * 1000
                elif fields[field] == "temporal_segment" and h["slot"] == a["slot"]:
                    channel = next(c for c in sample.channels if c.slot == h["slot"])
                    timing = clock(assets[clips[channel.clip_id].asset_id])
                    seg_pairs += 1
                    iou_sum += _segment_iou(h, a, timing)
        summaries.append(
            {
                "definition_id": definition.id,
                "samples": len(def_samples),
                "human_samples": len(latest["human"]),
                "ai_samples": len(latest["ai"]),
                "human_results": counts["human"],
                "ai_results": counts["ai"],
                "class_pairs": paired,
                "agreement_rate": matches / paired if paired else None,
                "keyframe_pairs": frames,
                "mae_frames": df / frames if frames else None,
                "mae_ms": dt / frames if frames else None,
                "segment_pairs": seg_pairs,
                "mean_iou": iou_sum / seg_pairs if seg_pairs else None,
                "label_counts": labels,
                **({"spatial_review": spatial.report()} if spatial else {}),
                "first_pending_sample_id": pending,
            }
        )
        total_pairs += paired
        total_hits += matches
        total_seg_pairs += seg_pairs
        total_iou += iou_sum
    author_counts = Counter(row.annotator_id for row in scoped_results)
    return {
        "dataset_id": dataset_id,
        "assets": len(scoped_asset_ids),
        "clips": len(scoped_clip_ids),
        "datasets": len(datasets),
        "samples": len(scoped_samples),
        "results": len(scoped_results),
        "disposition_counts": {
            "active_completed": len(scoped_results),
            "skipped": sum(
                1
                for r in all_scoped_results
                if r.status == "skipped" and r.id not in voided_targets
            ),
            "voided_records": sum(
                1 for r in all_scoped_results if r.status == "voided"
            ),
            "voided_targets": sum(
                1
                for r in all_scoped_results
                if r.status != "voided" and r.id in voided_targets
            ),
        },
        "disposition_by_definition": disposition_by_def,
        "class_pairs": total_pairs,
        "agreement_rate": total_hits / total_pairs if total_pairs else None,
        "segment_pairs": total_seg_pairs,
        "mean_iou": total_iou / total_seg_pairs if total_seg_pairs else None,
        "annotator_counts": {key: author_counts[key] for key in types},
        "definitions": summaries,
    }
