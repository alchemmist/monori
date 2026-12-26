# Copyright (c) 2026
"""
Register the executor's post-fork lock reset before the application imports tracing.

OpenTelemetry refreshes process resources in a child callback using ThreadPoolExecutor.
Python calls child hooks in registration order. A later executor import can therefore
leave the child waiting on the shutdown lock held across fork by the parent.
"""

import runpy
import sys
from importlib import import_module

if __name__ == "__main__":
    import_module("concurrent.futures.thread")
    entry_point = sys.argv.pop(1)
    runpy.run_path(entry_point, run_name="__main__")
