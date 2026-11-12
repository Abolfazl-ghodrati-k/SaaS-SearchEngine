"""Fresh interpreter; credentials/cursors travel only through stdin."""

import json
import sys

from fastapi.testclient import TestClient

from search_platform.main import app

payload = json.load(sys.stdin)
with TestClient(app) as client:
    response = client.post(
        payload["path"],
        json=payload["request"],
        headers={"Authorization": "Bearer " + payload["bearer"]},
    )
    print(json.dumps({"status": response.status_code, "body": response.json()}))
