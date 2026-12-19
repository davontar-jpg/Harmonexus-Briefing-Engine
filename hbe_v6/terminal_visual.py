"""Single visual token source for the opt-in V6 Streamlit terminal."""
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType


TOKENS = MappingProxyType({
    "canvas": "#0b0e13",
    "graphite": "#10151d",
    "surface": "#151b25",
    "raised": "#1b2330",
    "rule": "#323e4e",
    "strong-rule": "#56637a",
    "text": "#eff2f5",
    "muted": "#aab6c5",
    "dim": "#96a4b6",
    "identity": "#e0c194",
    "identity-ink": "#20170d",
    "bullish": "#83c4a9",
    "bearish": "#efa1a8",
    "neutral": "#bac7d7",
    "warning": "#f0bd7d",
    "focus": "#f5d9a9",
    "sans": "system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
    "editorial": "Georgia, 'Times New Roman', serif",
    "mono": "'Cascadia Mono', 'SFMono-Regular', Consolas, monospace",
    "space-1": "0.25rem",
    "space-2": "0.5rem",
    "space-3": "0.75rem",
    "space-4": "1rem",
    "space-5": "1.25rem",
    "space-6": "1.5rem",
    "space-8": "2rem",
    "space-10": "2.5rem",
    "radius": "0.3rem",
    "content-max": "112rem",
    "directory-width": "17.5rem",
    "control-min": "2.75rem",
    "motion": "120ms",
})


@lru_cache(maxsize=1)
def terminal_styles() -> str:
    """Generate the same CSS payload across reruns without re-reading disk."""
    declarations = ";\n".join(f" --hbe-{name}: {value}" for name, value in TOKENS.items())
    sheet = Path(__file__).with_name("terminal.css").read_text(encoding="utf-8")
    sheet += "\n" + Path(__file__).with_name("structural.css").read_text(encoding="utf-8")
    return f".stApp {{\n{declarations};\n}}\n{sheet}"


def apply_terminal_visuals(st) -> None:
    """Install the visual system only in the opt-in V6 entry point."""
    st.html(f"<style>{terminal_styles()}</style>")


def plotly_terminal_layout() -> dict:
    """Fresh, Plotly-safe values derived from the same terminal palette."""
    axis = {
        "gridcolor": TOKENS["rule"],
        "linecolor": TOKENS["strong-rule"],
        "tickfont": {"family": TOKENS["mono"], "color": TOKENS["muted"], "size": 11},
        "zerolinecolor": TOKENS["strong-rule"],
        "automargin": True,
    }
    return {
        "font": {"family": TOKENS["sans"], "color": TOKENS["text"], "size": 12},
        "paper_bgcolor": TOKENS["canvas"],
        "plot_bgcolor": TOKENS["canvas"],
        "colorway": [TOKENS[key] for key in ("identity", "bullish", "bearish", "neutral", "warning")],
        "margin": {"l": 8, "r": 8, "t": 18, "b": 14},
        "xaxis": {**axis, "tickfont": dict(axis["tickfont"])},
        "yaxis": {**axis, "tickfont": dict(axis["tickfont"])},
        "hoverlabel": {"bgcolor": TOKENS["surface"], "bordercolor": TOKENS["strong-rule"]},
    }
