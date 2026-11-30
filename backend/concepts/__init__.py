"""Independent, position-level instructional concept classification."""

import os


def classification_enabled():
    """Allow unrequested historical backfill in addition to Analyze requests."""
    return os.getenv("CONCEPT_CLASSIFICATION_ENABLED", "false").strip().lower() in {"true", "1", "yes", "on"}
