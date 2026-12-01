# Scout

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://opensource.org/licenses/MIT)
[![Discord](https://img.shields.io/discord/1467620600267931713?color=7289da&label=Discord&logo=discord&logoColor=white)](https://discord.gg/eneDNUbzcc)

> **Early access** — Scout is a CLI tool right now. A full web app with dashboard, CRM, and team features is in development. Looking for testers and feedback. Join the [Discord](https://discord.gg/eneDNUbzcc) or open an issue.

Lead generation tool for appointment setters. Scrapes profiles from 8 platforms, enriches contact details with native extraction and optional provider APIs, records field provenance and verification state, and exports to CSV.

![Scout CLI](screenshot.png)

## Install

```bash
git clone https://github.com/Harshit-149/ScoutOS.git
cd ScoutOS
pip install -r requirements.txt
cp .env.example .env
```

## Usage

```bash
python scout.py
python scout.py --verbose   # enable debug logging
python scout.py --version
python scout.py --help
```

Interactive CLI for scraping profiles, enriching leads with contact info, and exporting to CSV.

## Supported Platforms

| Platform | Auth Required | What It Scrapes |
|----------|--------------|-----------------|
| Instagram | None | profile, bio, followers, email, phone, links |
| TikTok | None | profile, bio, followers, likes, email |
| LinkedIn | Session cookie | profile, headline, bio, email |
| GitHub | None | profile, bio, repos, email, website |
| YouTube | None | channel name, description, subscribers, email, links |
| Twitch | None | profile, bio, followers, partner/affiliate status, social links |
| Pinterest | None | profile, bio, followers, pins, website |
| Linktree | None | all link-in-bio platforms (Linktree, Stan, Linkr, Bio.link) |

## Features

- 8 platform scrapers with consistent output format
- Native contact extraction and an optional sequential waterfall across four enrichment providers
- Email format, DNS/MX, and optional SMTP verification (SMTP acceptance is not proof of deliverability)
- Company domain detection from headline/bio
- Email pattern detection (first.last@company.com patterns)
- Lead scoring (0-100)
- Website deep scraping for contact info
- Bio link scraping (Linktree, WhatsApp, tel: links)
- CSV export with enriched data
- Bulk scraping from username lists (CSV/TXT)
- Proxy rotation and user-agent rotation
- Configurable scrape delay and proxy settings
- Automatic update checker with version enforcement
- Debug logging with `--verbose` flag

## LinkedIn Setup

1. Log into LinkedIn in Chrome
2. Open DevTools (F12) > Application > Cookies > linkedin.com
3. Copy the value of `li_at`
4. Add to `.env`:

```
LINKEDIN_COOKIE=your_li_at_cookie_value
```

## Proxy Setup

```
# Single proxy
SCOUT_PROXY=http://user:pass@host:port

# Rotating proxies from file (one per line)
SCOUT_PROXY_FILE=proxies.txt

# Free anonymous proxies (no config needed)
SCOUT_FREE_PROXY=true
```

Proxies are optional. All scrapers work without them. Twitch automatically falls back to a direct connection if the proxy fails.

## How Enrichment Works

After scraping, Scout enriches leads with verified email addresses:

1. Extracts email/phone from bio text
2. Scrapes the lead's website, /contact, and /about pages
3. Detects the company from their headline (e.g. "CEO at CompanyX")
4. Finds the company domain via DNS MX lookup
5. Detects the email pattern from existing emails on the site
6. Generates email candidates (first.last@, first@, etc.)
7. Verifies each candidate against the mail server via SMTP
8. Scores confidence 0-100% based on source and verification

Native bio and website extraction runs first. Optional API enrichment then uses a sequential, field-aware waterfall: Apollo → Hunter → SignalHire → ContactOut by default. Providers without credentials or explicitly disabled are skipped. The waterfall stops when configured required fields meet the confidence threshold, and asks each provider only for the fields still missing where the API supports field selection. Existing verified or stronger values are retained; conflicting lower-quality candidates are recorded in `enrichment_conflicts`.

Provider credentials and order are configured in `.env` (see `.env.example`). Set `ENRICHMENT_PROVIDER_ORDER` to reorder providers, or set an `ENRICHMENT_<PROVIDER>_ENABLED=false` flag to disable one. `ENRICHMENT_MAX_PROVIDERS_PER_LEAD`, request timeouts, bounded retries, response caching, and verification are configurable.

Email and phone retrieval is kept separate from verification. Emails receive format, MX, and optional SMTP checks; catch-all domains are marked risky. SMTP acceptance is a signal and does not prove deliverability. Phone numbers receive conservative length/normalization checks; no country-specific validity is inferred without a numbering library. Each enriched field includes source, confidence, verification status, and retrieval time in `field_provenance`.

Provider status and limitations:
- **Apollo:** implemented against the synchronous People Enrichment endpoint. Phone reveal requires asynchronous polling; this adapter does not request or claim asynchronous phone results.
- **Hunter:** implemented against the Email Finder endpoint; it can fill email only.
- **SignalHire:** implemented against the synchronous `withoutWaterfall` Person API, which avoids a callback server but searches internal data only and can have lower contact coverage than SignalHire's asynchronous mode. A LinkedIn profile URL is required.
- **ContactOut:** implemented against the People Enrich endpoint and requests only missing work email and/or phone fields. Account access and available credits depend on the ContactOut plan.

Provider pricing is plan-specific and not estimated by Scout. The per-lead provider-call limit and cache reduce unnecessary repeated lookups; no unsupported cost estimates are recorded.

## Limitations

- Instagram may require retries depending on region/IP
- TikTok may serve CAPTCHAs depending on region or IP
- LinkedIn cookies expire periodically
- GitHub API is limited to 60 requests/hour without a token
- SMTP verification may be blocked by some mail servers
- Free proxies are unreliable

## Community

[Discord](https://discord.gg/eneDNUbzcc)

## License

MIT


## Waterfall Configuration

Copy the provider settings from `.env.example` into `.env` and add only the provider keys you use. Missing optional keys do not stop Scout. Set `ENRICHMENT_PROVIDER_ORDER` to a comma-separated order from `apollo,hunter,signalhire,contactout`; set any `ENRICHMENT_<PROVIDER>_ENABLED=false` to skip that provider. `ENRICHMENT_REQUIRED_FIELDS` defaults to `email,phone`. The waterfall checks the next provider only while a required field is missing or below the configured quality threshold. The default cache is in-process and does not persist personal contact data to disk.

Retries are bounded by `ENRICHMENT_MAX_RETRIES`; transient rate-limit and server responses honor `Retry-After` when present. Requests use `ENRICHMENT_TIMEOUT`. The native website scraper accepts only HTTP/HTTPS targets that resolve to public IP addresses, validates redirect destinations, and limits response bodies.

Run automated tests with `python -m unittest discover -s tests`. Tests use mock provider responses and do not make paid API calls.