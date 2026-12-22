#!/usr/bin/env python3
import argparse
import csv
import json
import hashlib
import os
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "data" / "casascius_explorer.csv"
GRADED_CSV_PATH = ROOT / "data" / "casascius_graded.csv"
STATE_PATH = ROOT / "data" / "casascius_explorer_update_state.json"
ENV_PATH = Path(os.getenv("CASASCIUS_EXPLORER_ENV_FILE", str(ROOT.parent.parent / ".env"))).expanduser()
RIGHT_PANEL_SCRIPT = ROOT / "scripts" / "generate_right_panel_data.py"
ASSETS_DIR = ROOT / "assets"
SATOSHIS_PER_BTC = Decimal("100000000")
TRACKER_TYPE_YEARS = {
    "S1-BAR-100": "2011",
    "S1-BAR-500": "2011",
    "S1-BAR-1000": "2011",
    "S2-BAR-100": "2011",
    "S2-BAR-500": "2011",
    "S2-BAR-DIY": "2011",
    "S1-COIN-1": "2011",
    "S1-COIN-5": "2012",
    "S1-COIN-25": "2011",
    "S1-COIN-1000": "2012",
    "S2-COIN-0.5": "2013",
    "S2-COIN-1-2011": "2011",
    "S2-COIN-1-2012": "2012",
    "S2-COIN-1-2013": "2013",
    "S2-COIN-5": "2012",
    "S2-COIN-10": "2012",
    "S2-COIN-25": "2011",
    "S3-COIN-0.1-AG": "2013",
    "S3-COIN-0.5-AG": "2013",
    "S3-COIN-1-AG": "2013",
}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Incrementally update data/casascius_explorer.csv from Postgres UTXO tables."
    )
    parser.add_argument("--csv", type=Path, default=CSV_PATH)
    parser.add_argument("--state", type=Path, default=STATE_PATH)
    parser.add_argument("--from-height", type=int, help="Override the state's last checked height.")
    parser.add_argument("--to-height", type=int, help="Override the Postgres tip height.")
    parser.add_argument("--dry-run", action="store_true", help="Report changes without writing files.")
    parser.add_argument(
        "--skip-right-panel",
        action="store_true",
        help="Do not regenerate assets/right_panel_data.js after CSV changes.",
    )
    return parser.parse_args()


def read_env(path):
    values = {}
    if not path.exists():
        return values
    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip("\"'")
        values[key.strip()] = value
    return values


def psql_command(env_values):
    missing = [key for key in ("POSTGRES_HOST", "POSTGRES_DB", "POSTGRES_USER") if not env_values.get(key)]
    if missing:
        raise RuntimeError(f"Missing required .env keys: {', '.join(missing)}")
    return [
        "psql",
        "-X",
        "-w",
        "-p", str(env_values.get("POSTGRES_PORT") or 5432),
        "-v",
        "ON_ERROR_STOP=1",
        "-h",
        env_values["POSTGRES_HOST"],
        "-U",
        env_values["POSTGRES_USER"],
        "-d",
        env_values["POSTGRES_DB"],
    ]


def run_psql(env_values, sql):
    env = os.environ.copy()
    env.update(PGCONNECT_TIMEOUT="5", PGOPTIONS="-c statement_timeout=60000 -c lock_timeout=3000")
    if env_values.get("POSTGRES_PASSWORD"):
        env["PGPASSWORD"] = env_values["POSTGRES_PASSWORD"]
    result = subprocess.run(
        psql_command(env_values) + ["-At", "-c", sql],
        cwd=ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def run_psql_file(env_values, sql_text):
    env = os.environ.copy()
    env.update(PGCONNECT_TIMEOUT="5", PGOPTIONS="-c statement_timeout=60000 -c lock_timeout=3000")
    if env_values.get("POSTGRES_PASSWORD"):
        env["PGPASSWORD"] = env_values["POSTGRES_PASSWORD"]
    with tempfile.TemporaryDirectory(prefix="casascius_pg_") as tmpdir:
        sql_path = Path(tmpdir) / "query.sql"
        sql_path.write_text(sql_text)
        result = subprocess.run(
            psql_command(env_values) + ["-q", "-f", str(sql_path)],
            cwd=ROOT,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())


def sql_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def sql_path(path):
    return sql_literal(path)


def read_csv_rows(path):
    with path.open(newline="") as csvfile:
        reader = csv.DictReader(csvfile)
        return list(reader), list(reader.fieldnames or [])


def write_csv_rows(path, fieldnames, rows):
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    tmp_path.replace(path)


def read_state(path):
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def write_state(path, state):
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    tmp_path.replace(path)


def int_or_none(value):
    try:
        text = str(value or "").strip()
        return int(text) if text else None
    except ValueError:
        return None


def valid_year(value):
    text = str(value or "").strip()
    return text if is_year_text(text) else ""


def is_year_text(text):
    return len(text) == 4 and text.isdigit()


def ensure_year_field(fieldnames):
    fieldnames = list(fieldnames)
    if "Year" in fieldnames:
        return fieldnames
    try:
        address_index = fieldnames.index("Address")
    except ValueError:
        fieldnames.append("Year")
        return fieldnames
    return fieldnames[: address_index + 1] + ["Year"] + fieldnames[address_index + 1 :]


def read_graded_years(path=GRADED_CSV_PATH):
    if not path.exists():
        return {}
    with path.open(newline="") as csvfile:
        reader = csv.DictReader(csvfile)
        years = {}
        for row in reader:
            address = (row.get("address") or row.get("Address") or "").strip()
            year = valid_year(row.get("Year"))
            if address and year:
                years[address] = year
        return years


def default_year_for_row(row):
    return TRACKER_TYPE_YEARS.get((row.get("Type") or "").strip(), "2013")


def apply_year_overrides(rows, graded_years=None):
    graded_years = graded_years if graded_years is not None else read_graded_years()
    changed = []
    for row in rows:
        address = (row.get("Address") or "").strip()
        before = dict(row)
        row["Year"] = graded_years.get(address) or default_year_for_row(row)
        if row != before:
            changed.append((address, before, dict(row)))
    return changed


def initial_checked_height(rows):
    heights = []
    for row in rows:
        for key in ("Create Block", "Redeem Block"):
            value = int_or_none(row.get(key))
            if value is not None:
                heights.append(value)
    return max(heights) if heights else 0


def archive_tables_for_range(start_height, end_height):
    if end_height < start_height:
        return []
    start_bucket = (start_height // 100000) * 100000
    end_bucket = (end_height // 100000) * 100000
    return [f"stxos_{height}_{height + 99999}_archive" for height in range(start_bucket, end_bucket + 1, 100000)]


def existing_archive_tables(env_values, table_names):
    if not table_names:
        return set()
    names_sql = ", ".join(sql_literal(name) for name in sorted(set(table_names)))
    output = run_psql(
        env_values,
        "select table_name from information_schema.tables "
        f"where table_schema = 'public' and table_name in ({names_sql}) order by table_name;",
    )
    return set(output.splitlines()) if output else set()


def copy_query_to_csv(env_values, setup_sql, query_sql, output_path):
    sql_text = (
        setup_sql
        + "\ncreate temp table copy_result as\n"
        + query_sql
        + ";\n"
        + f"\\copy copy_result to {sql_path(output_path)} with (format csv, header true)\n"
    )
    run_psql_file(env_values, sql_text)


def load_addresses_temp_sql(address_path):
    return f"""
create temp table target_addresses (address text primary key);
\\copy target_addresses(address) from {sql_path(address_path)} with (format csv)
analyze target_addresses;
"""


def write_addresses_file(rows, tmpdir):
    path = Path(tmpdir) / "addresses.csv"
    with path.open("w", newline="") as csvfile:
        writer = csv.writer(csvfile)
        for row in rows:
            address = (row.get("Address") or "").strip()
            if address:
                writer.writerow([address])
    return path


def fetch_tip(env_values, override_height):
    if override_height is not None:
        return override_height
    value = run_psql(env_values, "select max(blockheight) from blockheader;")
    if not value:
        raise RuntimeError("Could not determine chain tip from blockheader.")
    return int(value)


def header(env_values, height):
    result = run_psql(env_values, f"SELECT blockhash, time FROM public.blockheader WHERE blockheight = {int(height)}")
    digest, timestamp = result.split("|")
    if len(digest) != 64 or int(timestamp) <= 0:
        raise RuntimeError("Invalid Casascius header")
    return digest, int(timestamp)


def fetch_affected_addresses(env_values, rows, from_height, to_height, tmpdir):
    address_path = write_addresses_file(rows, tmpdir)
    output_path = Path(tmpdir) / "affected.csv"
    archive_names = archive_tables_for_range(from_height + 1, to_height)
    existing_archives = existing_archive_tables(env_values, archive_names)
    missing_archives = [name for name in archive_names if name not in existing_archives]
    # Scan only the indexed height ranges. An address-driven lateral join
    # can issue tens of thousands of cold random reads after a restart.
    ranges = [f"""
select address from public.outputs
where blockheight > {int(from_height)} and blockheight <= {int(to_height)}
"""]
    for table_name in sorted(existing_archives):
        ranges.append(f"""
select address from public.{table_name}
where spendingblock > {int(from_height)} and spendingblock <= {int(to_height)}
""")
    query = f"""
with changed as materialized (
    {" union all ".join(ranges)}
)
select distinct changed.address
from changed join target_addresses using (address)
order by changed.address
"""
    copy_query_to_csv(env_values, load_addresses_temp_sql(address_path), query, output_path)
    with output_path.open(newline="") as csvfile:
        affected = [row["address"] for row in csv.DictReader(csvfile)]
    return affected, missing_archives


def fetch_recomputed_rows(env_values, affected_addresses, from_height, to_height, tmpdir):
    if not affected_addresses:
        return {}
    affected_path = Path(tmpdir) / "affected_addresses.csv"
    with affected_path.open("w", newline="") as csvfile:
        writer = csv.writer(csvfile)
        for address in affected_addresses:
            writer.writerow([address])

    archive_candidates = archive_tables_for_range(from_height + 1, to_height)
    existing_archives = existing_archive_tables(env_values, archive_candidates)
    if set(archive_candidates) != existing_archives:
        raise RuntimeError("Missing Casascius spend archive during recomputation")
    archive_parts = [
        f"""
select blockheight, transactionnum, transactionid, vout, address, amount, spendingblock, 'spent' as output_state
from (
  select blockheight, transactionnum, transactionid, vout, address, amount, spendingblock
  from {table_name}
  where spendingblock > {int(from_height)}
    and spendingblock <= {int(to_height)}
) spent_outputs
join affected_addresses using (address)
"""
        for table_name in sorted(existing_archives)
    ]
    recent_spends_sql = "\nunion all\n".join(archive_parts) if archive_parts else """
select null::bigint as blockheight, null::integer as transactionnum, null::text as transactionid,
  null::integer as vout, null::text as address, null::bigint as amount,
  null::bigint as spendingblock, null::text as output_state
where false
"""
    query = f"""
with recent_spends as (
  {recent_spends_sql}
),
ranked_recent_spends as (
  select
    recent_spends.*,
    row_number() over (
      partition by address
      order by blockheight nulls last, transactionnum nulls last, transactionid, vout
    ) as rn
  from recent_spends
),
new_redeems as (
  select *
  from ranked_recent_spends
  where rn = 1
),
balances as (
  select aa.address, coalesce(sum(o.amount), 0) as current_balance_sats
  from affected_addresses aa
  left join lateral (
    select amount
    from outputs
    where address = aa.address
  ) o on true
  group by aa.address
)
select
  aa.address,
  coalesce(b.current_balance_sats, 0) as current_balance_sats,
  nr.blockheight as create_block,
  create_header.time as create_time,
  nr.spendingblock as redeem_block,
  redeem_header.time as redeem_time
from affected_addresses aa
left join new_redeems nr using (address)
left join balances b using (address)
left join blockheader create_header on create_header.blockheight = nr.blockheight
left join blockheader redeem_header on redeem_header.blockheight = nr.spendingblock
order by aa.address
"""
    output_path = Path(tmpdir) / "recomputed.csv"
    setup_sql = f"""
create temp table affected_addresses (address text primary key);
\\copy affected_addresses(address) from {sql_path(affected_path)} with (format csv)
analyze affected_addresses;
"""
    copy_query_to_csv(env_values, setup_sql, query, output_path)
    with output_path.open(newline="") as csvfile:
        return {row["address"]: row for row in csv.DictReader(csvfile)}


def format_btc(sats):
    return str((Decimal(int(sats)) / SATOSHIS_PER_BTC).quantize(Decimal("0.00000001")))


def apply_updates(rows, recomputed, tip_time):
    changed = []
    for row in rows:
        address = row.get("Address")
        update = recomputed.get(address)
        if not update:
            continue
        before = dict(row)
        balance_sats = int(update.get("current_balance_sats") or 0)
        redeem_block = update.get("redeem_block") or ""
        row["Balance"] = format_btc(balance_sats)
        if redeem_block and (row.get("Status") != "Redeemed" or not row.get("Redeem Block")):
            row["Status"] = "Redeemed"
            if update.get("create_block") and not row.get("Create Block"):
                row["Create Block"] = update["create_block"]
            if update.get("create_time") and not row.get("Create Time"):
                row["Create Time"] = update["create_time"]
            row["Redeem Block"] = redeem_block
            row["Redeem Time"] = update.get("redeem_time") or ""
        # if tip_time is not None:
        #     row["Update Time"] = str(tip_time)
        if row != before:
            changed.append((address, before, dict(row)))
    return changed


def regenerate_right_panel():
    result = subprocess.run(
        [sys.executable, str(RIGHT_PANEL_SCRIPT)],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def resume_checkpoint(env, state, rows):
    """Undo only recorded tracker changes if a short reorg replaced our tip."""
    if state.get("missing_stxo_archive_tables"):
        raise RuntimeError("Previous Casascius checkpoint lacks archive coverage")
    height = int(state["last_checked_height"])
    expected = state.get("last_checked_hash")
    history = list(state.get("rollback", []))
    restored = False
    while True:
        digest, timestamp = header(env, height)
        if not expected:
            # Initial migration from the timestamp-only hourly checkpoint.
            if state.get("last_checked_block_time") != timestamp:
                raise RuntimeError("Legacy Casascius checkpoint does not match the database")
        if not expected or digest == expected:
            return height, digest, history, restored
        if not history:
            raise RuntimeError("No matching Casascius checkpoint within rollback history")
        prior = history.pop()
        for index, address, fields in prior["undo"]:
            if rows[index]["Address"] != address:
                raise RuntimeError("Casascius row identity changed")
            rows[index].update(fields)
        height, expected = prior["height"], prior["hash"]
        restored = True


def scan_range(env, rows, start, end, tip_time):
    # Keep the spend index range bounded even after a prolonged outage.
    addresses, changed = set(), []
    with tempfile.TemporaryDirectory(prefix="casascius_update_") as tmpdir:
        for lower in range(start, end, 144):
            upper = min(lower + 144, end)
            affected, missing = fetch_affected_addresses(env, rows, lower, upper, tmpdir)
            if missing:
                raise RuntimeError("Missing Casascius spend archives: " + ", ".join(missing))
            updates = fetch_recomputed_rows(env, affected, lower, upper, tmpdir)
            if set(updates) != set(affected):
                raise RuntimeError("Incomplete Casascius address coverage")
            addresses.update(affected)
            changed.extend(apply_updates(rows, updates, tip_time))
    return addresses, changed


def main():
    args = parse_args()
    rows, fieldnames = read_csv_rows(args.csv)
    fieldnames = ensure_year_field(fieldnames)
    state = read_state(args.state)
    env = read_env(ENV_PATH)
    pinned = os.getenv("CASASCIUS_EXPECTED_TIP")
    if pinned and (not state or args.from_height is not None or args.to_height is not None):
        raise RuntimeError("Managed Casascius runs require a published checkpoint")
    to_height = fetch_tip(env, args.to_height)
    tip_hash, tip_time = header(env, to_height)
    if pinned and pinned != f"{to_height}:{tip_hash}":
        raise RuntimeError("Casascius tip differs from the Target generation")
    if args.from_height is None and state:
        if state.get("tracker_sha256") and state["tracker_sha256"] != hashlib.sha256(args.csv.read_bytes()).hexdigest():
            raise RuntimeError("Casascius tracker disagrees with its checkpoint")
        from_height, base_hash, history, restored = resume_checkpoint(env, state, rows)
    else:
        from_height = args.from_height if args.from_height is not None else initial_checked_height(rows)
        base_hash, _ = header(env, from_height)
        history, restored = [], False
    if to_height < from_height:
        raise RuntimeError("Database is behind the Casascius checkpoint")
    initial_year_changes = apply_year_overrides(rows)
    before = [row.copy() for row in rows]
    affected, changed = scan_range(env, rows, from_height, to_height, tip_time)
    year_changes = apply_year_overrides(rows)
    changed_addresses = {address for address, _, _ in changed + initial_year_changes + year_changes if address}
    print(f"checked through {to_height} from {from_height}, affected {len(affected)}, changed {len(changed_addresses)}")
    if args.dry_run:
        for address, old, new in changed[:20]:
            print(f"{address}: {old.get('Status')} {old.get('Balance')} -> {new.get('Status')} {new.get('Balance')}")
        return
    if pinned and (fetch_tip(env, None) != to_height or header(env, to_height)[0] != tip_hash):
        raise RuntimeError("Database changed during Casascius scan")
    if to_height > from_height:
        undo = []
        for index, (old, new) in enumerate(zip(before, rows)):
            fields = {k: v for k, v in old.items() if k != "Year" and new[k] != v}
            if fields:
                undo.append([index, old["Address"], fields])
        history.append(dict(height=from_height, hash=base_hash, undo=undo))
    if changed_addresses or restored:
        write_csv_rows(args.csv, fieldnames, rows)
    if not args.skip_right_panel:
        regenerate_right_panel()
    if (state.get("last_checked_hash") != tip_hash or restored or changed_addresses
            or args.from_height is not None or not state.get("tracker_sha256")):
        write_state(args.state, {
            "last_checked_height": to_height,
            "last_checked_hash": tip_hash,
            "last_checked_block_time": tip_time,
            "previous_checked_height": from_height,
            "affected_address_count": len(affected),
            "changed_row_count": len(changed_addresses),
            "tracker_sha256": hashlib.sha256(args.csv.read_bytes()).hexdigest(),
            "rollback": history[-20:],
        })


if __name__ == "__main__":
    main()
