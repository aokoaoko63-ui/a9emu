"""Service handlers. Import order matters only for route priority (first match wins)."""
from . import eve, misc, migration, janus, lobby, fuel, assets, social, osiris  # noqa: F401
from . import tle_api  # noqa: F401 (TLE-only endpoints; before fallback)
from . import fallback  # noqa: F401  (must be last)
