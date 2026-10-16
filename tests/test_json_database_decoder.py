"""JSONB adaptation preserves the canonical value types and complete payloads."""

import json

from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine


def test_database_decoder_matches_standard_json_for_supported_values():
    values = {
        "text": "ی ك نیم\u200cفاصله ۱۲۳ English",
        "empty": [None, True, False, [], {}],
        "numbers": [0, -1, 2**100, -(2**100), 1.125, 1e-100, 1e100],
        "nested": {"offers": [{"id": "shared", "price": 12345}]},
    }
    engine = build_engine(Settings())
    try:
        with engine.connect() as connection:
            decoded, encoded = connection.execute(
                text("SELECT CAST(:value AS jsonb), CAST(CAST(:value AS jsonb) AS text)"),
                {"value": json.dumps(values, ensure_ascii=False)},
            ).one()
        # JSONB expands exponent-form numbers into PostgreSQL numeric text;
        # compare the emitted representation, rather than its input float type.
        assert decoded == json.loads(encoded)
        assert decoded["text"] == values["text"] and decoded["nested"] == values["nested"]
        assert type(decoded["numbers"][2]) is int
        assert type(decoded["numbers"][4]) is float
    finally:
        engine.dispose()
