# Privacy Policy — WHOOP for Home Assistant

This application is a personal, self-hosted Home Assistant custom integration used solely to display your own WHOOP biometric data (profile, recovery, sleep, and physiological cycles) inside your private Home Assistant instance.

## Data Collection & Usage
- **What is accessed:** Only the WHOOP API scopes you explicitly authorize (`offline`, `read:profile`, `read:recovery`, `read:sleep`, `read:cycles`).
- **Where data is stored:** All OAuth2 tokens, WHOOP metrics, and overnight room temperature correlation records are stored locally inside your own Home Assistant instance.
- **No third-party sharing:** No data is transmitted to, collected by, or shared with any external server or third party other than direct API requests to WHOOP (`api.prod.whoop.com`).

## Revoking Access & Deleting Data
You may revoke access at any time by:
1. Removing the **WHOOP** integration in Home Assistant (**Settings → Devices & Services → WHOOP → Delete**), and/or
2. Revoking the application from your WHOOP account settings or the WHOOP Developer Dashboard.
