# Phase-2 Automated `manuka_prices.json` Feed (`bee-honey-price-feed`)

This template upgrades `bee-honey.org` from **Phase 1 (`manual_verified`)** to **Phase 2 (`affiliate_feed_auto`)** using GitHub Actions + TOS-compliant official affiliate product feeds (no Shopify scraping, no Amazon HTML scraping).

## 1. Create the Feed Repository

1. Create a small public GitHub repository named `bee-honey-price-feed`.
2. Copy this folder's contents (`README.md`, `scripts/sync_feeds.py`, `.github/workflows/sync-manuka-prices.yml`) plus `tools/data/manuka_prices.json` and `tools/data/manuka_price_history.json` into the repo root:
   ```text
   bee-honey-price-feed/
     .github/workflows/sync-manuka-prices.yml
     scripts/sync_feeds.py
     manuka_prices.json
     manuka_price_history.json
     README.md
   ```
3. Commit and push to `main`.

## 2. Add Affiliate Feed Secrets

In GitHub: **Settings -> Secrets and variables -> Actions -> New repository secret**.

Add only the networks where your account is approved (unconfigured merchants automatically preserve their verified baseline prices):

| Merchant | Secret Names |
| :--- | :--- |
| **Manukora** (Impact) | `IMPACT_ACCOUNT_SID`, `IMPACT_AUTH_TOKEN`, `IMPACT_CATALOG_ID` |
| **Manuka Doctor** (Awin) | `AWIN_FEED_URL`, `AWIN_FEED_KEY` |
| **ManukaGuard** (ShareASale) | `SHAREASALE_AFFILIATE_ID`, `SHAREASALE_TOKEN`, `SHAREASALE_SECRET` |
| **NZ Honey Co. / Wedderspoon / Comvita** (Direct CSV/JSON) | `DIRECT_FEED_NZHONEYCO_URL`, `DIRECT_FEED_WEDDERSPOON_URL`, `DIRECT_FEED_COMVITA_URL` |

## 3. Publish Both JSON Files via GitHub Pages or jsDelivr

Choose either free CDN option:

- **GitHub Pages:** Enable **Settings -> Pages -> Deploy from branch (`main` / root)**. Your live URLs will be:
  - `https://<your-username>.github.io/bee-honey-price-feed/manuka_prices.json`
  - `https://<your-username>.github.io/bee-honey-price-feed/manuka_price_history.json`
- **jsDelivr CDN:** Automatically serves any public repo file:
  - `https://cdn.jsdelivr.net/gh/<your-username>/bee-honey-price-feed@main/manuka_prices.json`
  - `https://cdn.jsdelivr.net/gh/<your-username>/bee-honey-price-feed@main/manuka_price_history.json`

## 4. Flip the Switch on `bee-honey.org`

1. Set `meta.remote_feed_url` in `tools/data/manuka_prices.json` to your live `manuka_prices.json` CDN URL.
2. Set `meta.remote_history_url` in `tools/data/manuka_price_history.json` to your live `manuka_price_history.json` CDN URL.
3. Run:
   ```bash
   python deploy_manuka_leaderboard.py
   ```
4. From that point on, the daily GitHub Action logs a fresh daily snapshot into `manuka_price_history.json` (up to 365 days) even on days when prices are unchanged, and all widgets automatically refresh live from the CDN while keeping their instant SSR HTML fallback.
