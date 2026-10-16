"""Restore the declared 500-product workload through public CAS deletes.

Requires a separate PILOT_EVIDENCE_ROOT containing a copy of the original state;
historical state and HTTP transcripts stay intact.
"""

import time

from common import API, ROOT, load_state, save
from journey import item_body


def main():
    assert ROOT.name == "remediation", "Use separate remediation evidence"
    state = load_state()
    customer = state["customers"][0]
    api = API(customer)
    receipts = []
    try:
        for item in list(customer["expected"]):
            if not item.startswith("RECOVERY-"):
                continue
            current = api.get("/v1/canonical/entities/item/" + item)
            if current["lifecycle"] != "tombstoned":
                accepted = api.post(
                    "/v1/canonical/mutations",
                    item_body(
                        customer,
                        {"item_id": item},
                        operation="delete",
                        state=current,
                        event="remediation-delete-" + item,
                    ),
                )
                receipts.append(accepted["receipt_id"])
            del customer["expected"][item]
        assert all(len(c["expected"]) == 500 for c in state["customers"])
        save("state.json", state)
        start = time.perf_counter()
        while time.perf_counter() - start < 180:
            result = api.search({"q": "بازیابی"})
            if result["item_total"] == 0:
                break
            time.sleep(1)
        assert result["item_total"] == 0
        save(
            "s1-preparation.json",
            {
                "deleted_supplemental_receipts": receipts,
                "products_per_tenant": [len(c["expected"]) for c in state["customers"]],
                "canonical_exclusion_seconds": time.perf_counter() - start,
            },
        )
        print(
            "Restored 500/500/500 expected products; supplemental recovery items canonically excluded.",
            flush=True,
        )
    finally:
        api.client.close()


if __name__ == "__main__":
    main()
