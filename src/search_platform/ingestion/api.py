"""Object upload and resumable, source-authorized bulk lifecycle."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.contracts.bulk import BulkCreate, ObjectChunk, RecordChunk
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import canonical_json
from search_platform.ingestion import bulk, objects
from search_platform.tenancy.authentication import Claims

router = APIRouter()


def store(request: Request) -> objects.ObjectStore:
    return objects.ObjectStore(request.app.state.settings.object_storage_directory)


@router.post("/v1/canonical/objects", status_code=201, responses=errors)
async def upload(
    request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> dict[str, Any]:
    data = bytearray()
    async for part in request.stream():
        if len(data) + len(part) > objects.MAX_BYTES:
            raise AcceptanceError(413, "OBJECT_SIZE_LIMIT", "Object exceeds 1 MiB.")
        data.extend(part)
    return objects.upload(request.app.state.engine, claims, store(request), bytes(data))


@router.post("/v1/canonical/bulk-operations", status_code=201, responses=errors)
def create(
    request: Request, body: BulkCreate, claims: Annotated[Claims, Depends(authenticate)]
) -> dict[str, Any]:
    return public(bulk.create(request.app.state.engine, claims, body))


@router.put("/v1/canonical/bulk-operations/{operation}/chunks/{ordinal}", responses=errors)
def chunk(
    request: Request,
    operation: str,
    ordinal: Annotated[int, Path(ge=0, le=999)],
    body: ObjectChunk,
    claims: Annotated[Claims, Depends(authenticate)],
) -> dict[str, Any]:
    return bulk.register(request.app.state.engine, claims, operation, ordinal, body)


@router.put("/v1/canonical/bulk-operations/{operation}/records/{ordinal}", responses=errors)
def records(
    request: Request,
    operation: str,
    ordinal: Annotated[int, Path(ge=0, le=999)],
    body: RecordChunk,
    claims: Annotated[Claims, Depends(authenticate)],
) -> dict[str, Any]:
    data = ("\n".join(canonical_json(v) for v in body.records) + "\n").encode()
    obj = objects.upload(request.app.state.engine, claims, store(request), data)
    return bulk.register(
        request.app.state.engine,
        claims,
        operation,
        ordinal,
        ObjectChunk(
            object_id=obj["object_id"], checksum=obj["checksum"], record_count=len(body.records)
        ),
    )


@router.post("/v1/canonical/bulk-operations/{operation}/actions/{action}", responses=errors)
def action(
    request: Request,
    operation: str,
    action: Literal["validate", "commit", "abort"],
    claims: Annotated[Claims, Depends(authenticate)],
) -> dict[str, Any]:
    return public(
        bulk.transition(request.app.state.engine, claims, operation, action, store(request))
    )


@router.get("/v1/canonical/bulk-operations/{operation}", responses=errors)
def status(
    request: Request, operation: str, claims: Annotated[Claims, Depends(authenticate)]
) -> dict[str, Any]:
    return public(
        bulk.transition(request.app.state.engine, claims, operation, "status", store(request))
    )


def public(value: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value[key]
        for key in (
            "operation_id",
            "state",
            "expected_chunks",
            "expected_records",
            "cursor_chunk",
            "cursor_record",
            "accepted",
            "rejected",
            "attempts",
            "duplicate",
        )
        if key in value
    }


@router.get("/v1/canonical/bulk-operations/{operation}/outcomes", responses=errors)
def outcomes(
    request: Request,
    operation: str,
    claims: Annotated[Claims, Depends(authenticate)],
    after: Annotated[int, Query(ge=-1, le=99999)] = -1,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> dict[str, Any]:
    return bulk.outcomes(request.app.state.engine, claims, operation, after, limit)
