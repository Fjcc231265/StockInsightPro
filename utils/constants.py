"""Application-wide constants for StockInsightPro."""

APP_NAME = "StockInsightPro"
APP_TAGLINE = "Executive Stock Market Analysis Platform"
DEFAULT_TICKER = "AAPL"

# Executive dashboard color palette
COLORS = {
    "primary": "#1e3a5f",
    "secondary": "#2d6a9f",
    "accent": "#c9a227",
    "positive": "#1a7f4e",
    "negative": "#c0392b",
    "neutral": "#5a6a7a",
    "background": "#f4f6f9",
    "card_border": "#d8dee6",
    "text_muted": "#6b7c93",
    # Affordance for clickable controls (soft brand blue, not bright sky/cyan)
    "clickable": "#5b8fc7",
    "clickable_bg": "#e8eef5",
    "clickable_text": "#1e3a5f",
}

# Default page when the app starts (new browser session).
LANDING_SECTION = "Market Snapshot"

SYMBOL_OVERVIEW = "Symbol overview"

# Analysis hubs nested under Symbol Dashboard (formerly top-level menus).
SYMBOL_ANALYSIS_HUBS = (
    "Technical Analysis",
    "Fundamental Analysis",
    "News & Sentiment",
    "Options Intelligence",
)

# Main navigation sections (sidebar)
MAIN_SECTIONS = [
    LANDING_SECTION,
    "Sector Analysis",
    "Symbol Dashboard",
    "Scan Trades",
    "Reports",
    "Portfolio Watchlist",
    "Settings",
    "Education",
]

# Detail views for each Symbol Dashboard analysis hub.
DETAIL_SUBMENUS = {
    "Technical Analysis": [
        "Price chart",
        "Moving averages",
        "RSI",
        "MACD",
        "Support and resistance",
        "Volume analysis",
        "Candlestick patterns",
    ],
    "Fundamental Analysis": [
        "Income statement",
        "Balance sheet",
        "Cash flow statement",
        "Latest earnings release",
        "Earnings calendar",
        "Valuation ratios",
        "Growth metrics",
        "Profitability metrics",
        "Debt and liquidity",
    ],
    "News & Sentiment": [
        "Latest news",
        "Sentiment score",
        "Insider transactions",
        "Key risks",
        "Market catalysts",
        "AI summary",
    ],
    "Options Intelligence": [
        "Options Chain Viewer",
        "Open Interest Analysis",
        "Put/Call Ratio",
        "Implied Volatility",
        "IV Rank",
        "Gamma Exposure",
        "Max Pain",
        "AI Conclusions",
    ],
}

# Submenus keyed by main section
SUBMENUS = {
    "Market Snapshot": [
        "Live Snapshot",
        "Market Lean playbook",
    ],
    "Sector Analysis": [
        "Sector performance",
        "Sector rotation",
        "Breadth and movers",
    ],
    "Symbol Dashboard": [
        SYMBOL_OVERVIEW,
        *SYMBOL_ANALYSIS_HUBS,
    ],
    "Portfolio Watchlist": [
        "Add ticker",
        "Track favorites",
        "Compare stocks",
    ],
    "Scan Trades": [
        "Going Up",
        "Going Down",
        "Bottom Phising",
        "Breakout scan",
        "Pullback scan",
        "Volume surge scan",
    ],
    "Reports": [
        "Market & Sector Analysis",
        "Current Symbol",
    ],
    "Settings": [
        "API keys placeholder",
        "Data source selection",
        "Theme options",
        "User preferences",
    ],
    "Education": [
        "Learning roadmap",
        "Lesson library",
        "Trading tutor",
        "Stock P&L simulator",
        "Options P&L simulator",
        "Strategy payoff lab",
        "Market scenario lab",
    ],
}
