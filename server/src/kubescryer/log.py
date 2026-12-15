"""One JSON line per event on stderr. Never log cluster data, prompts or credentials."""

import json
import sys
import time


def log(event: str, **fields: object) -> None:
    record = {"t": round(time.time(), 3), "event": event, **fields}
    print(json.dumps(record, default=str), file=sys.stderr, flush=True)
