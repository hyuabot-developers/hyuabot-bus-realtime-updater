import os
from urllib.parse import unquote


def get_bus_api_key() -> str | None:
    """Return BUS_API_KEY in its decoded form, or None when it is not set.

    data.go.kr issues both an encoded key (with %2F, %3D, ...) and a decoded
    one. aiohttp percent-encodes query parameters, so an encoded key would be
    double-encoded and rejected as SERVICE_KEY_IS_NOT_REGISTERED_ERROR.
    Decoding is a no-op for a key that is already decoded.
    """
    api_key = (os.getenv("BUS_API_KEY") or "").strip()
    return unquote(api_key) if api_key else None


def _env_flag(name: str) -> bool:
    return (os.getenv(name) or "").strip().lower() in {"1", "true", "yes", "on"}


def use_v2_arrivals() -> bool:
    """GBIS v2 arrivals are opt-in.

    The realtime loop polls every stop several times a minute, which uses up
    the data.go.kr daily quota (about 10,000 calls) within an hour. The legacy
    feed has no quota and carries everything clients show.
    """
    return _env_flag("BUS_ARRIVAL_V2")


def location_interval_minutes() -> int:
    """Minutes between GBIS v2 vehicle location refreshes (default 2).

    One refresh calls the API once per route; every two minutes keeps the
    daily call count under the data.go.kr quota during service hours.
    """
    try:
        value = int(os.getenv("BUS_LOCATION_INTERVAL_MINUTES", "2"))
    except ValueError:
        return 2
    return max(1, value)
