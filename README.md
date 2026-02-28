# GenAI Prices Parser -> PostgreSQL

Daily ETL service that fetches LLM model pricing data from
[pydantic/genai-prices](https://github.com/pydantic/genai-prices)
and loads it into PostgreSQL for BI analytics.

**Live dashboard:** [GenAI Prices on Yandex DataLens](https://datalens.yandex/4ydq4ls2tp9go)

**Author:** Andrei Anisimov — [Telegram](https://t.me/ideasforai) | [LinkedIn](https://www.linkedin.com/in/aaanisimovvv/)

## PostgreSQL Tables

### `genai_prices_daily` — current snapshot
- **Recreated** on each run (DROP + CREATE)
- Contains only the latest data
- Use for current dashboards

### `genai_prices_history` — historical data
- **Accumulates** data over time
- Key: `report_date` + `provider_id` + `model_id`
- Idempotent: re-running on the same day replaces existing data
- Use for trends and historical analysis

### Table Schema

| Column | Type | Description |
|---|---|---|
| `report_date` | DATE | Date when data was loaded |
| `provider_id` | VARCHAR(100) | Provider ID (anthropic, openai, google...) |
| `provider_name` | VARCHAR(100) | Provider name |
| `pricing_url` | TEXT | Link to provider's pricing page |
| `model_id` | VARCHAR(100) | Model ID |
| `model_name` | VARCHAR(100) | Model name |
| `description` | TEXT | Model description |
| `context_window` | BIGINT | Context window size (tokens) |
| `input_price_per_mtok` | DOUBLE PRECISION | Input price per 1M tokens (USD) |
| `output_price_per_mtok` | DOUBLE PRECISION | Output price per 1M tokens (USD) |
| `cache_read_price_per_mtok` | DOUBLE PRECISION | Cache read price per 1M tokens |
| `cache_write_price_per_mtok` | DOUBLE PRECISION | Cache write price per 1M tokens |
| `input_audio_price_per_mtok` | DOUBLE PRECISION | Audio input price per 1M tokens |
| `output_audio_price_per_mtok` | DOUBLE PRECISION | Audio output price per 1M tokens |
| `requests_price_per_kcount` | DOUBLE PRECISION | Price per 1K requests |
| `has_tiered_pricing` | BOOLEAN | Whether tiered pricing applies |
| `loaded_at` | TIMESTAMP | Row insertion timestamp |

## Quick Start (Docker)

```bash
# First run — starts PostgreSQL + loads data
docker compose up --build

# Subsequent runs (PostgreSQL data persists in volume)
docker compose up loader
```

PostgreSQL is available at `localhost:5432` (user: `postgres`, password: `postgres`, db: `genai_prices`).

### Daily cron job with Docker

```cron
5 0 * * * docker run --rm --network host --env-file /path/to/.env loader >> /var/log/genai-prices.log 2>&1
```

### Connecting to an external PostgreSQL

If you already have PostgreSQL running, use the loader only:

```bash
docker run --rm --network host \
  -e PGHOST=localhost \
  -e PGPORT=5432 \
  -e PGDATABASE=genai_prices \
  -e PGUSER=your_user \
  -e PGPASSWORD=your_password \
  loader
```

---

## Installation Without Docker

### 1. Dependencies

```bash
pip install -r requirements.txt
```

### 2. Create database

```bash
psql -U postgres -c "CREATE DATABASE genai_prices;"
```

### 3. Configure connection

```bash
cp .env.example .env
# Edit .env with your settings
```

### 4. Run

```bash
export $(cat .env | xargs) && python3 parse-yaml.py
```

### Daily cron job

```cron
0 6 * * * cd /path/to/genai-prices-parser && export $(cat .env | xargs) && /usr/bin/python3 parse-yaml.py >> /var/log/genai-prices.log 2>&1
```

### systemd timer

Create `/etc/systemd/system/genai-prices.service`:

```ini
[Unit]
Description=GenAI Prices Loader
After=network-online.target postgresql.service
Wants=network-online.target

[Service]
Type=oneshot
WorkingDirectory=/path/to/genai-prices-parser
EnvironmentFile=/path/to/genai-prices-parser/.env
ExecStart=/usr/bin/python3 parse-yaml.py
StandardOutput=journal
StandardError=journal
```

Create `/etc/systemd/system/genai-prices.timer`:

```ini
[Unit]
Description=Run GenAI Prices Loader daily

[Timer]
OnCalendar=*-*-* 06:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now genai-prices.timer
```

## Useful SQL Queries for BI

```sql
-- Current prices for all models
SELECT * FROM genai_prices_daily
ORDER BY provider_name, input_price_per_mtok DESC;

-- Top 10 cheapest models (by input price)
SELECT provider_name, model_id, input_price_per_mtok, output_price_per_mtok, context_window
FROM genai_prices_daily
WHERE input_price_per_mtok > 0
ORDER BY input_price_per_mtok ASC
LIMIT 10;

-- Price history for a specific model
SELECT report_date, input_price_per_mtok, output_price_per_mtok
FROM genai_prices_history
WHERE provider_id = 'openai' AND model_id = 'gpt-4o'
ORDER BY report_date;

-- Compare prices for the same model across providers
SELECT provider_name, model_id, input_price_per_mtok, output_price_per_mtok
FROM genai_prices_daily
WHERE model_id LIKE '%claude-3-5-sonnet%'
ORDER BY input_price_per_mtok;

-- New models added in the last 30 days
SELECT h.provider_name, h.model_id, MIN(h.report_date) AS first_seen
FROM genai_prices_history h
WHERE h.report_date >= CURRENT_DATE - INTERVAL '30 days'
GROUP BY h.provider_name, h.model_id
HAVING MIN(h.report_date) >= CURRENT_DATE - INTERVAL '30 days'
ORDER BY first_seen DESC;
```
