"""Deterministic authoritative REST fixture with trigger-only webhooks."""

from threading import Lock

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from search_platform.connectors.unversioned_rest.models import Enumeration, SourceItem, Webhook


class FixtureState:
    def __init__(self) -> None:
        self.items: dict[str, SourceItem] = {}
        self.webhooks: list[Webhook] = []
        self.failures = 0
        self.enumeration_complete = True
        self.lock = Lock()

    def change(self, item: SourceItem, event_id: str, *, emit: bool = True) -> Webhook:
        with self.lock:
            self.items[item.item_id] = item
            webhook = Webhook(event_id=event_id, item_id=item.item_id, hint="changed")
            if emit:
                self.webhooks.append(webhook)
            return webhook

    def delete(self, item_id: str, event_id: str, *, emit: bool = True) -> Webhook:
        with self.lock:
            self.items.pop(item_id, None)
            webhook = Webhook(event_id=event_id, item_id=item_id, hint="deleted")
            if emit:
                self.webhooks.append(webhook)
            return webhook

    def read(self, item_id: str) -> SourceItem | None:
        with self.lock:
            if self.failures:
                self.failures -= 1
                raise RuntimeError("controlled source failure")
            return self.items.get(item_id)

    def enumerate(self) -> Enumeration:
        with self.lock:
            if self.failures:
                self.failures -= 1
                raise RuntimeError("controlled source failure")
            return Enumeration(
                complete=self.enumeration_complete,
                items=sorted(self.items.values(), key=lambda item: item.item_id),
            )


def create_fixture_app(state: FixtureState) -> FastAPI:
    app = FastAPI(title="Unversioned REST Fixture")

    @app.get("/items", response_model=Enumeration)
    def enumerate_items() -> Enumeration:
        try:
            return state.enumerate()
        except RuntimeError as exc:
            raise HTTPException(503, "controlled source failure") from exc

    @app.get("/items/{item_id}", response_model=SourceItem)
    def get_item(item_id: str) -> SourceItem:
        try:
            item = state.read(item_id)
        except RuntimeError as exc:
            raise HTTPException(503, "controlled source failure") from exc
        if item is None:
            raise HTTPException(404, "absent")
        return item

    class Change(BaseModel):
        title: str
        active: bool
        event_id: str
        emit: bool = True

    @app.put("/control/items/{item_id}", response_model=Webhook)
    def change_item(item_id: str, change: Change) -> Webhook:
        return state.change(
            SourceItem(item_id=item_id, title=change.title, active=change.active),
            change.event_id,
            emit=change.emit,
        )

    @app.delete("/control/items/{item_id}", response_model=Webhook)
    def delete_item(item_id: str, event_id: str, emit: bool = True) -> Webhook:
        return state.delete(item_id, event_id, emit=emit)

    @app.post("/control/failures/{count}")
    def failures(count: int) -> dict[str, int]:
        state.failures = count
        return {"failures": count}

    @app.post("/control/enumeration/{complete}")
    def enumeration(complete: bool) -> dict[str, bool]:
        state.enumeration_complete = complete
        return {"complete": complete}

    return app
