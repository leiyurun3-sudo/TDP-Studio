from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import uuid4

from jsonschema import Draft202012Validator
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from .spatial import MAX_OBSERVATIONS, complete_spatial_schema

Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
Slot = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
Frame = Annotated[int, Field(ge=0, strict=True)]
Json = dict[str, Any]


class Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )


class Entity(Record):
    id: str = Field(default_factory=lambda: uuid4().hex)


class RawAsset(Entity):
    name: Text
    kind: Literal["video"] = "video"
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int
    media_url: str
    media_type: str
    width: int
    height: int
    codec: str
    has_audio: bool
    thumbnail_url: str
    fps: float
    frame_count: int = Field(gt=0)
    media_end_s: float
    duration_s: float
    clock: Literal["decoded_pts", "packet_pts"]
    pts_origin_s: float
    pts_shift_s: float = 0
    discarded_packets: int = 0


class VideoClock(Record):
    frame_times_s: tuple[float, ...]
    media_end_s: float
    pts_origin_s: float
    pts_shift_s: float = 0


ClockReader = Callable[[RawAsset], VideoClock]


class ClipInput(Record):
    name: Text
    asset_id: str
    start_frame: Frame
    end_frame: Frame
    view_kind: Literal["full", "clip"] = "clip"


class ClipView(ClipInput, Entity):
    pass


class DatasetInput(Record):
    name: Text
    description: str = Field(default="", max_length=2000)
    source_dataset_id: str | None = None
    sample_ids: list[str] = Field(default_factory=list, max_length=10000)
    frozen: bool = False

    @field_validator("sample_ids")
    @classmethod
    def unique_sample_ids(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("Dataset sample_ids must not contain duplicates")
        return value


class Dataset(DatasetInput, Entity):
    pass


class Channel(Record):
    kind: Literal["video"] = "video"
    slot: Slot
    clip_id: str
    offset_s: float = Field(default=0, ge=0)
    anchor_frame: Frame | None = None


class SampleInput(Record):
    source_sample_id: str | None = None
    name: Text
    dataset_id: str | None = None
    channels: list[Channel] = Field(min_length=1, max_length=32)

    @field_validator("channels")
    @classmethod
    def unique_slots(cls, value: list[Channel]) -> list[Channel]:
        if len({ch.slot for ch in value}) != len(value):
            raise ValueError("Channel slots must be unique within the sample")
        return value


class Sample(SampleInput, Entity):
    revision: int = 1


class EditInput(Record):
    name: Text | None = None
    channels: list[Channel] | None = Field(default=None, min_length=1, max_length=32)
    expected_revision: int | None = None


ATOMIC_WIDGETS = {
    "single_choice",
    "multi_choice",
    "number",
    "text",
    "keyframe_timestamp",
    "temporal_segment",
    "spatial_observations",
}


def widget(prop: dict) -> str:
    kind = prop.get("type")
    if kind == "string":
        return "single_choice" if "enum" in prop else "text"
    if kind == "array":
        if prop.get("x-widget") in {"event_group", "spatial_observations"}:
            return prop["x-widget"]
        return "multi_choice"
    if kind in {"number", "integer"}:
        return "number"
    if kind == "object" and prop.get("x-widget") in {
        "keyframe_timestamp",
        "temporal_segment",
    }:
        return prop["x-widget"]
    raise ValueError("Unsupported annotation field")


def _keys(spec: dict, allowed: set[str]) -> None:
    if not isinstance(spec, dict) or set(spec) - (
        allowed | {"type", "title", "description"}
    ):
        raise ValueError("Unsupported schema keyword")


def _options(choices):
    if not isinstance(choices, list) or not 1 <= len(choices) <= 128:
        raise ValueError("Expected 1 to 128 choices")
    if not all(isinstance(s, str) and s.strip() for s in choices):
        raise ValueError("Options must be nonempty strings")
    if len(set(choices)) != len(choices):
        raise ValueError("Duplicate options")


def _bounds(prop, low, high, limit):
    first = prop.get(low, 0)
    last = prop.get(high, limit)
    if (
        type(first) is not int
        or type(last) is not int
        or not 0 <= first <= last <= limit
    ):
        raise ValueError(f"Invalid {low}/{high} bounds")


def _object(spec):
    _keys(spec, {"properties", "required", "additionalProperties", "x-widget"})
    if (
        spec.get("type") != "object"
        or spec.get("additionalProperties", False) is not False
    ):
        raise ValueError("Expected an object of named fields")
    props = spec.get("properties")
    if not isinstance(props, dict) or not 1 <= len(props) <= 64:
        raise ValueError("A definition must contain 1 to 64 fields")
    if not set(spec.get("required", [])) <= props.keys():
        raise ValueError("Unknown required field")
    return props


def _check_field(key: str, prop: dict, allow_group: bool = True) -> None:
    if not key or len(key) > 120 or not isinstance(prop, dict):
        raise ValueError("Invalid definition field")
    kind = widget(prop)
    if prop.get("x-widget", kind) != kind:
        raise ValueError("Field type differs from its widget")
    if kind == "spatial_observations":
        if not allow_group:
            raise ValueError(
                "Spatial observations require a top-level annotation field"
            )
        _keys(prop, {"x-widget", "items", "minItems", "maxItems"})
        _bounds(prop, "minItems", "maxItems", MAX_OBSERVATIONS)
        complete_spatial_schema(prop)
        return
    if kind == "event_group":
        if not allow_group:
            raise ValueError("Nested event groups are not supported")
        _keys(prop, {"x-widget", "items", "minItems", "maxItems"})
        _bounds(prop, "minItems", "maxItems", 200)
        item_spec = prop.get("items")
        if not isinstance(item_spec, dict):
            raise ValueError("Event group requires an object item schema")
        for sub_key, sub_prop in _object(item_spec).items():
            _check_field(sub_key, sub_prop, allow_group=False)
        return
    if kind == "single_choice":
        _keys(prop, {"x-widget", "enum"})
        _options(prop["enum"])
    elif kind == "multi_choice":
        _keys(prop, {"x-widget", "items", "minItems", "maxItems", "uniqueItems"})
        spec = prop.get("items")
        if not isinstance(spec, dict) or spec.get("type") != "string":
            raise ValueError("Multi-choice requires string options")
        _keys(spec, {"enum"})
        _options(spec.get("enum"))
        _bounds(prop, "minItems", "maxItems", len(spec["enum"]))
    elif kind == "text":
        _keys(prop, {"x-widget", "minLength", "maxLength"})
        _bounds(prop, "minLength", "maxLength", 20000)
    elif kind == "number":
        _keys(prop, {"x-widget", "minimum", "maximum"})
        low, high = prop.get("minimum", -1e308), prop.get("maximum", 1e308)
        if not -1e308 <= low <= high <= 1e308:
            raise ValueError("Invalid numerical bounds")
        if prop["type"] == "integer" and math.ceil(low) > math.floor(high):
            raise ValueError("No integer fits this range")
    else:
        fields = _object(prop)
        frame_keys = (
            {"frame"} if kind == "keyframe_timestamp" else {"start_frame", "end_frame"}
        )
        if set(fields) != frame_keys | {"slot"} or set(prop.get("required", [])) != set(
            fields
        ):
            raise ValueError("Timed answers require original frame indices and slot")
        for name, spec in fields.items():
            if name == "slot":
                _keys(spec, {"enum"})
                if spec.get("type") != "string":
                    raise ValueError("Expected a string slot")
                if "enum" in spec:
                    _options(spec["enum"])
            else:
                _keys(spec, {"minimum"})
                if (
                    spec.get("type") != "integer"
                    or type(spec.get("minimum", 0)) is not int
                    or spec.get("minimum", 0) < 0
                ):
                    raise ValueError("Frame indices must be nonnegative integers")


def check_definition_schema(schema: Json) -> None:
    # Limit the JSON Schema dialect to widgets the form and runner can represent.
    for key, prop in _object(schema).items():
        _check_field(key, prop, allow_group=True)


class FieldConstraint(Record):
    kind: Literal[
        "strictly_increasing", "non_decreasing", "distinct_frames", "same_slot"
    ]
    fields: list[str] = Field(min_length=2, max_length=32)
    scope: str | None = None
    message: str = Field(default="", max_length=300)

    @field_validator("fields")
    @classmethod
    def unique_fields(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("Constraint fields must be distinct")
        return value


class DefinitionInput(Record):
    source_definition_id: str | None = None
    name: Text
    dataset_id: str | None = None
    version: Text
    input_contract: str = Field(default="", max_length=4000)
    guidelines: str = Field(min_length=1, max_length=20000)
    answer_contract: str = Field(default="", max_length=4000)
    constraints: list[FieldConstraint] = Field(default_factory=list, max_length=32)
    answer_schema: Json = Field(alias="schema")

    @field_validator("answer_schema")
    @classmethod
    def validate_schema(cls, value: Json) -> Json:
        from jsonschema.exceptions import SchemaError

        try:
            check_definition_schema(value)
            Draft202012Validator.check_schema(value)
        except (SchemaError, TypeError) as exc:
            raise ValueError("Invalid annotation JSON Schema") from exc
        return value

    @model_validator(mode="after")
    def validate_constraints(self) -> DefinitionInput:
        top_props = self.answer_schema["properties"]
        for constraint in self.constraints:
            if constraint.scope is None:
                props = top_props
            else:
                group = top_props.get(constraint.scope)
                if not group or widget(group) != "event_group":
                    raise ValueError(
                        f"Constraint scope {constraint.scope} must be an event_group field"
                    )
                props = group["items"]["properties"]
            for field_name in constraint.fields:
                if field_name not in props:
                    raise ValueError(
                        f"Constraint references unknown field: {field_name}"
                    )
                kind = widget(props[field_name])
                if constraint.kind == "same_slot":
                    if kind not in {"keyframe_timestamp", "temporal_segment"}:
                        raise ValueError(
                            f"same_slot constraint requires temporal fields: {field_name}"
                        )
                elif kind != "keyframe_timestamp":
                    raise ValueError(
                        f"{constraint.kind} constraint requires keyframe_timestamp fields: {field_name}"
                    )
        return self


class AnnotationDefinition(DefinitionInput, Entity):
    pass


class AnnotatorInput(Record):
    name: Text
    type: Literal["human", "ai"]


class Annotator(AnnotatorInput, Entity):
    pass


class ResultInput(Record):
    expected_revision: int | None = Field(default=None, exclude=True)
    sample_id: str
    definition_id: str
    annotator_id: str
    status: Literal["completed", "skipped", "voided"] = "completed"
    answer: Json = Field(default_factory=dict)
    reason: str = Field(default="", max_length=2000)
    target_result_id: str | None = None
    reference_result_ids: list[str] = Field(default_factory=list, max_length=64)

    @model_validator(mode="after")
    def check_disposition(self) -> ResultInput:
        if self.status == "completed":
            if self.target_result_id is not None:
                raise ValueError("Completed results cannot set target_result_id")
        elif self.status == "skipped":
            if self.answer:
                raise ValueError("Skipped results must have an empty answer")
            if self.target_result_id is not None:
                raise ValueError("Skipped results cannot set target_result_id")
            if not self.reason.strip():
                raise ValueError("跳过样本时请填写原因")
        elif self.status == "voided":
            if self.answer:
                raise ValueError("Voided results must have an empty answer")
            if not self.target_result_id:
                raise ValueError("作废记录必须指定目标标注结果")
            if not self.reason.strip():
                raise ValueError("作废记录时请填写原因")
        if len(set(self.reference_result_ids)) != len(self.reference_result_ids):
            raise ValueError("Duplicate reference_result_ids")
        return self


class AnnotationResult(ResultInput, Entity):
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    runner: str | None = None


class VoidInput(Record):
    annotator_id: str
    reason: str = Field(min_length=1, max_length=2000)


class RunInput(Record):
    expected_revision: int | None = Field(default=None, exclude=True)
    sample_id: str
    definition_id: str
    annotator_id: str | None = None
    runner: str = "mock"
    reference_result_ids: list[str] = Field(default_factory=list, max_length=64)
    save_as_result: bool = True


class DeliveryInput(Record):
    name: Text
    note: str = Field(default="", max_length=2000)
    dataset_id: str
    definition_id: str | None = None
    annotator_id: str | None = None
    annotator_type: Literal["human", "ai"] | None = None
    selection: Literal["all", "latest_per_sample", "latest_per_annotator"] = "all"
    include_skipped: bool = False
    include_voided: bool = False
    split_group_by: Literal["none", "source_asset"] = "none"


class DeliveryManifest(DeliveryInput, Entity):
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    sample_ids: list[str] = Field(default_factory=list)
    result_ids: list[str] = Field(default_factory=list)
    definition_ids: list[str] = Field(default_factory=list)
    asset_sha256s: list[str] = Field(default_factory=list)
    # Names can change after delivery. Older manifests only have IDs.
    record_names: dict[str, str] = Field(default_factory=dict)


class Workspace(Record):
    format_version: Literal[2] = 2
    webhook_url: str = ""
    assets: list[RawAsset] = Field(default_factory=list)
    clips: list[ClipView] = Field(default_factory=list)
    datasets: list[Dataset] = Field(default_factory=list)
    samples: list[Sample] = Field(default_factory=list)
    definitions: list[AnnotationDefinition] = Field(default_factory=list)
    annotators: list[Annotator] = Field(default_factory=list)
    results: list[AnnotationResult] = Field(default_factory=list)
    deliveries: list[DeliveryManifest] = Field(default_factory=list)


def by_id(records, id_: str):
    for record in records:
        if record.id == id_:
            return record
    raise KeyError(id_)


def dataset_samples(state: Workspace, dataset_id: str) -> list[Sample]:
    """Return ordered unique samples belonging to a dataset (explicit static sample_ids + owned samples)."""
    dataset = by_id(state.datasets, dataset_id)
    by_sample = {s.id: s for s in state.samples}
    seen: set[str] = set()
    ordered: list[Sample] = []
    for sid in dataset.sample_ids:
        sample = by_sample.get(sid)
        if sample is not None and sid not in seen:
            seen.add(sid)
            ordered.append(sample)
    if not dataset.frozen:
        for sample in state.samples:
            if sample.dataset_id == dataset_id and sample.id not in seen:
                seen.add(sample.id)
                ordered.append(sample)
    return ordered


def sample_dataset_ids(state: Workspace, sample: Sample) -> set[str]:
    """All datasets containing this sample (primary dataset_id + any dataset listing sample.id)."""
    ids = {d.id for d in state.datasets if sample.id in d.sample_ids}
    if sample.dataset_id is not None:
        ds = next((d for d in state.datasets if d.id == sample.dataset_id), None)
        if ds is not None and not ds.frozen:
            ids.add(ds.id)
    return ids


def definition_matches_dataset(
    definition: AnnotationDefinition, dataset_id: str
) -> bool:
    return definition.dataset_id is None or definition.dataset_id == dataset_id


def definition_matches_sample(
    state: Workspace, definition: AnnotationDefinition, sample: Sample
) -> bool:
    if definition.dataset_id is None:
        return True
    return definition.dataset_id in sample_dataset_ids(state, sample)


def voided_result_ids(state: Workspace) -> set[str]:
    return {
        r.target_result_id
        for r in state.results
        if r.status == "voided" and r.target_result_id is not None
    }


def source_asset_groups(state: Workspace, samples: list[Sample]) -> dict[str, str]:
    """Group samples sharing any underlying RawAsset sha256 into leak-free train/val split groups."""
    clips = {c.id: c for c in state.clips}
    assets = {a.id: a for a in state.assets}
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    sample_shas: dict[str, list[str]] = {}
    for s in samples:
        shas = sorted(
            {
                assets[clips[ch.clip_id].asset_id].sha256
                for ch in s.channels
                if ch.clip_id in clips and clips[ch.clip_id].asset_id in assets
            }
        )
        sample_shas[s.id] = shas
        for sha in shas:
            parent.setdefault(sha, sha)
        for sha in shas[1:]:
            union(shas[0], sha)

    groups: dict[str, str] = {}
    for s in samples:
        shas = sample_shas[s.id]
        root = find(shas[0]) if shas else s.id
        groups[s.id] = f"asset_group:{root[:12]}"
    return groups


def play_ranges(
    state: Workspace, channels: list[Channel], clock: ClockReader
) -> dict[str, tuple[int, int]]:
    """Inclusive raw frame indices visible anywhere along the shared clip timeline."""
    bounds = []
    for channel in channels:
        clip = by_id(state.clips, channel.clip_id)
        asset = by_id(state.assets, clip.asset_id)
        times = clock(asset).frame_times_s
        begin = times[clip.start_frame] + channel.offset_s
        end = (
            times[clip.end_frame + 1]
            if clip.end_frame + 1 < len(times)
            else asset.media_end_s
        )
        if end <= begin:
            raise ValueError(f"Offset leaves no playable time in {channel.slot}")
        bounds.append((channel, clip, times, begin, end))
    shared_duration = min(end - begin for _, _, _, begin, end in bounds)
    if any(channel.anchor_frame is not None for channel in channels):
        anchor_times = []
        for channel, clip, times, begin, _ in bounds:
            frame = channel.anchor_frame
            if frame is None:
                raise ValueError("Mark the same event on every channel")
            if not clip.start_frame <= frame <= clip.end_frame:
                raise ValueError(f"Event frame is outside the clip in {channel.slot}")
            event = round(times[frame] - begin, 12)
            if not 0 <= event < round(shared_duration, 12):
                raise ValueError(
                    f"Event lies outside the shared interval in {channel.slot}"
                )
            anchor_times.append(event)
        if max(anchor_times) - min(anchor_times) > 0.000001:
            raise ValueError(
                "Channel offsets do not align the marked event within 1 microsecond"
            )
    # Round computed seconds to a picosecond to avoid a float ULP selecting
    # the next frame exactly at an exclusive clip boundary.
    return {
        channel.slot: (
            max(clip.start_frame, bisect_right(times, round(begin, 12)) - 1),
            min(
                clip.end_frame,
                bisect_left(times, round(begin + shared_duration, 12)) - 1,
            ),
        )
        for channel, clip, times, begin, _ in bounds
    }
