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
