# AGENTS.md

## Cursor Cloud specific instructions

### Overview

This is a Python ETL batch job (not a long-running server). It downloads GenAI/LLM pricing data from GitHub and loads it into PostgreSQL. The script runs once and exits.

### Services

| Service | How to start | Notes |
|---------|-------------|-------|
| PostgreSQL 16 | `docker compose up -d postgres` | Must be healthy before running the loader. Exposed on `localhost:5432`. |
| Loader (`parse-yaml.py`) | `export PGHOST=localhost PGPORT=5432 PGDATABASE=genai_prices PGUSER=postgres PGPASSWORD=postgres PGSCHEMA=public && python3 parse-yaml.py` | Requires internet access to fetch data from GitHub. |

### Running the loader

Docker must be running first (`sudo dockerd` if daemon is not started). Start PostgreSQL with `docker compose up -d postgres`, wait for it to be healthy, then run the Python script with the PG env vars set. The `.env.example` file has a comment line that breaks `export $(cat .env | xargs)` — set env vars directly instead.

### Docker in Cloud VM

The Cloud VM runs inside a Firecracker VM container. Docker requires:
- `fuse-overlayfs` as the storage driver (configured in `/etc/docker/daemon.json`)
- `iptables-legacy` mode (`sudo update-alternatives --set iptables /usr/sbin/iptables-legacy`)
- Start daemon with `sudo dockerd &>/tmp/dockerd.log &`
- After starting, run `sudo chmod 666 /var/run/docker.sock` for non-root access

### No linting or test framework

This project has no linter config, no test framework, and no build step. Validation is done by running `parse-yaml.py` and checking PostgreSQL for loaded data. See `README.md` for useful SQL queries.
