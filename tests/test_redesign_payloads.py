import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from unittest.mock import patch

from scripts.location import parse_bus_locations, parse_route_stations, should_refresh_route_stations
from scripts.realtime import get_realtime_data, parse_realtime_v2_data


FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


class FakeResponse:
    def __init__(self, payload, is_json):
        self.payload = payload
        self.is_json = is_json

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    def raise_for_status(self):
        return None

    async def json(self):
        return self.payload

    async def text(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return next(self.responses)


def test_v2_bus_arrival_keeps_existing_fields_and_adds_optional_details():
    now = datetime(2026, 10, 4, 1, 0, tzinfo=timezone.utc)

    snapshot = parse_realtime_v2_data(fixture("bus_realtime_v2.json"), 7001, [1001], now)

    assert snapshot.stop_id == 7001
    assert snapshot.route_ids == (1001,)
    assert snapshot.arrival_items == [{
        "route_id": 1001,
        "stop_id": 7001,
        "arrival_seq": 1,
        "remaining_stop_count": 3,
        "remaining_seat_count": 12,
        "remaining_time": timedelta(minutes=5),
        "low_plate": True,
        "current_stop_name": "한대앞역",
        "plate_no": "경기70아1234",
        "crowded": 2,
        "state_code": 2,
        "last_updated_time": now,
    }]


def test_v2_route_station_and_vehicle_location_fixtures_parse():
    now = datetime(2026, 10, 4, 1, 0, tzinfo=timezone.utc)

    assert parse_route_stations(fixture("bus_route_station_v2.json"), 1001, now) == [{
        "route_id": 1001,
        "station_seq": 1,
        "station_id": 200000001,
        "station_name": "한대앞역",
        "updated_at": now,
    }]
    location = parse_bus_locations(fixture("bus_location_v2.json"), 1001, now)[0]
    assert location["plate_no"] == "경기70아1234"
    assert location["crowded"] == 2
    assert location["remaining_seat_count"] == 12
    assert location["state_code"] == 2


def test_route_station_refresh_uses_a_24_hour_ttl():
    now = datetime(2026, 10, 4, 1, 0, tzinfo=timezone.utc)

    assert should_refresh_route_stations(None, now)
    assert not should_refresh_route_stations(now - timedelta(hours=23), now)
    assert should_refresh_route_stations(now - timedelta(hours=25), now)


def test_bus_v2_auth_error_falls_back_to_v1_fixture(monkeypatch):
    monkeypatch.setenv("BUS_API_KEY", "fixture-key")
    monkeypatch.setenv("BUS_ARRIVAL_V2", "1")
    v1_xml = (FIXTURES / "bus_realtime_v1.xml").read_text()
    session = FakeSession([
        FakeResponse({"response": {"header": {"resultCode": "30"}, "body": {"items": []}}}, True),
        FakeResponse(v1_xml, False),
    ])

    with patch("scripts.realtime.ClientSession", return_value=session):
        snapshot = asyncio.run(get_realtime_data(7001, [1001]))

    assert len(session.calls) == 2
    assert snapshot.arrival_items[0]["remaining_stop_count"] == 3
    assert snapshot.arrival_items[0]["current_stop_name"] is None


def test_bus_v2_no_data_result_code_is_an_empty_snapshot_without_fallback(monkeypatch):
    monkeypatch.setenv("BUS_API_KEY", "fixture-key")
    monkeypatch.setenv("BUS_ARRIVAL_V2", "1")
    session = FakeSession([
        FakeResponse({"response": {"header": {"resultCode": "4"}, "body": {"items": []}}}, True),
    ])

    with patch("scripts.realtime.ClientSession", return_value=session):
        snapshot = asyncio.run(get_realtime_data(7001, [1001]))

    assert len(session.calls) == 1
    assert snapshot.stop_id == 7001
    assert snapshot.route_ids == (1001,)
    assert snapshot.arrival_items == []


def test_bus_api_key_is_decoded_so_aiohttp_does_not_double_encode_it(monkeypatch):
    from utils.api_key import get_bus_api_key

    monkeypatch.setenv("BUS_API_KEY", "ab%2Bcd%2Fef%3D%3D")

    monkeypatch.setenv("BUS_ARRIVAL_V2", "1")
    assert get_bus_api_key() == "ab+cd/ef=="
    monkeypatch.setenv("BUS_API_KEY", "ab+cd/ef==")
    monkeypatch.setenv("BUS_ARRIVAL_V2", "1")
    assert get_bus_api_key() == "ab+cd/ef=="
    monkeypatch.setenv("BUS_API_KEY", "  ")
    monkeypatch.setenv("BUS_ARRIVAL_V2", "1")
    assert get_bus_api_key() is None
    monkeypatch.delenv("BUS_API_KEY")
    assert get_bus_api_key() is None


def test_bus_v2_request_sends_the_decoded_service_key(monkeypatch):
    monkeypatch.setenv("BUS_API_KEY", "ab%2Fcd%3D%3D")
    monkeypatch.setenv("BUS_ARRIVAL_V2", "1")
    session = FakeSession([FakeResponse(fixture("bus_realtime_v2.json"), True)])

    with patch("scripts.realtime.ClientSession", return_value=session):
        asyncio.run(get_realtime_data(7001, [1001]))

    assert session.calls[0][1]["params"]["serviceKey"] == "ab/cd=="


def _arrival_payload(route_type_code, seats):
    return {"response": {"msgHeader": {"resultCode": 0}, "msgBody": {"busArrivalList": [{
        "routeId": 1001, "routeTypeCd": route_type_code,
        "locationNo1": 2, "predictTime1": 4, "remainSeatCnt1": seats, "lowPlate1": 0,
        "stationNm1": "한대앞역", "plateNo1": "경기73바1131", "crowded1": 1, "stateCd1": 0,
        "locationNo2": "", "predictTime2": "", "remainSeatCnt2": "",
    }]}}}


def test_v2_general_bus_seat_count_is_unknown_not_full():
    # GBIS v2 reports 0 seats for standing-room buses (e.g. route 62, type 13);
    # the legacy feed reported -1, which clients treat as "no seat info".
    snapshot = parse_realtime_v2_data(_arrival_payload(13, 0), 7001, [1001])
    assert [item["remaining_seat_count"] for item in snapshot.arrival_items] == [-1]


def test_v2_seated_bus_keeps_reported_seat_count_including_full():
    assert parse_realtime_v2_data(_arrival_payload(11, 41), 7001, [1001]).arrival_items[0]["remaining_seat_count"] == 41
    assert parse_realtime_v2_data(_arrival_payload(11, 0), 7001, [1001]).arrival_items[0]["remaining_seat_count"] == 0
    assert parse_realtime_v2_data(_arrival_payload(None, 7), 7001, [1001]).arrival_items[0]["remaining_seat_count"] == 7


def test_v2_general_bus_location_seat_count_is_null():
    payload = {"response": {"msgHeader": {"resultCode": 0}, "msgBody": {"busLocationList": [
        {"plateNo": "경기73바1131", "stationSeq": 3, "remainSeatCnt": 0, "routeTypeCd": 13, "crowded": 1},
        {"plateNo": "경기70사1225", "stationSeq": 5, "remainSeatCnt": 0, "routeTypeCd": 11, "crowded": 2},
    ]}}}
    seats = [item["remaining_seat_count"] for item in parse_bus_locations(payload, 1001)]
    assert seats == [None, 0]


def test_location_no_data_result_code_means_no_running_vehicles():
    payload = {"response": {"msgHeader": {"resultCode": 4, "resultMessage": "결과가 존재하지 않습니다."}}}
    assert parse_bus_locations(payload, 1001) == []
    assert parse_route_stations(payload, 1001) == []


def test_legacy_fallback_always_uses_the_sample_key(monkeypatch):
    # The legacy feed rejects data.go.kr keys (resultCode 5), so after a v2
    # failure such as 429 it must still be called with its sample key.
    monkeypatch.setenv("BUS_API_KEY", "ab%2Fcd%3D%3D")
    monkeypatch.setenv("BUS_ARRIVAL_V2", "1")
    v1_xml = (FIXTURES / "bus_realtime_v1.xml").read_text()
    session = FakeSession([
        FakeResponse({"response": {"header": {"resultCode": "30"}, "body": {"items": []}}}, True),
        FakeResponse(v1_xml, False),
    ])

    with patch("scripts.realtime.ClientSession", return_value=session):
        asyncio.run(get_realtime_data(7001, [1001]))

    assert session.calls[0][1]["params"]["serviceKey"] == "ab/cd=="
    assert session.calls[1][1]["params"]["serviceKey"] == "1234567890"


def test_v2_arrivals_are_opt_in_and_default_to_the_legacy_feed(monkeypatch):
    monkeypatch.setenv("BUS_API_KEY", "real-key")
    monkeypatch.delenv("BUS_ARRIVAL_V2", raising=False)
    v1_xml = (FIXTURES / "bus_realtime_v1.xml").read_text()
    session = FakeSession([FakeResponse(v1_xml, False)])

    with patch("scripts.realtime.ClientSession", return_value=session):
        snapshot = asyncio.run(get_realtime_data(7001, [1001]))

    assert len(session.calls) == 1
    assert session.calls[0][1]["params"]["serviceKey"] == "1234567890"
    assert snapshot.arrival_items[0]["remaining_stop_count"] == 3


def test_location_refresh_runs_every_configured_minutes(monkeypatch):
    from main import should_refresh_locations

    monkeypatch.delenv("BUS_LOCATION_INTERVAL_MINUTES", raising=False)
    assert should_refresh_locations(datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc))
    assert not should_refresh_locations(datetime(2026, 12, 14, 7, 1, tzinfo=timezone.utc))
    monkeypatch.setenv("BUS_LOCATION_INTERVAL_MINUTES", "1")
    assert should_refresh_locations(datetime(2026, 12, 14, 7, 1, tzinfo=timezone.utc))
    monkeypatch.setenv("BUS_LOCATION_INTERVAL_MINUTES", "oops")
    assert should_refresh_locations(datetime(2026, 12, 14, 7, 2, tzinfo=timezone.utc))
