import json
import math
import os
from abc import ABC, abstractmethod
from urllib.parse import urlsplit

import httpx

from .domain import (
    AnnotationDefinition,
    AnnotationResult,
    ClockReader,
    FieldConstraint,
    Sample,
    Workspace,
    by_id,
    play_ranges,
    widget,
)


class AlgorithmRunner(ABC):
    name: str

    def describe(self, state):
        return {"name": self.name, "configured": True}

    @abstractmethod
    def predict(
        self,
        sample: Sample,
        definition: AnnotationDefinition,
        state: Workspace,
        clock: ClockReader,
        reference_results: list[AnnotationResult] | None = None,
    ) -> dict: ...


def _mock_object(
    properties: dict,
    required: list[str],
    ranges: dict[str, tuple[int, int]],
    constraints: list[FieldConstraint],
    scope: str | None = None,
) -> dict:
    answer = {}
    ordered_offsets: dict[str, int] = {}
    for constraint in constraints:
        if constraint.scope != scope:
            continue
        if constraint.kind in {"strictly_increasing", "distinct_frames"}:
            for idx, field_name in enumerate(constraint.fields):
                ordered_offsets[field_name] = max(
                    ordered_offsets.get(field_name, 0), idx
                )
    for key, spec in properties.items():
        kind = widget(spec)
        if kind == "single_choice":
            answer[key] = spec["enum"][0]
        elif kind == "multi_choice":
            size = max(spec.get("minItems", 0), min(spec.get("maxItems", 1), 1))
            answer[key] = spec["items"]["enum"][:size]
        elif kind == "number":
            val = max(
                spec.get("minimum", -math.inf),
                min(0, spec.get("maximum", math.inf)),
            )
            if spec["type"] == "integer":
                val = math.ceil(val) if val > 0 else math.floor(val)
            answer[key] = val
        elif kind == "text":
            answer[key] = "模拟结果".ljust(spec.get("minLength", 0), "·")[
                : spec.get("maxLength", 20000)
            ]
        elif kind == "spatial_observations":
            if not spec.get("minItems", 0):
                answer[key] = []
            elif key in required:
                raise ValueError("此定义要求画面观测，请手工绘制或接入视觉算法")
        elif kind == "event_group":
            item_spec = spec["items"]
            count = max(spec.get("minItems", 0), min(spec.get("maxItems", 1), 1))
            answer[key] = [
                _mock_object(
                    item_spec["properties"],
                    item_spec.get("required", []),
                    ranges,
                    constraints,
                    scope=key,
                )
                for _ in range(count)
            ]
        else:
            fields = spec["properties"]
            slots = fields["slot"].get("enum", list(ranges))
            for slot in slots:
                if slot not in ranges:
                    continue
                start, end = ranges[slot]
                if kind == "keyframe_timestamp":
                    offset = ordered_offsets.get(key, 0)
                    frame = max(start, fields["frame"].get("minimum", 0)) + offset
                    if frame <= end:
                        answer[key] = {"slot": slot, "frame": frame}
                        break
                else:
                    first = max(start, fields["start_frame"].get("minimum", 0))
                    if first <= end and fields["end_frame"].get("minimum", 0) <= end:
                        answer[key] = {
                            "slot": slot,
                            "start_frame": first,
                            "end_frame": end,
                        }
                        break
            else:
                if key in required:
                    raise ValueError(f"No eligible channel for {key}")
    return answer


class MockAlgorithmRunner(AlgorithmRunner):
    """Deterministic schema fixture. Never evaluates pixels or predicts model quality."""

    name = "模拟算法"

    def predict(self, sample, definition, state, clock, reference_results=None):
        ranges = play_ranges(state, sample.channels, clock)
        return _mock_object(
            definition.answer_schema["properties"],
            definition.answer_schema.get("required", []),
            ranges,
            definition.constraints,
            scope=None,
        )


def webhook_url(url: str) -> str:
    if not url:
        return ""
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.port == 0
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or any(ord(c) <= 32 or c == "\\" for c in url)
    ):
        raise ValueError("使用无凭据、无查询参数的 HTTP(S) 地址")
    if parts.hostname not in {"localhost", "127.0.0.1", "::1"}:
        allowed = os.getenv("TDP_STUDIO_WEBHOOK_ORIGINS", "")
        origin = f"{parts.scheme}://{parts.netloc}".lower()
        if parts.scheme != "https" or origin not in {
            x.strip().lower() for x in allowed.split(",")
        }:
            raise ValueError("远程 HTTPS 服务须先列入 TDP_STUDIO_WEBHOOK_ORIGINS")
    return url


class HttpAdapterAlgorithmRunner(AlgorithmRunner):
    name = "HTTP 算法服务"

    def describe(self, state):
        return {
            "name": self.name,
            "configured": bool(state.webhook_url),
            "url": state.webhook_url,
        }

    def predict(self, sample, definition, state, clock, reference_results=None):
        url = webhook_url(state.webhook_url)
        if not url:
            raise ValueError("请先设置 HTTP 算法服务地址")
        refs = []
        for channel in sample.channels:
            clip = by_id(state.clips, channel.clip_id)
            asset = by_id(state.assets, clip.asset_id)
            refs.append(
                {
                    "slot": channel.slot,
                    "clip": clip.model_dump(),
                    "asset": asset.model_dump(),
                }
            )
        ref_annotations = []
        if reference_results:
            defs = {d.id: d for d in state.definitions}
            authors = {a.id: a for a in state.annotators}
            for item in reference_results:
                ref_def = defs.get(item.definition_id)
                ref_author = authors.get(item.annotator_id)
                ref_annotations.append(
                    {
                        "result": item.model_dump(mode="json"),
                        "definition": ref_def.model_dump(by_alias=True)
                        if ref_def
                        else None,
                        "annotator": ref_author.model_dump() if ref_author else None,
                    }
                )
        payload = {
            "sample": sample.model_dump(),
            "definition": definition.model_dump(by_alias=True),
            "media_refs": refs,
            "reference_results": ref_annotations,
        }
        try:
            with httpx.stream(
                "POST",
                url,
                json=payload,
                timeout=20,
                follow_redirects=False,
                trust_env=False,
            ) as response:
                response.raise_for_status()
                body = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    if len(body) + len(chunk) > 1024 * 1024:
                        raise ValueError("算法响应超过 1 MiB")
                    body.extend(chunk)
            result = json.loads(body)
        except (httpx.HTTPError, httpx.InvalidURL, json.JSONDecodeError) as exc:
            raise ValueError(f"HTTP 算法服务调用失败：{exc}") from exc
        if not isinstance(result, dict) or not isinstance(result.get("answer"), dict):
            raise ValueError("算法服务须返回包含 answer 对象的 JSON")  # noqa: TRY004
        return result["answer"]
