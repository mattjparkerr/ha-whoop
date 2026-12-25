# WHOOP for Home Assistant (HACS)

A custom Home Assistant integration for the **WHOOP Developer API v2** using Home Assistant's native **OAuth2 Application Credentials** — plus built-in **Overnight Home Temperature vs. Sleep & Recovery Correlation** analytics.

## Features

- **WHOOP API v2 Native** — Uses `/developer/v2` endpoints with automatic OAuth2 token refresh (`offline` scope) and built-in HA re-authentication.
- **Recovery Sensors** — Recovery Score (with green/yellow/red zone), HRV (RMSSD), Resting Heart Rate, Blood Oxygen (SpO2), and Skin Temperature.
- **Sleep Sensors** — Sleep Performance, Efficiency, Consistency, Respiratory Rate, Total Sleep Duration, Light / Deep / REM / Awake breakdown, Sleep Needed, and Sleep Debt.
- **Daily Cycle & Strain Sensors** — Day Strain (0–21), Energy Burned (kJ + kcal attribute), Cycle Average HR, and Cycle Max HR.
- **Home Temperature ↔ Sleep & Recovery Correlation** — Select any Home Assistant temperature sensor (e.g., your bedroom thermostat or room sensor) in the integration options to automatically:
  - Query Home Assistant Recorder for the exact overnight temperature during each WHOOP sleep window (`sleep.start` → `sleep.end`) using a time-weighted average.
  - Backfill up to the last 14 nights immediately on setup.
  - Track up to 365 nights (1 full year of seasonal data) of paired `(overnight room temp, recovery, sleep performance, HRV)` history.
  - Compute Pearson correlation (`r`), plain-English interpretations, and your **Optimal Sleep Temperature** range.

---

## Step 1: Create a WHOOP Developer App

1. Go to the [WHOOP Developer Dashboard](https://developer-dashboard.whoop.com/) and sign in with your WHOOP account.
2. Click **Create App**.
3. Fill in a name (e.g., `Home Assistant`) and select the scopes:
   - `offline`
   - `read:profile`
   - `read:recovery`
   - `read:sleep`
   - `read:cycles`
4. Set **Redirect URI** to:
   ```text
   https://my.home-assistant.io/redirect/oauth
   ```
5. Set **Privacy Policy URL** to the `PRIVACY.md` link in your GitHub repo (`https://github.com/mattjparkerr/ha-whoop/blob/main/PRIVACY.md`), or `https://www.home-assistant.io/privacy/` if you haven't pushed the repo yet.
6. Save the app and copy your **Client ID** and **Client Secret**.

---

## Step 2: Install via HACS

### Option A: Custom Repository in HACS (after pushing to GitHub)
1. Push this folder to a GitHub repository (`https://github.com/mattjparkerr/ha-whoop`).
2. In Home Assistant, open **HACS** → click the **⋮** menu (top right) → **Custom repositories**.
3. Add your repository URL with category **Integration**.
4. Search for **WHOOP**, click **Download**, and restart Home Assistant.

### Option B: Direct Local Install (Manual)
1. Copy `custom_components/whoop` into your Home Assistant `config/custom_components/whoop` directory.
2. Restart Home Assistant.

---

## Step 3: Configure WHOOP in Home Assistant

1. Go to **Settings → Devices & Services → Add Integration** and search for **WHOOP**.
2. When prompted for **Application Credentials**, paste your WHOOP **Client ID** and **Client Secret**.
3. Complete the WHOOP OAuth2 sign-in in your browser.

---

## Step 4: Enable Home Temperature ↔ Sleep & Recovery Correlation

1. Go to **Settings → Devices & Services → WHOOP** and click **Configure**.
2. Under **Bedroom / Home Temperature Sensor**, select your bedroom or home temperature sensor (e.g., `sensor.bedroom_temperature`).
3. Optionally adjust the **Polling Interval** (default: 15 minutes) and whether to include naps.
4. Click **Submit**. The integration will reload, automatically backfill recent scored nights against Home Assistant Recorder, and create four new sensors:
   - `Overnight Bedroom Temperature` (time-weighted avg during your exact sleep window, with `min_temp` and `max_temp` attributes)
   - `Temp–Recovery Correlation` (Pearson `r` between `-1.0` and `+1.0`, with plain-English `interpretation` and `recent_nights` attributes)
   - `Temp–Sleep Correlation` (Pearson `r` for sleep performance)
   - `Optimal Sleep Temperature` (average temperature & range from your top recovery nights)

---

## Dashboard

A ready-to-use Lovelace dashboard is included in [`dashboards/whoop_sleep_temp_dashboard.yaml`](dashboards/whoop_sleep_temp_dashboard.yaml).

## Running Unit Tests Locally

```bash
python -m unittest discover -s tests -v
```
