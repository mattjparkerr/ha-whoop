"""Constants for the WHOOP integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "whoop"

# WHOOP OAuth2 endpoints
OAUTH2_AUTHORIZE = "https://api.prod.whoop.com/oauth/oauth2/auth"
OAUTH2_TOKEN = "https://api.prod.whoop.com/oauth/oauth2/token"

# WHOOP API v2 base URL
API_BASE_URL = "https://api.prod.whoop.com/developer/v2"

# Required OAuth2 scopes (offline is required for refresh tokens)
OAUTH2_SCOPES = [
    "offline",
    "read:profile",
    "read:recovery",
    "read:sleep",
    "read:cycles",
]

# Config / options keys
CONF_TEMP_ENTITY_ID = "temp_entity_id"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_INCLUDE_NAPS = "include_naps"

# Defaults
DEFAULT_SCAN_INTERVAL_MINUTES = 15
DEFAULT_SCAN_INTERVAL = timedelta(minutes=DEFAULT_SCAN_INTERVAL_MINUTES)
MIN_SCAN_INTERVAL_MINUTES = 5
MAX_SCAN_INTERVAL_MINUTES = 120

# Correlation storage
STORAGE_VERSION = 1
STORAGE_KEY_PREFIX = "whoop_temp_correlation"
MAX_STORED_NIGHTS = 365
BACKFILL_DAYS = 90
WHOOP_PAGE_LIMIT = 25
MIN_CORRELATION_NIGHTS = 3

# Score states from WHOOP API v2
SCORE_STATE_SCORED = "SCORED"
SCORE_STATE_PENDING = "PENDING_SCORE"
SCORE_STATE_UNSCORABLE = "UNSCORABLE"
