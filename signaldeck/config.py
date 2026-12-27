"""Paths and limits shared by the app and its routers."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_UPLOAD = 5 * 1024 * 1024
MAX_BODY = 32_768
# Rollback: SIGNALDECK_LIVE_DETECTOR=rolling (previous detector) or baseline (legacy statistics only).
DEFAULT_DETECTOR = "adaptive"  # Promoted on development evidence: docs/ADAPTIVE_DETECTION.md
# Public demo mode (SIGNALDECK_PUBLIC_DEMO=1): for a hosted copy. Turns off adding sources, imports and replay,
# accepts the hosts in SIGNALDECK_ALLOWED_HOSTS (plus Render's RENDER_EXTERNAL_HOSTNAME) and rate-limits writes.
PUBLIC_WRITES_PER_MINUTE = 40
# A public demo starts its own traffic and, after this many seconds of normal requests, one database failure,
# so the first visitor after a restart sees a live incident instead of an empty page.
PUBLIC_FIRST_SCENARIO_SECONDS = 20.0
EVALUATION_METRICS = ("ml", "rag", "system", "live", "investigation", "job-models", "adaptive-detection", "fresh-holdout")
