"""Cross-platform entrypoint for running or freezing sql-tools Python core engine."""

import os
import sys
from pathlib import Path

import uvicorn

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))


def main() -> None:
    host = os.getenv("SQL_TOOLS_HOST", "127.0.0.1")
    port = int(os.getenv("SQL_TOOLS_PORT", "18765"))
    uvicorn.run("app.main:app", host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
