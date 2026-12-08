"""Test package.

Redirect the application's data folder to a throwaway directory before any test
imports Store, so a test run never writes into the user's real configuration,
change history or reports. Tests must stay read-only towards real user data.
"""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("UACC_DATA_DIR", tempfile.mkdtemp(prefix="uacc-tests-"))
