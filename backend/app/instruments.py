"""Read-only instrument catalogue; catalogue presence never grants execution permission."""

INSTRUMENTS = (
    {
        "symbol": "XAUUSD",
        "name": "Gold / US Dollar",
        "asset_class": "METAL",
        "market": "SPOT",
        "execution_enabled": True,
    },
)


def list_instruments():
    """Return defensive copies of the configured instrument catalogue."""
    return [dict(item) for item in INSTRUMENTS]
