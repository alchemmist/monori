# Copyright (c) 2026
"""Print the shadow SQL without reading database credentials."""

import sys

from .runner import plan

sys.stdout.write(plan())
