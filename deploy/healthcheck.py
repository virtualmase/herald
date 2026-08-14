#!/usr/bin/env python3
"""Minimal TCP readiness probe for a Bittensor Axon or legacy HTTP service."""

import socket
import sys


def main() -> int:
    if len(sys.argv) != 2:
        return 64
    try:
        port = int(sys.argv[1])
        with socket.create_connection(("127.0.0.1", port), timeout=3):
            return 0
    except (OSError, ValueError):
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
