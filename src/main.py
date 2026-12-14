import asyncio
import logging
import os
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, select, delete, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from models import BusRouteStop, BusRealtime
from scripts.location import refresh_bus_route_data
from scripts.realtime import BusRealtimeSnapshot, get_realtime_data
from utils.api_key import location_interval_minutes
from utils.database import get_db_engine, get_master_db_engine

DEFAULT_STALE_TTL_SECONDS = 120


def _stale_ttl_seconds() -> int:
    raw_value = os.getenv("REALTIME_STALE_TTL_SECONDS")
    if raw_value is None:
        return DEFAULT_STALE_TTL_SECONDS
    try:
        value = int(raw_value)
    except ValueError:
        value = 0
    if value <= 0:
        logging.warning(
            "Invalid REALTIME_STALE_TTL_SECONDS=%r (must be a positive integer); using %d",
            raw_value, DEFAULT_STALE_TTL_SECONDS,
        )
        return DEFAULT_STALE_TTL_SECONDS
    return value


def should_refresh_locations(now: datetime) -> bool:
    """Refresh GBIS v2 vehicle locations only every few minutes (quota)."""
    minute_of_day = now.hour * 60 + now.minute
    return minute_of_day % location_interval_minutes() == 0


async def main(iteration: int = 0):
    connection = get_db_engine()
    try:
        await execute_with_connection(connection, iteration)
    except OperationalError:
        connection = get_master_db_engine()
        await execute_with_connection(connection, iteration)


async def execute_with_connection(connection, iteration: int = 0):
    session_constructor = sessionmaker(bind=connection)
    session = session_constructor()
    try:
        await execute_script(session, iteration)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


async def execute_script(session, iteration: int = 0):
    stop_group = defaultdict(list)
    stop_query = select(BusRouteStop.stop_id, BusRouteStop.route_id)
    for stop_id, route_id in session.execute(stop_query):
        stop_group[stop_id].append(route_id)
    job_list = [get_realtime_data(stop_id, route_id_list) for stop_id, route_id_list in stop_group.items()]
    results = await asyncio.gather(*job_list, return_exceptions=True)
    snapshots: list[BusRealtimeSnapshot] = []
    for stop_id, result in zip(stop_group.keys(), results):
        if isinstance(result, BaseException):
            print(f"Bus realtime fetch failed for stop {stop_id}:", result)
        else:
            snapshots.append(result)
    if stop_group and not snapshots:
        raise RuntimeError("All bus realtime fetches failed")
    for snapshot in snapshots:
        session.execute(delete(BusRealtime).where(and_(
            BusRealtime.stop_id == snapshot.stop_id,
            BusRealtime.route_id.in_(snapshot.route_ids),
        )))
        if snapshot.arrival_items:
            insert_statement = insert(BusRealtime).values(snapshot.arrival_items)
            session.execute(insert_statement)
    if snapshots:
        # Drop rows that no successful fetch refreshed, e.g. stops whose fetch
        # raised, so stale arrivals do not linger. Uses the database clock.
        stale_ttl_seconds = _stale_ttl_seconds()
        session.execute(delete(BusRealtime).where(
            BusRealtime.last_updated_time < func.now() - timedelta(seconds=stale_ttl_seconds)
        ))
    if iteration == 0 and should_refresh_locations(datetime.now(timezone.utc)):
        try:
            await refresh_bus_route_data(session)
        except Exception as error:  # noqa: BLE001 - route/location data is additive
            print("Bus location and route-stop refresh skipped:", error)
    session.commit()


async def run_loop():
    # CronJob fires every minute; loop several times within that window to
    # achieve sub-minute refresh. Tuned via LOOP_ITERATIONS / LOOP_INTERVAL_SECONDS
    # (default: every 15s, 4 iterations per minute). Pacing keeps the loop inside
    # the 60s window so consecutive CronJob runs never overlap.
    iterations = int(os.getenv("LOOP_ITERATIONS", "4"))
    interval = float(os.getenv("LOOP_INTERVAL_SECONDS", "15"))
    for i in range(iterations):
        started_at = time.monotonic()
        try:
            await main(i)
        except Exception as e:  # noqa: BLE001 - keep loop alive on transient errors
            print("Bus realtime iteration failed:", e)
        if i < iterations - 1:
            await asyncio.sleep(max(0.0, interval - (time.monotonic() - started_at)))


if __name__ == '__main__':
    asyncio.run(run_loop())
