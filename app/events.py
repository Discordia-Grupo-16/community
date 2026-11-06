import logging
from typing import Any, Protocol

import anyio.from_thread
from discordia_pubsub import Bus, new_envelope
from fastapi import Request

logger = logging.getLogger(__name__)

PRODUCER = "community"


class EventPublisher(Protocol):
    def publish(self, event_type: str, data: dict[str, Any], correlation_id: str) -> None: ...


class BusEventPublisher:
    """Publishes from community's sync handlers through the async pubsub client.

    FastAPI runs sync endpoints in an anyio worker thread; anyio.from_thread.run hands the
    coroutine back to the event loop that owns the broker connection. Best effort:
    a failure is logged, never raised.
    """

    def __init__(self, bus: Bus) -> None:
        self._bus = bus

    def publish(self, event_type: str, data: dict[str, Any], correlation_id: str = "") -> None:
        try:
            event = new_envelope(event_type, PRODUCER, data, correlation_id=correlation_id)
        except Exception:
            logger.exception("event not built", extra={"eventType": event_type})
            return
        try:
            anyio.from_thread.run(self._bus.publish, event)
        except Exception:
            logger.exception(
                "event publish failed",
                extra={
                    "eventType": event_type,
                    "eventId": event.event_id,
                    "correlationId": event.correlation_id,
                },
            )


class DisabledEventPublisher:
    """EVENT_BUS_ENABLED=false (tests, community running alone): log and drop."""

    def publish(self, event_type: str, data: dict[str, Any], correlation_id: str = "") -> None:
        logger.warning("event bus disabled, dropping %s", event_type)


def get_event_publisher(request: Request) -> EventPublisher:
    return request.app.state.event_publisher
