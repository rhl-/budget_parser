"""Where each kind of figure comes from, so that every table and chart can name and link its source."""
from . import offered, st3, staff

SOURCES = {
    "comptroller": ("financial reports of local governments, State Comptroller", offered.COMPTROLLER),
    "detailed": ("account-by-account financial reports, State Comptroller", offered.COMPTROLLER),
    "levies": ("tax rates and levies by municipality, Open NY", "https://data.ny.gov/d/iq85-sdzs"),
    "aid": ("state aid to school districts, Open NY", "https://data.ny.gov/d/9pb8-dg53"),
    "accounts": ("ST-3 financial reports, State Education Department", st3.PAGE),
    "cap": ("property tax report cards, State Education Department", offered.REPORT_CARDS),
    "staff": ("personnel statistics, State Education Department", staff.PAGE),
    "headcount": ("Common Core of Data staff files, National Center for Education Statistics", "https://nces.ed.gov/ccd/files.asp"),
    "cpi": ("Consumer Price Index CUURS12ASA0, Bureau of Labor Statistics", "https://data.bls.gov/timeseries/CUURS12ASA0"),
    "health": ("health insurance cost per hour CMU3150000000000D, Bureau of Labor Statistics", "https://data.bls.gov/timeseries/CMU3150000000000D"),
}


def cited(*names: str) -> list[tuple[str, str]]:
    return [SOURCES[name] for name in names]
