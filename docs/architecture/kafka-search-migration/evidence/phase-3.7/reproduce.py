"""Reuse the frozen Phase 3.5 diagnostic, writing only to new Phase 3.7 paths.

Run from repository root with PYTHONPATH=.; all original CLI bounds apply.
No serving code or diagnostic algorithm is changed.
"""
from pathlib import Path

source = Path('qualification/kafka/phase35_campaign.py').read_text()
source = source.replace('evidence/phase-3.5', 'evidence/phase-3.7')
source = source.replace('"qualification/kafka/.runtime/phase35"', '"qualification/kafka/.runtime/phase37"')
exec(compile(source, 'qualification/kafka/phase35_campaign.py', 'exec'))
