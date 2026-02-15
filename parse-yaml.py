"""
Парсер данных из pydantic/genai-prices → PostgreSQL.

Скачивает data.json из GitHub, преобразует в плоскую таблицу
и загружает в PostgreSQL:
  - genai_prices_daily   — актуальный снимок (пересоздаётся при каждом запуске)
  - genai_prices_history — накопительная таблица со всеми историческими данными

Настройки подключения через переменные окружения (или .env файл):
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
# Конфигурация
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
# Загрузка данных из GitHub
# ---------------------------------------------------------------------------

def download_data(url: str) -> List[dict]:
    """Скачивает data.json из GitHub."""
    print(f"[1/4] Скачиваю данные из GitHub...")
    with urllib.request.urlopen(url) as response:
        data = json.loads(response.read().decode("utf-8"))
    print(f"       Получено {len(data)} провайдеров")
    return data


# ---------------------------------------------------------------------------
# Преобразование данных
# ---------------------------------------------------------------------------

def extract_base_price(price_value) -> Optional[float]:
    """
    Извлекает базовую цену из значения, которое может быть:
    - числом (float/int)
    - объектом TieredPrices с полями base и tiers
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
    Извлекает актуальные цены из данных модели.

    prices может быть:
    - объектом ModelPrice (простые цены)
    - списком ConditionalPrice (цены с условиями по дате/времени)

    Для conditional prices берём самую актуальную цену на сегодня.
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
            # Off-peak (time-based) пропускаем — берём стандартную цену
            if "start_time" in constraint:
                continue

        return best_prices

    return {}


def flatten_providers(providers: List[dict], report_date: date) -> List[tuple]:
    """Преобразует иерархические данные провайдеров в плоские строки (tuples)."""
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

    print(f"[2/4] Подготовлено {len(rows)} строк (report_date={report_date})")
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
    """Создаёт подключение к PostgreSQL."""
    return psycopg2.connect(**DB_CONFIG)


def ensure_schema(conn):
    """Создаёт схему, если она не public."""
    if DB_SCHEMA != "public":
        with conn.cursor() as cur:
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {DB_SCHEMA}")
        conn.commit()


def load_daily(conn, rows: List[tuple]):
    """
    Пересоздаёт таблицу genai_prices_daily с актуальным снимком.
    DROP + CREATE чтобы гарантировать чистые данные.
    """
    print(f"[3/4] Загружаю daily-таблицу ({TABLE_DAILY})...")
    with conn.cursor() as cur:
        cur.execute(f"DROP TABLE IF EXISTS {TABLE_DAILY}")
        cur.execute(CREATE_TABLE_SQL.format(table=TABLE_DAILY))
        execute_values(
            cur,
            INSERT_SQL.format(table=TABLE_DAILY, columns=", ".join(COLUMNS)),
            rows,
        )
    conn.commit()
    print(f"       Записано {len(rows)} строк в {TABLE_DAILY}")


def load_history(conn, rows: List[tuple], report_date: date):
    """
    Добавляет данные в накопительную таблицу genai_prices_history.
    Если данные за эту дату уже есть — удаляет их и вставляет заново
    (идемпотентность: можно запускать повторно в тот же день).
    """
    print(f"[4/4] Загружаю history-таблицу ({TABLE_HISTORY})...")
    with conn.cursor() as cur:
        cur.execute(CREATE_TABLE_SQL.format(table=TABLE_HISTORY))

        # Удаляем старые данные за эту дату (идемпотентность)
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
        print(f"       Удалено {deleted} старых строк за {report_date}")
    print(f"       Вставлено {len(rows)} строк в {TABLE_HISTORY}")


# ---------------------------------------------------------------------------
# Сводка
# ---------------------------------------------------------------------------

def print_summary(rows: List[tuple]):
    """Выводит краткую сводку."""
    providers = set(r[1] for r in rows)       # provider_id
    with_prices = [r for r in rows if r[8] is not None]  # input_price_per_mtok

    print(f"\n{'='*60}")
    print(f"  Дата:                 {rows[0][0]}")
    print(f"  Провайдеров:          {len(providers)}")
    print(f"  Всего моделей:        {len(rows)}")
    print(f"  С ценами:             {len(with_prices)}")
    print(f"{'='*60}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    report_date = date.today()

    # 1. Скачиваем данные
    providers = download_data(DATA_URL)

    # 2. Преобразуем
    rows = flatten_providers(providers, report_date)

    # 3-4. Загружаем в PostgreSQL
    conn = get_connection()
    try:
        ensure_schema(conn)
        load_daily(conn, rows)
        load_history(conn, rows, report_date)
    except Exception as e:
        conn.rollback()
        print(f"\nОШИБКА: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        conn.close()

    # Сводка
    print_summary(rows)
    print("\nГотово!")


if __name__ == "__main__":
    main()
