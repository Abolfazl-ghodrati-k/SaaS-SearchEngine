"""Durable content-addressed object adapter with authenticated ownership metadata."""

import hashlib
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.tenancy.authentication import Claims, authenticated_transaction

MAX_BYTES = 1048576


class ObjectStore:
    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    def path(self, tenant: str, source: str, checksum: str) -> Path:
        if len(checksum) != 64 or any(c not in "0123456789abcdef" for c in checksum):
            raise ValueError("Invalid checksum")
        owner = hashlib.sha256((str(len(tenant)) + ":" + tenant + source).encode()).hexdigest()
        return self.directory / owner / checksum

    def put(self, tenant: str, source: str, data: bytes) -> str:
        if len(data) > MAX_BYTES:
            raise AcceptanceError(413, "OBJECT_SIZE_LIMIT", "Object exceeds 1 MiB.")
        checksum = hashlib.sha256(data).hexdigest()
        target = self.path(tenant, source, checksum)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = target.parent / ("upload-" + uuid4().hex)
        try:
            with temporary.open("xb") as output:
                os.chmod(temporary, 0o600)
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, target)
            fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temporary.unlink(missing_ok=True)
        return checksum

    def get(self, tenant: str, source: str, checksum: str, size: int) -> bytes:
        try:
            with self.path(tenant, source, checksum).open("rb") as source_file:
                data = source_file.read(MAX_BYTES + 1)
        except OSError as exc:
            raise AcceptanceError(
                503, "OBJECT_UNAVAILABLE", "Import object unavailable; retry later.", retryable=True
            ) from exc
        if len(data) != size or hashlib.sha256(data).hexdigest() != checksum:
            raise AcceptanceError(
                409, "OBJECT_INTEGRITY_FAILURE", "Import object checksum or size differs."
            )
        return data


def upload(engine: Engine, claims: Claims, store: ObjectStore, data: bytes) -> dict[str, Any]:
    with authenticated_transaction(engine, claims) as (connection, context):
        checksum = store.put(context.tenant_id, context.source_id, data)
        row = (
            connection.execute(
                text("""INSERT INTO platform.catalog_object(tenant_id,source_id,object_id,checksum,byte_count)
          VALUES(:tenant,:source,:id,:checksum,:size) RETURNING object_id,checksum,byte_count"""),
                {
                    "tenant": context.tenant_id,
                    "source": context.source_id,
                    "id": uuid4(),
                    "checksum": checksum,
                    "size": len(data),
                },
            )
            .mappings()
            .one()
        )
        return dict(row)
