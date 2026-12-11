"""Local FastAPI application. Run with python -m ripple."""

from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
import asyncio
import logging
import os
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .demo import seed_demo
from .project_io import ImportSizeError, MAX_IMPORT_BYTES, parse_project
from .store import ConflictError, NotFoundError, RippleStore, ValidationError

STATIC = Path(__file__).parent / "static"


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ItemCreate(InputModel):
    kind: Literal["Source", "Assumption", "Decision", "Task"]
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=20000)


class ItemEdit(InputModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=20000)
    expected_revision: int = Field(strict=True, ge=1)


class DependencyCreate(InputModel):
    dependent_id: str = Field(min_length=1, max_length=100)
    basis_id: str = Field(min_length=1, max_length=100)
    expected_revision: int = Field(strict=True, ge=1)


class ReviewCreate(InputModel):
    impact_ids: list[str] = Field(min_length=1, max_length=1000)
    comment: str = Field(min_length=1, max_length=4000)
    expected_revision: int = Field(strict=True, ge=1)


def create_app(database=None, *, demo=True):
    database = Path(database or os.environ.get("RIPPLE_DATABASE", "data/ripple.rl"))

    @asynccontextmanager
    async def lifespan(app):
        database.parent.mkdir(parents=True, exist_ok=True)
        # Relate connections are thread-affine, not just mutually exclusive.
        # Construct, use and close this connection on the same dedicated worker.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="ripple-db") as worker:
            def initialize():
                store = RippleStore(database)
                try:
                    if demo and not store.list_items():
                        seed_demo(store)
                    return store
                except BaseException:
                    store.close()
                    raise

            loop = asyncio.get_running_loop()
            store = await loop.run_in_executor(worker, initialize)
            app.state.store = store
            app.state.worker = worker
            try:
                yield
            finally:
                await loop.run_in_executor(worker, store.close)

    app = FastAPI(title="Ripple local API", version="0.1.0", lifespan=lifespan)

    async def call(request, method, *args, **kwargs):
        def operation():
            store = request.app.state.store
            token = request.headers.get("X-Ripple-Workspace-Version")
            if (token is not None and method in {"create_item", "update_item", "add_dependency", "confirm_review"}
                    and token != store._version()):
                raise ConflictError("The workspace changed; reload the latest workspace before saving.")
            return getattr(store, method)(*args, **kwargs)
        return await asyncio.get_running_loop().run_in_executor(request.app.state.worker, operation)

    def error(status, code, message):
        return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})

    @app.exception_handler(ValidationError)
    async def invalid(_request, exc):
        return error(422, "validation_error", str(exc))

    @app.exception_handler(ImportSizeError)
    async def oversized_import(_request, exc):
        return error(413, "import_too_large", str(exc))

    @app.exception_handler(NotFoundError)
    async def missing(_request, exc):
        return error(404, "not_found", str(exc))

    @app.exception_handler(ConflictError)
    async def conflict(_request, exc):
        return error(409, "conflict", str(exc))

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, exc):
        message = "; ".join(f"{'.'.join(str(p) for p in e['loc'][1:])}: {e['msg']}" for e in exc.errors())
        return error(422, "validation_error", message)

    @app.exception_handler(Exception)
    async def unexpected(_request, exc):
        logging.getLogger("ripple").exception("Request failed", exc_info=exc)
        return error(500, "server_error", "Could not complete this operation. Your last saved state is retained.")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/workspace")
    async def workspace(request: Request):
        return await call(request, "workspace_snapshot")

    @app.get("/api/items/{item_id}")
    async def details(item_id: str, request: Request):
        return await call(request, "item_details", item_id)

    @app.post("/api/items", status_code=201)
    async def create_item(body: ItemCreate, request: Request):
        return await call(request, "create_item", **body.model_dump())

    @app.patch("/api/items/{item_id}")
    async def edit_item(item_id: str, body: ItemEdit, request: Request):
        return await call(request, "update_item", item_id, **body.model_dump())

    @app.post("/api/dependencies", status_code=201)
    async def create_dependency(body: DependencyCreate, request: Request):
        return await call(request, "add_dependency", **body.model_dump())

    @app.get("/api/reviews")
    async def reviews(request: Request):
        return await call(request, "review_queue")

    @app.post("/api/items/{item_id}/reviews", status_code=201)
    async def confirm(item_id: str, body: ReviewCreate, request: Request):
        return await call(request, "confirm_review", item_id, **body.model_dump())

    @app.post("/api/demo", status_code=201)
    async def load_demo(request: Request):
        def load():
            seed_demo(request.app.state.store)
            return request.app.state.store.workspace_snapshot()
        return await asyncio.get_running_loop().run_in_executor(request.app.state.worker, load)

    async def read_import(request):
        # Count actual streamed bytes, not just the caller's Content-Length.
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_IMPORT_BYTES:
                raise ImportSizeError("The JSON file must be at most 1 MiB")
            chunks.append(chunk)
        return parse_project(b"".join(chunks))

    import_body = {"requestBody": {"required": True, "content": {"application/json": {
        "schema": {"type": "object", "required": ["schema_version", "items", "dependencies"]}}}}}

    @app.post("/api/import/validate", openapi_extra=import_body)
    async def preview_import(request: Request):
        """Validate the raw project JSON without modifying the current workspace."""
        project = await read_import(request)
        return await call(request, "preview_import", project)

    @app.post("/api/import", status_code=201, openapi_extra=import_body)
    async def import_project(request: Request,
                             expected_version: str = Header(alias="X-Ripple-Workspace-Version", min_length=1, max_length=100),
                             replace: Literal["true", "false"] = Header(default="false", alias="X-Ripple-Replace")):
        """Import a new baseline; nonempty workspaces require explicit replacement."""
        project = await read_import(request)
        return await call(request, "import_project", project,
                          expected_version=expected_version, replace=replace == "true")

    @app.get("/api/import/example")
    def import_example():
        return FileResponse(Path(__file__).parent.parent / "examples" / "project.json",
                            media_type="application/json", filename="ripple-project.json")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
