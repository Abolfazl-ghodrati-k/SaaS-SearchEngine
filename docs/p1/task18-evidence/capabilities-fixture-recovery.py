"""Remove only the four fixture tenants identified in the retained fourth-run log."""

import json
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

sys.path[:0] = [str(Path.cwd() / "src"), str(Path.cwd() / "tests")]
from conftest import dependency_inventory  # noqa: E402
from test_acceptance import cleanup_tenants  # noqa: E402
from test_indexing import cleanup_generation_rows  # noqa: E402
from test_profile_search import cleanup_second_profile  # noqa: E402

pairs = [
    [
        "acceptance-acf369fa-5aa4-42d9-acfa-0267542ab08b",
        "acceptance-be2d6dee-938b-4139-8244-006930fc3725",
    ],
    [
        "acceptance-14d0fe02-ed28-46e1-95b0-a4abf5f359b9",
        "acceptance-a1f8859e-dc4c-4655-ade1-e5af88c4a105",
    ],
]
owned_tenants = {tenant for pair in pairs for tenant in pair}
before = dependency_inventory()
assert owned_tenants <= before["tenants"]
admin = create_engine(os.environ["TEST_ADMIN_URL"])
try:
    with admin.connect() as connection:
        owned_generations = set(
            connection.execute(
                text(
                    "SELECT generation_id::text FROM platform.search_generation WHERE tenant_id=ANY(:tenants)"
                ),
                {"tenants": sorted(owned_tenants)},
            ).scalars()
        )
    for pair in pairs:
        fixture = {"admin": admin, "tenants": pair}
        cleanup_second_profile(fixture)
        cleanup_generation_rows(fixture)
        with admin.begin() as connection:
            for table in ("projection_transition", "item_materialization"):
                connection.execute(
                    text(f"DELETE FROM platform.{table} WHERE tenant_id=ANY(:tenants)"),
                    {"tenants": pair},
                )
        cleanup_tenants(admin, pair)
finally:
    admin.dispose()
after = dependency_inventory()
assert after["tenants"] == before["tenants"] - owned_tenants
assert after["generations"] == before["generations"] - owned_generations
for name in ("indexes", "databases"):
    assert after[name] == before[name]
assert not after["sessions"] - before["sessions"]
print(
    json.dumps(
        {
            "removed_owned_tenants": sorted(owned_tenants),
            "removed_owned_generations": sorted(owned_generations),
            "unrelated_resources_preserved": True,
            "retained_fourth_run_failure_evidence": True,
        },
        indent=2,
    )
)
