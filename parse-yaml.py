"""
GenAI Prices Parser -> PostgreSQL.

Downloads data.json from pydantic/genai-prices on GitHub, flattens it
into a tabular format, and loads into PostgreSQL:
  - genai_prices_daily   — current snapshot (recreated on each run)
  - genai_prices_history — cumulative table with all historical data

Connection settings via environment variables (or .env file):
  PGHOST, PGPORT, PGDATABASE, PGUSER, PGPASSWORD, PGSCHEMA
"""

import json
import os
import sys
import urllib.request
from datetime import date
from typing import Optional, List

import psycopg2
from psycopg2.extras import execute_values

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
DATA_URL = "https://raw.githubusercontent.com/pydantic/genai-prices/main/prices/data.json"

DB_CONFIG = {
    "host":     os.environ.get("PGHOST", "localhost"),
    "port":     int(os.environ.get("PGPORT", 5432)),
    "dbname":   os.environ.get("PGDATABASE", "genai_prices"),
    "user":     os.environ.get("PGUSER", "postgres"),
    "password": os.environ.get("PGPASSWORD", "postgres"),
}
DB_SCHEMA = os.environ.get("PGSCHEMA", "public")

TABLE_DAILY   = f"{DB_SCHEMA}.genai_prices_daily"
TABLE_HISTORY = f"{DB_SCHEMA}.genai_prices_history"

COLUMNS = [
    "report_date",
    "provider_id",
    "provider_name",
    "pricing_url",
    "model_id",
    "model_name",
    "description",
    "context_window",
    "input_price_per_mtok",
    "output_price_per_mtok",
    "cache_read_price_per_mtok",
    "cache_write_price_per_mtok",
    "input_audio_price_per_mtok",
    "output_audio_price_per_mtok",
    "requests_price_per_kcount",
    "has_tiered_pricing",
]

# ---------------------------------------------------------------------------
# Download data from GitHub
# ---------------------------------------------------------------------------

def download_data(url: str) -> List[dict]:
    """Downloads data.json from GitHub."""
    print(f"[1/4] Downloading data from GitHub...")
    with urllib.request.urlopen(url) as response:
        data = json.loads(response.read().decode("utf-8"))
    print(f"       Fetched {len(data)} providers")
    return data


# ---------------------------------------------------------------------------
# Data transformation
# ---------------------------------------------------------------------------

def extract_base_price(price_value) -> Optional[float]:
    """
    Extracts the base price from a value that can be:
    - a number (float/int)
    - a TieredPrices object with base and tiers fields
    - None
    """
    if price_value is None:
        return None
    if isinstance(price_value, (int, float)):
        return float(price_value)
    if isinstance(price_value, dict) and "base" in price_value:
        return float(price_value["base"])
    return None


def resolve_prices(prices_data) -> dict:
    """
    Resolves the current prices from model data.

    prices can be:
    - a ModelPrice object (simple prices)
    - a list of ConditionalPrice (prices with date/time constraints)

    For conditional prices, picks the most recent applicable price as of today.
    """
    if isinstance(prices_data, dict):
        return prices_data

    if isinstance(prices_data, list) and len(prices_data) > 0:
        today = date.today()
        best_prices = prices_data[0].get("prices", {})

        for cp in prices_data:
            constraint = cp.get("constraint")
            if constraint is None:
                best_prices = cp.get("prices", {})
                continue
            if "start_date" in constraint:
                start = date.fromisoformat(constraint["start_date"])
                if start <= today:
                    best_prices = cp.get("prices", {})
            # Skip off-peak (time-based) constraints, use standard pricing
            if "start_time" in constraint:
                continue

        return best_prices

    return {}


def flatten_providers(providers: List[dict], report_date: date) -> List[tuple]:
    """Flattens hierarchical provider data into flat rows (tuples)."""
    rows = []

    for provider in providers:
        provider_id = provider.get("id", "")
        provider_name = provider.get("name", "")
        pricing_urls = provider.get("pricing_urls", [])
        pricing_url = pricing_urls[0] if pricing_urls else ""

        for model in provider.get("models", []):
            model_id = model.get("id", "")
            model_name = model.get("name", "")
            description = (model.get("description", "")
                           .replace("\n", " ")
                           .replace(",", ";")
                           .replace('"', "'")
                           .strip())
            context_window = model.get("context_window")

            prices = resolve_prices(model.get("prices", {}))

            input_price = extract_base_price(prices.get("input_mtok"))
            output_price = extract_base_price(prices.get("output_mtok"))
            cache_read_price = extract_base_price(prices.get("cache_read_mtok"))
            cache_write_price = extract_base_price(prices.get("cache_write_mtok"))
            input_audio_price = extract_base_price(prices.get("input_audio_mtok"))
            output_audio_price = extract_base_price(prices.get("output_audio_mtok"))
            requests_kcount = prices.get("requests_kcount")

            input_tiered = False
            raw_input = prices.get("input_mtok")
            if isinstance(raw_input, dict) and "tiers" in raw_input:
                input_tiered = True

            rows.append((
                report_date,
                provider_id,
                provider_name,
                pricing_url,
                model_id,
                model_name,
                description,
                context_window,
                input_price,
                output_price,
                cache_read_price,
                cache_write_price,
                input_audio_price,
                output_audio_price,
                requests_kcount,
                input_tiered,
            ))

    print(f"[2/4] Prepared {len(rows)} rows (report_date={report_date})")
    return rows


# ---------------------------------------------------------------------------
# PostgreSQL
# ---------------------------------------------------------------------------

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS {table} (
    report_date                 DATE           NOT NULL,
    provider_id                 VARCHAR(100)   NOT NULL,
    provider_name               VARCHAR(100),
    pricing_url                 TEXT,
    model_id                    VARCHAR(100)   NOT NULL,
    model_name                  VARCHAR(100),
    description                 TEXT,
    context_window              BIGINT,
    input_price_per_mtok        DOUBLE PRECISION,
    output_price_per_mtok       DOUBLE PRECISION,
    cache_read_price_per_mtok   DOUBLE PRECISION,
    cache_write_price_per_mtok  DOUBLE PRECISION,
    input_audio_price_per_mtok  DOUBLE PRECISION,
    output_audio_price_per_mtok DOUBLE PRECISION,
    requests_price_per_kcount   DOUBLE PRECISION,
    has_tiered_pricing          BOOLEAN        DEFAULT FALSE,
    loaded_at                   TIMESTAMP      DEFAULT NOW()
);
"""

INSERT_SQL = """
INSERT INTO {table} ({columns})
VALUES %s
"""


def get_connection():
    """Creates a connection to PostgreSQL."""
    return psycopg2.connect(**DB_CONFIG)


def ensure_schema(conn):
    """Creates the schema if it is not public."""
    if DB_SCHEMA != "public":
        with conn.cursor() as cur:
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {DB_SCHEMA}")
        conn.commit()


def load_daily(conn, rows: List[tuple]):
    """
    Recreates the genai_prices_daily table with a fresh snapshot.
    DROP + CREATE to guarantee clean data.
    """
    print(f"[3/4] Loading daily table ({TABLE_DAILY})...")
    with conn.cursor() as cur:
        cur.execute(f"DROP TABLE IF EXISTS {TABLE_DAILY}")
        cur.execute(CREATE_TABLE_SQL.format(table=TABLE_DAILY))
        execute_values(
            cur,
            INSERT_SQL.format(table=TABLE_DAILY, columns=", ".join(COLUMNS)),
            rows,
        )
    conn.commit()
    print(f"       Inserted {len(rows)} rows into {TABLE_DAILY}")


def load_history(conn, rows: List[tuple], report_date: date):
    """
    Appends data to the cumulative genai_prices_history table.
    If data for this date already exists, deletes it first and reinserts
    (idempotent: safe to re-run on the same day).
    """
    print(f"[4/4] Loading history table ({TABLE_HISTORY})...")
    with conn.cursor() as cur:
        cur.execute(CREATE_TABLE_SQL.format(table=TABLE_HISTORY))

        cur.execute(
            f"DELETE FROM {TABLE_HISTORY} WHERE report_date = %s",
            (report_date,)
        )
        deleted = cur.rowcount

        execute_values(
            cur,
            INSERT_SQL.format(table=TABLE_HISTORY, columns=", ".join(COLUMNS)),
            rows,
        )
    conn.commit()

    if deleted > 0:
        print(f"       Deleted {deleted} old rows for {report_date}")
    print(f"       Inserted {len(rows)} rows into {TABLE_HISTORY}")


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

def print_summary(rows: List[tuple]):
    """Prints a brief summary."""
    providers = set(r[1] for r in rows)       # provider_id
    with_prices = [r for r in rows if r[8] is not None]  # input_price_per_mtok

    print(f"\n{'='*60}")
    print(f"  Date:                 {rows[0][0]}")
    print(f"  Providers:            {len(providers)}")
    print(f"  Total models:         {len(rows)}")
    print(f"  With prices:          {len(with_prices)}")
    print(f"{'='*60}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    report_date = date.today()

    # 1. Download data
    providers = download_data(DATA_URL)

    # 2. Transform
    rows = flatten_providers(providers, report_date)

    # 3-4. Load into PostgreSQL
    conn = get_connection()
    try:
        ensure_schema(conn)
        load_daily(conn, rows)
        load_history(conn, rows, report_date)
    except Exception as e:
        conn.rollback()
        print(f"\nERROR: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        conn.close()

    print_summary(rows)
    print("\nDone!")


if __name__ == "__main__":
    main()
