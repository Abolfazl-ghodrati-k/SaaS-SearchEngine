"""Run the real-HTTP, one-user diagnostic instead of the retired TestClient probe.

Accepts run_diagnostic_load.py's CLI arguments and forces a one-user smoke phase.
SQL traces come from opt-in V2 instrumentation in the measured API workers. The
private credentials manifest must be supplied explicitly; payloads, SQL parameters
and cursors are never serialized by this entry point.
"""

import runpy
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.argv.extend(["--phase", "smoke", "--vus", "1"])
    runpy.run_path(str(Path(__file__).with_name("run_diagnostic_load.py")), run_name="__main__")
