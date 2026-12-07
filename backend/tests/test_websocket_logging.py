import logging

import pytest

from app.core.log_filters import WebSocketQueryFilter


@pytest.mark.parametrize(
    ("logger_name", "message", "args", "expected"),
    [
        (
            "uvicorn.error", '%s - "WebSocket %s" [accepted]',
            ("client", "/api/v1/ws?token=test-secret&other=value"),
            'client - "WebSocket /api/v1/ws" [accepted]',
        ),
        (
            "uvicorn.error", '%s - "WebSocket %s" 403',
            ("client", "/api/v1/ws?token=test-secret"),
            'client - "WebSocket /api/v1/ws" 403',
        ),
        (
            "uvicorn.access", '%s - "%s %s HTTP/%s" %d',
            ("client", "GET", "/api/v1/ws?token=test-secret", "1.1", 404),
            'client - "GET /api/v1/ws HTTP/1.1" 404',
        ),
        (
            "uvicorn.access", '%s - "%s %s HTTP/%s" %d',
            ("client", "GET", "/health?probe=ready", "1.1", 200),
            'client - "GET /health?probe=ready HTTP/1.1" 200',
        ),
    ],
)
def test_websocket_request_logs_omit_query_string(logger_name, message, args, expected):
    record = logging.LogRecord(logger_name, logging.INFO, __file__, 1, message, args, None)

    assert WebSocketQueryFilter().filter(record)
    assert record.getMessage() == expected
