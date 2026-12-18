"""Private immutable local bundles; loaders require an independently pinned binding."""

import json
import os
import tempfile
from pathlib import Path

from pydantic import ValidationError

from search_platform.category_intelligence.contracts import (
    CategoryBinding,
    CategoryProfileManifest,
    TaxonomySnapshot,
)
from search_platform.category_intelligence.profiles import (
    MAX_ARTIFACT_BYTES,
    LoadedCategoryProfiles,
    ProfileArtifactError,
    artifact_bytes,
    load_profile_bytes,
)


def canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def _publish(path: Path, raw: bytes) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=".profile-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        # Atomic exclusive publication: even a competing writer cannot overwrite a file.
        os.link(temporary, path)
    finally:
        os.unlink(temporary)


def write_profile_bundle(directory: Path, profiles: LoadedCategoryProfiles) -> None:
    profiles = LoadedCategoryProfiles(profiles.snapshot, profiles.artifact)
    raw = artifact_bytes(profiles.artifact)
    if len(raw) > MAX_ARTIFACT_BYTES:
        raise ProfileArtifactError("Profile file exceeds its byte budget")
    directory.mkdir(mode=0o700)
    _publish(directory / "profiles.json", raw)
    _publish(
        directory / "taxonomy.json",
        canonical_bytes(profiles.snapshot.taxonomy.model_dump(mode="json")),
    )
    # The manifest is the completion marker, published after both content files.
    _publish(
        directory / "manifest.json",
        canonical_bytes(profiles.snapshot.profiles.model_dump(mode="json")),
    )
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _read(path: Path, maximum: int) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ProfileArtifactError("Bundle file exceeds its byte budget")
    return raw


def load_profile_bundle(directory: Path, expected: CategoryBinding) -> LoadedCategoryProfiles:
    """Never take the expected version from an untrusted bundle itself in serving."""
    try:
        raw_manifest = _read(directory / "manifest.json", 64 * 1024)
        manifest = CategoryProfileManifest.model_validate_json(raw_manifest)
        if (
            manifest.scope != expected.scope
            or manifest.version != expected.profile_version
            or manifest.taxonomy_version != expected.taxonomy_version
        ):
            raise ProfileArtifactError("Profile manifest differs from the requested binding")
        raw_taxonomy = _read(directory / "taxonomy.json", 32 * 1024 * 1024)
        taxonomy = TaxonomySnapshot.model_validate_json(raw_taxonomy)
        if (
            canonical_bytes(manifest.model_dump(mode="json")) != raw_manifest
            or canonical_bytes(taxonomy.model_dump(mode="json")) != raw_taxonomy
        ):
            raise ProfileArtifactError("Bundle headers must be canonically encoded")
        return load_profile_bytes(
            _read(directory / "profiles.json", MAX_ARTIFACT_BYTES), manifest, taxonomy, expected
        )
    except (OSError, ValidationError) as exc:
        raise ProfileArtifactError("Profile bundle is incomplete, unavailable or invalid") from exc
