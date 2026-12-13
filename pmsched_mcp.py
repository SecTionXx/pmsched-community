#!/usr/bin/env python3
"""pmsched MCP server entry point (stdio).
"""
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("FASTMCP_SHOW_SERVER_BANNER", "false")
os.environ.setdefault("FASTMCP_CHECK_FOR_UPDATES", "false")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

from pmsched.mcp_server import main  # noqa: E402

if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("PMSCHED_LOG", "WARNING"))
    main()
