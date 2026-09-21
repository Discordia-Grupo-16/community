import json
import logging
import uuid
from datetime import datetime, timezone

import pika

from app.config import settings

logger = logging.getLogger(__name__)

EXCHANGE = "discordia.events"
_MAX_RETRIES = 3


def _build_envelope(event_type: str, data: dict, correlation_id: str) -> bytes:
    return json.dumps(
        {
            "eventId": str(uuid.uuid4()),
            "eventType": event_type,
            "eventVersion": 1,
            "occurredAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "correlationId": correlation_id,
            "causationId": "",
            "producer": "community",
            "data": data,
        }
    ).encode()


def publish(event_type: str, data: dict, correlation_id: str = "") -> None:
    """Publica un evento al bus. Reintenta hasta 3 veces y loguea si falla — nunca levanta."""
    body = _build_envelope(event_type, data, correlation_id)
    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            conn = pika.BlockingConnection(pika.URLParameters(settings.rabbitmq_url))
            ch = conn.channel()
            ch.exchange_declare(exchange=EXCHANGE, exchange_type="topic", durable=True)
            ch.basic_publish(
                exchange=EXCHANGE,
                routing_key=event_type,
                body=body,
                properties=pika.BasicProperties(
                    content_type="application/json",
                    delivery_mode=2,
                ),
            )
            conn.close()
            return
        except Exception as exc:
            logger.error(
                "rabbitmq publish attempt %d/%d failed [%s]: %s",
                attempt,
                _MAX_RETRIES,
                event_type,
                exc,
            )
    logger.error("rabbitmq publish gave up after %d attempts [%s]", _MAX_RETRIES, event_type)
