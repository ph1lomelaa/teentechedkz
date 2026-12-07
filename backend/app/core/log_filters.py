import logging


class WebSocketQueryFilter(logging.Filter):
    """Omit the chat WebSocket query string from Uvicorn request logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not isinstance(record.args, tuple) or not isinstance(record.msg, str):
            return True

        # Uvicorn sends handshake messages to uvicorn.error and ordinary HTTP
        # requests (including failed upgrade attempts) to uvicorn.access.
        if record.name == "uvicorn.error" and record.msg.startswith('%s - "WebSocket %s"'):
            path_index = 1
        elif record.name == "uvicorn.access" and record.msg == '%s - "%s %s HTTP/%s" %d':
            path_index = 2
        else:
            return True

        if len(record.args) > path_index:
            path = record.args[path_index]
            if isinstance(path, str) and path.startswith("/api/v1/ws?"):
                record.args = (*record.args[:path_index], "/api/v1/ws", *record.args[path_index + 1 :])
        return True
