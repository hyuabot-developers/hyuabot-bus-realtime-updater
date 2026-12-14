from typing import Any

# GBIS routeTypeCd values for standing-room ("일반형") buses. They have no seat
# counting: the legacy feed reports -1 for them, but GBIS v2 reports 0, which
# clients would render as a full bus.
#   13 일반형시내버스, 23 일반형농어촌버스, 30 마을버스,
#   43 일반형시외버스, 53 일반형공항버스
NO_SEAT_INFO_ROUTE_TYPES = {13, 23, 30, 43, 53}
UNKNOWN_SEAT_COUNT = -1


def route_reports_seats(route_type_code: Any) -> bool:
    try:
        return int(route_type_code) not in NO_SEAT_INFO_ROUTE_TYPES
    except (TypeError, ValueError):
        # Unknown type: keep whatever GBIS reported.
        return True
