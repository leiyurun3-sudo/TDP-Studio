from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from anyio import from_thread
from fastapi import Body, FastAPI, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from filelock import Timeout

from .domain import (
    AnnotationDefinition,
    Annotator,
    AnnotatorInput,
    ClipInput,
    ClipView,
    Dataset,
    DatasetInput,
    DefinitionInput,
    DeliveryInput,
    EditInput,
    ResultInput,
    RunInput,
    Sample,
    SampleInput,
    VoidInput,
)
from .exports import JsonManifestExportView, csv_rows, jsonl
from .repository import LocalFileRepository
from .runners import HttpAdapterAlgorithmRunner, MockAlgorithmRunner
from .services import Conflict, Platform

IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}
Collection = Literal[
    "assets",
    "clips",
    "datasets",
    "samples",
    "definitions",
    "annotators",
    "results",
    "deliveries",
]


def create_app(store: Path | None = None) -> FastAPI:
    root = store or Path(
        os.environ.get(
            "TDP_STUDIO_STORE", Path(__file__).resolve().parents[1] / "data_store"
        )
    )
    repo = LocalFileRepository(root)
    runners = {
        "mock": MockAlgorithmRunner(),
        "http_webhook": HttpAdapterAlgorithmRunner(),
    }
    platform = Platform(repo, runners, JsonManifestExportView())
    app = FastAPI(title="TDP Local Studio", version="2.0")

    @app.exception_handler(KeyError)
    async def missing(_, exc):
        return JSONResponse(
            {"detail": f"Record not found: {exc.args[0]}"}, status_code=404
        )

    @app.exception_handler(ValueError)
    async def invalid(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(Conflict)
    async def conflict(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(Timeout)
    async def busy(_, exc):
        return JSONResponse(
            {"detail": "Local store is busy. Retry the request."}, status_code=503
        )

    @app.get("/api/workspace")
    def workspace():
        return repo.snapshot().model_dump(
            mode="json", by_alias=True, exclude={"webhook_url"}
        )

    @app.post("/api/assets", status_code=201)
    def import_asset(file: UploadFile):
        return repo.import_video(file.filename or "", file.file)

    @app.post("/api/assets/stream", status_code=201)
    def import_stream(name: str, request: Request):
        # Consume the raw request once. Disk writes, hashing and indexing stay on
        # this worker thread; only the ASGI receive runs on the main event loop.
        stream = request.stream()

        def chunks():
            while True:
                try:
                    yield from_thread.run(stream.__anext__)
                except StopAsyncIteration:
                    return

        return repo.import_chunks(name, chunks())

    @app.get("/api/media/{sha}")
    def media(sha: str):
        path, asset = repo.media(sha)
        # URLs are content-addressed. Reuse byte ranges across layout changes
        # without making user footage cacheable by a shared proxy.
        return FileResponse(
            path,
            media_type=asset.media_type,
            headers={"Cache-Control": "private, max-age=3600, immutable"},
        )

    @app.get("/api/assets/{asset_id}/clock")
    def get_clock(asset_id: str):
        return FileResponse(
            repo.clock_path(asset_id), media_type="application/json", headers=IMMUTABLE
        )

    @app.get("/api/assets/{sha}/thumbnail")
    def thumbnail(sha: str):
        return FileResponse(
            repo.thumbnail(sha), media_type="image/jpeg", headers=IMMUTABLE
        )

    @app.patch("/api/{collection}/{record_id}")
    def rename_or_align(collection: Collection, record_id: str, data: EditInput):
        return platform.edit(collection, record_id, data)

    @app.delete("/api/{collection}/{record_id}")
    def delete(collection: Collection, record_id: str):
        return platform.delete(collection, record_id)

    @app.post("/api/assets/{asset_id}/default-view", status_code=201)
    def default_view(asset_id: str):
        return platform.ensure_default_view(asset_id)

    @app.get("/api/samples/{sample_id}/handoff")
    def sample_handoff(
        sample_id: str,
        reference_result_ids: str | None = None,
        include_clock: bool = False,
    ):
        ids = (
            [item.strip() for item in reference_result_ids.split(",") if item.strip()]
            if reference_result_ids
            else None
        )
        return platform.handoff(sample_id, ids, include_clock)

    @app.post("/api/clips", status_code=201)
    def add_clip(data: ClipInput):
        return platform.create(ClipView(**data.model_dump()))

    @app.post("/api/datasets", status_code=201)
    def add_dataset(data: DatasetInput):
        return platform.create(Dataset(**data.model_dump()))

    @app.post("/api/samples", status_code=201)
    def add_sample(data: SampleInput):
        return platform.create(Sample(**data.model_dump()))

    @app.post("/api/definitions", status_code=201)
    def add_definition(data: DefinitionInput):
        return platform.create(AnnotationDefinition(**data.model_dump()))

    @app.post("/api/annotators", status_code=201)
    def add_annotator(data: AnnotatorInput):
        return platform.create(Annotator(**data.model_dump()))

    @app.post("/api/results", status_code=201)
    def submit(data: ResultInput):
        return platform.save_answer(data)

    @app.post("/api/results/{result_id}/void", status_code=201)
    def void_result(result_id: str, data: VoidInput):
        return platform.void_result(result_id, data)

    @app.get("/api/runners")
    def available_runners():
        state = repo.snapshot()
        return [
            {"id": key, **runner.describe(state)}
            for key, runner in platform.runners.items()
        ]

    @app.put("/api/runners/http_webhook")
    def configure_runner(url: str = Body(embed=True, max_length=2048)):
        return platform.configure_webhook(url)

    @app.post("/api/run", status_code=201)
    def run(data: RunInput):
        return platform.run(data)

    @app.post("/api/run/draft")
    def run_draft(data: RunInput):
        return platform.run(data.model_copy(update={"save_as_result": False}))

    @app.get("/api/stats")
    def stats(dataset_id: str | None = None):
        return platform.stats(dataset_id)

    def _format_export(view: dict, fmt: Literal["json", "jsonl", "csv"]):
        headers = {
            f"X-{key}-Count": str(len(view[key + "s"]))
            for key in ("sample", "clip", "asset", "result")
        }
        if fmt == "jsonl":
            return StreamingResponse(
                jsonl(view), media_type="application/x-ndjson", headers=headers
            )
        if fmt == "csv":
            return StreamingResponse(
                csv_rows(view), media_type="text/csv", headers=headers
            )
        return JSONResponse(view, headers=headers)

    @app.get("/api/export")
    def export(
        dataset_id: str,
        definition_id: str | None = None,
        annotator_id: str | None = None,
        annotator_type: Literal["human", "ai"] | None = None,
        format: Literal["json", "jsonl", "csv"] = "json",
        include_clock: bool = False,
        selection: Literal["all", "latest_per_sample", "latest_per_annotator"] = "all",
        include_skipped: bool = False,
        include_voided: bool = False,
        split_group_by: Literal["none", "source_asset"] = "none",
    ):
        view = platform.exporter.render(
            repo.snapshot(),
            dataset_id,
            definition_id,
            annotator_id,
            annotator_type,
            repo.clock if include_clock else None,
            selection=selection,
            include_skipped=include_skipped,
            include_voided=include_voided,
            split_group_by=split_group_by,
        )
        return _format_export(view, format)

    @app.post("/api/deliveries", status_code=201)
    def create_delivery(data: DeliveryInput):
        return platform.create_delivery(data)

    @app.get("/api/deliveries/{delivery_id}/export")
    def export_delivery(
        delivery_id: str,
        format: Literal["json", "jsonl", "csv"] = "json",
        include_clock: bool = False,
    ):
        view = platform.export_delivery(delivery_id, include_clock)
        return _format_export(view, format)

    from .sensor_routes import sensor_router

    app.include_router(sensor_router(platform))
    return app


app = create_app()
