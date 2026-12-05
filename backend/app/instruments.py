"""Reference instrument catalogue; entries are not broker execution approval."""
INSTRUMENTS = (
    ("XAUUSD", "COMMODITY", "Gold priced in US dollars"),
    ("EURUSD", "FOREX", "Euro / US dollar"),
    ("GBPUSD", "FOREX", "British pound / US dollar"),
    ("USDJPY", "FOREX", "US dollar / Japanese yen"),
    ("AUDUSD", "FOREX", "Australian dollar / US dollar"),
    ("USDCAD", "FOREX", "US dollar / Canadian dollar"),
    ("USDCHF", "FOREX", "US dollar / Swiss franc"),
    ("NZDUSD", "FOREX", "New Zealand dollar / US dollar"),
    ("NAS100", "INDEX", "Nasdaq 100 index reference"),
    ("US30", "INDEX", "US 30 index reference"),
    ("SPX500", "INDEX", "S&P 500 index reference"),
    ("BTCUSD", "CRYPTO", "Bitcoin / US dollar reference"),
    ("ETHUSD", "CRYPTO", "Ether / US dollar reference"),
)

def list_instruments():
    """Return catalogue metadata without implying broker availability or trade permission."""
    return [{"symbol": s, "asset_class": a, "description": d,
             "catalogue_only": True, "broker_verified": False,
             "execution_enabled": False} for s, a, d in INSTRUMENTS]
