import itertools
import json

from jsonschema import Draft202012Validator

from .analytics import summary
from .domain import (
    AnnotationDefinition,
    AnnotationResult,
    Annotator,
    ClipView,
    ClockReader,
    Dataset,
    DeliveryInput,
    DeliveryManifest,
    EditInput,
    FieldConstraint,
    Record,
    ResultInput,
    RunInput,
    Sample,
    VoidInput,
    Workspace,
    by_id,
    definition_matches_sample,
    play_ranges,
    voided_result_ids,
    widget,
)
from .exports import ExportView, named_records
from .repository import BaseRepository
from .runners import AlgorithmRunner, webhook_url
from .spatial import validate_observations


class Conflict(Exception):
    """The write would invalidate references or overwrite a later edit."""


def _validate_atomic_values(
    props: dict, values: dict, ranges: dict[str, tuple[int, int]], prefix: str = ""
) -> None:
    for key, value in values.items():
        label = f"{prefix}{key}"
        if key not in props:
            raise ValueError(f"Undeclared field: {label}")
        kind = widget(props[key])
        if kind == "multi_choice" and len(value) != len(set(value)):
            raise ValueError(f"Duplicate option in {label}")
        if kind == "number" and abs(value) > 1e308:
            raise ValueError(f"Number too large in {label}")
        if kind == "text" and len(value) > 20000:
            raise ValueError(f"Text too long in {label}")
        if kind == "spatial_observations":
            validate_observations(value, ranges)
            continue
        if kind == "event_group":
            if len(value) > 200:
                raise ValueError(f"Too many events in {label}")
            item_props = props[key]["items"]["properties"]
            for idx, item in enumerate(value):
                _validate_atomic_values(
                    item_props, item, ranges, prefix=f"{label}[{idx}]."
                )
            continue
        if kind not in {"keyframe_timestamp", "temporal_segment"}:
            continue
        fields = (
            ("frame",) if kind == "keyframe_timestamp" else ("start_frame", "end_frame")
        )
        if set(value) != {"slot", *fields} or any(
            type(value[f]) is not int for f in fields
        ):
            raise ValueError(
                "Timed answer must contain a slot and integer frame indices"
            )
        bounds = ranges.get(value["slot"])
        if (
            bounds is None
            or not bounds[0] <= value[fields[0]] <= value[fields[-1]] <= bounds[1]
        ):
            raise ValueError(
                f"{label} lies outside the sample's aligned range or has reversed endpoints"
            )


def _check_constraints_on_object(
    constraints: list[FieldConstraint], values: dict, props: dict, prefix: str = ""
) -> None:
    for c in constraints:
        present = [(f, values[f]) for f in c.fields if f in values]
        if len(present) < 2:
            continue
        titles = [props[f].get("title") or f for f, _ in present]
        custom = c.message.strip()
        if c.kind == "same_slot":
            slots = {v["slot"] for _, v in present}
            if len(slots) > 1:
                raise ValueError(
                    custom or f"{prefix}字段（{'、'.join(titles)}）须位于同一通道槽位"
                )
        elif c.kind == "distinct_frames":
            coords = [(v["slot"], v["frame"]) for _, v in present]
            if len(coords) != len(set(coords)):
                raise ValueError(
                    custom or f"{prefix}关键帧（{'、'.join(titles)}）帧号不能重复"
                )
        elif c.kind in {"strictly_increasing", "non_decreasing"}:
            slots = {v["slot"] for _, v in present}
            if len(slots) > 1:
                raise ValueError(
                    custom
                    or f"{prefix}顺序校验字段（{'、'.join(titles)}）须位于同一通道槽位"
                )
            for (f1, v1), (f2, v2) in itertools.pairwise(present):
                t1 = props[f1].get("title") or f1
                t2 = props[f2].get("title") or f2
                ok = (
                    v1["frame"] < v2["frame"]
                    if c.kind == "strictly_increasing"
                    else v1["frame"] <= v2["frame"]
                )
                if not ok:
                    op = "严格小于" if c.kind == "strictly_increasing" else "不大于"
                    raise ValueError(
                        custom
                        or f"{prefix}「{t1}」(#{v1['frame']}) 须{op}「{t2}」(#{v2['frame']})"
                    )


def _validate_reference_results(
    state: Workspace, sample_id: str, reference_result_ids: list[str]
) -> list[AnnotationResult]:
    voided = voided_result_ids(state)
    refs: list[AnnotationResult] = []
    for rid in reference_result_ids:
        ref = by_id(state.results, rid)
        if ref.sample_id != sample_id:
            raise ValueError(f"参考标注 {rid} 不属于当前样本")
        if ref.status != "completed":
            raise ValueError(f"参考标注 {rid} 不是已完成的标注结果")
        if ref.id in voided:
            raise ValueError(f"参考标注 {rid} 已被作废，不能作为算法输入")
        refs.append(ref)
    return refs


def validate_answer(state: Workspace, request: ResultInput, clock: ClockReader) -> None:
    sample = by_id(state.samples, request.sample_id)
    definition = by_id(state.definitions, request.definition_id)
    if not definition_matches_sample(state, definition, sample):
        raise ValueError("Sample and definition must belong to the same dataset")
    if request.reference_result_ids:
        _validate_reference_results(state, sample.id, request.reference_result_ids)
    if request.status == "skipped":
        return
    if request.status == "voided":
        assert request.target_result_id is not None
        target = by_id(state.results, request.target_result_id)
        if target.sample_id != sample.id or target.definition_id != definition.id:
            raise ValueError("作废目标与当前样本或标注定义不匹配")
        if target.status == "voided":
            raise ValueError("无法对作废记录本身再次执行作废")
        if target.id in voided_result_ids(state):
            raise Conflict("该条标注记录已被作废")
        return
    schema = definition.answer_schema
    props = schema["properties"]
    if set(request.answer) - set(props):
        raise ValueError("Answer contains an undeclared field")
    json.dumps(request.answer, allow_nan=False)
    error = next(Draft202012Validator(schema).iter_errors(request.answer), None)
    if error:
        raise ValueError(f"Answer does not match the definition: {error.message}")
    ranges = play_ranges(state, sample.channels, clock)
    _validate_atomic_values(props, request.answer, ranges)
    top_constraints = [c for c in definition.constraints if c.scope is None]
    _check_constraints_on_object(top_constraints, request.answer, props)
    for key, prop in props.items():
        if widget(prop) == "event_group" and key in request.answer:
            group_constraints = [c for c in definition.constraints if c.scope == key]
            if not group_constraints:
                continue
            item_props = prop["items"]["properties"]
            for idx, item in enumerate(request.answer[key]):
                _check_constraints_on_object(
                    group_constraints,
                    item,
                    item_props,
                    prefix=f"{prop.get('title') or key}[#{idx + 1}]：",
                )


def _check_revision(sample, expected_revision):
    if expected_revision is not None and sample.revision != expected_revision:
        raise Conflict("样本对齐参数已改变，请刷新后重新检查")


_ENTITY_LABELS = {
    "ClipView": "素材视图",
    "Dataset": "数据集",
    "Sample": "样本",
    "AnnotationDefinition": "标注定义",
    "AnnotationResult": "标注记录",
    "DeliveryManifest": "交付清单",
}


def _describe_ref(state: Workspace, record) -> str:
    label = _ENTITY_LABELS.get(type(record).__name__, type(record).__name__)
    if isinstance(record, AnnotationResult):
        sample = next((s.name for s in state.samples if s.id == record.sample_id), "")
        who = next(
            (a.name for a in state.annotators if a.id == record.annotator_id), ""
        )
        ctx = "·".join(p for p in (sample, who) if p)
        return f"{label}「{ctx}」({record.id})" if ctx else f"{label} ({record.id})"
    name = getattr(record, "name", "")
    if isinstance(record, AnnotationDefinition):
        return f"{label}「{name} · {record.version}」({record.id})"
    return f"{label}「{name}」({record.id})" if name else f"{label} ({record.id})"


def _dependents(state, collection, target):
    if collection == "assets":
        yield from (c for c in state.clips if c.asset_id == target)
    elif collection == "clips":
        yield from (
            s for s in state.samples if any(c.clip_id == target for c in s.channels)
        )
    elif collection == "datasets":
        yield from (s for s in state.samples if s.dataset_id == target)
        yield from (d for d in state.definitions if d.dataset_id == target)
        yield from (ds for ds in state.datasets if ds.source_dataset_id == target)
        yield from (m for m in state.deliveries if m.dataset_id == target)
    elif collection == "samples":
        yield from (r for r in state.results if r.sample_id == target)
        yield from (s for s in state.samples if s.source_sample_id == target)
        yield from (ds for ds in state.datasets if target in ds.sample_ids)
        yield from (m for m in state.deliveries if target in m.sample_ids)
    elif collection == "definitions":
        yield from (r for r in state.results if r.definition_id == target)
        yield from (d for d in state.definitions if d.source_definition_id == target)
        yield from (m for m in state.deliveries if target in m.definition_ids)
    elif collection == "annotators":
        yield from (r for r in state.results if r.annotator_id == target)
        yield from (m for m in state.deliveries if m.annotator_id == target)
    elif collection == "results":
        yield from (
            r
            for r in state.results
            if r.target_result_id == target or target in r.reference_result_ids
        )
        yield from (m for m in state.deliveries if target in m.result_ids)


class Platform:
    def __init__(
        self,
        repository: BaseRepository,
        runners: dict[str, AlgorithmRunner],
        exporter: ExportView,
    ):
        self.repo = repository
        self.runners = runners
        self.exporter = exporter

    def ensure_default_view(self, asset_id: str) -> ClipView:
        def change(state: Workspace) -> ClipView:
            asset = by_id(state.assets, asset_id)
            existing = next(
                (
                    c
                    for c in state.clips
                    if c.asset_id == asset_id
                    and c.view_kind == "full"
                    and c.start_frame == 0
                    and c.end_frame == asset.frame_count - 1
                ),
                None,
            )
            if existing is not None:
                return existing
            stem = asset.name.rsplit(".", 1)[0][:170]
            view = ClipView(
                name=f"{stem} · 整段默认视图",
                asset_id=asset.id,
                start_frame=0,
                end_frame=asset.frame_count - 1,
                view_kind="full",
            )
            state.clips.append(view)
            return view

        return self.repo.update(change)

    def create(self, entity: Record):
        def change(state):
            if isinstance(entity, Dataset):
                if entity.source_dataset_id is not None:
                    by_id(state.datasets, entity.source_dataset_id)
                for sid in entity.sample_ids:
                    by_id(state.samples, sid)
                collection = state.datasets
            elif isinstance(entity, Annotator):
                collection = state.annotators
            elif isinstance(entity, ClipView):
                asset = by_id(state.assets, entity.asset_id)
                if not 0 <= entity.start_frame <= entity.end_frame < asset.frame_count:
                    raise ValueError(
                        "Clip interval must contain valid raw video frame indices"
                    )
                if entity.view_kind == "full" and (
                    entity.start_frame != 0 or entity.end_frame != asset.frame_count - 1
                ):
                    raise ValueError("默认整段视图必须覆盖素材完整帧区间")
                collection = state.clips
            elif isinstance(entity, Sample):
                if entity.dataset_id is not None:
                    ds = by_id(state.datasets, entity.dataset_id)
                    if ds.frozen:
                        raise Conflict(
                            "静态数据集成员已固化，无法直接新增样本，请基于此数据集派生新数据集"
                        )
                if entity.source_sample_id is not None:
                    source = by_id(state.samples, entity.source_sample_id)
                    if (
                        source.dataset_id is not None
                        and entity.dataset_id is not None
                        and source.dataset_id != entity.dataset_id
                    ):
                        raise ValueError("Source sample belongs to a different dataset")
                play_ranges(state, entity.channels, self.repo.clock)
                collection = state.samples
            elif isinstance(entity, AnnotationDefinition):
                if entity.dataset_id is not None:
                    by_id(state.datasets, entity.dataset_id)
                if entity.source_definition_id is not None:
                    source = by_id(state.definitions, entity.source_definition_id)
                    if (
                        source.dataset_id is not None
                        and entity.dataset_id is not None
                        and source.dataset_id != entity.dataset_id
                    ):
                        raise ValueError(
                            "Source definition belongs to a different dataset"
                        )
                collection = state.definitions
            else:
                raise TypeError("Unsupported entity")
            collection.append(entity)
            return entity

        return self.repo.update(change)

    def edit(self, collection: str, record_id: str, request: EditInput):
        def change(state):
            entity = by_id(getattr(state, collection), record_id)
            if collection in {"results", "deliveries"}:
                raise Conflict("历史标注与交付清单均不可就地修改")
            if request.channels is None and request.name is None:
                raise ValueError("Specify a name or sample channels")
            if request.channels is not None:
                if collection != "samples":
                    raise ValueError("Only samples have channels")
                _check_revision(entity, request.expected_revision)
                if any(r.sample_id == record_id for r in state.results):
                    raise Conflict("该样本已有标注结果，请另存为新版本样本")
                if any(record_id in m.sample_ids for m in state.deliveries):
                    raise Conflict("该样本已被交付清单收录，请另存为新版本样本")
                if any(
                    record_id in ds.sample_ids and ds.frozen for ds in state.datasets
                ):
                    raise Conflict("该样本已被静态数据集固化收录，请另存为新版本样本")
                Sample.unique_slots(request.channels)
                play_ranges(state, request.channels, self.repo.clock)
                entity.channels = request.channels
                entity.revision += 1
            if request.name is not None:
                entity.name = request.name
            return entity

        return self.repo.update(change)

    def delete(self, collection: str, record_id: str):
        def change(state):
            records = getattr(state, collection)
            entity = by_id(records, record_id)
            if collection == "results" and entity.status == "voided":
                raise Conflict("作废记录须保留，无法删除")
            references = [
                _describe_ref(state, r)
                for r in _dependents(state, collection, record_id)
            ]
            if references:
                shown = "、".join(references[:5])
                suffix = f" 等共 {len(references)} 项" if len(references) > 5 else ""
                raise Conflict(f"无法删除，正被以下对象引用：{shown}{suffix}")
            records.remove(entity)
            return {"deleted": record_id}

        return self.repo.update(change)

    def save_answer(self, request: ResultInput, runner: str | None = None):
        def change(state):
            annotator = by_id(state.annotators, request.annotator_id)
            if (runner is None and annotator.type != "human") or (
                runner is not None and annotator.type != "ai"
            ):
                raise ValueError("Annotator type does not match the result producer")
            _check_revision(
                by_id(state.samples, request.sample_id), request.expected_revision
            )
            validate_answer(state, request, self.repo.clock)
            result = AnnotationResult(**request.model_dump(), runner=runner)
            state.results.append(result)
            return result

        return self.repo.update(change)

    def void_result(self, result_id: str, request: VoidInput) -> AnnotationResult:
        def change(state):
            target = by_id(state.results, result_id)
            annotator = by_id(state.annotators, request.annotator_id)
            if annotator.type != "human":
                raise ValueError("仅支持由人工标注员发起作废处置")
            void_input = ResultInput(
                sample_id=target.sample_id,
                definition_id=target.definition_id,
                annotator_id=request.annotator_id,
                status="voided",
                answer={},
                reason=request.reason.strip(),
                target_result_id=target.id,
            )
            validate_answer(state, void_input, self.repo.clock)
            record = AnnotationResult(**void_input.model_dump(), runner=None)
            state.results.append(record)
            return record

        return self.repo.update(change)

    def configure_webhook(self, url: str):
        def change(state):
            state.webhook_url = webhook_url(url)
            return {
                "id": "http_webhook",
                **self.runners["http_webhook"].describe(state),
            }

        return self.repo.update(change)

    def run(self, request: RunInput):
        state = self.repo.snapshot()
        sample = by_id(state.samples, request.sample_id)
        definition = by_id(state.definitions, request.definition_id)
        if not definition_matches_sample(state, definition, sample):
            raise ValueError("Select an AI annotator and a definition for this dataset")
        if request.save_as_result:
            if not request.annotator_id:
                raise ValueError(
                    "Select an AI annotator and a definition for this dataset"
                )
            annotator = by_id(state.annotators, request.annotator_id)
            if annotator.type != "ai":
                raise ValueError(
                    "Select an AI annotator and a definition for this dataset"
                )
        runner = self.runners.get(request.runner)
        if runner is None:
            raise ValueError("Unknown algorithm runner")
        _check_revision(sample, request.expected_revision)
        refs = _validate_reference_results(
            state, sample.id, request.reference_result_ids
        )
        # Never hold the manifest lock during inference. Commit only if the sample still matches.
        answer = runner.predict(
            sample, definition, state, self.repo.clock, reference_results=refs
        )
        if not request.save_as_result:
            # Validate predicted draft without persisting an AnnotationResult.
            probe_author = request.annotator_id or (
                state.annotators[0].id if state.annotators else "draft"
            )
            validate_answer(
                state,
                ResultInput(
                    sample_id=sample.id,
                    definition_id=definition.id,
                    annotator_id=probe_author,
                    answer=answer,
                    reference_result_ids=request.reference_result_ids,
                ),
                self.repo.clock,
            )
            return {
                "draft": answer,
                "runner": request.runner,
                "reference_result_ids": request.reference_result_ids,
                "sample_revision": sample.revision,
            }
        assert request.annotator_id is not None
        return self.save_answer(
            ResultInput(
                sample_id=request.sample_id,
                definition_id=request.definition_id,
                annotator_id=request.annotator_id,
                answer=answer,
                reference_result_ids=request.reference_result_ids,
                expected_revision=sample.revision,
            ),
            request.runner,
        )

    def handoff(
        self,
        sample_id: str,
        reference_result_ids: list[str] | None = None,
        include_clock: bool = False,
    ) -> dict:
        state = self.repo.snapshot()
        sample = by_id(state.samples, sample_id)
        views = [by_id(state.clips, ch.clip_id) for ch in sample.channels]
        seen_assets = set()
        assets = []
        for view in views:
            if view.asset_id in seen_assets:
                continue
            seen_assets.add(view.asset_id)
            asset = by_id(state.assets, view.asset_id)
            record = asset.model_dump()
            if include_clock:
                record["frame_times_s"] = self.repo.clock(asset).frame_times_s
            assets.append(record)
        voided = voided_result_ids(state)
        if reference_result_ids:
            selected = _validate_reference_results(
                state, sample.id, reference_result_ids
            )
        else:
            selected = [
                r
                for r in state.results
                if r.sample_id == sample.id
                and r.status == "completed"
                and r.id not in voided
            ]
        defs = {d.id: d for d in state.definitions}
        authors = {a.id: a for a in state.annotators}
        return {
            "sample": sample.model_dump(),
            "views": [v.model_dump() for v in views],
            "assets": assets,
            "reference_results": [
                {
                    "result": r.model_dump(mode="json"),
                    "definition": defs[r.definition_id].model_dump(by_alias=True)
                    if r.definition_id in defs
                    else None,
                    "annotator": authors[r.annotator_id].model_dump()
                    if r.annotator_id in authors
                    else None,
                }
                for r in selected
            ],
        }

    def create_delivery(self, request: DeliveryInput) -> DeliveryManifest:
        def change(state: Workspace) -> DeliveryManifest:
            view = self.exporter.render(
                state,
                request.dataset_id,
                request.definition_id,
                request.annotator_id,
                request.annotator_type,
                None,
                selection=request.selection,
                include_skipped=request.include_skipped,
                include_voided=request.include_voided,
                split_group_by=request.split_group_by,
            )
            delivery = DeliveryManifest(
                **request.model_dump(),
                sample_ids=[s["id"] for s in view["samples"]],
                result_ids=[r["id"] for r in view["results"]],
                definition_ids=[d["id"] for d in view["definitions"]],
                asset_sha256s=[a["sha256"] for a in view["assets"]],
                record_names={r["id"]: r["name"] for r in named_records(view)},
            )
            state.deliveries.append(delivery)
            return delivery

        return self.repo.update(change)

    def export_delivery(self, delivery_id: str, include_clock: bool = False) -> dict:
        state = self.repo.snapshot()
        delivery = by_id(state.deliveries, delivery_id)
        return self.exporter.render_delivery(
            state, delivery, self.repo.clock if include_clock else None
        )

    def stats(self, dataset_id: str | None = None):
        state = self.repo.snapshot()
        if dataset_id is not None:
            by_id(state.datasets, dataset_id)
        return summary(state, self.repo.clock, dataset_id)
