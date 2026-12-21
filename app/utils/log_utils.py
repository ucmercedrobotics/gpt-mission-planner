"""Readable console logging.

One line per event (`12:03:04 INFO     message`). Multi-line content -- LLM
prompts and responses, XML, SPIN output -- goes through `block()`, which
indents it under a titled header so it stands apart from the log lines around
it instead of running into them.

Levels:
  INFO   what the planner is doing (attempts, which check passed or failed)
  DEBUG  plus LLM prompts/responses, generated XML/LTL, SPIN output
  TRACE  plus the complete request payload sent to the LLM (system prompt,
         schemas and all prior context), which is very large
"""

import logging
import sys

TRACE = 5
logging.addLevelName(TRACE, "TRACE")

# Third-party loggers that flood DEBUG with HTTP chatter.
NOISY_LOGGERS = ("openai", "anthropic", "LiteLLM", "httpx", "httpcore")

_COLORS = {
    "TRACE": "\033[90m",  # grey
    "DEBUG": "\033[36m",  # cyan
    "INFO": "\033[32m",  # green
    "WARNING": "\033[33m",  # yellow
    "ERROR": "\033[31m",  # red
    "CRITICAL": "\033[1;31m",  # bold red
}
_RESET = "\033[0m"
_DIM = "\033[2m"


class ConsoleFormatter(logging.Formatter):
    """`HH:MM:SS LEVEL    [logger] message`, continuation lines aligned."""

    def __init__(self, color: bool):
        super().__init__(datefmt="%H:%M:%S")
        self.color = color

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.exc_info:
            message += "\n" + self.formatException(record.exc_info)

        time_str = self.formatTime(record, self.datefmt)
        level = f"{record.levelname:<8}"
        name = ""
        if record.name not in ("root", "__main__"):
            name = f"[{record.name}] "

        plain_prefix = f"{time_str} {level} "
        if self.color:
            prefix = (
                f"{_DIM}{time_str}{_RESET} "
                f"{_COLORS.get(record.levelname, '')}{level}{_RESET} "
            )
        else:
            prefix = plain_prefix

        indent = " " * len(plain_prefix)
        lines = (name + message).split("\n")
        return prefix + lines[0] + "".join("\n" + indent + ln for ln in lines[1:])


def setup_logging(level: str | int = "INFO") -> logging.Logger:
    """Configure the root logger once; safe to call again to change the level."""
    if isinstance(level, str):
        level = logging.getLevelName(level.upper())
        if not isinstance(level, int):
            level = logging.INFO

    root = logging.getLogger()
    root.setLevel(level)
    handler = next(
        (h for h in root.handlers if isinstance(h.formatter, ConsoleFormatter)),
        None,
    )
    if handler is None:
        for h in list(root.handlers):
            root.removeHandler(h)
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(ConsoleFormatter(color=sys.stderr.isatty()))
        root.addHandler(handler)

    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.CRITICAL)
    return root


def block(title: str, body: object, max_lines: int | None = None) -> str:
    """Format multi-line content as an indented block under a header.

    `max_lines` keeps long content (e.g. a prompt that embeds context files)
    from drowning the log; the omitted line count is reported.
    """
    text = str(body if body is not None else "").strip("\n")
    if not text:
        return f"{title}: (empty)"
    lines = text.split("\n")
    omitted = 0
    if max_lines is not None and len(lines) > max_lines:
        omitted = len(lines) - max_lines
        lines = lines[:max_lines]
    out = [f"{title}:"] + ["  │ " + ln for ln in lines]
    if omitted:
        out.append(f"  │ … ({omitted} more lines)")
    return "\n".join(out)
