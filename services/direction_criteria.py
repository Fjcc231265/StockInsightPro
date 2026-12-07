"""Shared directional vocabulary and thresholds for net takeaways.

All recommendation chips should use:
- Going up (green)
- Sideways (yellow)
- Going down (red)
"""

from __future__ import annotations

GOING_UP = "Going up"
GOING_DOWN = "Going down"
SIDEWAYS = "Sideways"

# Four-pillar composite (Tech + Fund + Options + Sentiment), typical range ~-4..+4.
SYMBOL_COMPOSITE_UP = 1.5
SYMBOL_COMPOSITE_DOWN = -1.5

# ETF tech+options composite, typical range ~-2..+2.
ETF_COMPOSITE_UP = 1.0
ETF_COMPOSITE_DOWN = -1.0

# Near-term options lean (shared by Options AI Conclusions and report options pillar).
OPTIONS_PUT_CALL_BULLISH = 0.8
OPTIONS_PUT_CALL_BEARISH = 1.2
OPTIONS_MAX_PAIN_GAP_PCT = 2.0  # percent vs spot

# News/sentiment composite is 0..100.
NEWS_COMPOSITE_UP = 65.0
NEWS_COMPOSITE_DOWN = 35.0

DIRECTION_CAPTION = (
    "Recommendation colors: Going up = green, Sideways = yellow, Going down = red."
)


def direction_from_signed_score(score: float) -> str:
    """Map a signed pillar/composite contribution to the shared vocabulary."""
    if score > 0:
        return GOING_UP
    if score < 0:
        return GOING_DOWN
    return SIDEWAYS


def overall_symbol_direction(score: float) -> tuple[str, str, str]:
    """Four-pillar symbol/report composite thresholds."""
    if score >= SYMBOL_COMPOSITE_UP:
        return (
            GOING_UP,
            "green",
            "The evidence leans bullish. Technicals, fundamentals, options, and/or news sentiment are constructive enough to outweigh the opposing signals.",
        )
    if score <= SYMBOL_COMPOSITE_DOWN:
        return (
            GOING_DOWN,
            "red",
            "The evidence leans bearish. Downside risk dominates because weak trend, weak fundamentals, defensive options positioning, or negative news outweigh the positive evidence.",
        )
    return (
        SIDEWAYS,
        "yellow",
        "The evidence is mixed. The better stance is neutral until price, fundamentals, options, or news sentiment gives cleaner confirmation.",
    )


def overall_etf_direction(score: float) -> tuple[str, str, str]:
    """ETF tech+options composite thresholds."""
    if score >= ETF_COMPOSITE_UP:
        return (
            GOING_UP,
            "green",
            "The ETF lean is bullish: technical structure and/or options positioning favor upside.",
        )
    if score <= ETF_COMPOSITE_DOWN:
        return (
            GOING_DOWN,
            "red",
            "The ETF lean is bearish: weak technicals and/or defensive options positioning favor downside risk.",
        )
    return (
        SIDEWAYS,
        "yellow",
        "The ETF lean is mixed/sideways. Wait for cleaner confirmation from price or options flow.",
    )


def options_signal_scores(put_call: float | None, max_pain_gap_pct: float | None) -> tuple[int, int]:
    """Return (put_call_score, max_pain_score) in {-1, 0, +1} using shared thresholds."""
    pc_score = 0
    if put_call is not None:
        if put_call < OPTIONS_PUT_CALL_BULLISH:
            pc_score = 1
        elif put_call > OPTIONS_PUT_CALL_BEARISH:
            pc_score = -1

    mp_score = 0
    if max_pain_gap_pct is not None:
        if max_pain_gap_pct > OPTIONS_MAX_PAIN_GAP_PCT:
            mp_score = 1
        elif max_pain_gap_pct < -OPTIONS_MAX_PAIN_GAP_PCT:
            mp_score = -1
    return pc_score, mp_score


def options_direction_from_signals(
    put_call: float | None,
    max_pain_gap_pct: float | None,
) -> tuple[str, float, str]:
    """Classify near-term options lean with shared thresholds and vocabulary.

    Conflicting put/call vs max-pain signals resolve to Sideways. A strongly
    call-leaning put/call never becomes Going down only because max pain is below spot.
    """
    pc_score, mp_score = options_signal_scores(put_call, max_pain_gap_pct)
    put_call_txt = "n/a" if put_call is None else f"{put_call:.2f}"
    gap_txt = "n/a" if max_pain_gap_pct is None else f"{max_pain_gap_pct:+.2f}%"

    if pc_score == 1 and mp_score == 1:
        return (
            GOING_UP,
            1.0,
            "Bullish tilt. Call-side positioning and max-pain levels sit above spot.",
        )
    if pc_score == -1 and mp_score == -1:
        return (
            GOING_DOWN,
            -1.0,
            "Bearish / defensive tilt. Put-side positioning is elevated and max pain sits below spot.",
        )
    if pc_score == 1 and mp_score == -1:
        return (
            SIDEWAYS,
            0.2,
            (
                f"Sideways lean: near-term put/call is call-leaning at {put_call_txt}, "
                f"but max pain sits below spot ({gap_txt}). "
                "The two signals conflict, so the near-term options read stays range-bound rather than directional."
            ),
        )
    if pc_score == -1 and mp_score == 1:
        return (
            SIDEWAYS,
            -0.2,
            (
                f"Sideways lean: near-term put/call is put-leaning at {put_call_txt}, "
                f"but max pain sits above spot ({gap_txt}). "
                "The two signals conflict, so the near-term options read stays range-bound rather than directional."
            ),
        )
    if pc_score == 1:
        return (
            GOING_UP,
            0.7,
            f"Call-leaning put/call at {put_call_txt}; max pain is close to spot.",
        )
    if pc_score == -1:
        return (
            GOING_DOWN,
            -0.7,
            f"Put-leaning put/call at {put_call_txt}; max pain is close to spot.",
        )
    if mp_score == 1:
        return (
            GOING_UP,
            0.5,
            "Max pain is above spot, while put/call positioning is balanced.",
        )
    if mp_score == -1:
        return (
            GOING_DOWN,
            -0.5,
            "Max pain is below spot, while put/call positioning is balanced.",
        )
    return (
        SIDEWAYS,
        0.0,
        "Sideways / pinning setup. Options open interest is centered close to spot.",
    )


def news_direction_from_composite(
    composite: float,
    *,
    risk_count: int = 0,
    catalyst_count: int = 0,
) -> tuple[str, str, float]:
    """Map live news composite (0..100) to Going up / Sideways / Going down."""
    score = round((float(composite) - 50.0) / 25.0, 1)
    if catalyst_count > risk_count:
        score += 0.3
    elif risk_count > catalyst_count:
        score -= 0.3
    score = round(max(-2.0, min(2.0, score)), 1)

    if composite >= NEWS_COMPOSITE_UP and catalyst_count >= risk_count:
        return GOING_UP, "green", max(score, 0.5)
    if composite <= NEWS_COMPOSITE_DOWN and risk_count >= catalyst_count:
        return GOING_DOWN, "red", min(score, -0.5)
    if composite >= NEWS_COMPOSITE_UP:
        return GOING_UP, "green", max(score, 0.5)
    if composite <= NEWS_COMPOSITE_DOWN:
        return GOING_DOWN, "red", min(score, -0.5)
    return SIDEWAYS, "yellow", score


def normalize_direction_label(label: str | None) -> str:
    """Normalize legacy adjectives onto the shared recommendation vocabulary."""
    text = str(label or "").strip().lower()
    if not text:
        return SIDEWAYS
    if any(token in text for token in ("going up", "bullish", "strong", "constructive", "positive")):
        if "mixed" in text or "sideways" in text or "neutral" in text:
            return SIDEWAYS
        return GOING_UP
    if any(token in text for token in ("going down", "bearish", "weak", "defensive", "negative", "cautious")):
        if "mixed" in text or "sideways" in text or "neutral" in text:
            return SIDEWAYS
        return GOING_DOWN
    return SIDEWAYS


def color_for_direction(direction: str) -> str:
    """Return green/yellow/red for a shared direction label."""
    if direction == GOING_UP:
        return "green"
    if direction == GOING_DOWN:
        return "red"
    return "yellow"
