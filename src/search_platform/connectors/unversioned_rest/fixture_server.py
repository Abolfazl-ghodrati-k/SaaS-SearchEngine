"""ASGI entry point for the live authoritative source fixture."""

from search_platform.connectors.unversioned_rest.fixture import FixtureState, create_fixture_app

state = FixtureState()
app = create_fixture_app(state)
