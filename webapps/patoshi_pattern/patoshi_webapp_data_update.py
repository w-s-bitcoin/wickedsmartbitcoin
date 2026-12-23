#!/usr/bin/env python3
"""Build compact Patoshi-pattern data for the web dashboard."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple


REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = Path("/Users/wicked/Projects/animations/Patoshi Patterns")
BLOCK_DATA_PATH = REPO_ROOT / "assets" / "block_data_0_99999.csv"
COINBASE_2009_PATH = SOURCE_ROOT / "Coinbase2009.csv"
COINBASE_2010_PATH = SOURCE_ROOT / "Coinbase2010.csv"
PATOSHI_ORIGINAL_BLOCKS_PATH = SOURCE_ROOT / "patoshi-pattern-blocks.csv"
PATOSHI_UPDATED_BLOCKS_PATH = SOURCE_ROOT / "patoshi-pattern-blocks-edit.csv"
OUTPUT_DIR = Path(os.getenv("PATOSHI_WEBAPP_DATA_DIR", str(Path(__file__).resolve().parent / "webapp_data"))).expanduser()
OUTPUT_CSV = OUTPUT_DIR / "patoshi_blocks.csv"
OUTPUT_META = OUTPUT_DIR / "patoshi_metadata.json"
ENV_PATH = Path("/Users/wicked/Projects/animations/.env")
SPENDING_HEIGHT_BATCH_SIZE = 5000
PATTERN_SUPPORT_PATH = Path(__file__).resolve().parent / "webapp_data" / "patoshi_pattern_support_v3.csv"
PATTERN_SUPPORT_VERSION = "trajectory-v3"
PATTERN_BANDS = {"strong", "ambiguous", "weak", "insufficient"}

# Corrections apply only to the Updated classification. The Original
# classification is always read verbatim from its historical source.
UPDATED_PATOSHI_EXCLUSIONS = {30172, 30178, 30250}


def atomic_write_bytes(path: Path, payload: bytes) -> None:
    """Replace *path* only after the complete payload is durable on disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


class CoinbaseSpendSource(NamedTuple):
    table: str
    height_column: str
    spent_column: str
    spending_column: str
    from_coinbase_column: str | None


def read_block_data() -> dict[int, dict[str, str]]:
    blocks: dict[int, dict[str, str]] = {}
    with BLOCK_DATA_PATH.open(newline="") as handle:
        for row in csv.DictReader(handle):
            height = int(row["block_height"])
            blocks[height] = row
    return blocks


def block_data_path_for_height(height: int) -> Path:
    bucket_start = (height // 100000) * 100000
    bucket_end = bucket_start + 99999
    return REPO_ROOT / "assets" / f"block_data_{bucket_start}_{bucket_end}.csv"


def read_block_times_for_heights(heights: set[int], staged_assets: Path | None = None) -> dict[int, tuple[int, str]]:
    by_height: dict[int, tuple[int, str]] = {}
    paths: dict[Path, set[int]] = {}
    for height in heights:
        if height < 0:
            continue
        paths.setdefault(block_data_path_for_height(height), set()).add(height)

    for path, wanted in paths.items():
        sources = (staged_assets / path.name, path) if staged_assets else (path,)
        for source in sources:
            wanted = wanted - by_height.keys()
            if not wanted or not source.is_file():
                continue
            with source.open(newline="") as handle:
                for row in csv.DictReader(handle):
                    height = int(row["block_height"])
                    if height in wanted:
                        by_height[height] = block_time(int(row["timestamp"]))
    return by_height


def block_time(timestamp: int) -> tuple[int, str]:
    return timestamp, datetime.fromtimestamp(timestamp, timezone.utc).isoformat().replace("+00:00", "Z")


def resolve_spending_block_times(
    heights: set[int], staged_assets: Path | None = None,
) -> dict[int, tuple[int, str]]:
    by_height = read_block_times_for_heights(heights, staged_assets)
    # The live spend index can see a block that arrived after Phase 1's snapshot.
    # Look up only those missing headers rather than waiting for the next hour.
    remaining = sorted(heights - by_height.keys())
    for index in range(0, len(remaining), SPENDING_HEIGHT_BATCH_SIZE):
        batch = remaining[index:index + SPENDING_HEIGHT_BATCH_SIZE]
        height_values = ",".join(str(height) for height in batch)
        rows, status = run_psql_query(
            "SELECT blockheight, EXTRACT(EPOCH FROM timeutc)::bigint FROM blockheader "
            f"WHERE blockheight IN ({height_values}) AND timeutc IS NOT NULL"
        )
        if status and status.startswith("skipped"):
            print(f"Patoshi spending block dates: {status}")
            break
        for height, timestamp in rows:
            by_height[int(height)] = block_time(int(timestamp))
    return by_height


def read_coinbase_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def read_patoshi_heights(path: Path) -> set[int]:
    heights = {0}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            raw = (row.get("Block Height") or "").strip()
            if raw:
                heights.add(int(raw))
    return heights


def read_pattern_support(block_data: dict[int, dict[str, str]]) -> dict[int, tuple[str, str]]:
    # Match the versioned mining-geometry snapshot to canonical block hashes.
    scores: dict[int, tuple[str, str]] = {}
    seen: set[int] = set()
    with PATTERN_SUPPORT_PATH.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            height, score, band = int(row["height"]), row["score"], row["band"]
            if height in seen:
                raise ValueError(f"Duplicate pattern support for block {height}")
            seen.add(height)
            if row["block_hash"] != block_data.get(height, {}).get("block_hash"):
                continue
            if band not in PATTERN_BANDS or (band == "insufficient" and score) or (
                band != "insufficient" and (not score or not 0 <= float(score) <= 1)
            ):
                raise ValueError(f"Invalid pattern support for block {height}")
            scores[height] = (score, band)
    if not scores:
        raise ValueError("No pattern support matches canonical block hashes")
    return scores


def target_hashrate(target_hex: str) -> float:
    target = int(target_hex, 16)
    if target <= 0:
        return 0.0
    return (2**256 / target) / 60 / 10


def read_existing_spending_state() -> tuple[dict[int, tuple[int, int | None]], int]:
    spend_state: dict[int, tuple[int, int | None]] = {}
    if OUTPUT_CSV.exists():
        with OUTPUT_CSV.open(newline="") as handle:
            for row in csv.DictReader(handle):
                raw_height = (row.get("height") or "").strip()
                raw_is_spent = (row.get("is_spent") or "").strip()
                raw_spending_height = (row.get("spending_height") or "").strip()
                if raw_height:
                    spend_state[int(raw_height)] = (
                        int(float(raw_is_spent)) if raw_is_spent else 0,
                        int(float(raw_spending_height)) if raw_spending_height else None,
                    )

    last_queried_height = -1
    if OUTPUT_META.exists():
        try:
            metadata = json.loads(OUTPUT_META.read_text())
            last_queried_height = int(metadata.get("spending_height_last_queried_height", -1))
        except (json.JSONDecodeError, TypeError, ValueError):
            last_queried_height = -1

    return spend_state, last_queried_height


def read_env_values() -> dict[str, str]:
    values = dict(os.environ)
    if not ENV_PATH.exists():
        return values
    for raw_line in ENV_PATH.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
            value = value[1:-1]
        values.setdefault(key.strip(), value)
    return values


def connect_postgres():
    try:
        import psycopg2  # type: ignore
    except ImportError as exc:
        return None, f"skipped: psycopg2 unavailable ({exc})"

    env = read_env_values()
    database = env.get("POSTGRES_DB") or env.get("PGDATABASE")
    user = env.get("POSTGRES_USER") or env.get("PGUSER")
    password = env.get("POSTGRES_PASSWORD") or env.get("PGPASSWORD")
    host = env.get("POSTGRES_HOST") or env.get("PGHOST") or "localhost"
    port = env.get("POSTGRES_PORT") or env.get("PGPORT") or "5432"
    if not database or not user:
        return None, "skipped: POSTGRES_DB/POSTGRES_USER not configured"

    try:
        return psycopg2.connect(
            host=host,
            port=port,
            database=database,
            user=user,
            password=password,
        ), "connected"
    except Exception as exc:  # pragma: no cover - depends on local archival DB availability.
        return None, f"skipped: postgres connection failed ({exc})"


def psql_base_command() -> tuple[list[str] | None, dict[str, str], str]:
    env_values = read_env_values()
    database = env_values.get("POSTGRES_DB") or env_values.get("PGDATABASE")
    user = env_values.get("POSTGRES_USER") or env_values.get("PGUSER")
    password = env_values.get("POSTGRES_PASSWORD") or env_values.get("PGPASSWORD")
    host = env_values.get("POSTGRES_HOST") or env_values.get("PGHOST") or "localhost"
    port = env_values.get("POSTGRES_PORT") or env_values.get("PGPORT") or "5432"
    if not database or not user:
        return None, {}, "skipped: POSTGRES_DB/POSTGRES_USER not configured"

    psql_env = dict(os.environ)
    if password:
        psql_env["PGPASSWORD"] = password
    return [
        "psql",
        "-h",
        host,
        "-p",
        port,
        "-U",
        user,
        "-d",
        database,
        "-At",
        "-F",
        "\t",
    ], psql_env, "connected via psql"


def run_psql_query(sql: str) -> tuple[list[list[str]], str | None]:
    base_command, psql_env, status = psql_base_command()
    if base_command is None:
        return [], status
    try:
        result = subprocess.run(
            [*base_command, "-c", sql],
            check=True,
            capture_output=True,
            env=psql_env,
            text=True,
        )
    except FileNotFoundError as exc:
        return [], f"skipped: psql unavailable ({exc})"
    except subprocess.CalledProcessError as exc:
        return [], f"skipped: psql query failed ({exc.stderr.strip() or exc})"

    rows = [line.split("\t") for line in result.stdout.splitlines() if line]
    return rows, status


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def pick_column(columns: set[str], *names: str) -> str | None:
    for name in names:
        if name in columns:
            return name
    return None


def resolve_coinbase_spend_source(cursor) -> CoinbaseSpendSource | None:
    cursor.execute(
        """
        SELECT table_name, column_name
        FROM information_schema.columns
        WHERE table_schema = current_schema()
        """
    )
    columns_by_table: dict[str, set[str]] = {}
    for table_name, column_name in cursor.fetchall():
        columns_by_table.setdefault(str(table_name), set()).add(str(column_name).lower())

    columns = columns_by_table.get("coinbases")
    if not columns:
        return None
    height_column = pick_column(columns, "blockheight", "block_height", "height")
    spent_column = pick_column(columns, "isspent", "is_spent", "spent")
    spending_column = pick_column(columns, "spendingblock", "spending_block", "spending_height", "spent_height")
    if not height_column or not spent_column or not spending_column:
        return None
    from_coinbase_column = pick_column(columns, "fromcoinbase", "from_coinbase")
    return CoinbaseSpendSource("coinbases", height_column, spent_column, spending_column, from_coinbase_column)


def get_database_tip_height(cursor, fallback_height: int) -> int:
    for table, column in (
        ("blockheader", "blockheight"),
        ("blocks", "height"),
        ("headers", "height"),
    ):
        try:
            cursor.execute(f"SELECT COALESCE(MAX({quote_ident(column)}), -1) FROM {quote_ident(table)}")
            value = cursor.fetchone()[0]
            if value is not None and int(value) >= 0:
                return int(value)
        except Exception:
            cursor.connection.rollback()
    return fallback_height


def get_database_tip_height_with_psql(fallback_height: int) -> int:
    rows, status = run_psql_query("SELECT COALESCE(MAX(blockheight), -1) FROM blockheader")
    if status and status.startswith("skipped"):
        return fallback_height
    if rows and rows[0] and rows[0][0]:
        try:
            value = int(rows[0][0])
            if value >= 0:
                return value
        except ValueError:
            return fallback_height
    return fallback_height


def parse_optional_int(value: object) -> int | None:
    raw = str(value).strip()
    if not raw or raw.lower() in {"none", "null", "nan", "\\n"}:
        return None
    try:
        return int(raw)
    except ValueError:
        try:
            numeric = float(raw)
        except ValueError:
            return None
        return int(numeric) if numeric.is_integer() else None


def coerce_coinbase_spend_state(is_spent: object, spending_height: object) -> tuple[int, int | None]:
    raw_spent = str(is_spent).strip().lower()
    spent_value = raw_spent in {"t", "true", "1", "yes"}
    spend_height_value = parse_optional_int(spending_height)
    spent_flag = spent_value and spend_height_value is not None
    return (1 if spent_flag else 0, spend_height_value if spent_flag else None)


def query_coinbase_spend_state(cursor, source: CoinbaseSpendSource, heights: list[int]) -> dict[int, tuple[int, int | None]]:
    results: dict[int, tuple[int, int | None]] = {}
    if not heights:
        return results

    table = quote_ident(source.table)
    height_column = quote_ident(source.height_column)
    spent_column = quote_ident(source.spent_column)
    spending_column = quote_ident(source.spending_column)
    where = [f"{height_column} = ANY(%s)"]
    if source.from_coinbase_column:
        where.append(f"{quote_ident(source.from_coinbase_column)} = TRUE")

    for index in range(0, len(heights), SPENDING_HEIGHT_BATCH_SIZE):
        batch = heights[index:index + SPENDING_HEIGHT_BATCH_SIZE]
        sql = (
            f"SELECT {height_column}, MIN({spending_column}) FILTER (WHERE COALESCE({spent_column}, FALSE) AND {spending_column} IS NOT NULL) "
            f"FROM {table} "
            f"WHERE {' AND '.join(where)} "
            f"GROUP BY {height_column}"
        )
        cursor.execute(sql, [batch])
        for height, spending_height in cursor.fetchall():
            results[int(height)] = coerce_coinbase_spend_state(spending_height is not None, spending_height)
    return results


def query_coinbase_spend_state_with_psql(heights: list[int]) -> tuple[dict[int, tuple[int, int | None]], str]:
    results: dict[int, tuple[int, int | None]] = {}
    if not heights:
        return results, "queried: coinbases.isspent/spendingblock via psql"

    for index in range(0, len(heights), SPENDING_HEIGHT_BATCH_SIZE):
        batch = heights[index:index + SPENDING_HEIGHT_BATCH_SIZE]
        height_values = ",".join(str(int(height)) for height in batch)
        sql = (
            "SELECT blockheight, MIN(spendingblock) FILTER (WHERE COALESCE(isspent, FALSE) AND spendingblock IS NOT NULL) "
            "FROM coinbases "
            f"WHERE blockheight IN ({height_values}) AND fromcoinbase = TRUE "
            "GROUP BY blockheight"
        )
        rows, status = run_psql_query(sql)
        if status and status.startswith("skipped"):
            return results, status
        for row in rows:
            if len(row) < 2:
                continue
            results[int(row[0])] = coerce_coinbase_spend_state(bool(row[1]), row[1])
    return results, "queried: coinbases.isspent/spendingblock via psql"


def enrich_coinbase_spend_state(merged: list[dict[str, object]], fallback_tip_height: int) -> tuple[dict[int, tuple[int, int | None]], int, str]:
    spend_state, last_queried_height = read_existing_spending_state()
    conn, status = connect_postgres()
    if conn is None:
        heights = [int(row["height"]) for row in merged]
        psql_spend_state, psql_status = query_coinbase_spend_state_with_psql(heights)
        if psql_status.startswith("skipped"):
            return spend_state, last_queried_height, status if "psycopg2 unavailable" in status else psql_status
        spend_state.update(psql_spend_state)
        return spend_state, get_database_tip_height_with_psql(fallback_tip_height), psql_status

    try:
        with conn:
            with conn.cursor() as cursor:
                source = resolve_coinbase_spend_source(cursor)
                if source is None:
                    return spend_state, last_queried_height, "skipped: coinbases table with isspent/spendingblock columns not found"
                tip_height = get_database_tip_height(cursor, fallback_tip_height)
                heights = [int(row["height"]) for row in merged]
                spend_state.update(query_coinbase_spend_state(cursor, source, heights))
                return spend_state, tip_height, f"queried: {source.table}.{source.spent_column}/{source.spending_column}"
    finally:
        conn.close()


def build_dataset(output: Path, *, verified=None) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    block_data = read_block_data()
    pattern_support = read_pattern_support(block_data)
    patoshi_original_heights = read_patoshi_heights(PATOSHI_ORIGINAL_BLOCKS_PATH)
    patoshi_updated_heights = read_patoshi_heights(PATOSHI_UPDATED_BLOCKS_PATH) - UPDATED_PATOSHI_EXCLUSIONS

    rows: list[dict[str, object]] = [
        {
            "height": 0,
            "extranonce": 4,
            "is_spent": 0,
        }
    ]
    for path in (COINBASE_2009_PATH, COINBASE_2010_PATH):
        for row in read_coinbase_rows(path):
            raw_height = (row.get("Height") or "").strip()
            raw_extranonce = (row.get("ExtraNonceDecimal") or "").strip()
            if not raw_height or not raw_extranonce:
                continue
            rows.append(
                {
                    "height": int(raw_height),
                    "extranonce": int(raw_extranonce),
                    "is_spent": int((row.get("isSpent") or "0").strip() or "0"),
                }
            )

    seen: set[int] = set()
    merged: list[dict[str, object]] = []
    for row in sorted(rows, key=lambda item: int(item["height"])):
        height = int(row["height"])
        if height in seen or height not in block_data:
            continue
        seen.add(height)
        block = block_data[height]
        timestamp = int(block["timestamp"])
        dt = datetime.fromtimestamp(timestamp, timezone.utc)
        score, band = pattern_support.get(height, ("", "")) if height in patoshi_updated_heights else ("", "")
        merged.append(
            {
                "height": height,
                "timestamp": timestamp,
                "datetime": dt.isoformat().replace("+00:00", "Z"),
                "extranonce": int(row["extranonce"]),
                "is_spent": int(row["is_spent"]),
                "patoshi": 1 if height in patoshi_updated_heights else 0,
                "patoshi_original": 1 if height in patoshi_original_heights else 0,
                "patoshi_updated": 1 if height in patoshi_updated_heights else 0,
                "patoshi_pattern_support": score,
                "patoshi_pattern_band": band,
                "difficulty": float(block["difficulty"]),
                "target_hashrate": round(target_hashrate(block["target"]), 8),
            }
        )

    if verified is None:
        spend_state, spending_tip_height, spending_query_status = enrich_coinbase_spend_state(
            merged, max(block_data))
    else:
        rewards, spending_block_times, spending_tip_height = verified
        if [row["height"] for row in merged] != list(range(ORIGINS)):
            raise RuntimeError("Patoshi source history is incomplete")
        spend_state = {o: (int(h is not None), h) for o, h in rewards.items()}
        spending_query_status = "queried: full reconciliation"
    for row in merged:
        is_spent, spending_height = spend_state.get(int(row["height"]), (int(row["is_spent"]), None))
        row["is_spent"] = is_spent
        row["spending_height"] = spending_height if is_spent and spending_height is not None else ""

    if verified is None:
        staged_assets = os.getenv("PATOSHI_STAGED_ASSETS_DIR")
        spending_block_times = resolve_spending_block_times({
            int(row["spending_height"]) for row in merged if row["spending_height"] != ""
        }, Path(staged_assets) if staged_assets else None)
    for row in merged:
        spending_height = row["spending_height"]
        timestamp, datetime_iso = spending_block_times.get(int(spending_height), ("", "")) if spending_height != "" else ("", "")
        row["spending_timestamp"] = timestamp
        row["spending_datetime"] = datetime_iso

    fields = [
        "height",
        "timestamp",
        "datetime",
        "extranonce",
        "is_spent",
        "spending_height",
        "spending_timestamp",
        "spending_datetime",
        "patoshi",
        "patoshi_original",
        "patoshi_updated",
        "difficulty",
        "target_hashrate",
        "patoshi_pattern_support",
        "patoshi_pattern_band",
    ]
    csv_temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            newline="",
            encoding="utf-8",
            dir=output,
            prefix=f".{OUTPUT_CSV.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            csv_temporary_path = Path(handle.name)
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(merged)
            handle.flush()
            os.fsync(handle.fileno())
        data_sha256 = hashlib.sha256(csv_temporary_path.read_bytes()).hexdigest()
        os.replace(csv_temporary_path, output / OUTPUT_CSV.name)
        csv_temporary_path = None
    finally:
        if csv_temporary_path is not None:
            csv_temporary_path.unlink(missing_ok=True)

    start = merged[0]
    end = merged[-1]
    metadata = {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": "Patoshi Pattern notebook CSVs plus assets/block_data_0_99999.csv",
        "block_count": len(merged),
        "pattern_support_version": PATTERN_SUPPORT_VERSION,
        "pattern_support_scored_count": sum(1 for row in merged if row["patoshi_pattern_support"]),
        "patoshi_count": sum(1 for row in merged if row["patoshi"]),
        "patoshi_original_count": sum(1 for row in merged if row["patoshi_original"]),
        "patoshi_updated_count": sum(1 for row in merged if row["patoshi_updated"]),
        "spent_count": sum(1 for row in merged if row["is_spent"]),
        "spending_height_count": sum(1 for row in merged if row["spending_height"] != ""),
        "spent_without_spending_height_count": sum(1 for row in merged if row["is_spent"] and row["spending_height"] == ""),
        "spent_without_spending_date_count": sum(1 for row in merged if row["is_spent"] and row["spending_timestamp"] == ""),
        "spending_height_last_queried_height": spending_tip_height,
        "spending_height_query_status": spending_query_status,
        "first_height": start["height"],
        "last_height": end["height"],
        "first_datetime": start["datetime"],
        "last_datetime": end["datetime"],
        "max_extranonce": max(int(row["extranonce"]) for row in merged),
        "data_sha256": data_sha256,
    }
    return metadata


# The production publisher uses one read-only snapshot for the overlay, full
# reconciliation and header timestamps. Manual notebook exports keep main().
ORIGINS = 100000
WINDOW = 144


def checked_header(cur, tip, digest):
    cur.execute("""SELECT blockheight, blockhash, previousblockhash
                   FROM public.blockheader ORDER BY blockheight DESC LIMIT 1""")
    row = cur.fetchone()
    if not row or tuple(row[:2]) != (tip, digest):
        raise RuntimeError("Patoshi database tip differs from the staged block")
    return row[2]


def recent_spends(cur, tip):
    first = max(0, tip - WINDOW + 1)
    cur.execute("""
        WITH candidates AS (
            SELECT DISTINCT blockheight FROM public.coinbases
            WHERE fromcoinbase AND isspent AND blockheight BETWEEN 0 AND 99999
              AND spendingblock BETWEEN %s AND %s
        ), spends AS (
            SELECT a.blockheight, MIN(c.spendingblock) AS spending_height
            FROM candidates a JOIN public.coinbases c USING (blockheight)
            WHERE c.fromcoinbase AND c.isspent GROUP BY a.blockheight
        )
        SELECT s.blockheight, s.spending_height, h.time FROM spends s
        LEFT JOIN public.blockheader h ON h.blockheight = s.spending_height
        WHERE s.spending_height >= %s ORDER BY s.blockheight
    """, (first, tip, first))
    spends = []
    for origin, height, timestamp in cur:
        if not 0 <= origin < ORIGINS or not first <= height <= tip or not timestamp or timestamp <= 0:
            raise RuntimeError("Invalid recent Patoshi spend")
        spends.append([int(origin), int(height), int(timestamp)])
    return spends


def all_rewards(cur, tip):
    """Require coverage of every origin, including unspent rewards and genesis."""
    cur.execute("""
        SELECT blockheight, MIN(spendingblock) FILTER (WHERE isspent),
               bool_or(isspent IS NULL OR (isspent AND
                   (spendingblock IS NULL OR spendingblock <= blockheight OR spendingblock > %s)))
        FROM public.coinbases
        WHERE fromcoinbase AND blockheight BETWEEN 0 AND 99999
        GROUP BY blockheight
    """, (tip,))
    rewards = {}
    for origin, spent, invalid in cur:
        if invalid or origin in rewards or not 0 <= origin < ORIGINS:
            raise RuntimeError("Invalid early coinbase record")
        rewards[int(origin)] = int(spent) if spent is not None else None
    if len(rewards) != ORIGINS:
        raise RuntimeError("Incomplete early coinbase coverage")
    heights = sorted({h for h in rewards.values() if h is not None})
    times = {}
    for i in range(0, len(heights), SPENDING_HEIGHT_BATCH_SIZE):
        cur.execute("SELECT blockheight, time FROM public.blockheader WHERE blockheight = ANY(%s)",
                    (heights[i:i + SPENDING_HEIGHT_BATCH_SIZE],))
        for height, timestamp in cur:
            if timestamp is None or timestamp <= 0:
                raise RuntimeError("Invalid spending timestamp")
            times[int(height)] = block_time(int(timestamp))
    if set(times) != set(heights):
        raise RuntimeError("Missing spending header")
    return rewards, times


def reconciliation_digest(rewards, times):
    # Include the label and scoring inputs so their changes are picked up
    # during reconciliation even when no coin has moved.
    digest = hashlib.sha256()
    for path in (BLOCK_DATA_PATH, COINBASE_2009_PATH, COINBASE_2010_PATH,
                 PATOSHI_ORIGINAL_BLOCKS_PATH, PATOSHI_UPDATED_BLOCKS_PATH,
                 PATTERN_SUPPORT_PATH, Path(__file__)):
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    digest.update(json.dumps([rewards, times], sort_keys=True, separators=(",", ":")).encode())
    return digest.hexdigest()


def publish_snapshot(cur, source: Path, output: Path, tip: int, digest: str, now: datetime):
    """Write an isolated generation. Unchanged CSV bytes can stay in the checkout."""
    parent = checked_header(cur, tip, digest)
    spends = recent_spends(cur, tip)
    old_marker = source / OUTPUT_META.name
    old_csv = source / OUTPUT_CSV.name
    old = json.loads(old_marker.read_text()) if old_marker.is_file() else {}
    height = old.get("spending_height_last_queried_height", -1)
    anchor = old.get("spending_height_last_queried_hash")
    contiguous = (height == tip - 1 and anchor == parent) or (height == tip and anchor == digest)
    verified_csv = (old.get("block_count") == ORIGINS and old_csv.is_file()
                    and hashlib.sha256(old_csv.read_bytes()).hexdigest() == old.get("data_sha256"))
    current_hour = int(now.timestamp()) // 3600
    check_all = (not contiguous or not verified_csv or not old.get("reconciliation_sha256")
                 or old.get("reconciled_hour") != current_hour
                 or any(h > height for _, h, _ in spends))
    meta = dict(old)
    if check_all:
        rewards, times = all_rewards(cur, tip)
        expected = sorted([o, h, times[h][0]] for o, h in rewards.items()
                          if h is not None and h > tip - WINDOW)
        if spends != expected:
            raise RuntimeError("Patoshi spend window disagrees with full reconciliation")
        fingerprint = reconciliation_digest(rewards, times)
        if not verified_csv or fingerprint != old.get("reconciliation_sha256"):
            meta = build_dataset(output, verified=(rewards, times, tip))
            if reconciliation_digest(rewards, times) != fingerprint:
                raise RuntimeError("Patoshi inputs changed during reconciliation")
        meta.update(reconciled_hour=current_hour, reconciled_height=tip,
                    reconciled_hash=digest, reconciliation_sha256=fingerprint)
    stamp = now.isoformat().replace("+00:00", "Z")
    if check_all:
        meta["reconciled_at"] = stamp
    meta.update(generated_at=stamp, spending_height_last_queried_height=tip,
                spending_height_last_queried_hash=digest,
                spending_height_query_status="queried: full reconciliation" if check_all
                else "queried: linked early reward spend window")
    recent = dict(version=1, checked_at_ms=int(now.timestamp() * 1000), tip=tip,
                  first=max(0, tip - WINDOW + 1), spends=spends)
    output.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(output / "patoshi_recent_spends.json",
                       (json.dumps(recent, separators=(",", ":")) + "\n").encode())
    atomic_write_bytes(output / OUTPUT_META.name, (json.dumps(meta, indent=2) + "\n").encode())
    return meta


def main():
    metadata = build_dataset(OUTPUT_DIR)
    atomic_write_bytes(OUTPUT_META, (json.dumps(metadata, indent=2) + "\n").encode())


if __name__ == "__main__":
    main()
