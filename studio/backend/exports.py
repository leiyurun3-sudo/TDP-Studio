import csv
import io
import json
from abc import ABC, abstractmethod
from collections import defaultdict

from .domain import (
    ClockReader,
    DeliveryManifest,
    Workspace,
    by_id,
    dataset_samples,
    definition_matches_dataset,
    source_asset_groups,
    voided_result_ids,
)


class ExportView(ABC):
    @abstractmethod
    def render(
        self,
        state: Workspace,
        dataset_id: str,
        definition_id: str | None = None,
        annotator_id: str | None = None,
        annotator_type: str | None = None,
        clock: ClockReader | None = None,
        selection: str = "all",
        include_skipped: bool = False,
        include_voided: bool = False,
        split_group_by: str = "none",
    ) -> dict: ...

    @abstractmethod
    def render_delivery(
        self,
        state: Workspace,
        delivery: DeliveryManifest,
        clock: ClockReader | None = None,
    ) -> dict: ...


def named_records(view):
    yield view["dataset"]
    for collection in ("samples", "clips", "assets", "definitions", "annotators"):
        yield from view[collection]


def _apply_selection(results, selection: str):
    if selection == "all":
        return results
    picked = {}
    for row in results:
        if selection == "latest_per_sample":
            key = (row.sample_id, row.definition_id)
        elif selection == "latest_per_annotator":
            key = (row.sample_id, row.definition_id, row.annotator_id)
        else:
            raise ValueError(f"Unsupported selection policy: {selection}")
        prev = picked.get(key)
        if prev is None or prev.created_at <= row.created_at:
            picked[key] = row
    chosen_ids = {r.id for r in picked.values()}
    return [r for r in results if r.id in chosen_ids]


class JsonManifestExportView(ExportView):
    def _assemble(
        self,
        state: Workspace,
        dataset,
        samples,
        definitions,
        results,
        clock,
        filters: dict,
        selection_policy: dict,
        extra: dict | None = None,
    ) -> dict:
        clip_ids = {ch.clip_id for s in samples for ch in s.channels}
        clips = [c for c in state.clips if c.id in clip_ids]
        asset_ids = {c.asset_id for c in clips}
        annotators = {r.annotator_id for r in results}
        assets = []
        for asset in state.assets:
            if asset.id in asset_ids:
                record = asset.model_dump()
                if clock:
                    record["frame_times_s"] = clock(asset).frame_times_s
                assets.append(record)
        payload = {
            "format_version": 2,
            "dataset": dataset.model_dump(),
            "samples": [s.model_dump() for s in samples],
            "clips": [c.model_dump() for c in clips],
            "assets": assets,
            "definitions": [d.model_dump(by_alias=True) for d in definitions],
            "annotators": [
                a.model_dump() for a in state.annotators if a.id in annotators
            ],
            "results": [r.model_dump(mode="json") for r in results],
            "filters": filters,
            "selection_policy": selection_policy,
        }
        if selection_policy.get("split_group_by") == "source_asset":
            payload["split_groups"] = source_asset_groups(state, samples)
        if extra:
            payload.update(extra)
        return payload

    def render(
        self,
        state,
        dataset_id,
        definition_id=None,
        annotator_id=None,
        annotator_type=None,
        clock=None,
        selection="all",
        include_skipped=False,
        include_voided=False,
        split_group_by="none",
    ):
        dataset = by_id(state.datasets, dataset_id)
        definitions = [
            d for d in state.definitions if definition_matches_dataset(d, dataset_id)
        ]
        if definition_id is not None:
            definitions = [by_id(definitions, definition_id)]
        if annotator_id is not None:
            by_id(state.annotators, annotator_id)
        authors = {
            a.id
            for a in state.annotators
            if (annotator_id is None or annotator_id == a.id)
            and (annotator_type is None or annotator_type == a.type)
        }
        samples = dataset_samples(state, dataset_id)
        sample_ids = {s.id for s in samples}
        definition_ids = {d.id for d in definitions}
        voided_targets = voided_result_ids(state)
        results = []
        for r in state.results:
            if (
                r.sample_id not in sample_ids
                or r.definition_id not in definition_ids
                or r.annotator_id not in authors
            ):
                continue
            if not include_voided and (r.status == "voided" or r.id in voided_targets):
                continue
            if not include_skipped and r.status == "skipped":
                continue
            results.append(r)
        results = _apply_selection(results, selection)
        if (
            definition_id is not None
            or annotator_id is not None
            or annotator_type is not None
        ):
            selected = {r.sample_id for r in results}
            samples = [s for s in samples if s.id in selected]
        used_def_ids = {r.definition_id for r in results}
        if definition_id is None:
            # Keep definitions scoped to this dataset plus any global definition with results in this export.
            definitions = [
                d
                for d in definitions
                if d.dataset_id == dataset_id or d.id in used_def_ids
            ]
        return self._assemble(
            state,
            dataset,
            samples,
            definitions,
            results,
            clock,
            filters={
                "definition_id": definition_id,
                "annotator_id": annotator_id,
                "annotator_type": annotator_type,
            },
            selection_policy={
                "selection": selection,
                "include_skipped": include_skipped,
                "include_voided": include_voided,
                "split_group_by": split_group_by,
            },
        )

    def render_delivery(self, state, delivery, clock=None):
        dataset = by_id(state.datasets, delivery.dataset_id)
        sample_map = {s.id: s for s in state.samples}
        samples = [sample_map[sid] for sid in delivery.sample_ids]
        result_map = {r.id: r for r in state.results}
        results = [result_map[rid] for rid in delivery.result_ids]
        def_map = {d.id: d for d in state.definitions}
        definitions = [def_map[did] for did in delivery.definition_ids]
        delivered = set(delivery.result_ids)
        void_events = defaultdict(list)
        for r in state.results:
            if (
                r.status == "voided"
                and r.target_result_id in delivered
                and r.created_at > delivery.created_at
            ):
                void_events[r.target_result_id].append(
                    {
                        "void_result_id": r.id,
                        "annotator_id": r.annotator_id,
                        "reason": r.reason,
                        "created_at": r.created_at.isoformat(),
                    }
                )
        view = self._assemble(
            state,
            dataset,
            samples,
            definitions,
            results,
            clock,
            filters={
                "definition_id": delivery.definition_id,
                "annotator_id": delivery.annotator_id,
                "annotator_type": delivery.annotator_type,
            },
            selection_policy={
                "selection": delivery.selection,
                "include_skipped": delivery.include_skipped,
                "include_voided": delivery.include_voided,
                "split_group_by": delivery.split_group_by,
            },
            extra={
                "delivery": delivery.model_dump(mode="json"),
                "voided_since_delivery": dict(void_events),
            },
        )
        if [a["sha256"] for a in view["assets"]] != delivery.asset_sha256s:
            raise ValueError("源素材与交付清单不一致")
        for record in named_records(view):
            record["name"] = delivery.record_names.get(record["id"], record["name"])
        return view


def _json(item):
    return json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _samples(view):
    groups = defaultdict(list)
    for row in view["results"]:
        groups[row["sample_id"]].append(row)
    clips = {c["id"]: c for c in view["clips"]}
    assets = {a["id"]: a for a in view["assets"]}
    authors = {a["id"]: a for a in view["annotators"]}
    split_groups = view.get("split_groups")
    for sample in view["samples"]:
        results = groups[sample["id"]]
        used = {ch["clip_id"]: clips[ch["clip_id"]] for ch in sample["channels"]}
        media = {c["asset_id"]: assets[c["asset_id"]] for c in used.values()}
        producers = {r["annotator_id"]: authors[r["annotator_id"]] for r in results}
        item = {
            "format_version": view["format_version"],
            "dataset": view["dataset"],
            "sample": sample,
            "clips": list(used.values()),
            "assets": list(media.values()),
            "definitions": view["definitions"],
            "annotators": list(producers.values()),
            "results": results,
        }
        if split_groups is not None:
            item["split_group"] = split_groups.get(sample["id"])
        if "delivery" in view:
            item["delivery_id"] = view["delivery"]["id"]
            warnings = view["voided_since_delivery"]
            item["voided_since_delivery"] = {
                r["id"]: warnings[r["id"]] for r in results if r["id"] in warnings
            }
        yield item


def jsonl(view):
    for item in _samples(view):
        yield _json(item) + "\n"


def _flat_answer(answer):
    for key, value in answer.items():
        # Escape dotted field names so user keys cannot shadow frame sub-fields.
        name = "answer." + key.replace("%", "%25").replace(".", "%2E")
        if isinstance(value, dict):
            for attr, val in value.items():
                yield name + "." + attr, val
        else:
            yield name, _json(value) if isinstance(value, list) else value


def csv_rows(view):
    fields = [
        "dataset_id",
        "dataset_name",
        "sample_id",
        "sample_name",
        "channels",
        "result_id",
        "result_status",
        "disposition_reason",
        "target_result_id",
        "reference_result_ids",
        "definition_id",
        "definition_version",
        "annotator_id",
        "annotator_type",
        "runner",
        "created_at",
    ]
    if "split_groups" in view:
        fields.insert(5, "source_asset_group")
    if "delivery" in view:
        fields.extend(["delivery_id", "voided_since_delivery"])
    include_clock = any("frame_times_s" in a for a in view["assets"])
    if include_clock:
        fields.append("frame_times_s")
    names = {k for r in view["results"] for k, _ in _flat_answer(r["answer"])}
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields + sorted(names))
    writer.writeheader()
    yield buffer.getvalue()
    versions = {d["id"]: d["version"] for d in view["definitions"]}
    types = {a["id"]: a["type"] for a in view["annotators"]}
    for item in _samples(view):
        sample = item["sample"]
        by_clip = {c["id"]: c for c in item["clips"]}
        hashes = {a["id"]: a["sha256"] for a in item["assets"]}
        channels = []
        for channel in sample["channels"]:
            clip = by_clip[channel["clip_id"]]
            channels.append(
                {
                    **channel,
                    "view_kind": clip.get("view_kind", "clip"),
                    "start_frame": clip["start_frame"],
                    "end_frame": clip["end_frame"],
                    "sha256": hashes[clip["asset_id"]],
                }
            )
        base = {
            "dataset_id": item["dataset"]["id"],
            "dataset_name": item["dataset"]["name"],
            "sample_id": sample["id"],
            "sample_name": sample["name"],
            "channels": _json(channels),
        }
        if "split_group" in item:
            base["source_asset_group"] = item["split_group"]
        if "delivery_id" in item:
            base["delivery_id"] = item["delivery_id"]
        if include_clock:
            base["frame_times_s"] = _json(
                {a["sha256"]: a["frame_times_s"] for a in item["assets"]}
            )
        for result in item["results"] or [None]:
            row = base.copy()
            if result:
                row.update(
                    result_id=result["id"],
                    result_status=result.get("status", "completed"),
                    disposition_reason=result.get("reason", ""),
                    target_result_id=result.get("target_result_id"),
                    reference_result_ids=_json(result.get("reference_result_ids", [])),
                    definition_id=result["definition_id"],
                    definition_version=versions[result["definition_id"]],
                    runner=result["runner"],
                    annotator_id=result["annotator_id"],
                    annotator_type=types[result["annotator_id"]],
                    created_at=result["created_at"],
                )
                row.update(_flat_answer(result["answer"]))
                if "delivery_id" in item:
                    row["voided_since_delivery"] = _json(
                        item["voided_since_delivery"].get(result["id"], [])
                    )
            buffer.seek(0)
            buffer.truncate()
            # Avoid spreadsheet formula evaluation of text, while keeping numeric values numeric.
            writer.writerow(
                {
                    k: "'" + v
                    if isinstance(v, str)
                    and v.lstrip().startswith(("=", "+", "-", "@"))
                    else v
                    for k, v in row.items()
                }
            )
            yield buffer.getvalue()
