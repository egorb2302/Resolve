import json
import os
import sys
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from resolve import graph
from resolve.api import create_app

advance = graph.advance


def stop_after_checkpoint(*args: Any) -> graph.Progress:
    result = advance(*args)
    if result.events[-1].node == "operations":
        os._exit(73)
    return result


if __name__ == "__main__":
    data = json.load(sys.stdin)
    with TestClient(create_app(), base_url="http://testserver/api/v1/") as client:
        with patch("resolve.graph.advance", stop_after_checkpoint):
            client.post(data["path"], headers=data["headers"])
