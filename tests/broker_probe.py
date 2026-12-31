import os
import sys
from unittest.mock import patch
from uuid import UUID

import redis
import sqlalchemy as sa

from resolve import delivery, worker

handle = delivery.handle


def observe(engine: sa.Engine, event: UUID) -> str:
    result = handle(engine, event)
    if str(event) != sys.argv[2]:
        os._exit(71)
    if sys.argv[1] == "crash" and result == "completed":
        os._exit(73)
    if result == "ignored" and worker.task.request.delivery_info.get("redelivered"):
        redis.Redis.from_url(os.environ["RESOLVE_BROKER_URL"]).set(
            f"{event}:observed", "yes", ex=90
        )
    return result


if __name__ == "__main__":
    worker.app.conf.update(
        task_default_queue=f"proof-{sys.argv[2]}",
        broker_transport_options={
            **worker.app.conf.broker_transport_options,
            "visibility_timeout": 1,
            "unacked_restore_interval": 1,
            "global_keyprefix": sys.argv[2] + ":",
        },
    )
    if sys.argv[1] == "publish":
        assert worker.publish_one()
    else:
        with patch("resolve.delivery.handle", observe):
            worker.app.worker_main(
                [
                    "worker",
                    "--pool=solo",
                    "--concurrency=1",
                    "--without-gossip",
                    "--without-mingle",
                    "--without-heartbeat",
                    "--loglevel=WARNING",
                ]
            )
