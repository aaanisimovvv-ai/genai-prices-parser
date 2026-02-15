# GenAI Prices Parser → PostgreSQL

Ежедневный сервис, который скачивает актуальные цены LLM-моделей из
[pydantic/genai-prices](https://github.com/pydantic/genai-prices)
и загружает в PostgreSQL для BI-аналитики.

## Таблицы в PostgreSQL

### `genai_prices_daily` — актуальный снимок
- **Пересоздаётся** при каждом запуске (DROP + CREATE)
- Содержит только последние данные
- Используется для текущих дашбордов

### `genai_prices_history` — историческая витрина
- **Накапливает** данные за все дни
- Ключ: `report_date` + `provider_id` + `model_id`
- Идемпотентность: повторный запуск в тот же день перезаписывает данные
- Используется для трендов и исторического анализа

### Структура таблиц

| Колонка | Тип | Описание |
|---|---|---|
| `report_date` | DATE | Дата загрузки данных |
| `provider_id` | VARCHAR(100) | ID провайдера (anthropic, openai, google...) |
| `provider_name` | VARCHAR(100) | Название провайдера |
| `pricing_url` | TEXT | Ссылка на страницу цен |
| `model_id` | VARCHAR(100) | ID модели |
| `model_name` | VARCHAR(100) | Название модели |
| `description` | TEXT | Описание модели |
| `context_window` | BIGINT | Размер контекстного окна (токены) |
| `input_price_per_mtok` | DOUBLE PRECISION | Цена input за 1M токенов (USD) |
| `output_price_per_mtok` | DOUBLE PRECISION | Цена output за 1M токенов (USD) |
| `cache_read_price_per_mtok` | DOUBLE PRECISION | Цена чтения кэша за 1M токенов |
| `cache_write_price_per_mtok` | DOUBLE PRECISION | Цена записи кэша за 1M токенов |
| `input_audio_price_per_mtok` | DOUBLE PRECISION | Цена аудио-ввода за 1M токенов |
| `output_audio_price_per_mtok` | DOUBLE PRECISION | Цена аудио-вывода за 1M токенов |
| `requests_price_per_kcount` | DOUBLE PRECISION | Цена за 1K запросов |
| `has_tiered_pricing` | BOOLEAN | Есть ли многоуровневая тарификация |
| `loaded_at` | TIMESTAMP | Время вставки записи |

## Быстрый старт (Docker)

```bash
# Первый запуск — поднимает PostgreSQL + загружает данные
docker compose up --build

# Повторный запуск (данные в PostgreSQL сохраняются в volume)
docker compose up loader
```

PostgreSQL доступен на `localhost:5432` (user: `postgres`, password: `postgres`, db: `genai_prices`).

### Ежедневный запуск через cron + Docker

```cron
0 6 * * * cd /path/to/genai-prices-parser && docker compose up loader >> /var/log/genai-prices.log 2>&1
```

### Подключение к внешнему PostgreSQL

Если PostgreSQL уже есть, запускайте только loader с нужными переменными:

```bash
docker compose run --rm \
  -e PGHOST=your-pg-host \
  -e PGPORT=5432 \
  -e PGDATABASE=genai_prices \
  -e PGUSER=your_user \
  -e PGPASSWORD=your_password \
  loader
```

---

## Установка без Docker

### 1. Зависимости

```bash
pip install -r requirements.txt
```

### 2. Создание базы данных

```bash
psql -U postgres -c "CREATE DATABASE genai_prices;"
```

### 3. Настройка подключения

```bash
cp .env.example .env
# Отредактируйте .env под свои настройки
```

### 4. Запуск

```bash
export $(cat .env | xargs) && python3 parse-yaml.py
```

### Ежедневный запуск: cron

```cron
0 6 * * * cd /path/to/genai-prices-parser && export $(cat .env | xargs) && /usr/bin/python3 parse-yaml.py >> /var/log/genai-prices.log 2>&1
```

### Ежедневный запуск: systemd timer

Создайте `/etc/systemd/system/genai-prices.service`:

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

Создайте `/etc/systemd/system/genai-prices.timer`:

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

## Полезные SQL-запросы для BI

```sql
-- Актуальные цены всех моделей
SELECT * FROM genai_prices_daily
ORDER BY provider_name, input_price_per_mtok DESC;

-- Топ-10 самых дешёвых моделей (input)
SELECT provider_name, model_id, input_price_per_mtok, output_price_per_mtok, context_window
FROM genai_prices_daily
WHERE input_price_per_mtok > 0
ORDER BY input_price_per_mtok ASC
LIMIT 10;

-- Динамика цены конкретной модели
SELECT report_date, input_price_per_mtok, output_price_per_mtok
FROM genai_prices_history
WHERE provider_id = 'openai' AND model_id = 'gpt-4o'
ORDER BY report_date;

-- Сравнение цен одной модели у разных провайдеров
SELECT provider_name, model_id, input_price_per_mtok, output_price_per_mtok
FROM genai_prices_daily
WHERE model_id LIKE '%claude-3-5-sonnet%'
ORDER BY input_price_per_mtok;

-- Сколько новых моделей появилось за последний месяц
SELECT h.provider_name, h.model_id, MIN(h.report_date) AS first_seen
FROM genai_prices_history h
WHERE h.report_date >= CURRENT_DATE - INTERVAL '30 days'
GROUP BY h.provider_name, h.model_id
HAVING MIN(h.report_date) >= CURRENT_DATE - INTERVAL '30 days'
ORDER BY first_seen DESC;
```
