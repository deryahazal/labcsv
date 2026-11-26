"""Shared test configuration."""

from __future__ import annotations

import os

from hypothesis import settings

# Property tests write real files; timings on Windows CI runners vary a lot,
# so Hypothesis' per-example deadline would only produce flaky failures.
settings.register_profile("default", deadline=None)
settings.register_profile("ci", deadline=None, max_examples=500, print_blob=True)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))
