import os
from time import sleep
from uuid import UUID

import redis
import sqlalchemy as sa
from celery import Celery
from kombu.exceptions import OperationalError

from resolve import db, delivery

app = Celery("resolve", broker=os.environ["RESOLVE_BROKER_URL"])
app.conf.update(
    task_default_queue="resolve",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_ignore_result=True,
    worker_prefetch_multiplier=1,
    worker_enable_remote_control=False,
    accept_content=["json"],
    task_serializer="json",
    broker_transport_options={
        "visibility_timeout": 60,
        "unacked_restore_interval": 5,
        "unacked_restore_throttle": 1,
        "polling_interval": 3,
        "socket_timeout": 8,
        "socket_connect_timeout": 3,
    },
    broker_connection_retry_on_startup=True,
)
engine = db.engine_for()
broker = redis.Redis.from_url(
    os.environ["RESOLVE_BROKER_URL"], socket_timeout=3, socket_connect_timeout=3
)


def execute(identifier: str) -> str:
    try:
        event = UUID(identifier)
    except (ValueError, TypeError, AttributeError):
        return "ignored"
    return delivery.handle(engine, event)


task = app.task(name="resolve.process")(execute)


def publish_one() -> bool:
    prefix = app.conf.broker_transport_options.get("global_keyprefix", "")
    if broker.llen(prefix + app.conf.task_default_queue):
        return False
    with engine.begin() as conn:
        event = delivery.reserve(conn)
    if not event:
        return False
    task.apply_async(args=[str(event)], retry=False)
    with engine.begin() as conn:
        conn.execute(
            db.outbox.update()
            .where(db.outbox.c.id == event)
            .values(published_at=sa.func.clock_timestamp())
        )
    return True


def relay() -> None:
    while True:
        try:
            if not publish_one():
                sleep(0.5)
        except (OperationalError, sa.exc.OperationalError, redis.RedisError, OSError):
            sleep(2)


if __name__ == "__main__":
    relay()
