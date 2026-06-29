#!/usr/bin/env python3
"""WP2Patreon entry point.

Usage:
    python main.py fetch            # download WordPress posts -> data/
    python main.py list             # show stored posts + Patreon status
    python main.py login            # save a Patreon browser session
    python main.py post --id 10672 [--dry-run]
    python main.py post --all       [--dry-run]
"""

from wp2patreon.cli import main

if __name__ == "__main__":
    main()
