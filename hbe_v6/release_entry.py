"""V5-compatible Streamlit entry routing; a URL selects presentation, not access."""
from .terminal_navigation import DESTINATIONS

RELEASE_VERSION = "6.0.0"
RELEASE_URL_QUERY = "?view=command"
ROLLBACK_URL_QUERY = "?terminal=legacy"


def use_v6(params, *, disabled=False):
    """Keep the legacy root/rollback URL; permit canonical V6 shareable links."""
    if disabled:
        return False
    route, mode = params.get("view"), params.get("terminal")
    if mode is not None:
        return mode == "v6"
    return isinstance(route, str) and route in DESTINATIONS
