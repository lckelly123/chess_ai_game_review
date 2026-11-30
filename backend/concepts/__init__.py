"""Independent, position-level instructional concept classification."""

import os


def classification_enabled():
    """Automatic paid classification requires an explicit deployment opt-in."""
    return os.getenv("CONCEPT_CLASSIFICATION_ENABLED", "false").strip().lower() in {"true", "1", "yes", "on"}
