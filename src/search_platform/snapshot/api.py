"""Authenticated durable snapshot staging API."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response

from search_platform.canonical_acceptance.api import authenticate, errors
from search_platform.contracts.snapshot import (
    SnapshotChunk,
    SnapshotComplete,
    SnapshotCreate,
    SnapshotStatus,
)
from search_platform.contracts.snapshot_apply import SnapshotApplyStatus
from search_platform.contracts.snapshot_apply_diagnostics import SnapshotApplyDiagnostics
from search_platform.snapshot.apply import read_apply, request_apply
from search_platform.snapshot.observability import read_diagnostics
from search_platform.snapshot.service import complete, create, read, upload_chunk
from search_platform.tenancy.authentication import Claims

router = APIRouter()


@router.post(
    "/v1/snapshots",
    response_model=SnapshotStatus,
    status_code=202,
    responses={**errors, 200: {"model": SnapshotStatus}},
)
def create_snapshot(
    snapshot: SnapshotCreate,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> SnapshotStatus:
    result = create(request.app.state.engine, claims, snapshot)
    response.status_code = 200 if result.duplicate else 202
    return result


@router.put(
    "/v1/snapshots/{snapshot_id}/chunks/{chunk_number}",
    response_model=SnapshotStatus,
    status_code=202,
    responses={**errors, 200: {"model": SnapshotStatus}},
)
def put_chunk(
    snapshot_id: str,
    chunk_number: Annotated[int, Path(ge=0, le=999)],
    chunk: SnapshotChunk,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> SnapshotStatus:
    result, duplicate = upload_chunk(
        request.app.state.engine, claims, snapshot_id, chunk_number, chunk
    )
    response.status_code = 200 if duplicate else 202
    return result


@router.post(
    "/v1/snapshots/{snapshot_id}/complete",
    response_model=SnapshotStatus,
    status_code=202,
    responses={**errors, 200: {"model": SnapshotStatus}},
)
def complete_snapshot(
    snapshot_id: str,
    manifest: SnapshotComplete,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> SnapshotStatus:
    result = complete(request.app.state.engine, claims, snapshot_id, manifest)
    response.status_code = 200 if result.duplicate else 202
    return result


@router.get("/v1/snapshots/{snapshot_id}", response_model=SnapshotStatus, responses=errors)
def get_snapshot(
    snapshot_id: str,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> SnapshotStatus:
    return read(request.app.state.engine, claims, snapshot_id)


@router.post(
    "/v1/snapshots/{snapshot_id}/apply",
    response_model=SnapshotApplyStatus,
    status_code=202,
    responses={**errors, 200: {"model": SnapshotApplyStatus}},
)
def apply_snapshot(
    snapshot_id: str,
    request: Request,
    response: Response,
    claims: Annotated[Claims, Depends(authenticate)],
) -> SnapshotApplyStatus:
    result = request_apply(request.app.state.engine, claims, snapshot_id)
    response.status_code = 200 if result.duplicate else 202
    return result


@router.get(
    "/v1/snapshots/{snapshot_id}/apply",
    response_model=SnapshotApplyStatus,
    responses=errors,
)
def get_snapshot_apply(
    snapshot_id: str,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> SnapshotApplyStatus:
    return read_apply(request.app.state.engine, claims, snapshot_id)


@router.get(
    "/v1/snapshot-apply/diagnostics",
    response_model=SnapshotApplyDiagnostics,
    responses=errors,
)
def snapshot_apply_diagnostics(
    request: Request, claims: Annotated[Claims, Depends(authenticate)]
) -> SnapshotApplyDiagnostics:
    return read_diagnostics(request.app.state.engine, claims)


@router.post("/v1/snapshots/{snapshot_id}/publication", responses=errors)
def publish_snapshot(
    snapshot_id: str,
    request: Request,
    claims: Annotated[Claims, Depends(authenticate)],
) -> dict[str, object]:
    from search_platform.snapshot.atomic import publish

    return publish(request.app.state.engine, claims, snapshot_id)
