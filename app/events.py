import asyncio
import logging
from typing import Any, Protocol

from discordia_pubsub import Bus, new_envelope
from fastapi import Request

logger = logging.getLogger(__name__)

PRODUCER = "community"


class EventPublisher(Protocol):
    def publish(self, event_type: str, data: dict[str, Any], correlation_id: str) -> None: ...


class BusEventPublisher:
    """Publishes from community's sync handlers through the async pubsub client.

    Captures the running event loop at construction time (inside the async lifespan)
    and uses run_coroutine_threadsafe to hand the coroutine back to that loop from
    any sync endpoint thread. Best effort: a failure is logged, never raised.
    """

    def __init__(self, bus: Bus) -> None:
        self._bus = bus
        self._loop = asyncio.get_event_loop()

    def publish(self, event_type: str, data: dict[str, Any], correlation_id: str = "") -> None:
        try:
            event = new_envelope(event_type, PRODUCER, data, correlation_id=correlation_id)
        except Exception:
            logger.exception("event not built", extra={"eventType": event_type})
            return

        def _on_done(future: asyncio.Future) -> None:
            exc = future.exception()
            if exc:
                logger.error(
                    "event publish failed",
                    exc_info=exc,
                    extra={
                        "eventType": event_type,
                        "eventId": event.event_id,
                        "correlationId": event.correlation_id,
                    },
                )

        future = asyncio.run_coroutine_threadsafe(self._bus.publish(event), self._loop)
        future.add_done_callback(_on_done)


class DisabledEventPublisher:
    """EVENT_BUS_ENABLED=false (tests, community running alone): log and drop."""

    def publish(self, event_type: str, data: dict[str, Any], correlation_id: str = "") -> None:
        logger.warning("event bus disabled, dropping %s", event_type)


def get_event_publisher(request: Request) -> EventPublisher:
    return request.app.state.event_publisher
