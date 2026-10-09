"""Run the unchanged activation race with 20 fresh, independently cleaned fixtures."""

import json
import time
from pathlib import Path

from conftest import dependency_inventory
from fixture_resources import fixture_resource
from test_acceptance import setup
from test_generation_activation import test_activation_first_race_routes_later_mutation_to_winner
from test_indexing import indexing
from test_projection import projection


def main():
    before = dependency_inventory()
    outcomes = []
    result = {"requested_repetitions": 20, "outcomes": outcomes, "passed": False}
    try:
        for iteration in range(20):
            began = time.monotonic()
            outcome = {"iteration": iteration + 1, "passed": False}
            outcomes.append(outcome)
            try:
                with fixture_resource(setup) as base:
                    with fixture_resource(projection, base) as projected:
                        with fixture_resource(indexing, projected) as fixture:
                            test_activation_first_race_routes_later_mutation_to_winner(fixture)
                outcome["passed"] = True
            finally:
                outcome["seconds"] = time.monotonic() - began
                after = dependency_inventory()
                outcome["resource_inventory_preserved"] = after == before
                print(json.dumps(outcome), flush=True)
                assert after == before, "Race fixture changed the dependency resource inventory"
        result["passed"] = True
    finally:
        Path("/evidence/finish-activation-race-stress-2-result.json").write_text(
            json.dumps(result, indent=2) + "\n"
        )


if __name__ == "__main__":
    main()
