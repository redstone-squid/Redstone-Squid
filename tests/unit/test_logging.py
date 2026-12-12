"""Process logging configuration tests."""

import io
import json
import logging
import logging.config
from pathlib import Path

import pytest

from squid.config import LoggingConfig
from squid.core.observability import CORRELATION_BUFFER_HANDLER
from squid.logging_config import (
    build_logging_config,
    prepare_log_path,
)


class TestPrepareLogPath:
    def test_rejects_absolute_paths(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        absolute_path = (tmp_path / "discord.log").resolve()

        resolved_path = prepare_log_path(tmp_path, str(absolute_path))

        assert resolved_path is None
        captured = capsys.readouterr()
        assert "Absolute path" in captured.err


class TestBuildLoggingConfig:
    def test_correlation_buffer_bypasses_the_queue(self, tmp_path: Path) -> None:
        """The buffer must see records on the emitting thread, not the listener thread.

        An error is captured moments after the lines that explain it. Routed through the queue,
        those lines could still be in flight when the tail is drained, silently truncating it.
        """
        config = build_logging_config(
            config=LoggingConfig(
                level="INFO",
                root_level="WARNING",
                directory=tmp_path,
                log_file=None,
                access_log_file=None,
            ),
            named_logger_levels={"squid": "INFO"},
            use_queue=True,
            log_tail_records=25,
        )

        handlers = config["handlers"]
        loggers = config["loggers"]
        root = config["root"]
        assert isinstance(handlers, dict)
        assert isinstance(loggers, dict)
        assert isinstance(root, dict)
        assert handlers[CORRELATION_BUFFER_HANDLER]["max_records"] == 25
        assert CORRELATION_BUFFER_HANDLER not in handlers["queue"]["handlers"]
        assert root["handlers"] == ["queue", CORRELATION_BUFFER_HANDLER]
        assert loggers["squid"]["handlers"] == ["queue", CORRELATION_BUFFER_HANDLER]

    def test_json_formatter_serializes_structured_fields(self, tmp_path: Path) -> None:
        config = build_logging_config(
            config=LoggingConfig(
                level="INFO",
                root_level="INFO",
                directory=tmp_path,
                log_file=None,
                access_log_file=None,
            )
        )
        formatter_config = config["formatters"]
        assert isinstance(formatter_config, dict)
        logging.config.dictConfig(
            {
                "version": 1,
                "disable_existing_loggers": False,
                "formatters": {"json": formatter_config["json"]},
                "handlers": {"stream": {"class": "logging.StreamHandler", "formatter": "json"}},
            }
        )
        stream = io.StringIO()
        handler = logging.getHandlerByName("stream")
        assert isinstance(handler, logging.StreamHandler)
        handler.setStream(stream)

        record = logging.LogRecord("squid.test", logging.INFO, __file__, 1, "Build %s submitted", (42,), None)
        setattr(record, "squid.build.id", 42)
        handler.handle(record)

        payload = json.loads(stream.getvalue())
        assert payload["levelname"] == "INFO"
        assert payload["name"] == "squid.test"
        assert payload["message"] == "Build 42 submitted"
        assert payload["squid.build.id"] == 42
        assert payload["service_name"] == "redstone-squid"

        # A record forwarded from a schematic worker child names its own service, and the
        # supervisor's identity must not be stamped over it on the way to the collector.
        stream.truncate(0)
        stream.seek(0)
        forwarded = logging.LogRecord("squid.child", logging.INFO, __file__, 1, "From the child", None, None)
        forwarded.service_name = "redstone-squid-schematic-worker"  # type: ignore[attr-defined]
        handler.handle(forwarded)

        assert json.loads(stream.getvalue())["service_name"] == "redstone-squid-schematic-worker"
