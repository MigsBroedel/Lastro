"""One JSON log line per tool call. Goes to stderr: stdout carries the MCP protocol."""

import json
import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

logger = logging.getLogger("lastro.tools")


@contextmanager
def trace_tool_call(tool: str, **arguments: Any) -> Iterator[dict[str, Any]]:
    """Yields the log record, so the tool can add details to it."""
    record: dict[str, Any] = {"tool": tool, "trace_id": uuid.uuid4().hex, "arguments": arguments}
    started = time.perf_counter()
    try:
        yield record
    except Exception as error:
        record["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        record["duration_ms"] = round((time.perf_counter() - started) * 1000)
        logger.info(json.dumps(record, default=str, ensure_ascii=False))
